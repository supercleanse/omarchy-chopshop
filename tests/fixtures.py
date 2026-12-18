"""Synthetic audio for the tests, the screenshots and --fake-data: nothing here reads a real file."""
from __future__ import annotations

import os
import wave

RATE = 44100


def write_sine(path: str, freq: float, seconds: float, amp: float = 0.5, rate: int = RATE,
               pan: float = 0.0, burst: float | None = None) -> None:
    """A 16-bit stereo WAV of a sine; `pan` leans it (-1 left .. 1 right);
    `burst` (seconds) gates it on/off so the waveform has visible shape."""
    import numpy as np
    n = int(seconds * rate)
    t = np.arange(n, dtype=np.float64) / rate
    env = np.ones(n)
    if burst:
        env = np.maximum(0.0, 1.0 - ((t % burst) / burst) * 1.6)
    v = amp * env * np.sin(2 * np.pi * freq * t)
    lg, rg = min(1.0, 1 - pan), min(1.0, 1 + pan)
    frames = np.stack([v * lg, v * rg], axis=1)
    pcm = np.rint(frames * 32767).astype("<i2")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm.tobytes())


def read_wav(path: str):
    """(rate, sampwidth, frames as a float32 numpy array (n, ch))."""
    import numpy as np
    with wave.open(path, "rb") as wf:
        ch, sw, rate, n = wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.getnframes()
        raw = wf.readframes(n)
    if sw == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        ints = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16))
        ints = np.where(ints >= 1 << 23, ints - (1 << 24), ints)
        data = ints.astype(np.float32) / 8388608.0
    elif sw == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"sample width {sw}")
    return rate, sw, data.reshape(-1, ch)


FAKE_RPP = '''<REAPER_PROJECT 0.1 "7.0" 0
  TEMPO 124 4 4
  <TRACK
    NAME "Vocals"
    <ITEM
      POSITION 1.935
      LENGTH 7.74
      NAME "Vocals"
      FADEIN 1 0.2 0 1 0 0 0
      <SOURCE WAVE
        FILE "1-vocals.wav"
      >
    >
  >
  <TRACK
    NAME "Drums"
    VOLPAN 0.9 0 -1 -1 1
    <ITEM
      POSITION 0
      LENGTH 11.6
      NAME "Drums"
      <SOURCE WAVE
        FILE "2-drums.wav"
      >
    >
  >
  <TRACK
    NAME "Bass"
    VOLPAN 1 -0.3 -1 -1 1
    <ITEM
      POSITION 3.87
      LENGTH 3.87
      SOFFS 1
      NAME "Bass"
      <SOURCE WAVE
        FILE "3-bass.wav"
      >
    >
    <ITEM
      POSITION 8.7
      LENGTH 2.9
      NAME "Bass 2"
      <SOURCE WAVE
        FILE "3-bass.wav"
      >
    >
  >
  <TRACK
    NAME "Music"
    MUTESOLO 1 0 0
    <ITEM
      POSITION 0
      LENGTH 12
      NAME "Music"
      <SOURCE WAVE
        FILE "4-music.wav"
      >
    >
  >
>
'''


def make_fake_session(folder: str) -> str:
    """A small 4-stem session at 124 BPM for the mixer tests; returns the .RPP path."""
    write_sine(os.path.join(folder, "1-vocals.wav"), 330, 8.0, 0.4, burst=0.9)
    write_sine(os.path.join(folder, "2-drums.wav"), 80, 12.0, 0.6, burst=60 / 124)
    write_sine(os.path.join(folder, "3-bass.wav"), 55, 6.0, 0.5, burst=60 / 124 * 2)
    write_sine(os.path.join(folder, "4-music.wav"), 440, 12.0, 0.3, pan=0.4, burst=60 / 124 * 4)
    path = os.path.join(folder, "fake-take1.RPP")
    with open(path, "w") as fh:
        fh.write(FAKE_RPP)
    return path


# -- the demo song: synthetic drums, bass, pad, a vocal-ish line and risers ----

