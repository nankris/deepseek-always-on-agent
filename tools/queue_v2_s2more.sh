#!/bin/bash
# v2 S2 extra repeats (seeds 8, 9) once the seed-7 S2 lane is finished; S2 runs take ~5 min each.
cd "$(dirname "$0")/.."
until [ -f logs/v2_queue_done ]; do sleep 20; done  # after all S1 repeats so they share similar load
R=${RETRY_JOB:-}   # optional retry wrapper script (args: <log> <command...>); empty = run directly
for s in 8 9; do for c in no-restart restart; do for v in B1 B4; do
  ${R:+"$R" logs/v2-s2-$c-s$s-$v.log} tools/v2_run_one.sh v2-s2-$c-seed$s $v --suite 2 --condition $c --batch-noise 10 --distances 1 10 50 --facts-per-distance 2 --seed $s
done; done; done
echo "$(date) S2MORE DONE" > logs/v2_s2more_done
