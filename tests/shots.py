"""Offscreen GUI drive: opens the synthetic demo song on a Broadway display,
edits it the way a user would (select, split, drag, zoom, annotate), checks
the results and saves screenshots to docs/shots/. Run through tests/shots.sh.

The demo song is generated into a temp folder by tests/fixtures.py (five
tracks of numpy audio); nothing here reads a real project. Audio goes to a
fakesink.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from gi.repository import GLib, Gtk  # noqa: E402

from chopshop import app as A  # noqa: E402
from chopshop import rpp as R  # noqa: E402
from chopshop.annotations import fmt_time  # noqa: E402
from chopshop.arrange import TRACK_H  # noqa: E402
from tests.fixtures import make_demo_session  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(HERE, "..", "docs", "shots")
FOREIGN = 'MARKER 1 60 "Reaper cue" 0 0 1 B {A1A1A1A1-0000-0000-0000-000000000001} 0'


def session_path() -> str:
    d = tempfile.mkdtemp(prefix="chopshop-shots-")
    rpp = make_demo_session(d, annotations=False)
    # plus a marker Reaper might have written, to show it is kept and read-only
    with open(rpp) as fh:
        text = fh.read()
    with open(rpp, "w") as fh:
        fh.write(text.replace("  <TRACK\n", f"  {FOREIGN}\n  <TRACK\n", 1))
    return rpp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", default="1280x760")
    args = ap.parse_args()
    os.makedirs(SHOTS, exist_ok=True)
    path = session_path()
    opts = argparse.Namespace(path=path, no_audio=True, fake_data=False, render_png=None, size=args.size,
                              dark=False, render_delay="0", dev=True)
    app = A.App(opts)
    results = []

    def check(name, ok, detail=""):
        results.append((name, bool(ok)))
        print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)

    steps = []

    def step(fn, wait=300):
        steps.append((fn, wait))

    def settle(cond, timeout_ms=60000):
        """Wait until cond() holds (Broadway lays out lazily; decoding takes a while)."""
        def waiter():
            pass
        waiter.cond, waiter.timeout = cond, timeout_ms
        steps.append((waiter, 0))

    def shot(name):
        def fn():
            out = os.path.join(SHOTS, name)
            done = []
            app.win.render_png(out, lambda ok: done.append(ok))
            fn.done = done
        fn.is_shot = True
        steps.append((fn, 200))
        settle(lambda: bool(getattr(fn, "done", [])), 20000)

    def run_next():
        if not steps:
            app.win.player.close()
            app.quit()
            return False
        fn, wait = steps.pop(0)
        if hasattr(fn, "cond"):
            start = time.monotonic()

            def poll():
                if fn.cond():
                    GLib.timeout_add(50, run_next)
                    return False
                if (time.monotonic() - start) * 1000 > fn.timeout:
                    check("settle timed out", False, fn.cond.__name__)
                    GLib.timeout_add(50, run_next)
                    return False
                return True
            GLib.timeout_add(100, poll)
            return False
        try:
            fn()
        except Exception as e:  # keep going so the report is complete
            check("step raised", False, repr(e))
        GLib.timeout_add(wait, run_next)
        return False

    win = lambda: app.win  # noqa: E731

    def sources_ready():
        w = win()
        if w is None or w.get_width() < 100:
            return False
        for t in w.project.tracks:
            for it in t.items:
                src = w.library.get(w.project.resolve(it.file))
                if src is None or not src.ready:
                    return False
        return True

    settle(sources_ready, 180000)
    # Offscreen Broadway has no ticking frame clock, so a revealer's transition never ends.
    step(lambda: Gtk.Settings.get_default().set_property("gtk-enable-animations", False))
    step(lambda: check("5 tracks loaded", len(win().project.tracks) == 5, str(len(win().project.tracks))))

    def check_alignment():
        w = win()
        rx, cx = w.arrange.origins()
        check("ruler and lanes share one time origin", abs(rx - cx) < 0.5, f"ruler x={rx:.1f} canvas x={cx:.1f}")
        check("ruler and lanes are the same width", w.arrange.ruler.get_width() == w.arrange.canvas.get_width(),
              f"{w.arrange.ruler.get_width()} vs {w.arrange.canvas.get_width()}")
        w.set_position(w.project.bar * 8)
        v = w.arrange.view
        check("playhead x is one number for both", abs((rx + v.t2x(w.player.current())) - (cx + v.t2x(w.player.current()))) < 0.5)
        w.set_position(0)
    step(check_alignment)
    shot("01-session.png")

    def do_split():
        w = win()
        p = w.project
        drums = p.tracks[1].items[0]
        w.arrange.select(drums)
        w.set_position(p.bar * 16)  # bar 17
        ok = w.arrange.split_selected()
        check("split at bar 17", ok and len(p.tracks[1].items) == 2, f"items={len(p.tracks[1].items)}")
        right = p.tracks[1].items[1]
        check("split lands on the beat", abs(right.position - p.bar * 16) < 1e-6, f"{right.position:.4f}")
        check("split keeps the source offset", abs(right.soffs - p.bar * 16) < 1e-6, f"{right.soffs:.4f}")
        check("right half selected", w.arrange.view.selected == right.uid)
        w.arrange.scroll_to(max(0.0, p.bar * 16 - 4))
    step(do_split)
    shot("02-split.png")

    def do_drag_begin():
        w = win()
        p = w.project
        right = p.tracks[1].items[1]
        v = w.arrange.view
        x = v.t2x(right.position + 3.0)
        y = 1 * TRACK_H + TRACK_H / 2
        c = w.arrange.canvas
        c._drag_begin(None, x, y)
        check("drag picked the right half", c.drag is not None and c.drag["item"] is right and c.drag["zone"] == "move")
        c._drag_update(None, 4 * p.beat * v.pps + 7, TRACK_H)  # one bar + a bit, one track down: snaps
        check("drag moved to the Bass track", right in p.tracks[2].items)
        check("drag snapped to the grid", abs(right.position / p.beat - round(right.position / p.beat)) < 1e-6,
              f"{right.position:.4f}")
    step(do_drag_begin)
    shot("03-mid-drag.png")

    def do_drag_end():
        w = win()
        c = w.arrange.canvas
        c._drag_end(None, 0, 0)
        check("drag is undoable", w.history.can_undo and w.dirty)
        p = w.project
        moved_to = p.tracks[2].items[-1].position
        n_bass = len(p.tracks[2].items)  # with the moved half on it
        w.undo()
        check("undo puts it back", len(p.tracks[1].items) == 2 and len(p.tracks[2].items) == n_bass - 1,
              f"{len(p.tracks[1].items)}/{len(p.tracks[2].items)}")
        w.redo()
        check("redo moves it again", len(p.tracks[2].items) == n_bass and abs(p.tracks[2].items[-1].position - moved_to) < 1e-9)
        # trim the end of the left drums half by dragging its right edge
        # (zoomed so the snap grid is one bar: the drag is in bars)
        left = p.tracks[1].items[0]
        v = w.arrange.view
        v.pps = 20
        w.arrange.scroll_to(p.bar * 16 - 8)
        c._drag_begin(None, v.t2x(left.end) - 3, TRACK_H + 40)
        check("edge drag trims", c.drag is not None and c.drag["zone"] == "right")
        c._drag_update(None, -2 * p.bar * v.pps, 0)
        c._drag_end(None, 0, 0)
        check("trim shortened by two bars", abs(left.length - p.bar * 14) < 1e-6, f"{left.length:.4f}")
        # zoom in around the split
        w.arrange.view.pps = 180
        w.arrange.scroll_to(p.bar * 16 - 1.0)
        w.set_position(p.bar * 16 + 0.5)
    step(do_drag_end)
    shot("04-zoomed.png")

    def do_save_and_play():
        w = win()
        p = w.project
        out = os.path.join(os.path.dirname(p.path), "shots-edited.RPP")
        p.save(out)
        from chopshop.project import Project
        again = Project.load(out)
        same = [(t.name, t.vol, t.pan, t.mute, t.solo, [(round(i.position, 9), round(i.length, 9), round(i.soffs, 9), i.file)
                                                       for i in t.items]) for t in again.tracks]
        mine = [(t.name, t.vol, t.pan, t.mute, t.solo, [(round(i.position, 9), round(i.length, 9), round(i.soffs, 9), i.file)
                                                       for i in t.items]) for t in p.tracks]
        check("edited project saves and reloads", same == mine)
        w.player.play(p.bar * 16)
        w.playing_changed()
    step(do_save_and_play, 500)
    step(lambda: check("playback advances", win().player.current() > win().project.bar * 16 + 0.2,
                       f"{win().player.current():.3f}"))
    step(lambda: win().toggle_play())
    step(lambda: check("stopped", not win().player.playing))

    def do_delete():
        w = win()
        p = w.project
        n = sum(len(t.items) for t in p.tracks)
        w.arrange.select(p.tracks[0].items[0])
        w.arrange.delete_selected()
        check("delete removes the item", sum(len(t.items) for t in p.tracks) == n - 1)
        w.undo()
        check("undo restores it", sum(len(t.items) for t in p.tracks) == n)
        w.dirty = False
    step(do_delete)

    # -- annotations ---------------------------------------------------------------
    def do_notes():
        w = win()
        p = w.project
        w.arrange.clear_selection()
        w.arrange.fit()
        w.annotations.rebind(p.path)  # the project was saved as shots-edited.RPP above
        check("foreign marker shows read-only", [m.name for m in w.foreign_markers()] == ["Reaper cue"])
        w.set_position(p.bar * 8)
        a = w.new_annotation(text="Lift the vocal here")
        check("A makes a song annotation at the playhead", a.is_song and not a.is_range and abs(a.start - p.bar * 8) < 1e-9)
        w.arrange.set_range(p.bar * 16, p.bar * 20)
        b = w.new_annotation(text="Chorus needs more energy")
        check("A on a song range makes a range annotation", b.is_song and b.is_range and b.end == p.bar * 20)
        drums = p.tracks[1]
        w.arrange.clear_selection()
        w.arrange.select_track(drums)
        w.set_position(p.bar * 4)
        c = w.new_annotation(text="Kick too loud")
        check("A with a track selected makes a track annotation", c.track == "Drums" and not c.is_range)
        w.arrange.set_range(p.bar * 24, p.bar * 28, drums)
        d = w.new_annotation(text="Fill here")
        check("lane range makes a track range annotation", d.track == "Drums" and d.is_range)
        w.arrange.select(p.tracks[2].items[0])  # Bass item selected: a track annotation without time
        e = w.new_annotation(timed=False, text="Tighten the timing")
        check("whole-track annotation from the selected item", e.track == "Bass" and not e.timed)
        f = w.new_annotation(project=True, text="Master at -14 LUFS")
        check("project annotation", f.track is None and not f.timed)
        # the inline entry itself
        w.arrange.clear_selection()
        w.set_position(p.bar * 32)
        w.new_annotation()
        check("A opens the inline entry", w._entry is not None)
        w._entry.entry.set_text("From the popover")
        w._entry._commit(None)
        check("Enter in the entry saves the annotation", any(n.text == "From the popover" for n in w.annotations.annotations))
        with open(p.path + ".annotations.md") as fh:
            text = fh.read()
        T = lambda bars: fmt_time(p.bar * bars)  # noqa: E731
        for line in (f"- [ ] {T(8)}: Lift the vocal here", f"- [ ] {T(16)}-{T(20)}: Chorus needs more energy",
                     f"- [ ] [Drums] {T(4)}: Kick too loud", f"- [ ] [Drums] {T(24)}-{T(28)}: Fill here",
                     "- [ ] [Bass]: Tighten the timing", "- [ ] Master at -14 LUFS"):
            check("sidecar has: " + line, line in text)
        w.arrange.clear_selection()
        w.arrange.scroll_to(0)
    step(do_notes)
    shot("06-song-annotations.png")

    def do_track_view():
        w = win()
        p = w.project
        w.arrange.view.pps = 22
        w.arrange.scroll_to(0)
        w.arrange.select_track(p.tracks[1])
        w.set_position(p.bar * 4)
    step(do_track_view)
    shot("07-track-annotations.png")

    def do_panel():
        w = win()
        w.toggle_annotation_panel(True)
        check("panel lists every annotation plus the foreign marker", len(w.panel.rows) == 7 + 1, str(len(w.panel.rows)))
        row = w.panel.rows[-2]
        w.panel._activated(None, row)
        check("clicking an annotation jumps the playhead", abs(w.player.current() - row.annotation.start) < 1e-9)
        if row.annotation.is_range:
            check("…and selects its range", w.arrange.view.range == (row.annotation.start, row.annotation.end))
    step(do_panel, 600)
    shot("08-annotations-panel.png")

    def do_save_markers():
        w = win()
        p = w.project
        w.dirty = True
        w.save()
        with open(p.path) as fh:
            text = fh.read()
        check("foreign marker kept verbatim", FOREIGN in text)
        F = lambda bars: R.fmt(p.bar * bars)  # noqa: E731
        T = lambda bars: fmt_time(p.bar * bars)  # noqa: E731
        check("song annotation mirrored as a marker", f'MARKER 2 {F(8)} "[ ] Lift the vocal here" 0 0' in text)
        check("song range mirrored as a region", f'MARKER 1 {F(16)} "[ ] Chorus needs more energy" 1 0\n  MARKER 1 {F(20)} "" 1' in text)
        check("track annotations stay out of the RPP", "Kick too loud" not in text and "Tighten" not in text)
        # an AI ticks one item from outside
        with open(p.path + ".annotations.md") as fh:
            md = fh.read()
        with open(p.path + ".annotations.md", "w") as fh:
            fh.write(md.replace(f"- [ ] [Drums] {T(4)}: Kick too loud", f"- [x] [Drums] {T(4)}: Kick too loud"))
    step(do_save_markers)
    settle(lambda: any(n.done and n.text == "Kick too loud" for n in win().annotations.annotations), 5000)
    step(lambda: check("sidecar edits reload live", any(n.done and n.text == "Kick too loud" for n in win().annotations.annotations)))
    step(lambda: check("…and the panel follows", any(getattr(r, "annotation", None) is not None and r.annotation.done for r in win().panel.rows)))
    step(lambda: setattr(win(), "dirty", False))

    GLib.timeout_add(300, run_next)
    app.run([sys.argv[0], path])
    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    for n, ok in results:
        if not ok:
            print("  FAIL", n)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
