#!/bin/bash
# S2 (B1 + B4 only, CPU budget), after the repeat/terminal-reply loop fix.
cd "$(dirname "$0")/.."
lane() { for v in B1 B4; do python3 -m harness.run_suite --suite 2 --variant $v --condition $1 --batch-noise 10 --run-id full-s2-$1 --seed 7 > logs/s2-$1-$v.log 2>&1; done; }
lane no-restart & lane restart & wait
echo done > logs/s2_done
