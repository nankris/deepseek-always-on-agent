"""Shared noise grouping and single-turn handling for every variant."""
import json
import time
from agent.common import log, trim, tool_calls
from agent.tools import ROUTER_TOOLS


def groups(events: list[dict], enabled: bool, key: str = 'due_at') -> list[list[dict]]:
    """Keep non-noise singleton; combine only contiguous co-scheduled noise."""
    result = []
    for event in events:
        if (enabled and event['kind'] == 'noise' and result
                and result[-1][0]['kind'] == 'noise'
                and result[-1][0][key] == event[key]):
            result[-1].append(event)
        else:
            result.append([event])
    return result


def handle_group(runner: object, events: list[dict]) -> None:
    """Use the legacy handler for singles, one model decision for noise clumps."""
    if len(events) == 1:
        runner.handle(events[0])
        return
    assert all(e['kind'] == 'noise' for e in events)
    store = getattr(runner, 'store', None)
    router = hasattr(runner, 'store')
    pending = []
    for event in events:
        if not store and event['trigger_id'] in runner.seen:
            log(runner.directory / 'decisions.jsonl', trigger_id=event['trigger_id'],
                event_id=event['id'], kind='duplicate')
            continue
        runner.seen.add(event['trigger_id'])
        pending.append(event)
        log(runner.directory / 'lifecycle.jsonl', trigger_id=event['trigger_id'], phase='started')
    if not pending:
        return
    allowed = [e for e in pending if not router or e['sender'] in ('hari', 'ci-bot')]
    kind, args = 'ignore', {'reason': 'sender not allowed'}
    if allowed:
        content = 'Triggers queued meanwhile as one batch\n' + '\n'.join(
            e['trigger_id'] + ': ' + json.dumps(e) for e in allowed)
        message = {'role': 'user', 'content': content}
        if runner.messages[-1] != message:
            runner.messages.append(message)
        trim(runner.messages)
        if store:
            store.save_history(runner.messages)
        try:
            response = runner.llm.call(runner.messages, ROUTER_TOOLS if router else [],
                                       'router' if router else 'single',
                                       allowed[0]['trigger_id'], **({'required': True} if router else {}))
            if router:
                calls = tool_calls(response, ROUTER_TOOLS, runner.directory, allowed[0], 'router')
                if len(calls) != 1 or calls[0]['function']['name'] != 'ignore':
                    raise ValueError('noise batch requires one ignore decision')
                args = json.loads(calls[0]['function']['arguments'])
                if set(args) != {'reason'} or not isinstance(args['reason'], str):
                    raise ValueError('invalid ignore arguments')
                runner.messages.extend([response, {'role': 'tool', 'tool_call_id': calls[0]['id'],
                                                  'content': 'decision recorded'}])
                kind = 'ignore'
            else:
                runner.messages.append(response)
                kind, args = 'ended', {'summary': response.get('content', '')}
        except Exception as exc:
            kind, args = 'failed', {'reason': str(exc)}
    decisions = [(e, kind, args) if e in allowed else
                 (e, 'ignore', {'reason': 'sender not allowed'}) for e in pending]
    if store:
        # All receipts and history commit together, including after recovery.
        with store.connect() as db:
            for event, status, payload in decisions:
                db.execute('INSERT INTO decisions(trigger_id,kind,payload,at) VALUES (?,?,?,?)',
                           (event['trigger_id'], status, json.dumps(payload), time.time()))
                db.execute("UPDATE triggers SET status='decided' WHERE trigger_id=?", (event['trigger_id'],))
            store.save_history(runner.messages, db)
    for event, status, payload in decisions:
        if router:
            log(runner.directory / 'decisions.jsonl', trigger_id=event['trigger_id'],
                event_id=event['id'], kind=status, args=payload)
        log(runner.directory / 'lifecycle.jsonl', trigger_id=event['trigger_id'],
            phase='ended', status=status)
