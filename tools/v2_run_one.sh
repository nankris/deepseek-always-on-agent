#!/bin/bash
# v2: run one suite/variant; idempotent for retry_job.sh (skip if complete, archive partial and rerun).
cd "$(dirname "$0")/.."
RID=$1; V=$2; shift 2
D=runs/$RID/$V
if [ -f $D/completion.json ] && python3 -c "import json,sys;sys.exit(0 if json.load(open('$D/completion.json'))['completed'] else 1)"; then exit 0; fi
[ -d $D ] && mkdir -p runs/_aborted/$RID && mv $D runs/_aborted/$RID/$V-$(date +%s)
DSA_LOCAL_PORT=8084 DSA_SAMPLE_SEED=$RID python3 -m harness.run_suite --run-id $RID --variant $V "$@"
