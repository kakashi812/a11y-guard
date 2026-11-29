#!/usr/bin/env bash
# The whole demo, twice: round 1 (the animated checkout hurts accessibility → paused)
# and round 2 (the fixed version wins safely → rolled out).
#
#   ./scripts/run_demo.sh          # asks before rolling out
#   ./scripts/run_demo.sh --yes    # unattended (for recording)
#
# Needs Flagsmith on :8000 and port 3000 free (the script starts and stops the shop,
# because round 2 needs SHOP_ANIMATED_FIXED=1). Results refresh at most every 5 min,
# so a round can wait a few minutes before it decides.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/.venv/bin:$PATH"

SHOP_URL="${SHOP_URL:-http://localhost:3000}"
SHOP_PORT="${SHOP_PORT:-3000}"
CHECK_WAIT="${CHECK_WAIT:-300}"   # Flagsmith recomputes results at most every 5 min
SHOPPERS="${SHOPPERS:-1500}"
ROBOTS="${ROBOTS:-120}"
YES=""
[[ "${1:-}" == "--yes" ]] && YES="--yes"

shop_pid=""

step() { printf '\n\033[1m▶ %s\033[0m\n' "$*"; }

start_shop() {
  local fixed="$1"
  step "Starting the shop (SHOP_ANIMATED_FIXED=$fixed)"
  ( set -a; . ./.env; set +a
    SHOP_ANIMATED_FIXED="$fixed" exec uvicorn shop.app:app \
      --host 127.0.0.1 --port "$SHOP_PORT" --log-level warning ) &
  shop_pid=$!
  for _ in $(seq 1 60); do
    curl -fsS "$SHOP_URL/health" >/dev/null 2>&1 && return 0
    sleep 0.5
  done
  echo "shop did not start at $SHOP_URL" >&2
  exit 1
}

stop_shop() {
  if [[ -n "$shop_pid" ]]; then
    step "Stopping the shop"
    kill "$shop_pid" 2>/dev/null || true
    wait "$shop_pid" 2>/dev/null || true
    shop_pid=""
  fi
}
trap stop_shop EXIT

traffic() {
  step "Shoppers ($SHOPPERS)"
  python scripts/shoppers.py --count "$SHOPPERS" --animated-rate 0.47
  step "Robot testers ($ROBOTS)"
  a11y-guard robots --count "$ROBOTS"
}

# watch --once exits 2 = paused for harm, 0 = rolled out, 1 = no decision yet.
decide() {
  local report="$1" attempt rc
  for attempt in 1 2 3; do
    step "Decision (attempt $attempt)"
    set +e
    a11y-guard watch --once $YES
    rc=$?
    set -e
    [[ $rc -ne 1 ]] && return $rc
    echo "No decision yet. Flagsmith needs a little more time; checking again in ${CHECK_WAIT}s."
    sleep "$CHECK_WAIT"
  done
  return 1
}

# --- round 1: the buggy animated checkout -----------------------------------
start_shop 0
step "Round 1: setup (flag, metrics, experiment)"
a11y-guard setup --reset
traffic
rc=0; decide reports/round1.html || rc=$?
if [[ $rc -ne 2 ]]; then
  echo "Expected round 1 to pause for harm (exit 2), got $rc." >&2
  exit 1
fi
a11y-guard report --html reports/round1.html
stop_shop

# --- round 2: the fixed animated checkout -----------------------------------
start_shop 1
step "Round 2: setup --reset (serve control, start a new experiment)"
a11y-guard setup --reset
traffic
rc=0; decide reports/round2.html || rc=$?
if [[ $rc -ne 0 ]]; then
  echo "Round 2 did not reach a decision (exit $rc)." >&2
  exit 1
fi
a11y-guard report --html reports/round2.html
stop_shop

step "Done. Reports: reports/round1.html, reports/round2.html"
