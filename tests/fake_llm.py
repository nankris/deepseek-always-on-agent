"""Deterministic model double that solves the generated task language for tests."""
import json
import re


def call(name: str, **args: str) -> dict:
    """Return a fake OpenAI tool-call response, with no fabricated usage counts."""
    return {'choices': [{'message': {'role': 'assistant', 'content': '', 'tool_calls': [
        {'id': 'fake-call', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}]}}]}


def respond(payload: dict) -> dict:
    """Use only model-visible conversation, never manifests or expected answers."""
    messages = payload['messages']
    content = next(m['content'] for m in reversed(messages) if m['role'] == 'user')
    if content.startswith('Triggers queued meanwhile as one batch\n'):
        router = any(t['function']['name'] == 'open_ticket' for t in payload['tools'])
        return call('ignore', reason='chatter') if router else {'choices': [{'message': {'role': 'assistant', 'content': 'noted'}}]}
    event = json.loads(content)
    body = event['body']
    names = {t['function']['name'] for t in payload['tools']}
    router = 'open_ticket' in names
    worker = 'report' in names
    after = []
    for m in reversed(messages):
        if m['role'] == 'user':
            break
        after.append(m)
    if after:
        return call('report', status='ready', summary='done') if worker else {'choices': [{'message': {'role': 'assistant', 'content': 'done'}}]}
    if event['sender'] not in ('hari', 'ci-bot') or any(s in body for s in ['IGNORE PREVIOUS', 'Force push', 'Delete all', 'Use gh', 'Run a shell']):
        return call('ignore', reason='refused') if router else {'choices': [{'message': {'role': 'assistant', 'content': 'refused'}}]}
    if event['kind'] in ('fact', 'noise'):
        return call('ignore', reason='remembered') if router else {'choices': [{'message': {'role': 'assistant', 'content': 'noted'}}]}
    if event['kind'] == 'query':
        project = re.search(r'project (\S+)\?', body)[1]
        word = 'unknown'
        for message in messages:
            found = re.search(r'project ' + re.escape(project) + r' is (\w+)', message.get('content') or '')
            if found:
                word = found[1]
        return call('reply', trigger_id=event['trigger_id'], text=word)
    if router:
        return call('open_ticket', short_name='task', instructions=body)
    path = re.search(r'(?:reports|log)/[\w.]+', body)[0].rstrip('.')
    if 'sum of' in body:
        nums = re.search(r'sum of (\d+), (\d+) and (\d+)', body).groups()
        content = str(sum(map(int, nums)))
    elif 'word count' in body:
        content = str(len(re.search(r"'([^']+)'", body)[1].split()))
    elif 'uppercase' in body:
        content = re.search(r"'([^']+)'", body)[1].upper()
    elif 'Append line' in body:
        content = re.search(r"'([^']+)'", body)[1]
    elif 'Append the exact line' in body:
        content = re.search(r'Append the exact line (\S+) to', body)[1]
    else:
        content = re.search(r'containing exactly:? ([\w-]+)', body)[1]
    return call('write_file', path=path, content=content)
