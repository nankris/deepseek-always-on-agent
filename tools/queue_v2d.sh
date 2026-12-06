#!/bin/bash
# v2 S2 (seed 7, cut down) on the exact-v1-flag server, after the S1 reruns; 2 lanes (one per condition). No start after 19:15 IST.
cd "$(dirname "$0")/.."
until [ -f logs/v2c_queue_done ]; do sleep 20; done
R=${RETRY_JOB:-}   # optional retry wrapper script (args: <log> <command...>); empty = run directly
s2() { [ $(date +%H%M) -ge 1915 ] && { echo "$(date) skip s2 $1 $2 (late)" >> logs/v2d_skipped.log; return; }
       ${R:+"$R" logs/v2d-s2-$1-$2.log} tools/v2_run_one.sh v2f-s2-$1 $2 --suite 2 --condition $1 --batch-noise 10 --distances 1 10 50 --facts-per-distance 2 --seed 7; }
( s2 no-restart B1; s2 no-restart B4 ) & ( s2 restart B1; s2 restart B4 ) & wait
echo "$(date) ALLDONE" > logs/v2d_queue_done
