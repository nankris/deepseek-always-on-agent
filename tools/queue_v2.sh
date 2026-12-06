#!/bin/bash
# v2 queue: 3 S1-literal repeats per variant (one lane per variant) + cut-down S2 lane, all on :8084.
cd "$(dirname "$0")/.."
R=${RETRY_JOB:-}   # optional retry wrapper script (args: <log> <command...>); empty = run directly
s1lane() { for r in 1 2 3; do ${R:+"$R" logs/v2-s1-r$r-$1.log} tools/v2_run_one.sh v2-s1-literal-r$r $1 --suite 1 --task-set literal --seed $((6+r)); done; }
s2lane() { for c in no-restart restart; do for v in B1 B4; do ${R:+"$R" logs/v2-s2-$c-$v.log} tools/v2_run_one.sh v2-s2-$c $v --suite 2 --condition $c --batch-noise 10 --distances 1 10 50 --facts-per-distance 2 --seed 7; done; done; }
s1lane B1 & s1lane B3 & s1lane B4 & s2lane & wait
echo "$(date) ALLDONE" > logs/v2_queue_done
