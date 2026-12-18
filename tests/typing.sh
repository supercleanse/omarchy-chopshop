#!/bin/bash
# Real-keystroke test: types annotations into the app on a Broadway display
# through the Broadway web client (headless Chromium via Playwright). Uses its
# own broadwayd (:7 by default) and kills it afterward: a Broadway display that
# had a web client attached reports zero-sized layouts to later offscreen runs.
cd "$(dirname "$(readlink -f "$0")")/.."
export PATH="$HOME/.local/share/mise/shims:$PATH"
pw="$(find "$HOME/.local/share/mise/installs" -maxdepth 7 -type d -path "*playwright@*/node_modules/playwright" 2>/dev/null | sort | tail -1)"
if [[ -z "$pw" ]]; then echo "playwright not found (mise: playwright)"; exit 2; fi
export NODE_PATH="$(dirname "$pw")"
display=${BROADWAY_DISPLAY:-:7}
port=$((8080 + ${display#:}))
gtk4-broadwayd "$display" >/dev/null 2>&1 &
bd=$!
sleep 0.5
BROADWAY_PORT=$port GDK_BACKEND=broadway BROADWAY_DISPLAY="$display" python3 tests/keytyping.py "$@"
rc=$?
kill "$bd" 2>/dev/null
exit $rc
