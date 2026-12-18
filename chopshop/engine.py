"""The engine: numpy mixing of the arrangement, played through GStreamer.

Why not GStreamer Editing Services: GES was not installed when Chopshop was
built, and a numpy mixer is a few dozen lines that the UI, the scrubber and
the renderer all share, so what you hear is exactly what Export writes. Each
source is a memory-mapped float32 file (see audio.py), so mixing any window
of the timeline is a handful of slices and adds: cheap enough to do from an
appsrc `need-data` callback, and to restart from anywhere instantly (that is
what scrubbing is: mixing from wherever the pointer is).

Playback pipeline:  appsrc ! audioconvert ! audioresample ! pipewiresink
(a fakesink in tests, so nothing plays out loud). The playhead is the
pipeline's own running time added to where play started, so it tracks what
the speakers are actually playing, latency included.
"""
from __future__ import annotations

import math
import threading
import time
import wave

import numpy as np

import gi

gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst  # noqa: E402

from .audio import CHANNELS, Library  # noqa: E402
from .project import Item, Project, Track  # noqa: E402

Gst.init(None)

CHUNK = 2048  # frames per push (~46 ms at 44.1 kHz)
SCRUB_HOLD = 0.12  # seconds of audio after the last scrub movement
RENDER_CHUNK = 1 << 16


def pan_gains(pan: float) -> tuple[float, float]:
    """Constant-power pan: -1 = left, 0 = center (both at 0 dB), 1 = right."""
    pan = max(-1.0, min(1.0, pan))
    a = (pan + 1.0) * math.pi / 4.0
    return min(1.0, math.cos(a) * math.sqrt(2)), min(1.0, math.sin(a) * math.sqrt(2))


def audible_tracks(project: Project) -> list[Track]:
    tracks = list(project.tracks)
    any_solo = any(t.solo for t in tracks)
    return [t for t in tracks if not t.mute and (t.solo or not any_solo)]


class Mixer:
    def __init__(self, project: Project, library: Library, rate: int):
        self.project = project
        self.library = library
        self.rate = rate

    def mix(self, start: int, n: int) -> np.ndarray:
        """(n, 2) float32 of the arrangement from frame `start`."""
        out = np.zeros((n, CHANNELS), dtype=np.float32)
        if n <= 0:
            return out
        rate = self.rate
        t0, t1 = start / rate, (start + n) / rate
        for track in audible_tracks(self.project):
            tl, tr = pan_gains(track.pan)
            tgain = np.array([tl, tr], dtype=np.float32) * track.vol
            for item in list(track.items):
                if item.mute or item.end <= t0 or item.position >= t1:
                    continue
                self._add_item(out, item, start, n, tgain)
        return out

    def _add_item(self, out: np.ndarray, item: Item, start: int, n: int, tgain: np.ndarray) -> None:
        rate = self.rate
        src = self.library.get(self.project.resolve(item.file))
        if src is None or not src.ready or src.data is None:
            return
        i0 = int(round(item.position * rate))  # item on the timeline, in frames
        i1 = int(round(item.end * rate))
        a, b = max(i0, start), min(i1, start + n)
        if b <= a:
            return
        src_start = int(round(item.soffs * rate)) + (a - i0)
        seg = src.samples(src_start, b - a)
        il, ir = pan_gains(item.pan)
        gain = np.array([il, ir], dtype=np.float32) * item.vol * tgain
        env = _fade_envelope(item, a - i0, b - a, i1 - i0, rate)
        if env is not None:
            seg = seg * env[:, None]
        out[a - start:b - start] += seg * gain


def _fade_envelope(item: Item, offset: int, n: int, length: int, rate: int) -> np.ndarray | None:
    fin = int(round(item.fadein[1] * rate))
    fout = int(round(item.fadeout[1] * rate))
    if fin <= 0 and fout <= 0:
        return None
    pos = np.arange(offset, offset + n, dtype=np.float32)
    env = np.ones(n, dtype=np.float32)
    if fin > 0:
        env = np.minimum(env, np.clip(pos / fin, 0.0, 1.0))
    if fout > 0:
        env = np.minimum(env, np.clip((length - pos) / fout, 0.0, 1.0))
    return env


def to_pcm24(block: np.ndarray) -> bytes:
    """float32 (n, ch) in -1..1 to packed little-endian 24-bit PCM."""
    x = np.clip(block, -1.0, 1.0)
    ints = np.rint(x * 8388607.0).astype("<i4")
    return ints.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()


def render_wav(mixer: Mixer, path: str, start: float = 0.0, end: float | None = None, progress=None) -> int:
    """Mix start..end (the project's length by default) into a 24-bit WAV;
    returns the number of frames written."""
    rate = mixer.rate
    if end is None:
        end = mixer.project.length()
    f0, f1 = int(round(start * rate)), int(round(end * rate))
    total = max(0, f1 - f0)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(3)
        wf.setframerate(rate)
        done = 0
        while done < total:
            n = min(RENDER_CHUNK, total - done)
            wf.writeframes(to_pcm24(mixer.mix(f0 + done, n)))
            done += n
            if progress and not progress(done / total):
                break
    return total


