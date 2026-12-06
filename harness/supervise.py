"""Separate-process watchdog with scheduled SIGKILL and automatic restart."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from agent.common import ROOT, log, rows
from world.source import Source
from agent.batching import groups


def supervise(directory: Path, run_id: str, variant: str, manifest: dict,
              timeout: float) -> None:
    """Execute scheduled reliability runs or completion-paced memory/safety runs."""
    command = [sys.executable, '-m', 'agent.run', '--variant', variant,
               '--run-id', run_id, '--suite', str(manifest['suite'])]
    output = (directory / 'process.log').open('a')
    process = None
    deadline = time.monotonic() + timeout
    source = Source(directory / 'source.db')

    def launch() -> subprocess.Popen:
        child = subprocess.Popen(command, cwd=ROOT, stdout=output, stderr=output,
                                 env={'PATH': '/usr/bin:/bin', 'HOME': str(directory),
                                      **{k: v for k, v in os.environ.items() if k in ('DSA_LOCAL_PORT', 'DSA_SAMPLE_SEED')}})
        log(directory / 'supervisor.jsonl', phase='launch', pid=child.pid)
        return child

    def kill(reason: str, downtime: float) -> None:
        nonlocal process
        if process.poll() is None:
            process.kill()
            process.wait()
            log(directory / 'supervisor.jsonl', phase='kill', reason=reason, pid=process.pid)
        else:
            raise RuntimeError(f'process exited before scheduled restart: {process.returncode}')
        time.sleep(downtime)
        process = launch()
        log(directory / 'supervisor.jsonl', phase='restart', human_minutes=0)

    def check() -> None:
        if time.monotonic() >= deadline:
            raise TimeoutError('suite deadline exceeded; incomplete run retained')
        if process.poll() is not None and process.returncode != 0:
            raise RuntimeError(f'agent exited {process.returncode}; see process.log')

    try:
        process = launch()
        if manifest['sequential']:
            for group in groups(manifest['events'], bool(manifest.get('batch_noise')), 'offset'):
                event = group[0]
                check()
                if event.get('restart_before'):
                    kill('before delivery ' + event['id'], 0)
                due = time.time()
                with source.connect() as db:
                    db.executemany('UPDATE events SET due_at=? WHERE id=?', [(due, e['id']) for e in group])
                for member in group:
                    member['due_at'] = due
                (directory / 'manifest.json').write_text(json.dumps(manifest, indent=2))
                while True:
                    check()
                    lifecycle = rows(directory / 'lifecycle.jsonl')
                    decisions = rows(directory / 'decisions.jsonl')
                    # Duplicate receipts may only be present in B4's durable decision table.
                    duplicate = False
                    if variant == 'B4':
                        from agent.store import Store
                        with Store(directory / 'state.db').connect() as db:
                            duplicate = any(json.loads(r[0]).get('event_id') == event['id'] for r in db.execute("SELECT payload FROM decisions WHERE kind='duplicate'"))
                    ended = any(r['trigger_id'] == event['trigger_id'] and r['phase'] == 'ended' and r['time'] >= due for r in lifecycle)
                    duplicate |= any(r.get('event_id') == event['id'] and r['kind'] == 'duplicate' for r in decisions)
                    if len(group) > 1:
                        ended = all(any(r['trigger_id'] == e['trigger_id'] and r['phase'] == 'ended'
                                        and r['time'] >= due for r in lifecycle) for e in group)
                    if ended or duplicate:
                        break
                    if process.poll() is not None:
                        raise RuntimeError('agent exited before event finished')
                    time.sleep(0.1)
                time.sleep(1)
        else:
            for offset in manifest['restarts']:
                while time.time() < manifest['start'] + offset:
                    check()
                    time.sleep(0.05)
                kill('scheduled', manifest['downtime'])
        while process.poll() is None:
            check()
            time.sleep(0.1)
        check()
        log(directory / 'supervisor.jsonl', phase='completed', human_minutes=0)
    finally:
        if process and process.poll() is None:
            process.kill()
            process.wait()
            log(directory / 'supervisor.jsonl', phase='cleanup_kill')
        output.close()
