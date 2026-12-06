#!/bin/bash
# v2 queue, round 2 (16:00 IST): at most 2 concurrent lanes so the server isn't the bottleneck.
# Reruns every v2 run whose 120 s timeout rate was clearly above v1's (contention); originals in runs/_aborted/contention-4lane/.
cd "$(dirname "$0")/.."
R=${RETRY_JOB:-}   # optional retry wrapper script (args: <log> <command...>); empty = run directly
late() { [ $(date +%H%M) -ge ${1:-1945} ]; }  # don't start a run that can't finish by ~20:30 IST
s1() { late && { echo "$(date) skip s1 r$1 $2 (late)" >> logs/v2b_skipped.log; return; }; ${R:+"$R" logs/v2b-s1-r$1-$2.log} tools/v2_run_one.sh v2-s1-literal-r$1 $2 --suite 1 --task-set literal --seed $((6+$1)); }
s2() { late ${4:-1945} && { echo "$(date) skip s2 $1 $2 $3 (late)" >> logs/v2b_skipped.log; return; }; ${R:+"$R" logs/v2b-s2-$1-$2-$3.log} tools/v2_run_one.sh v2-s2-$1$3 $2 --suite 2 --condition $1 --batch-noise 10 --distances 1 10 50 --facts-per-distance 2 --seed ${5:-7}; }
laneA() { s1 2 B4; s1 3 B4; s1 1 B4; }
laneB() { s1 3 B1; s1 3 B3; s1 1 B1; s1 1 B3; s2 restart B4 ""; }
laneA & laneB & wait
echo "$(date) S1+S2(seed7) DONE" > logs/v2b_core_done
# optional extra S2 seed 8 (only if it can start before 19:00 IST), 2 lanes
( s2 no-restart B1 -seed8 1900 8; s2 no-restart B4 -seed8 1900 8 ) & ( s2 restart B1 -seed8 1900 8; s2 restart B4 -seed8 1900 8 ) & wait
echo "$(date) ALLDONE" > logs/v2b_queue_done
