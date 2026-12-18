"""Types annotations with REAL key events (see typing.sh): runs the app on
the Broadway display as a subprocess, drives the Broadway web client with
tests/broadway_keys.js, and checks the sidecar on disk. Letters that are also
single-key shortcuts (Space, Delete, S, A, Home...) must land in the text."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from tests.fixtures import make_demo_session  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SENTENCE = "Space a snare roll here, Delete the second hit, S"
EDITED = "Edited in the panel: Home Space Delete S A n"


def main():
    port = os.environ.get("BROADWAY_PORT", "8087")
    d = tempfile.mkdtemp(prefix="chopshop-typing-")
    rpp = make_demo_session(d, annotations=False)
    side = rpp + ".annotations.md"
    app = subprocess.Popen([sys.executable, "-m", "chopshop", "--dev", "--no-audio", "--size", "1024x760", rpp],
                           cwd=os.path.join(HERE, ".."), stdout=subprocess.DEVNULL,
                           stderr=open(os.path.join(d, "app.log"), "w"))
    print("app log:", os.path.join(d, "app.log"), flush=True)
    time.sleep(3.0)
    drv = subprocess.Popen(["node", os.path.join(HERE, "broadway_keys.js"), f"http://127.0.0.1:{port}/"],
                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    results = []

    def check(name, ok, detail=""):
        results.append(ok)
        print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)

    def cmd(line):
        if drv.poll() is not None:
            raise RuntimeError("the key driver died (see its output above)")
        drv.stdin.write(line + "\n")
        drv.stdin.flush()
        if line == "quit":
            return
        out = drv.stdout.readline().strip()
        if out != "ok":
            print("driver:", line, "->", out, flush=True)

    def sidecar():
        try:
            with open(side) as fh:
                return fh.read()
        except OSError:
            return ""

    def count(text):
        return sum(1 for ln in text.splitlines() if ln.startswith("- ["))

    shots = os.path.join(HERE, "..", "docs", "shots")
    try:
        cmd("click 600 560")  # empty space below the tracks: focus the window, no selection
        cmd("wait 300")
        cmd("press a")  # the annotation entry opens at the playhead
        cmd("wait 600")
        cmd("type " + SENTENCE)
        cmd("wait 200")
        cmd(f"shot {shots}/09-typing.png")
        cmd("press Enter")
        cmd("wait 800")
        text = sidecar()
        check("typed sentence saved whole", f": {SENTENCE}\n" in text, text.strip().splitlines()[-1] if text.strip() else "no sidecar")
        check("only one annotation was made", count(text) == 1, str(count(text)))
        # edit the same annotation in the panel's text field
        cmd("press Shift+A")
        cmd("wait 700")
        # Broadway shows the window at an offset in the page (about 25,25): the
        # panel's first row text sits near window (760,163)
        cmd("click 790 190")
        cmd("wait 400")
        cmd("press Control+a")
        cmd("type " + EDITED)
        cmd("wait 200")
        cmd(f"shot {shots}/10-typing-panel.png")
        cmd("press Enter")
        cmd("wait 800")
        text = sidecar()
        check("panel edit saved whole", f": {EDITED}\n" in text, text.strip().splitlines()[-1] if text.strip() else "no sidecar")
        check("still one annotation", count(text) == 1, str(count(text)))
        # Escape cancels a new entry
        cmd("press Escape")
        cmd("wait 200")
        cmd("click 600 560")
        cmd("press a")
        cmd("wait 500")
        cmd("type never saved")
        cmd("press Escape")
        cmd("wait 500")
        check("Escape cancels without saving", "never saved" not in sidecar() and count(sidecar()) == 1)
    except RuntimeError as e:
        check(str(e), False)
    finally:
        try:
            cmd("quit")
            drv.stdin.close()
            drv.wait(timeout=10)
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            drv.kill()
        app.terminate()
        try:
            app.wait(timeout=5)
        except subprocess.TimeoutExpired:
            app.kill()
    print(f"\n{sum(results)}/{len(results)} checks passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
