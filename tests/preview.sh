#!/bin/bash
# Renders preview.png from the synthetic demo song on its own Broadway display.
cd "$(dirname "$(readlink -f "$0")")/.."
display=${BROADWAY_DISPLAY:-:7}
gtk4-broadwayd "$display" >/dev/null 2>&1 &
bd=$!
sleep 0.5
GDK_BACKEND=broadway BROADWAY_DISPLAY="$display" python3 tests/preview.py "$@"
rc=$?
kill "$bd" 2>/dev/null
exit $rc
