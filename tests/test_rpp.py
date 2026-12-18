"""RPP parse/save round-trips and the project model (no GTK, no numpy)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from chopshop import rpp  # noqa: E402
from chopshop.project import History, Item, Project, Track  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))

# A project with the kinds of things Reaper writes that Chopshop does not model.
COMPLEX = '''<REAPER_PROJECT 0.1 "7.0" 1734000000
  RIPPLE 0
  GROUPOVERRIDE 0 0 0
  TEMPO 124 4 4
  <NOTES 0 2
    |A project note with "quotes" and 'apostrophes'
    |  and leading spaces
  >
  <TRACK {A1B2C3D4-0000-0000-0000-000000000001}
    NAME "Vocals Lead"
    PEAKCOL 16576
    VOLPAN 0.5 -0.25 -1 -1 1
    MUTESOLO 0 1 0
    <FXCHAIN
      WNDRECT 0 0 100 100
      SHOW 0
      <VST "VST3: ReaEQ (Cockos)" reaeq.vst3 0 "" 1919247729{56535472656571726561657100000000} ""
        cmVlcQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
        AAAAAA==
      >
    >
    <ITEM
      POSITION 1.5
      SNAPOFFS 0
      LENGTH 10.25
      LOOP 0
      ALLTAKES 0
      FADEIN 2 0.5 0 2 0 0 0
      FADEOUT 1 0.01 0 1 0 0 0
      MUTE 1 0
      SEL 0
      IGUID {7B6A1F0E-0000-0000-0000-000000000002}
      IID 1
      NAME "Vox 'take 2'"
      VOLPAN 0.8 0.1 1 -1
      SOFFS 3.25
      PLAYRATE 1 1 0 -1 0 0.0025
      CHANMODE 0
      GUID {7B6A1F0E-0000-0000-0000-000000000003}
      <SOURCE WAVE
        FILE "stems/vox.wav"
      >
    >
    <ITEM
      POSITION 20
      LENGTH 4
      NAME "section"
      <SOURCE SECTION
        LENGTH 4
        STARTPOS 1
        <SOURCE MP3
          FILE "/abs/path/loop.mp3"
        >
      >
    >
  >
  <TRACK
    NAME Drums
    VOLPAN 1 0 -1 -1 1
    <ITEM
      POSITION 0
      LENGTH 30
      <SOURCE FLAC
        FILE "kit.flac"
      >
    >
  >
  <MASTERPLAYSPEED 1 0
  >
>
'''


class ParseDump(unittest.TestCase):
    def test_tokenize(self):
        self.assertEqual(rpp.tokenize('NAME "Vocals Lead" 1 \'a "b"\' `x`'), ["NAME", "Vocals Lead", "1", 'a "b"', "x"])
        self.assertEqual(rpp.tokenize('FILE ""'), ["FILE", ""])

    def test_quote(self):
        self.assertEqual(rpp.quote("Drums"), "Drums")
        self.assertEqual(rpp.quote("Vocals Lead"), '"Vocals Lead"')
        self.assertEqual(rpp.quote('say "hi"'), "'say \"hi\"'")
        self.assertEqual(rpp.quote(""), '""')
        for s in ("plain", "two words", 'q"uote', "it's", 'both "\''):
            self.assertEqual(rpp.tokenize("K " + rpp.quote(s))[1], s)

    def test_fmt(self):
        self.assertEqual(rpp.fmt(0.0), "0")
        self.assertEqual(rpp.fmt(240.0), "240")
        self.assertEqual(rpp.fmt(1.5), "1.5")
        self.assertEqual(rpp.fmt(0.123456789), "0.123456789")
        self.assertEqual(rpp.fmt(1 / 3), "0.33333333333333")
        self.assertEqual(rpp.fmt(1e-9), "0.000000001")
        self.assertEqual(rpp.fmt(True), "1")

    def test_byte_roundtrip_complex(self):
        root = rpp.parse(COMPLEX)
        self.assertEqual(rpp.dump(root), COMPLEX)

    def test_byte_roundtrip_via_project(self):
        p = Project.from_text(COMPLEX)
        self.assertEqual(p.to_text(), COMPLEX)
        again = Project.from_text(p.to_text())
        self.assertEqual(again.tracks, p.tracks)

    def test_demo_session_roundtrips(self):
        from tests.fixtures import DEMO_RPP
        p = Project.from_text(DEMO_RPP)
        self.assertEqual(p.to_text(), DEMO_RPP)
        self.assertEqual([t.name for t in p.tracks], ["Vocal", "Drums", "Bass", "Pad", "FX"])
        self.assertEqual(p.bpm, 120)
        self.assertAlmostEqual(p.length(), 96.0)


class Model(unittest.TestCase):
    def test_fields(self):
        p = Project.from_text(COMPLEX)
        self.assertEqual(p.bpm, 124)
        self.assertAlmostEqual(p.beat, 60 / 124)
        self.assertAlmostEqual(p.bar, 4 * 60 / 124)
        t = p.tracks[0]
        self.assertEqual(t.name, "Vocals Lead")
        self.assertEqual((t.vol, t.pan, t.mute, t.solo), (0.5, -0.25, False, True))
        it = t.items[0]
        self.assertEqual((it.position, it.length, it.soffs), (1.5, 10.25, 3.25))
        self.assertEqual((it.vol, it.pan, it.mute), (0.8, 0.1, True))
        self.assertEqual(it.fadein, (2, 0.5))
        self.assertEqual(it.name, "Vox 'take 2'")
        self.assertEqual(it.file, "stems/vox.wav")
        sec = t.items[1]
        self.assertEqual(sec.file, "/abs/path/loop.mp3")
        self.assertEqual(sec.source_type, "MP3")
        self.assertEqual(p.tracks[1].items[0].source_type, "FLAC")
        self.assertEqual(p.tracks[1].name, "Drums")

    def test_edit_preserves_unknown_lines(self):
        p = Project.from_text(COMPLEX)
        it = p.tracks[0].items[0]
        it.position = 2.0
        it.name = 'new "name"'
        p.tracks[0].vol = 0.75
        p.tracks[0].mute = True
        text = p.to_text()
        self.assertIn("  <FXCHAIN\n", text)
        self.assertIn("cmVlcQ", text)
        self.assertIn("PLAYRATE 1 1 0 -1 0 0.0025", text)
        self.assertIn("      POSITION 2\n", text)
        self.assertIn("      NAME 'new \"name\"'\n", text)
        self.assertIn("    VOLPAN 0.75 -0.25 -1 -1 1\n", text)
        self.assertIn("    MUTESOLO 1 1 0\n", text)
        again = Project.from_text(text)
        self.assertEqual(again.tracks, p.tracks)
        # the NOTES chunk is untouched
        self.assertIn('    |A project note with "quotes" and \'apostrophes\'\n', text)

    def test_missing_default_lines_not_added(self):
        p = Project.from_text(COMPLEX)
        t = p.tracks[1]  # has no MUTESOLO; its item has no VOLPAN/SOFFS/FADEIN
        text = p.to_text()
        self.assertEqual(text.count("MUTESOLO"), 1)
        self.assertNotIn("SOFFS 0", text)
        t.mute = True
        t.items[0].soffs = 1.0
        text = p.to_text()
        self.assertIn("    MUTESOLO 1 0\n", text)
        self.assertIn("      SOFFS 1\n", text)

    def test_new_project_and_items(self):
        p = Project.new()
        p.path = "/tmp/x/proj.RPP"
        t = p.add_track()
        self.assertEqual(t.name, "Track 1")
        it = p.add_item(t, "/tmp/x/loops/a.wav", 2.0, 4.0)
        self.assertEqual(it.file, "loops/a.wav")
        self.assertEqual(it.name, "a")
        it2 = p.add_item(t, "/elsewhere/b.mp3", 0.0, 1.0)
        self.assertEqual(it2.file, "/elsewhere/b.mp3")
        self.assertEqual(it2.source_type, "MP3")
        text = p.to_text()
        again = Project.from_text(text)
        self.assertEqual(again.tracks, p.tracks)
        self.assertEqual(again.bpm, 120)
        self.assertIn('<SOURCE MP3\n        FILE /elsewhere/b.mp3\n', text)

    def test_split_move_trim_delete(self):
        p = Project.from_text(COMPLEX)
        t = p.tracks[0]
        it = t.items[0]  # 1.5 .. 11.75, soffs 3.25
        right = p.split_item(it, 5.0)
        self.assertIsNotNone(right)
        self.assertAlmostEqual(it.length, 3.5)
        self.assertAlmostEqual(right.position, 5.0)
        self.assertAlmostEqual(right.length, 6.75)
        self.assertAlmostEqual(right.soffs, 3.25 + 3.5)
        self.assertEqual(right.file, it.file)
        self.assertEqual(t.items.index(right), 1)
        self.assertNotEqual(right.chunk.string("GUID"), it.chunk.string("GUID"))
        self.assertIsNone(p.split_item(it, 1.5))  # at the edge: no split
        self.assertIsNone(p.split_item(it, 50))
        # move to the other track
        p.move_item(right, 7.0, p.tracks[1])
        self.assertNotIn(right, t.items)
        self.assertIn(right, p.tracks[1].items)
        self.assertAlmostEqual(right.position, 7.0)
        p.move_item(right, -3.0)
        self.assertEqual(right.position, 0.0)
        # trims
        p.trim_start(it, 2.5)
        self.assertAlmostEqual(it.position, 2.5)
        self.assertAlmostEqual(it.soffs, 4.25)
        self.assertAlmostEqual(it.length, 2.5)
        p.trim_start(it, -100)  # clamps at timeline 0 (the source has 4.25 s to spare)
        self.assertAlmostEqual(it.position, 0.0)
        self.assertAlmostEqual(it.soffs, 1.75)
        p.move_item(it, 10.0)
        p.trim_start(it, 1.0)  # would need soffs -7.25: stops at the source's start
        self.assertAlmostEqual(it.soffs, 0.0)
        self.assertAlmostEqual(it.position, 10.0 - 1.75)
        p.trim_end(it, 20.0)
        self.assertAlmostEqual(it.end, 20.0)
        p.trim_end(it, it.position - 5)
        self.assertGreater(it.length, 0)
        p.delete_item(it)
        self.assertNotIn(it, t.items)
        again = Project.from_text(p.to_text())
        self.assertEqual(again.tracks, p.tracks)

    def test_undo_redo(self):
        p = Project.from_text(COMPLEX)
        h = History(p)
        it = p.tracks[0].items[0]
        h.push()
        p.move_item(it, 9.0)
        h.push()
        p.split_item(it, 12.0)
        self.assertEqual(len(p.tracks[0].items), 3)
        self.assertTrue(h.undo())
        self.assertEqual(len(p.tracks[0].items), 2)
        self.assertAlmostEqual(p.tracks[0].items[0].position, 9.0)
        self.assertTrue(h.undo())
        self.assertAlmostEqual(p.tracks[0].items[0].position, 1.5)
        self.assertFalse(h.undo())
        self.assertTrue(h.redo())
        self.assertAlmostEqual(p.tracks[0].items[0].position, 9.0)
        self.assertTrue(h.redo())
        self.assertEqual(len(p.tracks[0].items), 3)
        self.assertFalse(h.redo())
        # uids survive snapshots, so a selection keeps pointing at its item
        self.assertIsNotNone(p.find_item(it.uid))
        h.push()
        p.delete_item(p.tracks[0].items[0])
        self.assertIsNone(p.find_item(it.uid))
        h.undo()
        self.assertIsNotNone(p.find_item(it.uid))
        self.assertEqual(p.to_text().count("<ITEM"), 4)

    def test_save_load_file(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "a.RPP")
            with open(src, "w", newline="") as fh:
                fh.write(COMPLEX.replace("\n", "\r\n"))
            p = Project.load(src)
            self.assertEqual(p.newline, "\r\n")
            self.assertEqual(p.resolve("stems/vox.wav"), os.path.join(d, "stems/vox.wav"))
            self.assertEqual(p.resolve("/abs/path/loop.mp3"), "/abs/path/loop.mp3")
            p.save()
            with open(src, newline="") as fh:
                self.assertEqual(fh.read(), COMPLEX.replace("\n", "\r\n"))
            # save as, into a subfolder: relative paths follow the project
            # (a file outside the new folder is written absolute, as Reaper does)
            sub = os.path.join(d, "sub")
            os.makedirs(os.path.join(sub, "stems"))
            p.tracks[1].items[0].file = "sub/stems/kit.flac"
            p.save(os.path.join(sub, "b.RPP"))
            self.assertEqual(p.path, os.path.join(sub, "b.RPP"))
            self.assertEqual(p.tracks[0].items[0].file, os.path.join(d, "stems/vox.wav"))
            self.assertEqual(p.tracks[1].items[0].file, "stems/kit.flac")
            q = Project.load(os.path.join(sub, "b.RPP"))
            self.assertEqual(q.tracks, p.tracks)

    def test_track_new_and_remove(self):
        p = Project.new()
        a = p.add_track("A")
        b = p.add_track("B")
        p.remove_track(a)
        self.assertEqual(p.tracks, [b])
        self.assertEqual(p.to_text().count("<TRACK"), 1)
        self.assertEqual(Track.new("x").name, "x")
        self.assertEqual(Item.new("f.wav", 0, 1).source_type, "WAVE")


if __name__ == "__main__":
    unittest.main()
