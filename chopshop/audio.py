"""Audio sources: decoded samples and waveform peaks.

A Source is one audio file. Its samples are decoded once by GStreamer (any
format decodebin reads: WAV, MP3, FLAC, OGG, ...) into a float32 stereo file
in ~/.cache/chopshop/audio/, memory-mapped from then on, so the mixer reads
any slice of any file at random without touching a decoder.

Peaks (min/max per 256 frames, int8) are computed once with numpy and kept
beside the file as `<file>.chopshop-peaks` (or in the cache when that folder
is read-only). pixel_peaks() reduces them to one min/max per screen pixel at
any zoom; when zoomed in past one bin per pixel it reduces the raw samples.

The Library decodes in a background thread and tells the UI when a source is
ready. Nothing here imports GTK.
"""
from __future__ import annotations

import hashlib
import os
import struct
import threading

import numpy as np

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstPbutils", "1.0")
from gi.repository import Gst, GstPbutils  # noqa: E402

Gst.init(None)

CACHE_DIR = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "chopshop")
PEAK_BIN = 256
PEAKS_SUFFIX = ".chopshop-peaks"
PEAKS_MAGIC = b"CHOPPK01"
PEAKS_HEADER = struct.Struct("<8sIIQQQ")  # magic, rate, bin, frames, src size, src mtime_ns
CHANNELS = 2
DEFAULT_RATE = 44100


def probe_rate(path: str, default: int = DEFAULT_RATE) -> int:
    """The file's sample rate (used to pick the project rate)."""
    try:
        disc = GstPbutils.Discoverer.new(5 * Gst.SECOND)
        info = disc.discover_uri(Gst.filename_to_uri(os.path.abspath(path)))
        for s in info.get_audio_streams():
            r = s.get_sample_rate()
            if r:
                return int(r)
    except Exception:
        pass
    return default


def _file_sig(path: str) -> tuple[int, int]:
    st = os.stat(path)
    return st.st_size, st.st_mtime_ns


def cache_path(path: str, rate: int) -> str:
    size, mtime = _file_sig(path)
    key = hashlib.sha1(f"{os.path.abspath(path)}|{size}|{mtime}|{rate}".encode()).hexdigest()
    return os.path.join(CACHE_DIR, "audio", f"{key}.f32")


def decode_file(path: str, rate: int, out_path: str) -> int:
    """Decode `path` to interleaved float32 stereo at `rate` in out_path;
    returns the number of frames. Raises RuntimeError on a decode error."""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp = out_path + ".part"
    pipe = Gst.Pipeline.new("decode")
    src = Gst.ElementFactory.make("filesrc")
    dec = Gst.ElementFactory.make("decodebin")
    conv = Gst.ElementFactory.make("audioconvert")
    res = Gst.ElementFactory.make("audioresample")
    caps = Gst.ElementFactory.make("capsfilter")
    sink = Gst.ElementFactory.make("filesink")
    if not all((src, dec, conv, res, caps, sink)):
        raise RuntimeError("GStreamer is missing a base element (filesrc/decodebin/audioconvert/filesink)")
    src.set_property("location", path)
    caps.set_property("caps", Gst.Caps.from_string(
        f"audio/x-raw,format=F32LE,channels={CHANNELS},rate={rate},layout=interleaved"))
    sink.set_property("location", tmp)
    for e in (src, dec, conv, res, caps, sink):
        pipe.add(e)
    src.link(dec)
    conv.link(res)
    res.link(caps)
    caps.link(sink)
    linked = []

    def on_pad(_dec, pad):
        if linked:
            return
        s = pad.get_current_caps() or pad.query_caps(None)
        if s.get_size() and s.get_structure(0).get_name().startswith("audio/"):
            if pad.link(conv.get_static_pad("sink")) == Gst.PadLinkReturn.OK:
                linked.append(pad)

    dec.connect("pad-added", on_pad)
    pipe.set_state(Gst.State.PLAYING)
    bus = pipe.get_bus()
    msg = bus.timed_pop_filtered(Gst.CLOCK_TIME_NONE, Gst.MessageType.EOS | Gst.MessageType.ERROR)
    err = None
    if msg and msg.type == Gst.MessageType.ERROR:
        e, dbg = msg.parse_error()
        err = f"{e.message} ({dbg or ''})".strip()
    pipe.set_state(Gst.State.NULL)
    if err or not linked:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise RuntimeError(err or "no audio stream")
    os.replace(tmp, out_path)
    return os.path.getsize(out_path) // (4 * CHANNELS)


