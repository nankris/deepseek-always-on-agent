"""Variant process entry point; host polling remains independent of router work."""
import argparse
import json
import queue
import threading
import time
from agent.common import run_dir, log
from agent.llm import LLM
from agent.b1 import Single
from agent.batching import groups, handle_group
from agent.router_workers import RouterWorkers
from world.source import Source


def main() -> None:
    """Poll every two seconds, intake durably for B4, and process ordered events."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', choices=['B1', 'B3', 'B4'], required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--suite', type=int, choices=[1, 2, 5], required=True)
    args = parser.parse_args()
    directory = run_dir(args.run_id, args.variant)
    config = json.loads((directory / 'config.json').read_text())
    transport = None
    if config['fake']:
        from tests.fake_llm import respond
        transport = respond
    llm = LLM(directory, args.run_id, args.variant, config['p_fail'],
              config['outages'], config['seed'] + time.time_ns(), transport)
    runner = Single(directory, llm) if args.variant == 'B1' else RouterWorkers(directory, llm, args.variant == 'B4')
    source = Source(directory / 'source.db')
    inbox: queue.Queue = queue.Queue()
    stop = threading.Event()
    errors = []
    intake_lock = threading.Lock()

    def poll() -> None:
        try:
            while not stop.is_set():
                with intake_lock:
                    events = source.fetch_unread(state=runner.store.path if args.variant == 'B4' else None)
                    if args.variant != 'B4':
                        for event in events:
                            inbox.put(event)
                stop.wait(2)
        except Exception as exc:
            errors.append(exc)
            stop.set()

    thread = threading.Thread(target=poll, daemon=True)
    thread.start()
    log(directory / 'process.jsonl', phase='started')
    try:
        while True:
            if errors:
                raise errors[0]
            events = runner.store.pending() if args.variant == 'B4' else []
            if args.variant != 'B4':
                while not inbox.empty():
                    events.append(inbox.get_nowait())
            for group in groups(events, bool(config.get('batch_noise'))):
                handle_group(runner, group)
            if args.variant == 'B4':
                runner.dispatch()
            with intake_lock:
                pending = (runner.store.pending() or runner.store.work()) if args.variant == 'B4' else []
                if source.remaining() == 0 and not events and not pending and inbox.empty() and runner.idle():
                    break
            time.sleep(0.05)
    finally:
        stop.set()
        thread.join()
        runner.close()
    log(directory / 'process.jsonl', phase='completed')


if __name__ == '__main__':
    main()
