"""Renders preview.png (the marketplace picture) from the synthetic demo song
on a Broadway display: the song opened, an item selected, annotations showing,
the annotations panel open. Run through tests/preview.sh."""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from gi.repository import GLib, Gtk  # noqa: E402

from chopshop import app as A  # noqa: E402
from tests.fixtures import make_demo_session  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "preview.png")


def main():
    path = make_demo_session(tempfile.mkdtemp(prefix="chopshop-preview-"))
    opts = argparse.Namespace(path=path, no_audio=True, fake_data=False, render_png=None, size="1024x768",
                              dark=False, render_delay="0", dev=True)
    app = A.App(opts)
    t0 = time.monotonic()

    def ready():
        w = app.win
        if w is None or w.get_width() < 100:
            return False
        return all(w.library.get(w.project.resolve(it.file)).ready for t in w.project.tracks for it in t.items)

    def poll():
        if not ready():
            if time.monotonic() - t0 > 120:
                print("preview: the demo never finished loading", file=sys.stderr)
                app.quit()
            return True
        w = app.win
        Gtk.Settings.get_default().set_property("gtk-enable-animations", False)
        p = w.project
        w.arrange.view.pps = 10.5
        w.arrange.scroll_to(0)
        w.arrange.select(p.tracks[2].items[0])
        w.set_position(p.bar * 20)
        w.toggle_annotation_panel(True)
        GLib.timeout_add(700, lambda: w.render_png(OUT, lambda ok: (w.player.close(), app.quit())) and False)
        return False
    GLib.timeout_add(200, poll)
    app.run([sys.argv[0], path])
    return 0 if os.path.exists(OUT) else 1


if __name__ == "__main__":
    sys.exit(main())
