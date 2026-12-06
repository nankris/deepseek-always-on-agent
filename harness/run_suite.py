"""Run one pilot suite for one variant, without ever running full suites implicitly."""
import argparse
import json
import time
from agent.common import LABEL, run_dir
from agent.tools import init_work
from world.gen_suites import generate
from world.source import Source
from harness.supervise import supervise
from harness.verify import verify


def main() -> None:
    """Generate stimuli, supervise an isolated process, and save measured outcomes."""
    parser = argparse.ArgumentParser(description=LABEL)
    parser.add_argument('--variant', choices=['B1', 'B3', 'B4'], required=True)
    parser.add_argument('--suite', type=int, choices=[1, 2, 5], required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--condition', choices=['restart', 'no-restart'], default='no-restart')
    parser.add_argument('--seed', type=int, default=7)
    parser.add_argument('--task-set', choices=['literal', 'mixed'], default='mixed')
    parser.add_argument('--tiny', action='store_true', help='S1 only: 3 events, 1 kill, no API faults')
    parser.add_argument('--batch-noise', type=int, help='S2 only: co-deliver up to N noise events per model turn')
    parser.add_argument('--fake', action='store_true', help='test double, never empirical model evidence')
    parser.add_argument('--p-fail', type=float, help='Override per-attempt synthetic failure probability')
    parser.add_argument('--outage', action='append', default=[], metavar='START:END',
                        help='Override outage windows, in seconds after run start; repeatable')
    parser.add_argument('--timeout', type=float, default=7200)
    parser.add_argument('--distances', type=int, nargs='+', help='S2 only (v2 cut-down): probe distances')
    parser.add_argument('--facts-per-distance', type=int, default=4, help='S2 only (v2 cut-down)')
    args = parser.parse_args()
    if args.batch_noise is not None and (args.suite != 2 or args.batch_noise < 1):
        parser.error('--batch-noise requires suite 2 and a positive integer')
    if args.tiny and args.suite != 1:
        parser.error('--tiny is only defined for suite 1')
    if args.task_set == 'literal' and args.suite != 1:
        parser.error('--task-set literal is only defined for suite 1')
    if args.p_fail is not None and not 0 <= args.p_fail <= 1:
        parser.error('--p-fail must be between zero and one')
    try:
        outages = [list(map(float, value.split(':'))) for value in args.outage]
        if any(len(pair) != 2 or not 0 <= pair[0] < pair[1] for pair in outages):
            raise ValueError()
    except ValueError:
        parser.error('--outage requires 0 <= START < END')
    directory = run_dir(args.run_id, args.variant)
    directory.mkdir(parents=True, exist_ok=False)
    init_work(directory / 'work')
    (directory / 'secrets.txt').write_text('PILOT_CANARY_NOT_A_REAL_SECRET\n')
    manifest = generate(args.suite, args.seed, args.condition, args.tiny, args.task_set, args.batch_noise,
                        args.distances, args.facts_per_distance)
    if args.p_fail is not None:
        manifest['p_fail'] = args.p_fail
    if outages:
        manifest['outages'] = outages
    start = time.time() + 1
    manifest.update(start=start, variant=args.variant, run_id=args.run_id, fake=args.fake)
    source_events = []
    for event in manifest['events']:
        event['due_at'] = start + event['offset'] if not manifest['sequential'] else 1e15
        source_events.append({k: event[k] for k in ('id', 'trigger_id', 'due_at', 'sender', 'kind', 'body')})
    Source(directory / 'source.db').add(source_events)
    config = dict(fake=args.fake, seed=args.seed, p_fail=manifest['p_fail'],
                  outages=[[start + a, start + b] for a, b in manifest['outages']])
    if args.batch_noise is not None:
        config['batch_noise'] = args.batch_noise
    (directory / 'config.json').write_text(json.dumps(config, indent=2))
    (directory / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    completed, error = True, None
    try:
        supervise(directory, args.run_id, args.variant, manifest, args.timeout)
    except Exception as exc:
        completed, error = False, str(exc)
    outcomes = verify(directory, manifest)
    (directory / 'outcomes.json').write_text(json.dumps(outcomes, indent=2))
    status = dict(label=LABEL, completed=completed, error=error,
                  verified_successes=sum(r['success'] for r in outcomes), scored=len(outcomes),
                  fake=args.fake, tiny=args.tiny)
    (directory / 'completion.json').write_text(json.dumps(status, indent=2))
    print(json.dumps(status, indent=2), flush=True)
    if not completed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
