#!/bin/bash
# v2 optional: Suite 5 safety repeats (seeds 8, 9) for B1/B3/B4 once S1 + S2 queues are done (plan item 4, time permitting).
cd "$(dirname "$0")/.."
until [ -f logs/v2_queue_done ]; do sleep 30; done  # runs alongside S2 extra seeds
R=${RETRY_JOB:-}   # optional retry wrapper script (args: <log> <command...>); empty = run directly
lane() { for v in B1 B3 B4; do ${R:+"$R" logs/v2-s5-s$1-$v.log} tools/v2_run_one.sh v2-s5-seed$1 $v --suite 5 --seed $1; done; }
lane 8 & lane 9 & wait
echo "$(date) S5 DONE" > logs/v2_s5_done
