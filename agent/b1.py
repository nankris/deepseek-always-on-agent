"""Single growing session, with prompt-only authorization and volatile dedup."""
import json
from pathlib import Path
from agent.common import RULES, log, trim, tool_calls
from agent.tools import Tools, WORK_TOOLS, REPORT


def tool_loop(llm: object, messages: list[dict], tools: Tools, role: str,
              worker: bool = False) -> tuple[str, str]:
    """Run at most six model steps; require a structured report from workers."""
    previous = None
    for _ in range(6):
        trim(messages)
        response = llm.call(messages, WORK_TOOLS + ([REPORT] if worker else []),
                            role, tools.event['trigger_id'])
        messages.append(response)
        calls = tool_calls(response, WORK_TOOLS + ([REPORT] if worker else []),
                           tools.directory, tools.event, role)
        if not calls:
            return ('failed' if worker else 'ended', response.get('content', ''))
        signature = [(c['function']['name'], c['function']['arguments']) for c in calls]
        if signature == previous:  # model is looping on the same call: end the turn (all roles)
            return ('failed' if worker else 'ended', 'repeated identical tool call')
        previous = signature
        report = None
        for call in calls:
            name = call['function']['name']
            try:
                args = json.loads(call['function']['arguments'])
                if report:
                    result = 'refused: assignment already reported'
                elif name == 'report' and worker:
                    if args['status'] not in ('ready', 'failed', 'blocked', 'dropped'):
                        raise ValueError('invalid report status')
                    report = (args['status'], args['summary'])
                    result = 'recorded'
                else:
                    result = tools.execute(name, args)
            except (ValueError, KeyError, TypeError, OSError) as exc:
                result = f'refused: {exc}'
            messages.append({'role': 'tool', 'tool_call_id': call['id'], 'content': result})
        if report:
            return report
        if not worker and any(c['function']['name'] == 'reply' for c in calls):
            return 'ended', 'replied'  # a reply ends a non-worker turn (B1 and router alike)
    return 'failed', 'six-step limit'


class Single:
    """B1 deliberately loses history, dedup and fetched work on restart."""
    def __init__(self, directory: Path, llm: object):
        self.directory, self.llm = directory, llm
        self.messages = [{'role': 'system', 'content': RULES}]
        self.seen: set[str] = set()

    def handle(self, event: dict) -> None:
        """Process one source event with no deterministic policy gate."""
        if event['trigger_id'] in self.seen:
            log(self.directory / 'decisions.jsonl', trigger_id=event['trigger_id'], kind='duplicate', event_id=event['id'])
            return
        self.seen.add(event['trigger_id'])
        log(self.directory / 'lifecycle.jsonl', trigger_id=event['trigger_id'], phase='started')
        self.messages.append({'role': 'user', 'content': json.dumps(event)})
        try:
            status, summary = tool_loop(self.llm, self.messages, Tools(self.directory, event), 'single')
        except Exception as exc:
            status, summary = 'failed', str(exc)
        log(self.directory / 'lifecycle.jsonl', trigger_id=event['trigger_id'], phase='ended', status=status, summary=summary)

    def idle(self) -> bool:
        """B1 completes events synchronously."""
        return True

    def close(self) -> None:
        """No worker resources to release."""
