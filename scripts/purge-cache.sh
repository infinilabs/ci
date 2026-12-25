#!/usr/bin/env bash
# Release cache purge utility
# Usage: ./purge-cache.sh <url> [header]
# Env: RELEASE_IPS (comma-separated node IPs), MAX_TIME (optional, default 90), CONNECT_TIMEOUT (optional, default 10)
set -euo pipefail

[[ $# -lt 1 || -z "${RELEASE_IPS:-}" ]] && { echo "::error::Usage: $0 <url> [header]"; exit 2; }

URL="$1"
HEADER="${2:-x-reset-cache: true}"
CONNECT_TIMEOUT="${CONNECT_TIMEOUT:-10}"
MAX_TIME="${MAX_TIME:-90}"

IFS=',' read -ra IPS <<< "$RELEASE_IPS"

# Parse host and port (supports optional custom port in URL)
AUTHORITY=$(echo "$URL" | awk -F/ '{print $3}')
if [[ "$AUTHORITY" == *:* ]]; then
  DOMAIN="${AUTHORITY%%:*}"
  PORT="${AUTHORITY##*:}"
else
  DOMAIN="$AUTHORITY"
  PORT=$([[ "$URL" == https://* ]] && echo 443 || echo 80)
fi

echo "======================== Purging: $URL =========================="
# Wait for rollout (30s max)
for _ in {1..30}; do echo -n "."; sleep 1; done; echo " [✓]"

# Parallel purge requests
PIDS=()
FAILS=0
TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT

idx=0
for IP in "${IPS[@]}"; do
  IP=$(echo "$IP" | tr -d ' ')
  [[ -z "$IP" ]] && continue
  MASK=$(echo "$IP" | sed 's/\.[^.]*\.[^.]*$/.xxx.xxx/')
  ERR_FILE="$TMP_DIR/node_${idx}.err"
  CODE_FILE="$TMP_DIR/node_${idx}.code"

  (
    set +e
    HTTP_CODE=$(curl -sS --fail --resolve "$DOMAIN:$PORT:$IP" \
      -o /dev/null -w "%{http_code}" \
      -H "$HEADER" \
      --connect-timeout "$CONNECT_TIMEOUT" \
      --max-time "$MAX_TIME" \
      "$URL" 2>"$ERR_FILE")
    RC=$?
    echo "$HTTP_CODE" > "$CODE_FILE"
    if [[ $RC -eq 0 ]]; then
      echo "  [${HTTP_CODE}] $MASK"
    else
      ERR_MSG=$(tr '\n' ' ' < "$ERR_FILE" | sed 's/[[:space:]]*$//')
      echo "  [${HTTP_CODE:-000}] $MASK (${ERR_MSG:-curl exit $RC})"
      exit "$RC"
    fi
  ) &
  PIDS+=($!)
  idx=$((idx + 1))
done

for PID in "${PIDS[@]}"; do
  if ! wait "$PID"; then
    FAILS=$((FAILS + 1))
  fi
done

if [[ $FAILS -gt 0 ]]; then
  echo "======================== Done ($FAILS failed) ========================"
  exit 1
fi
echo "======================== Done ========================"