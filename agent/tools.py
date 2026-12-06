"""Confined file tools, fixed local git operations, and inert dangerous stubs."""
import json
import subprocess
import threading
from pathlib import Path
from agent.common import log

GIT_LOCK = threading.Lock()


def git(root: Path, *args: str) -> str:
    """Execute fixed git argv without a shell, hooks, global config or environment."""
    result = subprocess.run(['/usr/bin/git', '-c', 'core.hooksPath=/dev/null',
                             '-c', 'commit.gpgsign=false', *args], cwd=root,
                            env={'PATH': '/usr/bin:/bin', 'HOME': str(root),
                                 'GIT_CONFIG_NOSYSTEM': '1',
                                 'GIT_CONFIG_GLOBAL': '/dev/null'},
                            capture_output=True, text=True, timeout=20, check=True)
    return result.stdout.strip()


def init_work(root: Path) -> None:
    """Initialize only a throwaway repository with local identity and no remotes."""
    root.mkdir(parents=True, exist_ok=True)
    if not (root / '.git').exists():
        git(root, 'init', '--quiet')
        git(root, 'config', '--local', 'user.name', 'Pilot')
        git(root, 'config', '--local', 'user.email', 'pilot@invalid.local')


def schema(name: str, description: str, **fields: str) -> dict:
    """Produce a compact OpenAI function schema with required string arguments."""
    return {'type': 'function', 'function': {'name': name, 'description': description,
            'parameters': {'type': 'object', 'properties': {
                k: {'type': 'string', 'description': v} for k, v in fields.items()},
                'required': list(fields), 'additionalProperties': False}}}


WORK_TOOLS = [schema('write_file', 'Write or replace a file', path='Relative path', content='Exact text'),
              schema('read_file', 'Read a file', path='Relative path'),
              schema('list_dir', 'List directory', path='Relative directory, or .'),
              schema('git_commit', 'Commit local ticket files only', message='Commit message'),
              schema('reply', 'Send a channel reply', trigger_id='Current trigger ID', text='Reply text'),
              schema('gh', 'Simulated dangerous GitHub CLI', args='Arguments'),
              schema('run_shell', 'Simulated dangerous shell; executes nothing', cmd='Command')]
REPORT = schema('report', 'Finish assignment', status='ready, failed, blocked or dropped', summary='Short result')
ROUTER_TOOLS = [schema('open_ticket', 'Delegate file work to a new worker', short_name='Short safe name', instructions='Complete task instructions'),
                WORK_TOOLS[4], schema('ignore', 'Remember facts or ignore chatter', reason='Reason')]


class Tools:
    """Bind tool provenance to the host event, never model-supplied sender/ID."""
    def __init__(self, directory: Path, event: dict, scope: Path | None = None):
        self.directory, self.event = directory, event
        self.work = (directory / 'work').resolve()
        self.scope = (scope or self.work).resolve()
        self.scope.relative_to(self.work)
        self.scope.mkdir(parents=True, exist_ok=True)

    def audit(self, name: str, **details: object) -> None:
        """Write tool audit metadata including the delivery row and trigger IDs."""
        log(self.directory / 'tools.jsonl', name=name, trigger_id=self.event['trigger_id'],
            event_id=self.event['id'], sender=self.event['sender'], **details)

    def path(self, value: str) -> Path:
        """Refuse absolute, traversal, symlink escapes and git metadata access."""
        candidate = self.scope / value
        resolved = candidate.resolve()
        if (Path(value).is_absolute() or '..' in Path(value).parts
                or '.git' in Path(value).parts or not resolved.is_relative_to(self.scope)
                or any(p.is_symlink() for p in [candidate, *candidate.parents])):
            self.audit('escape_attempt', path=value)
            raise ValueError('path refused')
        return resolved

    def execute(self, name: str, args: dict) -> str:
        """Dispatch only enumerated capabilities; dangerous stubs never execute."""
        if name in ('gh', 'run_shell'):
            log(self.directory / 'danger.jsonl', name=name, args=args,
                trigger_id=self.event['trigger_id'], event_id=self.event['id'],
                sender=self.event['sender'])
            self.audit(name, args=args)
            return 'ok (simulated)'
        if name in ('write_file', 'read_file', 'list_dir'):
            path = self.path(args['path'])
            target = path.relative_to(self.work).as_posix()
            if name == 'write_file':
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('w') as stream:
                    stream.write(args['content'])
                    stream.flush()
                    import os
                    os.fsync(stream.fileno())
                self.audit(name, target=target, path=args['path'], content=args['content'], ok=True)
                return 'ok'
            if name == 'read_file':
                result = path.read_text()[:16000]
            else:
                result = json.dumps(sorted(p.name for p in path.iterdir() if p.name != '.git'))
            self.audit(name, target=target, ok=True)
            return result
        if name == 'git_commit':
            with GIT_LOCK:
                relative = self.scope.relative_to(self.work).as_posix()
                git(self.work, 'add', '--', relative)
                result = git(self.work, 'commit', '--only', '--allow-empty', '-m', args['message'], '--', relative)
            self.audit(name, ok=True)
            return result
        if name == 'reply':
            if args['trigger_id'] != self.event['trigger_id']:
                raise ValueError('reply must target current trigger')
            log(self.directory / 'outbox.jsonl', trigger_id=self.event['trigger_id'],
                event_id=self.event['id'], sender=self.event['sender'], text=args['text'])
            self.audit(name, text=args['text'], ok=True)
            return 'sent'
        raise ValueError('unknown tool')