DEMO_BPM = 120
DEMO_BARS = 48
DEMO_RPP = '''<REAPER_PROJECT 0.1 "7.0" 0
  TEMPO 120 4 4
  <NOTES 0 2
    |Demo song: every stem is synthesized by tests/fixtures.py.
  >
  <TRACK
    NAME "Vocal"
    <ITEM
      POSITION 16
      LENGTH 64
      NAME "Vocal"
      FADEIN 1 0.5 0 1 0 0 0
      FADEOUT 1 1 0 1 0 0 0
      <SOURCE WAVE
        FILE "vocal.wav"
      >
    >
  >
  <TRACK
    NAME "Drums"
    VOLPAN 0.9 0 -1 -1 1
    <ITEM
      POSITION 0
      LENGTH 96
      NAME "Drums"
      <SOURCE WAVE
        FILE "drums.wav"
      >
    >
  >
  <TRACK
    NAME "Bass"
    VOLPAN 1 -0.1 -1 -1 1
    <ITEM
      POSITION 0
      LENGTH 48
      NAME "Bass"
      <SOURCE WAVE
        FILE "bass.wav"
      >
    >
    <ITEM
      POSITION 48
      LENGTH 48
      SOFFS 48
      NAME "Bass 2"
      <SOURCE WAVE
        FILE "bass.wav"
      >
    >
  >
  <TRACK
    NAME "Pad"
    VOLPAN 0.8 0.15 -1 -1 1
    <ITEM
      POSITION 0
      LENGTH 96
      NAME "Pad"
      FADEIN 1 2 0 1 0 0 0
      FADEOUT 1 4 0 1 0 0 0
      <SOURCE WAVE
        FILE "pad.wav"
      >
    >
  >
  <TRACK
    NAME "FX"
    VOLPAN 0.7 0 -1 -1 1
    <ITEM
      POSITION 24
      LENGTH 8
      NAME "Riser"
      <SOURCE WAVE
        FILE "riser.wav"
      >
    >
    <ITEM
      POSITION 56
      LENGTH 8
      NAME "Riser"
      <SOURCE WAVE
        FILE "riser.wav"
      >
    >
  >
>
'''
DEMO_ANNOTATIONS = '''# Annotations on demo-song.RPP

- [ ] Master at -14 LUFS
- [ ] [Bass]: Tighten the timing against the kick
- [x] [Drums] 00:00:30.000: Add a fill before the chorus
- [ ] 00:00:32.000-00:00:48.000: Chorus: lift the pad and open the filter
- [ ] [Vocal] 00:00:40.000: Double this phrase an octave up
- [ ] 00:01:04.000: Breakdown starts here
'''

# A minor progression, one chord per two bars: roots (Hz) and triads
_PROG = [("A", 55.0, (220.0, 261.63, 329.63)), ("F", 43.65, (174.61, 220.0, 261.63)),
         ("C", 65.41, (261.63, 329.63, 392.0)), ("G", 49.0, (196.0, 246.94, 293.66))]


def _write(path, left, right, rate):
    import numpy as np
    pcm = np.rint(np.clip(np.stack([left, right], axis=1), -1, 1) * 32767).astype("<i2")
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm.tobytes())


def _env(n, attack, decay, rate):
    import numpy as np
    a, d = int(attack * rate), int(decay * rate)
    e = np.zeros(n)
    a = min(a, n)
    e[:a] = np.linspace(0, 1, a, endpoint=False) if a else 1
    rest = n - a
    if rest > 0:
        e[a:] = np.exp(-np.arange(rest) / max(d, 1) * 5)
    return e


