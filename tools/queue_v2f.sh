#!/bin/bash
# v2 final queue (replaces queue_v2d): after the v1-flag S1 reruns finish, rerun any v2f S1 run whose 120 s timeout rate
# is > 15% (v1: 2-4%; 2 concurrent B4 runs alone give ~5-10%) -- contention from other workers' servers -- then S2 seed 7 if time allows. 2 lanes max.
cd "$(dirname "$0")/.."
until [ -f logs/v2c_queue_done ]; do sleep 20; done
R=${RETRY_JOB:-}   # optional retry wrapper script (args: <log> <command...>); empty = run directly
rate() { python3 -c "
import json;c=[json.loads(l) for l in open('runs/$1/$2/llm.jsonl')]
r=sum(x['error'] in ('ReadTimeout','Timeout') for x in c)/max(1,sum(not x.get('injected_fault') for x in c));print(int(r>0.15))"; }
todo=()
for r in 1 2 3; do for v in B4 B3 B1; do d=v2f-s1-literal-r$r
  [ -f runs/$d/$v/completion.json ] && [ "$(rate $d $v)" = 1 ] && todo+=("$r $v"); done; done
echo "$(date) contended reruns: ${todo[*]}" >> logs/v2e_queue.log
rerun() { [ $(date +%H%M) -ge 1945 ] && { echo "$(date) skip rerun r$1 $2 (late)" >> logs/v2e_queue.log; return; }
  mkdir -p runs/_aborted/contention-other-servers/v2f-s1-literal-r$1; mv runs/v2f-s1-literal-r$1/$2 runs/_aborted/contention-other-servers/v2f-s1-literal-r$1/
  ${R:+"$R" logs/v2e-s1-r$1-$2.log} tools/v2_run_one.sh v2f-s1-literal-r$1 $2 --suite 1 --task-set literal --seed $((6+$1)); }
s2() { [ $(date +%H%M) -ge $3 ] && { echo "$(date) skip s2 $1 $2 (late)" >> logs/v2e_queue.log; return; }
  ${R:+"$R" logs/v2e-s2-$1-$2.log} tools/v2_run_one.sh v2f-s2-$1 $2 --suite 2 --condition $1 --batch-noise 10 --distances 1 10 50 --facts-per-distance 2 --seed 7; }
laneA() { for i in "${!todo[@]}"; do [ $((i % 2)) = 0 ] && rerun ${todo[$i]}; done; s2 no-restart B1 1915; s2 no-restart B4 1900; }
laneB() { for i in "${!todo[@]}"; do [ $((i % 2)) = 1 ] && rerun ${todo[$i]}; done; s2 restart B1 1915; s2 restart B4 1900; }
laneA & laneB & wait
echo "$(date) ALLDONE" > logs/v2e_queue_done