def peaks_path(path: str) -> str:
    """Where this file's peaks go: beside it, or in the cache when its
    folder can't be written."""
    side = path + PEAKS_SUFFIX
    d = os.path.dirname(os.path.abspath(path))
    if os.access(d, os.W_OK) or os.path.exists(side):
        return side
    key = hashlib.sha1(os.path.abspath(path).encode()).hexdigest()
    return os.path.join(CACHE_DIR, "peaks", key + PEAKS_SUFFIX)


def compute_peaks(data: np.ndarray, bin_size: int = PEAK_BIN) -> np.ndarray:
    """int8 (nbins, channels, 2) of [min, max] per bin of `data` (frames, channels)."""
    frames, ch = data.shape
    nbins = (frames + bin_size - 1) // bin_size
    pad = nbins * bin_size - frames
    if pad:
        data = np.concatenate([data, np.zeros((pad, ch), dtype=data.dtype)])
    blocks = data.reshape(nbins, bin_size, ch)
    out = np.empty((nbins, ch, 2), dtype=np.int8)
    out[:, :, 0] = np.clip(np.rint(blocks.min(axis=1) * 127), -127, 127)
    out[:, :, 1] = np.clip(np.rint(blocks.max(axis=1) * 127), -127, 127)
    return out


def load_peaks(ppath: str, src_path: str, rate: int, frames: int) -> np.ndarray | None:
    try:
        with open(ppath, "rb") as fh:
            head = fh.read(PEAKS_HEADER.size)
            magic, prate, pbin, pframes, size, mtime = PEAKS_HEADER.unpack(head)
            if magic != PEAKS_MAGIC or prate != rate or pbin != PEAK_BIN or pframes != frames:
                return None
            if (size, mtime) != _file_sig(src_path):
                return None
            nbins = (frames + PEAK_BIN - 1) // PEAK_BIN
            arr = np.frombuffer(fh.read(nbins * CHANNELS * 2), dtype=np.int8)
            if arr.size != nbins * CHANNELS * 2:
                return None
            return arr.reshape(nbins, CHANNELS, 2).copy()
    except (OSError, struct.error):
        return None


def save_peaks(ppath: str, src_path: str, rate: int, frames: int, peaks: np.ndarray) -> None:
    os.makedirs(os.path.dirname(ppath) or ".", exist_ok=True)
    size, mtime = _file_sig(src_path)
    tmp = ppath + ".part"
    with open(tmp, "wb") as fh:
        fh.write(PEAKS_HEADER.pack(PEAKS_MAGIC, rate, PEAK_BIN, frames, size, mtime))
        fh.write(np.ascontiguousarray(peaks, dtype=np.int8).tobytes())
    os.replace(tmp, ppath)


