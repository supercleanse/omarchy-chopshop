#!/bin/bash
# Offscreen screenshots on a Broadway display (never on a live desktop):
# starts gtk4-broadwayd on :7, drives the app with tests/shots.py on the
# synthetic demo song, kills broadwayd by PID. Output: docs/shots/*.png
cd "$(dirname "$(readlink -f "$0")")/.."
display=${BROADWAY_DISPLAY:-:7}
gtk4-broadwayd "$display" >/dev/null 2>&1 &
bd=$!
sleep 0.5
GDK_BACKEND=broadway BROADWAY_DISPLAY="$display" python3 tests/shots.py "$@"
rc=$?
kill "$bd" 2>/dev/null
exit $rc
