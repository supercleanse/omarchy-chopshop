"""Decoding, peaks, the mixer, the renderer and the (silent) player."""
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

from tests.fixtures import RATE, make_fake_session, read_wav, write_sine  # noqa: E402

if np is not None:
    from gi.repository import GLib

    from chopshop import audio, engine  # noqa: E402
    from chopshop.project import Project  # noqa: E402

TMP = tempfile.mkdtemp(prefix="chopshop-test-")
os.environ["XDG_CACHE_HOME"] = os.path.join(TMP, "cache")
if np is not None:
    audio.CACHE_DIR = os.path.join(TMP, "cache", "chopshop")


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


@unittest.skipIf(np is None, "numpy not installed")
class Decode(unittest.TestCase):
    def test_decode_and_peaks(self):
        d = tempfile.mkdtemp(dir=TMP)
        path = os.path.join(d, "tone.wav")
        write_sine(path, 440, 1.5, amp=0.5, pan=0.5)
        lib = audio.Library(RATE)
        src = lib.load_sync(path)
        self.assertTrue(src.ready, src.error)
        self.assertIsNone(src.error)
        self.assertEqual(src.frames, int(1.5 * RATE))
        _r, _w, ref = read_wav(path)
        self.assertTrue(np.allclose(src.data, ref, atol=1e-4))
        # peaks beside the file, and reused on the next load
        ppath = path + audio.PEAKS_SUFFIX
        self.assertTrue(os.path.exists(ppath))
        self.assertEqual(src.peaks.shape, ((src.frames + 255) // 256, 2, 2))
        self.assertTrue(np.array_equal(src.peaks, audio.compute_peaks(np.asarray(src.data))))
        self.assertLessEqual(src.peaks[:, 0, 1].max(), 127)
        self.assertAlmostEqual(src.peaks[:, 0, 1].max() / 127, 0.25, delta=0.02)  # left is half
        self.assertAlmostEqual(src.peaks[:, 1, 1].max() / 127, 0.5, delta=0.02)
        m = os.path.getmtime(ppath)
        time.sleep(0.01)
        again = audio.Library(RATE).load_sync(path)
        self.assertEqual(os.path.getmtime(ppath), m)
        self.assertTrue(np.array_equal(again.peaks, src.peaks))
        # a changed file invalidates both caches
        write_sine(path, 220, 0.5)
        os.utime(path, (time.time() + 5, time.time() + 5))
        third = audio.Library(RATE).load_sync(path)
        self.assertEqual(third.frames, int(0.5 * RATE))

    def test_decode_other_formats(self):
        d = tempfile.mkdtemp(dir=TMP)
        wav = os.path.join(d, "t.wav")
        write_sine(wav, 440, 1.0, amp=0.5)
        import subprocess
        for ext in ("flac", "ogg", "mp3"):
            out = os.path.join(d, "t." + ext)
            r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, out], capture_output=True)
            if r.returncode:
                self.skipTest("ffmpeg can't write " + ext)
            src = audio.Library(RATE).load_sync(out)
            self.assertIsNone(src.error, ext)
            self.assertAlmostEqual(src.duration, 1.0, delta=0.1, msg=ext)
            self.assertGreater(float(np.abs(src.data[RATE // 2:RATE // 2 + 1000]).max()), 0.3, ext)
        bad = os.path.join(d, "bad.wav")
        with open(bad, "wb") as fh:
            fh.write(b"not audio at all")
        src = audio.Library(RATE).load_sync(bad)
        self.assertTrue(src.ready)
        self.assertIsNotNone(src.error)

    def test_pixel_peaks(self):
        d = tempfile.mkdtemp(dir=TMP)
        path = os.path.join(d, "p.wav")
        write_sine(path, 100, 2.0, amp=0.8)
        src = audio.Library(RATE).load_sync(path)
        data = np.asarray(src.data)
        for fpp in (0.5, 3, 37.0, 256, 1000, 5000):
            npx = 120
            lo, hi = src.pixel_peaks(1000, fpp, npx)
            self.assertEqual(lo.shape, (npx, 2))
            self.assertTrue((hi >= lo).all(), fpp)
            # each column's extent lies within the true samples' extent (peaks are
            # int8-rounded; at >= 256 frames/px a column shows the 256-frame bins it
            # overlaps, so the extent may reach up to one bin past the column)
            for px in (0, 17, 119):
                a, b = int(1000 + px * fpp), int(1000 + (px + 1) * fpp)
                if a >= len(data):  # past the file: silence
                    self.assertEqual((float(lo[px, 0]), float(hi[px, 0])), (0.0, 0.0), (fpp, px))
                    continue
                slack = 256 if fpp >= 256 else 0
                seg = data[max(a - slack, 0):max(b + slack, a + 1), 0]
                inner = data[a:max(b, a + 1), 0]
                self.assertLessEqual(hi[px, 0], seg.max() + 0.01, (fpp, px))
                self.assertGreaterEqual(lo[px, 0], seg.min() - 0.01, (fpp, px))
                self.assertGreaterEqual(hi[px, 0], inner.max() - 0.01, (fpp, px))
                self.assertLessEqual(lo[px, 0], inner.min() + 0.01, (fpp, px))
        # fully outside the file: zeros; straddling the end: a mix
        lo, hi = src.pixel_peaks(src.frames + 10, 512, 10)
        self.assertEqual(float(np.abs(hi).max()), 0.0)
        lo, hi = src.pixel_peaks(-5000, 512, 20)
        self.assertEqual(float(np.abs(hi[:9]).max()), 0.0)
        self.assertGreater(float(hi[10:, 0].max()), 0.5)
        lo, hi = src.pixel_peaks(src.frames - 3000, 500, 20)
        self.assertGreater(float(hi[0, 0]), 0.5)
        self.assertEqual(float(hi[10:, 0].max()), 0.0)

    def test_peaks_fall_back_to_cache_when_readonly(self):
        d = tempfile.mkdtemp(dir=TMP)
        path = os.path.join(d, "ro.wav")
        write_sine(path, 100, 0.3)
        os.chmod(d, 0o555)
        try:
            p = audio.peaks_path(path)
            self.assertTrue(p.startswith(audio.CACHE_DIR), p)
            src = audio.Library(RATE).load_sync(path)
            self.assertTrue(os.path.exists(p))
            self.assertFalse(os.path.exists(path + audio.PEAKS_SUFFIX))
            self.assertIsNone(src.error)
        finally:
            os.chmod(d, 0o755)


@unittest.skipIf(np is None, "numpy not installed")
class Mixing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(dir=TMP)
        cls.rpp = make_fake_session(cls.dir)
        cls.project = Project.load(cls.rpp)
        cls.lib = audio.Library(RATE)
        for t in cls.project.tracks:
            for it in t.items:
                cls.lib.load_sync(cls.project.resolve(it.file))
        cls.stems = {n: np.asarray(cls.lib.load_sync(os.path.join(cls.dir, n)).data)
                     for n in ("1-vocals.wav", "2-drums.wav", "3-bass.wav", "4-music.wav")}

    def expected(self, start, n):
        """The fake session mixed by hand (track Music is muted)."""
        p = self.project
        rate = RATE
        out = np.zeros((n, 2), dtype=np.float64)

        def add(stem, pos, length, soffs=0.0, gain=1.0, pan=0.0, fadein=0.01, fadeout=0.01):
            """Reaper's default 10 ms fades apply to every item."""
            data = self.stems[stem]
            i0, i1 = int(round(pos * rate)), int(round((pos + length) * rate))
            a, b = max(i0, start), min(i1, start + n)
            if b <= a:
                return
            s0 = int(round(soffs * rate)) + (a - i0)
            seg = np.zeros((b - a, 2))
            s1 = min(s0 + (b - a), len(data))
            if s1 > s0:
                seg[:s1 - s0] = data[s0:s1]
            l, r = engine.pan_gains(pan)
            seg = seg * np.array([l, r]) * gain
            pos_f = np.arange(a - i0, b - i0)
            env = np.ones(b - a)
            if fadein:
                env = np.minimum(env, np.clip(pos_f / int(round(fadein * rate)), 0, 1))
            if fadeout:
                env = np.minimum(env, np.clip(((i1 - i0) - pos_f) / int(round(fadeout * rate)), 0, 1))
            seg *= env[:, None]
            out[a - start:b - start] += seg

        add("1-vocals.wav", 1.935, 7.74, fadein=0.2)
        add("2-drums.wav", 0, 11.6, gain=0.9)
        add("3-bass.wav", 3.87, 3.87, soffs=1.0, pan=-0.3)
        add("3-bass.wav", 8.7, 2.9, pan=-0.3)
        return out

    def test_mix_windows(self):
        mixer = engine.Mixer(self.project, self.lib, RATE)
        for start in (0, 1000, int(1.9 * RATE), int(3.87 * RATE) - 100, int(7.7 * RATE), int(11.59 * RATE)):
            got = mixer.mix(start, 4096)
            exp = self.expected(start, 4096)
            self.assertTrue(np.allclose(got, exp, atol=1e-5), start)
        self.assertEqual(float(np.abs(mixer.mix(int(13 * RATE), 1000)).max()), 0.0)

    def test_mute_solo_fades(self):
        p = Project.load(self.rpp)
        mixer = engine.Mixer(p, self.lib, RATE)
        start = int(5 * RATE)
        bass = self.stems["3-bass.wav"]
        p.tracks[2].solo = True
        got = mixer.mix(start, 2048)
        s0 = int(1.0 * RATE) + start - int(3.87 * RATE)
        l, r = engine.pan_gains(-0.3)
        self.assertTrue(np.allclose(got, bass[s0:s0 + 2048] * np.array([l, r], dtype=np.float32), atol=1e-5))
        self.assertGreater(l, r)
        p.tracks[2].mute = True
        self.assertEqual(float(np.abs(mixer.mix(start, 2048)).max()), 0.0)
        p.tracks[2].mute = p.tracks[2].solo = False
        p.tracks[3].mute = False  # Music unmuted: 440 Hz, panned right
        p.tracks[0].mute = p.tracks[1].mute = p.tracks[2].mute = True
        got = mixer.mix(0, 2048)
        self.assertGreater(float(np.abs(got[:, 1]).max()), float(np.abs(got[:, 0]).max()))
        it = p.tracks[3].items[0]
        it.fadein = (1, 1.0)
        it.fadeout = (1, 1.0)
        it.vol = 0.5
        got = mixer.mix(0, RATE)
        self.assertLess(float(np.abs(got[:100]).max()), 0.01)
        self.assertGreater(float(np.abs(got[20000:25000]).max()), 0.02)
        tail = mixer.mix(int(11.5 * RATE), int(0.5 * RATE))
        self.assertLess(float(np.abs(tail[-100:]).max()), 0.01)
        it.mute = True
        self.assertEqual(float(np.abs(mixer.mix(0, 2048)).max()), 0.0)

    def test_render_wav(self):
        mixer = engine.Mixer(self.project, self.lib, RATE)
        out = os.path.join(self.dir, "mix.wav")
        seen = []
        n = engine.render_wav(mixer, out, progress=lambda f: seen.append(f) or True)
        self.assertEqual(n, int(round(self.project.length() * RATE)))
        self.assertEqual(seen[-1], 1.0)
        rate, width, data = read_wav(out)
        self.assertEqual((rate, width), (RATE, 3))
        self.assertEqual(len(data), n)
        exp = np.clip(self.expected(0, n), -1, 1)  # the WAV clips like the mixer does
        self.assertTrue(np.allclose(data, exp, atol=2e-4), float(np.abs(data - exp).max()))
        self.assertGreater(float(np.abs(data).max()), 0.5)
        # a range
        n = engine.render_wav(mixer, out, start=1.0, end=2.0)
        self.assertEqual(n, RATE)
        _r, _w, data = read_wav(out)
        self.assertTrue(np.allclose(data, np.clip(self.expected(RATE, RATE), -1, 1), atol=2e-4))

    def test_pcm24(self):
        b = engine.to_pcm24(np.array([[1.0, -1.0], [0.0, 0.5]], dtype=np.float32))
        self.assertEqual(b, bytes([0xff, 0xff, 0x7f, 0x01, 0x00, 0x80, 0, 0, 0, 0x00, 0x00, 0x40]))


@unittest.skipIf(np is None, "numpy not installed")
class Playback(unittest.TestCase):
    """The player on a fakesink: nothing audible, but real timing."""

    def run_loop(self, seconds):
        loop = GLib.MainLoop()
        GLib.timeout_add(int(seconds * 1000), loop.quit)
        loop.run()

    def test_play_stop_seek_scrub_end(self):
        d = tempfile.mkdtemp(dir=TMP)
        rpp = make_fake_session(d)
        p = Project.load(rpp)
        lib = audio.Library(RATE)
        for t in p.tracks:
            for it in t.items:
                lib.load_sync(p.resolve(it.file))
        player = engine.Player(engine.Mixer(p, lib, RATE), sink="fakesink")
        player.play(2.0)
        self.assertTrue(player.playing)
        self.run_loop(0.6)
        pos = player.current()
        self.assertGreater(pos, 2.2)
        self.assertLess(pos, 3.2)
        player.stop()
        self.assertFalse(player.playing)
        self.assertAlmostEqual(player.position, pos, delta=0.15)
        player.seek(5.0)
        self.assertEqual(player.position, 5.0)
        player.play()
        self.run_loop(0.3)
        self.assertGreater(player.current(), 5.1)
        player.seek(1.0)  # while playing: restarts there
        self.run_loop(0.3)
        self.assertGreater(player.current(), 1.1)
        self.assertLess(player.current(), 1.8)
        player.stop()
        # scrubbing follows the pointer and ends cleanly
        for t in (3.0, 3.05, 3.1):
            player.scrub(t)
            self.run_loop(0.05)
        self.assertTrue(player.scrubbing)
        self.assertAlmostEqual(player.current(), 3.1)
        player.end_scrub()
        self.assertFalse(player.playing)
        self.assertAlmostEqual(player.position, 3.1)
        # play past the end: stops by itself at the project's end
        player.play(p.length() - 0.3)
        self.run_loop(1.5)
        self.assertFalse(player.playing)
        self.assertAlmostEqual(player.position, p.length(), delta=0.01)
        player.close()


if __name__ == "__main__":
    unittest.main()
