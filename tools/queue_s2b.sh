#!/bin/bash
# S2 trimmed to B1 + B4 because of CPU time (B3 not run; see issues-found/03).
cd "$(dirname "$0")/.."
lane() { while pgrep -f "suite 2 --variant B1 --condition $1 " >/dev/null; do sleep 10; done
         python3 -m harness.run_suite --suite 2 --variant B4 --condition $1 --batch-noise 10 --run-id full-s2-$1 --seed 7 > logs/s2-$1-B4.log 2>&1; }
lane no-restart & lane restart & wait
echo done > logs/s2_done