def _reduce(arr: np.ndarray, edges: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per-segment min and max of arr (n, ch) over consecutive index ranges
    edges[i]..edges[i+1]; a segment outside arr is 0, an empty one takes
    the sample at its start."""
    n = arr.shape[0]
    npx = len(edges) - 1
    lo = np.zeros((npx, arr.shape[1]), dtype=np.float32)
    hi = np.zeros((npx, arr.shape[1]), dtype=np.float32)
    if n == 0 or npx == 0:
        return lo, hi
    starts = edges[:-1]
    valid = (starts < n) & (edges[1:] >= 0) & (edges[1:] >= starts)
    if not valid.any():
        return lo, hi
    first, last = np.argmax(valid), npx - np.argmax(valid[::-1])  # valid span [first, last)
    end = min(int(edges[last]), n)
    idx = np.clip(starts[first:last], 0, end - 1).astype(np.intp)
    sub = arr[:end]
    mins = np.minimum.reduceat(sub, idx, axis=0)
    maxs = np.maximum.reduceat(sub, idx, axis=0)
    lo[first:last] = mins
    hi[first:last] = maxs
    return lo, hi


class Source:
    """One audio file at the project's sample rate."""

    def __init__(self, path: str, rate: int):
        self.path = os.path.abspath(path)
        self.rate = rate
        self.frames = 0
        self.data: np.ndarray | None = None  # memmap (frames, 2) float32
        self.peaks: np.ndarray | None = None  # int8 (nbins, 2, 2)
        self.ready = False
        self.error: str | None = None

    @property
    def duration(self) -> float:
        return self.frames / self.rate

    def load(self) -> None:
        """Decode (or open the cache) and compute/load peaks. Blocking."""
        try:
            cpath = cache_path(self.path, self.rate)
            if not os.path.exists(cpath):
                decode_file(self.path, self.rate, cpath)
            size = os.path.getsize(cpath)
            self.frames = size // (4 * CHANNELS)
            self.data = (np.memmap(cpath, dtype=np.float32, mode="r", shape=(self.frames, CHANNELS))
                         if self.frames else np.zeros((0, CHANNELS), dtype=np.float32))
            ppath = peaks_path(self.path)
            self.peaks = load_peaks(ppath, self.path, self.rate, self.frames)
            if self.peaks is None:
                self.peaks = compute_peaks(self.data)
                try:
                    save_peaks(ppath, self.path, self.rate, self.frames, self.peaks)
                except OSError:
                    pass
            self.ready = True
        except Exception as e:  # a bad file must not take the app down
            self.error = str(e)
            self.ready = True

    def samples(self, start: int, n: int) -> np.ndarray:
        """(n, 2) float32 from frame `start`, zero outside the file."""
        out = np.zeros((n, CHANNELS), dtype=np.float32)
        if self.data is None or n <= 0:
            return out
        a, b = max(start, 0), min(start + n, self.frames)
        if b > a:
            out[a - start:b - start] = self.data[a:b]
        return out

    def pixel_peaks(self, first_frame: float, frames_per_px: float, npx: int) -> tuple[np.ndarray, np.ndarray]:
        """(lo, hi) float32 (npx, 2) in -1..1: the waveform's extent in each
        of npx pixel columns starting at first_frame."""
        if self.peaks is None or self.data is None or npx <= 0:
            z = np.zeros((max(npx, 0), CHANNELS), dtype=np.float32)
            return z, z
        edges = first_frame + np.arange(npx + 1, dtype=np.float64) * frames_per_px
        if frames_per_px >= PEAK_BIN:
            # one min/max per bin; a column covers the bins from the one its
            # start falls in up to and including the one its end falls in
            bins = np.floor(edges / PEAK_BIN).astype(np.int64)
            mins, maxs = self.peaks[:, :, 0], self.peaks[:, :, 1]
            lo, _ = _reduce(mins, bins)
            _, hi = _reduce(maxs, bins)
            nb = mins.shape[0]
            ends = bins[1:]
            ok = (ends >= 0) & (ends < nb) & (bins[:-1] < nb)
            if ok.any():
                e = ends[ok]
                lo[ok] = np.minimum(lo[ok], mins[e])
                hi[ok] = np.maximum(hi[ok], maxs[e])
            return lo / 127.0, hi / 127.0
        idx = np.floor(edges).astype(np.int64)
        lo_i, hi_i = max(int(idx[0]), 0), min(int(idx[-1]) + 1, self.frames)
        if hi_i <= lo_i:
            z = np.zeros((npx, CHANNELS), dtype=np.float32)
            return z, z
        window = np.asarray(self.data[lo_i:hi_i], dtype=np.float32)
        return _reduce(window, idx - lo_i)


class Library:
    """Sources by path, decoded in the background."""

    def __init__(self, rate: int = DEFAULT_RATE, on_ready=None):
        self.rate = rate
        self.on_ready = on_ready  # called from the worker thread with the Source
        self._sources: dict[str, Source] = {}
        self._lock = threading.Lock()
        self._queue: list[Source] = []
        self._worker: threading.Thread | None = None

    def set_rate(self, rate: int) -> None:
        if rate != self.rate:
            self.rate = rate
            with self._lock:
                self._sources.clear()

    def get(self, path: str | None) -> Source | None:
        if not path:
            return None
        key = os.path.abspath(path)
        with self._lock:
            src = self._sources.get(key)
            if src is None:
                src = Source(key, self.rate)
                self._sources[key] = src
                self._queue.append(src)
                if self._worker is None or not self._worker.is_alive():
                    self._worker = threading.Thread(target=self._run, name="chopshop-decode", daemon=True)
                    self._worker.start()
            return src

    def load_sync(self, path: str) -> Source:
        key = os.path.abspath(path)
        with self._lock:
            src = self._sources.get(key)
            if src is None:
                src = Source(key, self.rate)
                self._sources[key] = src
        if not src.ready:
            src.load()
        return src

    def wait(self, timeout: float | None = None) -> None:
        w = self._worker
        if w is not None:
            w.join(timeout)

    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    return
                src = self._queue.pop(0)
            if not src.ready:
                src.load()
            if self.on_ready:
                self.on_ready(src)