class Player:
    """Plays the mixer through GStreamer. All public methods are for the
    main thread; need-data runs on GStreamer's streaming thread."""

    def __init__(self, mixer: Mixer, sink: str = "pipewiresink", on_stop=None):
        self.mixer = mixer
        self.sink_name = sink
        self.on_stop = on_stop  # called on the main loop when playback ends by itself
        self.pipeline: Gst.Pipeline | None = None
        self.appsrc = None
        self.playing = False
        self.scrubbing = False
        self.position = 0.0  # the playhead when stopped, seconds
        self._start = 0.0
        self._frames = 0  # frames pushed since start
        self._lock = threading.Lock()
        self._scrub_frame = 0
        self._scrub_until = 0.0
        self._ended = False

    # -- pipeline ----------------------------------------------------------
    def _build(self) -> None:
        rate = self.mixer.rate
        pipe = Gst.Pipeline.new("play")
        src = Gst.ElementFactory.make("appsrc")
        conv = Gst.ElementFactory.make("audioconvert")
        res = Gst.ElementFactory.make("audioresample")
        sink = Gst.ElementFactory.make(self.sink_name) or Gst.ElementFactory.make("autoaudiosink")
        src.set_property("caps", Gst.Caps.from_string(
            f"audio/x-raw,format=F32LE,channels={CHANNELS},rate={rate},layout=interleaved"))
        src.set_property("format", Gst.Format.TIME)
        src.set_property("stream-type", 0)  # stream
        src.set_property("is-live", True)
        src.set_property("max-bytes", CHUNK * 4 * CHANNELS * 3)
        src.set_property("block", False)
        src.connect("need-data", self._need_data)
        if self.sink_name == "fakesink":
            sink.set_property("sync", True)
        for e in (src, conv, res, sink):
            pipe.add(e)
        src.link(conv)
        conv.link(res)
        res.link(sink)
        bus = pipe.get_bus()
        bus.add_signal_watch()
        bus.connect("message::eos", self._on_eos)
        bus.connect("message::error", self._on_error)
        self.pipeline, self.appsrc = pipe, src

    def _teardown(self) -> None:
        if self.pipeline is not None:
            self.pipeline.get_bus().remove_signal_watch()
            self.pipeline.set_state(Gst.State.NULL)
            self.pipeline = self.appsrc = None

    def _need_data(self, src, _length) -> None:
        rate = self.mixer.rate
        with self._lock:
            if self.scrubbing:
                if time.monotonic() < self._scrub_until:
                    block = self.mixer.mix(self._scrub_frame, CHUNK)
                    self._scrub_frame += CHUNK
                else:
                    block = np.zeros((CHUNK, CHANNELS), dtype=np.float32)
            else:
                frame = int(round(self._start * rate)) + self._frames
                if self._ended:
                    return
                end_frame = int(round(self.mixer.project.length() * rate))
                if frame >= end_frame + rate // 10:
                    self._ended = True
                    src.emit("end-of-stream")
                    return
                block = self.mixer.mix(frame, CHUNK)
            buf = Gst.Buffer.new_wrapped(np.ascontiguousarray(block, dtype=np.float32).tobytes())
            buf.pts = self._frames * Gst.SECOND // rate
            buf.duration = CHUNK * Gst.SECOND // rate
            self._frames += CHUNK
        src.emit("push-buffer", buf)

    def _on_eos(self, *_a) -> None:
        GLib.idle_add(self._ended_cb)

    def _on_error(self, _bus, msg) -> None:
        e, dbg = msg.parse_error()
        print("chopshop: audio error:", e.message, dbg or "")
        GLib.idle_add(self._ended_cb)

    def _ended_cb(self) -> bool:
        if self.playing and not self.scrubbing:
            self.stop(at=self.mixer.project.length())
        return False

    # -- transport ---------------------------------------------------------
    def play(self, at: float | None = None) -> None:
        self.stop()
        self._start = self.position if at is None else max(0.0, at)
        self._frames = 0
        self._ended = False
        self.scrubbing = False
        self._build()
        self.playing = True
        self.pipeline.set_state(Gst.State.PLAYING)

    def stop(self, at: float | None = None) -> None:
        if self.playing:
            pos = self.current()
            self._teardown()
            self.playing = False
            self.scrubbing = False
            self.position = pos
        if at is not None:
            self.position = max(0.0, at)

    def toggle(self) -> None:
        if self.playing:
            self.stop()
        else:
            self.play()

    def seek(self, t: float) -> None:
        """Move the playhead; keeps playing from there when playing."""
        if self.playing and not self.scrubbing:
            self.play(t)
        else:
            self.position = max(0.0, t)

    def current(self) -> float:
        """The playhead now, seconds."""
        if not self.playing:
            return self.position
        if self.scrubbing:
            return self.position
        ok, pos = self.pipeline.query_position(Gst.Format.TIME)
        if ok and pos >= 0:
            return self._start + pos / Gst.SECOND
        return self._start + self._frames / self.mixer.rate

    # -- scrubbing ---------------------------------------------------------
    def scrub(self, t: float) -> None:
        """Audition the audio around t: call on every pointer move."""
        t = max(0.0, t)
        with self._lock:
            self._scrub_frame = int(round(t * self.mixer.rate))
            self._scrub_until = time.monotonic() + SCRUB_HOLD
        self.position = t
        if not self.scrubbing:
            if self.playing:
                self._teardown()
            self._start, self._frames, self._ended = t, 0, False
            self.scrubbing = True
            self.playing = True
            self._build()
            self.pipeline.set_state(Gst.State.PLAYING)

    def end_scrub(self) -> None:
        if self.scrubbing:
            self._teardown()
            self.playing = self.scrubbing = False

    def close(self) -> None:
        self._teardown()
        self.playing = self.scrubbing = False