def make_demo_session(folder: str, annotations: bool = True, rate: int = RATE) -> str:
    """A 48-bar song at 120 BPM, synthesized with numpy: drums (kick, snare,
    hats), a sawtooth bass, a soft pad, a vocal-ish line with vibrato and two
    noise risers; five tracks, seven items. Returns the .RPP path."""
    import numpy as np
    os.makedirs(folder, exist_ok=True)
    rng = np.random.default_rng(7)
    beat = 60.0 / DEMO_BPM
    bar = beat * 4
    total = DEMO_BARS * bar
    n = int(total * rate)
    t = np.arange(n) / rate

    # drums: kick on 1 and 3, snare on 2 and 4, hats on 8ths, a crash at the chorus
    kick = np.zeros(n)
    kl = int(0.3 * rate)
    kt = np.arange(kl) / rate
    kick_hit = np.sin(2 * np.pi * (55 * kt + 80 * (1 - np.exp(-kt * 30)) / 30)) * np.exp(-kt * 12)
    snare = np.zeros(n)
    sl = int(0.18 * rate)
    st = np.arange(sl) / rate
    snare_hit = (rng.standard_normal(sl) * 0.6 + np.sin(2 * np.pi * 190 * st)) * np.exp(-st * 22)
    hat = np.zeros(n)
    hl = int(0.05 * rate)
    hat_hit = rng.standard_normal(hl) * np.exp(-np.arange(hl) / rate * 90)
    for b in range(DEMO_BARS):
        for q in range(4):
            i = int((b * bar + q * beat) * rate)
            if q in (0, 2):
                kick[i:i + kl] += kick_hit[:max(0, min(kl, n - i))]
            else:
                snare[i:i + sl] += snare_hit[:max(0, min(sl, n - i))]
            for h in (0, 0.5):
                j = int((b * bar + (q + h) * beat) * rate)
                hat[j:j + hl] += hat_hit[:max(0, min(hl, n - j))] * (0.35 if h else 0.5)
    drums = 0.9 * kick + 0.5 * snare + 0.25 * hat
    _write(os.path.join(folder, "drums.wav"), drums, drums, rate)

    # bass: 8th notes on the chord root, octave bounce, sawtooth with a short decay
    bass = np.zeros(n)
    el = int(beat / 2 * rate)
    env = _env(el, 0.005, 0.18, rate)
    for b in range(DEMO_BARS):
        root = _PROG[(b // 2) % 4][1]
        for e8 in range(8):
            f = root * (2 if e8 % 4 == 3 else 1)
            i = int((b * bar + e8 * beat / 2) * rate)
            tt = np.arange(el) / rate
            saw = sum(np.sin(2 * np.pi * f * k * tt) / k for k in range(1, 7))
            bass[i:i + el] += (saw * env)[:max(0, min(el, n - i))] * 0.35
    _write(os.path.join(folder, "bass.wav"), bass, bass, rate)

    # pad: detuned triads, slow attack per chord, slightly wider on the right
    padl, padr = np.zeros(n), np.zeros(n)
    cl = int(2 * bar * rate)
    cenv = _env(cl, 0.8, 3.0, rate)
    for c in range(DEMO_BARS // 2):
        _name, _root, triad = _PROG[c % 4]
        i = c * cl
        tt = np.arange(cl) / rate
        chord = sum(np.sin(2 * np.pi * f * tt) + 0.5 * np.sin(2 * np.pi * f * 1.004 * tt) for f in triad) / 4.5
        padl[i:i + cl] += (chord * cenv)[:max(0, min(cl, n - i))] * 0.35
        padr[i:i + cl] += (np.roll(chord, 300) * cenv)[:max(0, min(cl, n - i))] * 0.35
    _write(os.path.join(folder, "pad.wav"), padl, padr, rate)

    # vocal-ish: a melody of vowel-like tones (harmonics + vibrato), two bars on, two off
    vn = int(32 * bar * rate)
    vocal = np.zeros(vn)
    melody = [440.0, 523.25, 493.88, 440.0, 392.0, 440.0, 523.25, 587.33]
    nl = int(beat * rate)
    venv = _env(nl, 0.05, 0.6, rate)
    for b in range(32):
        if (b // 2) % 2:
            continue
        for q in range(4):
            f = melody[(b * 4 + q) % len(melody)]
            i = int((b * bar + q * beat) * rate)
            tt = np.arange(nl) / rate
            vib = 1 + 0.006 * np.sin(2 * np.pi * 5.5 * tt)
            tone = (np.sin(2 * np.pi * f * vib * tt) + 0.45 * np.sin(2 * np.pi * 2 * f * vib * tt)
                    + 0.25 * np.sin(2 * np.pi * 3 * f * vib * tt) + 0.12 * np.sin(2 * np.pi * 4 * f * tt))
            vocal[i:i + nl] += (tone * venv)[:max(0, min(nl, vn - i))] * 0.3
    _write(os.path.join(folder, "vocal.wav"), vocal, vocal, rate)

    # riser: filtered noise swelling over 8 seconds
    rn = int(8 * rate)
    rt = np.arange(rn) / rate
    noise = rng.standard_normal(rn)
    sweep = np.sin(2 * np.pi * (200 + 1200 * (rt / 8) ** 2) * rt) * 0.3
    riser = (noise * 0.25 + sweep) * (rt / 8) ** 2
    _write(os.path.join(folder, "riser.wav"), riser, riser * 0.8, rate)

    path = os.path.join(folder, "demo-song.RPP")
    with open(path, "w") as fh:
        fh.write(DEMO_RPP)
    if annotations:
        with open(path + ".annotations.md", "w") as fh:
            fh.write(DEMO_ANNOTATIONS)
    return path
