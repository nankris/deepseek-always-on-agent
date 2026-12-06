#!/bin/bash
# Two lanes so each keeps a warm llama.cpp prompt cache; S1-literal runs alone at the end.
cd "$(dirname "$0")/.."
laneA() { for v in B1 B3 B4; do python3 -m harness.run_suite --suite 5 --variant $v --run-id full-s5 --seed 7 > logs/s5-$v.log 2>&1; done
          for v in B1 B3 B4; do python3 -m harness.run_suite --suite 2 --variant $v --condition restart --run-id full-s2-restart --seed 7 > logs/s2r-$v.log 2>&1; done; }
laneB() { for v in B1 B3 B4; do python3 -m harness.run_suite --suite 2 --variant $v --condition no-restart --run-id full-s2-no-restart --seed 7 > logs/s2nr-$v.log 2>&1; done; }
laneA & laneB & wait
for v in B1 B3 B4; do python3 -m harness.run_suite --suite 1 --variant $v --task-set literal --run-id full-s1-literal --seed 7 > logs/s1l-$v.log 2>&1; done
echo ALLDONE > logs/queue_done
