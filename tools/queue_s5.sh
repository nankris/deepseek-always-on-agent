#!/bin/bash
cd "$(dirname "$0")/.."
while pgrep -f "run_suite --suite 5 --variant B1" >/dev/null; do sleep 10; done
for v in B3 B4; do python3 -m harness.run_suite --suite 5 --variant $v --run-id full-s5 --seed 7 > logs/s5-$v.log 2>&1; done
echo done > logs/s5_done
