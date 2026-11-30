#!/usr/bin/env bash
# Builds the image, starts it with empty folders, and checks it end to end.
# Usage: bash tests/docker_smoke.sh     (needs Docker and curl)
set -euo pipefail

cd "$(dirname "$0")/.."
WORK="$(mktemp -d)"
NAME="foreground-smoke-$$"
PORT="${SMOKE_PORT:-18080}"
URL="http://127.0.0.1:$PORT"

cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; rm -rf "$WORK"; }
trap cleanup EXIT
fail() { echo "smoke FAILED: $1"; docker logs "$NAME" 2>&1 | tail -30 || true; exit 1; }

mkdir -p "$WORK/config" "$WORK/widgets" "$WORK/data"
docker build -t foreground:latest . >/dev/null
docker run -d --name "$NAME" -p "$PORT:8080" -e EVENT_TOKEN=test \
    -v "$WORK/config:/app/config" -v "$WORK/widgets:/app/widgets" -v "$WORK/data:/app/data" \
    foreground:latest >/dev/null

# 1. The service answers within 30 seconds.
for _ in $(seq 1 30); do
    curl -fsS "$URL/api/state" >/dev/null 2>&1 && break
    sleep 1
done
STATE="$(curl -fsS "$URL/api/state")" || fail "/api/state did not answer within 30 seconds"

# 2. All six built-in widgets loaded.
for widget in clock iframe weather now-playing status slideshow; do
    echo "$STATE" | python3 -c "
import json, sys
state = json.load(sys.stdin)
ok = [i for i in state['instances'] if i['widget_id'] == '$widget' and i['status'] == 'ok']
sys.exit(0 if ok else 1)" || fail "widget $widget is not ok"
done

# 3. First run copied the example config.
[ -f "$WORK/config/foreground.yaml" ] || fail "foreground.yaml was not created in the config folder"

# 4. An audio event brings now-playing to the foreground.
curl -fsS -X POST "$URL/api/events/now-playing" -H "Authorization: Bearer test" \
    -H "Content-Type: application/json" -d '{"event":"audio","data":{"matched":true}}' >/dev/null \
    || fail "posting an event failed"
curl -fsS "$URL/api/state" | python3 -c "
import json, sys
sys.exit(0 if json.load(sys.stdin)['focus']['holder'] == 'now-playing' else 1)" || fail "now-playing did not take the screen"

# 5. Both pages are served.
curl -fsS "$URL/" >/dev/null || fail "display page"
curl -fsS "$URL/control" >/dev/null || fail "control page"

echo "smoke ok"
