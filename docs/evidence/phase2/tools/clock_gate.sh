#!/usr/bin/env bash
# Loop clock_check.py until it passes, at most $1 minutes (default 30). Log: clock_gate.log. Exit 0 = passed.
cd ~/LLM-Graduation-Project; LOG=local/runs_1225/clock_gate.log; END=$(( $(date +%s) + ${1:-30}*60 ))
echo "== gate $(date -u +%FT%TZ) timesyncd=$(systemctl is-active systemd-timesyncd)" | tee -a $LOG
while (( $(date +%s) < END )); do
  rc=0; out=$(python3 monitoring/scripts/clock_check.py 2>&1) || rc=$?
  echo "$(date -u +%FT%TZ) rc=$rc $(echo "$out" | tr '\n' ' ')" | tee -a $LOG
  [ $rc = 0 ] && exit 0
done
echo "GATE FAILED" | tee -a $LOG; exit 1
