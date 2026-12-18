"""Annotations: sidecar parse/write round-trips, Reaper marker mirroring, live reload."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gi.repository import GLib  # noqa: E402

from chopshop import annotations as N  # noqa: E402
from chopshop import rpp  # noqa: E402
from chopshop.project import Project  # noqa: E402
from tests.test_rpp import COMPLEX  # noqa: E402

SIX = [
    N.Annotation("song point", start=83.456),
    N.Annotation("song range", start=83.456, end=100.0, done=True),
    N.Annotation("track point", start=83.456, track="Drums"),
    N.Annotation("track range", start=83.456, end=100.0, track="Drums"),
    N.Annotation("whole track", track="Drums"),
    N.Annotation("whole project"),
]
SIX_LINES = [
    "- [ ] 00:01:23.456: song point",
    "- [x] 00:01:23.456-00:01:40.000: song range",
    "- [ ] [Drums] 00:01:23.456: track point",
    "- [ ] [Drums] 00:01:23.456-00:01:40.000: track range",
    "- [ ] [Drums]: whole track",
    "- [ ] whole project",
]


class Sidecar(unittest.TestCase):
    def test_render_lines(self):
        self.assertEqual([N.render_line(n) for n in SIX], SIX_LINES)

    def test_parse_each_form(self):
        got = N.parse("\n".join(SIX_LINES) + "\n")
        self.assertEqual(got, SIX)
        self.assertEqual([n.scope_text() for n in got], ["Song", "Song", "Drums", "Drums", "Drums", "Project"])

    def test_roundtrip_and_order(self):
        text = N.render("x.RPP", SIX)
        again = N.parse(text)
        # untimed annotations first, then by time; the two sets are equal as sets
        self.assertEqual(sorted(again, key=N.Annotation.sort_key), sorted(SIX, key=N.Annotation.sort_key))
        self.assertEqual(N.render("x.RPP", again), text)
        self.assertTrue(text.startswith("# Annotations on x.RPP\n\n<!-- Chopshop annotations."))
        self.assertEqual(again[0].text, "whole project")

    def test_parse_variants(self):
        got = N.parse(
            "# heading\n\n* [X] [Lead Vox] 1:05.5 - 1:10: en dash and spaces\n"
            "- 00:02: no checkbox\n- [ ] [Bass]:   spaced   text  \n"
            "- [ ] Just text: with a colon\nfree line\n- [ ] 0:00:10.25-0:00:05: reversed\n"
            "  continued\n"
        )
        self.assertEqual(got[0], N.Annotation("en dash and spaces", done=True, start=65.5, end=70.0, track="Lead Vox"))
        self.assertEqual(got[1], N.Annotation("no checkbox", start=2.0))
        self.assertEqual(got[2], N.Annotation("spaced   text", track="Bass"))
        self.assertEqual(got[3], N.Annotation("Just text: with a colon"))
        self.assertEqual(got[4], N.Annotation("free line"))
        self.assertEqual(got[5], N.Annotation("reversed continued", start=5.0, end=10.25))

    def test_fmt_parse_time(self):
        self.assertEqual(N.fmt_time(83.456), "00:01:23.456")
        self.assertEqual(N.fmt_time(3661.0), "01:01:01.000")
        self.assertEqual(N.fmt_time(83.456, short=True), "1:23.4")
        self.assertAlmostEqual(N.parse_time("00:01:23.456"), 83.456)
        self.assertAlmostEqual(N.parse_time("1:23.456"), 83.456)

    def test_write_load_remove(self):
        with tempfile.TemporaryDirectory() as d:
            proj = os.path.join(d, "p.RPP")
            N.write(proj, SIX)
            self.assertTrue(os.path.exists(proj + ".annotations.md"))
            self.assertEqual(sorted(N.load(proj), key=N.Annotation.sort_key), sorted(SIX, key=N.Annotation.sort_key))
            N.write(proj, [])
            self.assertFalse(os.path.exists(proj + ".annotations.md"))
            self.assertEqual(N.load(proj), [])


class Markers(unittest.TestCase):
    FOREIGN = (
        '  MARKER 1 3.5 "Intro" 0 0 1 B {11111111-0000-0000-0000-000000000001} 0\n'
        '  MARKER 1 10 "Verse" 1 0 1 R {11111111-0000-0000-0000-000000000002} 0\n'
        '  MARKER 1 20 "" 1\n'
        '  MARKER 7 30 "Outro cue" 0\n'
    )

    def project_with(self, extra: str) -> Project:
        text = COMPLEX.replace("  <MASTERPLAYSPEED 1 0\n", extra + "  <MASTERPLAYSPEED 1 0\n")
        return Project.from_text(text)

    def test_read_foreign(self):
        p = self.project_with(self.FOREIGN)
        ms = N.read_markers(p.root)
        self.assertEqual([(m.id, m.start, m.name, m.region, m.end) for m in ms],
                         [(1, 3.5, "Intro", False, None), (1, 10.0, "Verse", True, 20.0), (7, 30.0, "Outro cue", False, None)])
        self.assertFalse(any(m.owned for m in ms))
        self.assertEqual(len(N.foreign_markers(p.root)), 3)

    def test_sync_adds_owned_and_keeps_foreign(self):
        p = self.project_with(self.FOREIGN)
        N.sync_markers(p.root, SIX)
        text = p.to_text()
        self.assertIn(self.FOREIGN, text)  # foreign lines untouched, in place
        self.assertIn('  MARKER 8 83.456 "[ ] song point" 0 0\n', text)  # ids continue after the foreign ones
        self.assertIn('  MARKER 2 83.456 "[x] song range" 1 0\n  MARKER 2 100 "" 1\n', text)
        self.assertEqual(text.count("MARKER"), 4 + 3)  # no track/project annotations in the RPP
        self.assertNotIn("Drums] ", text.split("<TRACK")[0])
        # markers follow the last foreign MARKER line
        self.assertLess(text.index('MARKER 7 30'), text.index('MARKER 8 83.456'))
        # re-sync with a changed list replaces only the owned ones
        N.sync_markers(p.root, [N.Annotation("moved", start=5.0)])
        text = p.to_text()
        self.assertIn(self.FOREIGN, text)
        self.assertNotIn("song point", text)
        self.assertIn('  MARKER 8 5 "[ ] moved" 0 0\n', text)
        self.assertEqual(text.count("MARKER"), 4 + 1)
        # and the whole file still parses/round-trips
        again = Project.from_text(text)
        self.assertEqual(again.to_text(), text)
        self.assertEqual(N.annotations_from_markers(again.root), [N.Annotation("moved", start=5.0)])

    def test_sync_without_foreign_goes_after_tracks(self):
        p = Project.from_text(COMPLEX)
        N.sync_markers(p.root, [N.Annotation("a", start=1.0), N.Annotation("b", start=2.0, end=3.0, done=True)])
        text = p.to_text()
        self.assertIn('  MARKER 1 1 "[ ] a" 0 0\n  MARKER 1 2 "[x] b" 1 0\n  MARKER 1 3 "" 1\n  <MASTERPLAYSPEED', text)
        self.assertGreater(text.index("MARKER 1 1"), text.rindex("<TRACK"))
        back = N.annotations_from_markers(rpp.parse(text))
        self.assertEqual(back, [N.Annotation("a", start=1.0), N.Annotation("b", start=2.0, end=3.0, done=True)])
        N.sync_markers(p.root, [])
        self.assertEqual(p.to_text(), COMPLEX)  # all owned markers gone: byte-identical again

    def test_quoting_in_marker_names(self):
        p = Project.from_text(COMPLEX)
        N.sync_markers(p.root, [N.Annotation('say "hi" it\'s', start=1.0)])
        back = N.annotations_from_markers(rpp.parse(p.to_text()))
        self.assertEqual(back[0].text, 'say "hi" it\'s')


class Store(unittest.TestCase):
    def run_loop(self, cond, timeout=3.0):
        loop = GLib.MainLoop()
        import time
        t0 = time.monotonic()

        def poll():
            if cond() or time.monotonic() - t0 > timeout:
                loop.quit()
                return False
            return True
        GLib.timeout_add(50, poll)
        loop.run()
        return cond()

    def test_store_edits_and_live_reload(self):
        with tempfile.TemporaryDirectory() as d:
            proj = os.path.join(d, "p.RPP")
            changes = []
            store = N.AnnotationStore(on_change=lambda: changes.append(1))
            store.bind(proj, fallback=[N.Annotation("from marker", start=1.0)])
            self.assertEqual(store.annotations, [N.Annotation("from marker", start=1.0)])
            self.assertFalse(os.path.exists(proj + ".annotations.md"))  # fallback is not written until an edit
            n = store.add(N.Annotation("hello", start=2.0, track="Drums"))
            self.assertTrue(os.path.exists(proj + ".annotations.md"))
            with open(proj + ".annotations.md") as fh:
                self.assertIn("- [ ] [Drums] 00:00:02.000: hello", fh.read())
            n.done = True
            store.changed()
            store.rename_track("Drums", "Kit")
            with open(proj + ".annotations.md") as fh:
                self.assertIn("- [x] [Kit] 00:00:02.000: hello", fh.read())
            self.assertEqual(store.for_track("Kit"), [n])
            self.assertEqual(len(store.song_annotations()), 1)
            # our own writes never trigger a reload
            self.assertFalse(self.run_loop(lambda: bool(changes), timeout=0.8))
            # an outside edit (an AI ticking the first item) reloads live
            with open(proj + ".annotations.md") as fh:
                text = fh.read()
            with open(proj + ".annotations.md", "w") as fh:
                fh.write(text.replace("- [ ] 00:00:01.000: from marker", "- [x] 00:00:01.000: from marker [done by AI]"))
            self.assertTrue(self.run_loop(lambda: bool(changes)))
            self.assertEqual([x.done for x in store.annotations], [True, True])
            self.assertEqual(store.song_annotations()[0].text, "from marker [done by AI]")
            # deleting the file empties the list
            os.remove(proj + ".annotations.md")
            self.assertTrue(self.run_loop(lambda: len(changes) >= 2 and not store.annotations))
            store.close()
            # a store bound to a project that already has a sidecar reads it
            N.write(proj, SIX)
            s2 = N.AnnotationStore()
            s2.bind(proj)
            self.assertEqual(len(s2.annotations), 6)
            s2.remove(s2.annotations[0])
            self.assertEqual(len(N.load(proj)), 5)
            s2.close()
            # a v0.2 sidecar (.notes.md) is renamed on open when there is no .annotations.md
            legacy = proj + ".notes.md"
            os.rename(proj + ".annotations.md", legacy)
            s4 = N.AnnotationStore()
            s4.bind(proj)
            self.assertEqual(len(s4.annotations), 5)
            self.assertFalse(os.path.exists(legacy))
            self.assertTrue(os.path.exists(proj + ".annotations.md"))
            s4.close()
            # an unsaved project keeps annotations in memory only
            s3 = N.AnnotationStore()
            s3.bind(None)
            s3.add(N.Annotation("x"))
            self.assertEqual(len(s3.annotations), 1)


if __name__ == "__main__":
    unittest.main()
