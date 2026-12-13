#!/bin/bash
# Daily pipeline: lock -> harvest -> extract -> projects -> merge -> summary row.
# A failing stage stops the rest. Extract `skipped` (model server down) is not a failure.
CODE="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="${PKM_ROOT:-$HOME/.agent-memory}"
PY="${PKM_PYTHON:-$CODE/.venv/bin/python}"
export PKM_ROOT="$ROOT" PKM_BATCH=1
unset ANTHROPIC_API_KEY
# launchd and cron give a minimal PATH, and bash -lc does not read zsh files.
# Add common install dirs, the newest fnm Node (for npm-installed CLIs) and PKM_EXTRA_PATH.
FNM_BIN="$(for d in "$HOME"/.local/share/fnm/node-versions/*/installation/bin; do [ -d "$d" ] && echo "$d"; done | sort -V | tail -n 1)"
export PATH="${PKM_EXTRA_PATH:+$PKM_EXTRA_PATH:}$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin${FNM_BIN:+:$FNM_BIN}:$PATH"
STATE="$ROOT/.state"
LOGS="$STATE/logs"
LOCK="$STATE/lock"
mkdir -p "$LOGS"
cd "$CODE" || exit 1
RUNS="$STATE/runs.jsonl"
offset() { if [ -f "$RUNS" ]; then wc -l < "$RUNS" | tr -d ' '; else echo 0; fi; }
OFFSET=$(offset)

if ! mkdir "$LOCK" 2>/dev/null; then
  if [ -n "$(find "$LOCK" -maxdepth 0 -mmin +360 2>/dev/null)" ]; then
    echo "stale lock (>6h), retaking" >&2
    # atomic takeover: only one mover can win; the loser falls through to the held path
    if mv "$LOCK" "$LOCK.stale.$$" 2>/dev/null; then rm -rf "$LOCK.stale.$$"; fi
    mkdir "$LOCK" 2>/dev/null || { "$PY" -m agent_memory.daily_summary --offset "$OFFSET" --lock-held; exit 1; }
  else
    "$PY" -m agent_memory.daily_summary --offset "$OFFSET" --lock-held
    exit 1
  fi
fi
trap 'rmdir "$LOCK" 2>/dev/null' EXIT
OFFSET=$(offset)  # read after the lock is ours

LOG="$LOGS/daily-$(date +%Y-%m-%d).log"
FAILED=""
{
  echo "=== $(date '+%Y-%m-%d %H:%M:%S') start"
  echo "pi: $(command -v pi || echo 'NOT FOUND')"
  echo "claude: $(command -v claude || echo 'NOT FOUND')"
} >> "$LOG"
run_stage() {
  local name="$1"; shift
  echo "=== $(date '+%Y-%m-%d %H:%M:%S') $name" >> "$LOG"
  "$@" >> "$LOG" 2>&1
  local rc=$?
  if [ $rc -ne 0 ]; then
    echo "stage $name failed rc=$rc" >> "$LOG"
    FAILED="$name"
    return 1
  fi
}

run_stage harvest "$PY" -m agent_memory.harvest \
  && run_stage extract "$PY" -m agent_memory.extract \
  && run_stage projects "$PY" -m agent_memory.projects \
  && run_stage merge "$PY" -m agent_memory.merge

if [ -n "$FAILED" ]; then
  "$PY" -m agent_memory.daily_summary --offset "$OFFSET" --failed "$FAILED" >> "$LOG" 2>&1
  exit 1
fi
"$PY" -m agent_memory.daily_summary --offset "$OFFSET" >> "$LOG" 2>&1
exit $?
