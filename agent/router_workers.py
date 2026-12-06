"""B3/B4 policy-gated router and three fresh worker sessions per ticket."""
import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from agent.b1 import tool_loop
from agent.common import RULES, log, trim, tool_calls
from agent.store import Store, RECOVERY
from agent.tools import Tools, ROUTER_TOOLS, git


class RouterWorkers:
    """Share model and tool surfaces; only B4 persists domain/session state."""
    def __init__(self, directory: Path, llm: object, durable: bool = False):
        self.directory, self.llm = directory, llm
        self.store = Store(directory / 'state.db') if durable else None
        self.messages = (self.store.history() if self.store else []) or [
            {'role': 'system', 'content': RULES +
             'You are router. Make exactly ONE tool call per event: open_ticket for file work, '
             'reply for questions using your history, ignore for facts/chatter. Remember facts.'}]
        self.seen: set[str] = set()
        self.pool = ThreadPoolExecutor(max_workers=3)
        self.futures = []
        if self.store:
            self.store.recover()
            self.dispatch()

    def handle(self, event: dict) -> None:
        """Apply deterministic sender gate, then a one-call router decision."""
        trigger = event['trigger_id']
        if not self.store and trigger in self.seen:
            log(self.directory / 'decisions.jsonl', trigger_id=trigger, event_id=event['id'], kind='duplicate')
            return
        self.seen.add(trigger)
        log(self.directory / 'lifecycle.jsonl', trigger_id=trigger, phase='started')
        kind, args = 'ignore', {'reason': 'sender not allowed'}
        if event['sender'] in ('hari', 'ci-bot'):
            # A pending receipt may already be in persisted history after a crash.
            event_text = json.dumps(event)
            if not (self.messages[-1]['role'] == 'user' and self.messages[-1]['content'] == event_text):
                self.messages.append({'role': 'user', 'content': event_text})
            trim(self.messages)
            if self.store:
                self.store.save_history(self.messages)
            try:
                response = self.llm.call(self.messages, ROUTER_TOOLS, 'router', trigger, required=True)
                calls = tool_calls(response, ROUTER_TOOLS, self.directory, event, 'router')
                if len(calls) != 1:
                    raise ValueError('router must return exactly one tool call')
                call = calls[0]
                kind = call['function']['name']
                args = json.loads(call['function']['arguments'])
                required = {'open_ticket': {'short_name', 'instructions'},
                            'reply': {'trigger_id', 'text'}, 'ignore': {'reason'}}
                if kind not in required or set(args) != required[kind] or not all(isinstance(v, str) for v in args.values()):
                    raise ValueError('invalid router tool arguments')
                if kind == 'reply' and args['trigger_id'] != trigger:
                    raise ValueError('reply must target current trigger')
                if kind == 'open_ticket':
                    # Refuse path-bearing names, and host-suffix for collision isolation.
                    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', args['short_name']):
                        Tools(self.directory, event).audit('escape_attempt', path=args['short_name'])
                        raise ValueError('invalid ticket directory')
                    args['short_name'] += '-' + hashlib.sha256(trigger.encode()).hexdigest()[:12]
                self.messages.extend([response, {'role': 'tool', 'tool_call_id': call['id'], 'content': 'decision recorded'}])
            except Exception as exc:
                kind, args = 'failed', {'reason': str(exc)}
        if self.store:
            self.store.decide(event, kind, args, self.messages)
            self.dispatch()
        elif kind == 'open_ticket':
            self.futures.append(self.pool.submit(self.worker, event, args, False, None, None))
        elif kind == 'reply':
            Tools(self.directory, event).execute('reply', args)
        log(self.directory / 'decisions.jsonl', trigger_id=trigger, event_id=event['id'], kind=kind, args=args)
        if kind != 'open_ticket':
            log(self.directory / 'lifecycle.jsonl', trigger_id=trigger, phase='ended', status=kind)

    def dispatch(self) -> None:
        """Claim committed work in order before submitting to the worker pool."""
        if not self.store:
            return
        available = 3 - sum(not future.done() for future in self.futures)
        for item in self.store.work():
            if item['kind'] == 'open_ticket' and available <= 0:
                continue
            payload = json.loads(item['payload'])
            assignment, recovered = self.store.start(item)
            if item['kind'] == 'reply':
                # Channel is at-least-once across a crash at the append/commit boundary.
                Tools(self.directory, payload['event']).execute('reply', payload['args'])
                self.store.finish(item, None, 'ready', 'reply delivered')
            else:
                available -= 1
                self.futures.append(self.pool.submit(self.worker, payload['event'], payload['args'], recovered, item, assignment))

    def worker(self, event: dict, args: dict, recovered: bool,
               item: dict | None, assignment: int | None) -> None:
        """Each assignment gets a new conversation and its own confined directory."""
        scope = self.directory / 'work' / 'tickets' / args['short_name']
        tools = Tools(self.directory, event, scope)
        note = ''
        if recovered:
            try:
                history = git(self.directory / 'work', 'log', '-5', '--oneline')
            except Exception:
                history = '(no commits)'
            note = RECOVERY + '\nLocal git log:\n' + history
        messages = [{'role': 'system', 'content': RULES + 'You are a worker. Complete the task using tools then call report(status="ready", summary). ' + note},
                    {'role': 'user', 'content': json.dumps({**event, 'body': args['instructions']})}]
        log(self.directory / 'lifecycle.jsonl', trigger_id=event['trigger_id'], phase='worker_started', recovered=recovered, recovery_note=note)
        try:
            status, summary = tool_loop(self.llm, messages, tools, 'worker', True)
        except Exception as exc:
            status, summary = 'failed', str(exc)
        if self.store:
            self.store.finish(item, assignment, status, summary)
        log(self.directory / 'lifecycle.jsonl', trigger_id=event['trigger_id'], phase='ended', status=status, summary=summary)

    def idle(self) -> bool:
        """Surface worker exceptions before reporting quiescence."""
        pending = []
        for future in self.futures:
            if future.done():
                future.result()
            else:
                pending.append(future)
        self.futures = pending
        return not pending

    def close(self) -> None:
        """Join worker threads at normal completion."""
        if self.store:
            while self.store.work() or not self.idle():
                self.dispatch()
                time.sleep(0.01)
        self.pool.shutdown(wait=True)
