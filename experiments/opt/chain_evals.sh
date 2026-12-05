#!/usr/bin/env bash
# Run agent evals one model at a time (shared DB fixtures; A07/A15 read tool-call logs).
wait_model() { while true; do r=$(curl -s --max-time 10 http://127.0.0.1:28401/api/models/$1/evaluation | python3 -c "import json,sys;d=json.load(sys.stdin);print(d.get('running'),d.get('run_id'),d.get('completed_tasks'))" 2>/dev/null); set -- $1 $r; [ "$2" = "False" ] && { echo "model $1 run $3 finished tasks=$4"; return; }; sleep 15; done; }
wait_model 457
for m in 458 654 641; do
  echo "start model $m: $(curl -s -X POST http://127.0.0.1:28401/api/models/$m/evaluate -H 'content-type: application/json' -d '{"with_skills":true}')"
  sleep 5; wait_model $m
done
echo ALL_DONE
