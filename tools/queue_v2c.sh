#!/bin/bash
# v2 queue, round 3 (~17:10 IST): server restarted with the EXACT v1 llama-server flags (-c 16384 --parallel 2 -t 3, q8 KV),
# because the router's first-call ', delivered: 0' copy rate depends on server flags (probe: 39/40 with -np 4 -t 6, 8/20 with v1 flags).
# 2 lanes = 2 server slots, as in v1. Run ids v2f-* ; the -np 4 runs are kept in runs/_aborted/np4-server/ as a sensitivity result.
cd "$(dirname "$0")/.."
R=${RETRY_JOB:-}   # optional retry wrapper script (args: <log> <command...>); empty = run directly
s1() { [ $(date +%H%M) -ge 1945 ] && { echo "$(date) skip r$1 $2 (late)" >> logs/v2c_skipped.log; return; }
       ${R:+"$R" logs/v2c-s1-r$1-$2.log} tools/v2_run_one.sh v2f-s1-literal-r$1 $2 --suite 1 --task-set literal --seed $((6+$1)); }
laneA() { s1 1 B4; s1 1 B3; s1 2 B4; s1 3 B1; }
laneB() { s1 1 B1; s1 2 B1; s1 2 B3; s1 3 B4; s1 3 B3; }
laneA & laneB & wait
echo "$(date) ALLDONE" > logs/v2c_queue_done
