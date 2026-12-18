"""The arrangement: tracks of items over source files, read from and written
back to a Reaper .RPP tree (see rpp.py).

Every Track and Item keeps the Chunk it came from. Known values live on the
dataclass and are written back into the chunk's lines on save; every other
line and nested chunk in it rides along untouched. A track or item created
in Chopshop gets a small, Reaper-compatible chunk of its own.

Times are seconds. Volumes are linear gains (1.0 = 0 dB). Pan is -1..1.
"""
from __future__ import annotations

import copy
import os
import uuid
from dataclasses import dataclass, field

from . import rpp
from .rpp import Chunk, Line

AUDIO_EXT = {".wav": "WAVE", ".mp3": "MP3", ".flac": "FLAC", ".ogg": "VORBIS", ".oga": "VORBIS",
             ".aif": "WAVE", ".aiff": "WAVE"}
MIN_ITEM_LENGTH = 0.01


def guid() -> str:
    return "{" + str(uuid.uuid4()).upper() + "}"


@dataclass
class Item:
    position: float = 0.0  # start on the timeline, seconds
    length: float = 1.0
    soffs: float = 0.0  # offset into the source, seconds
    vol: float = 1.0
    pan: float = 0.0
    fadein: tuple[int, float] = (1, 0.01)  # (shape, seconds)
    fadeout: tuple[int, float] = (1, 0.01)
    mute: bool = False
    name: str = ""
    file: str | None = None  # as written in the RPP (relative to the project, or absolute)
    source_type: str = "WAVE"
    chunk: Chunk = field(default_factory=lambda: Chunk("ITEM"), repr=False, compare=False)
    uid: str = field(default_factory=lambda: uuid.uuid4().hex, compare=False)

    @property
    def end(self) -> float:
        return self.position + self.length

    def source_offset_at(self, t: float) -> float:
        """Seconds into the source at timeline time t."""
        return self.soffs + (t - self.position)

    @classmethod
    def from_chunk(cls, c: Chunk) -> Item:
        it = cls(chunk=c)
        it.position = c.floats("POSITION", [0.0])[0]
        it.length = c.floats("LENGTH", [1.0])[0]
        it.soffs = c.floats("SOFFS", [0.0])[0]
        it.vol, it.pan = c.floats("VOLPAN", [1.0, 0.0])
        fi = c.floats("FADEIN", [1, 0.01])
        fo = c.floats("FADEOUT", [1, 0.01])
        it.fadein = (int(fi[0]), fi[1])
        it.fadeout = (int(fo[0]), fo[1])
        it.mute = bool(c.floats("MUTE", [0])[0])
        it.name = c.string("NAME", "")
        src = _find_source(c)
        if src is not None:
            toks = src.header_tokens()
            it.source_type = toks[1] if len(toks) > 1 else "WAVE"
            it.file = src.string("FILE", "") or None
        return it

    def sync_chunk(self) -> Chunk:
        c = self.chunk
        c.set("POSITION", [self.position])
        c.set("LENGTH", [self.length], after="POSITION")
        c.set("FADEIN", [self.fadein[0], self.fadein[1]], defaults=[1, 0.01], after="LENGTH")
        c.set("FADEOUT", [self.fadeout[0], self.fadeout[1]], defaults=[1, 0.01], after="FADEIN")
        c.set("MUTE", [int(self.mute)], defaults=[0], after="FADEOUT")
        c.set("NAME", [self.name], defaults=[""], after="MUTE")
        c.set("VOLPAN", [self.vol, self.pan], defaults=[1.0, 0.0], after="NAME")
        c.set("SOFFS", [self.soffs], defaults=[0.0], after="VOLPAN")
        if self.file is not None:
            src = _find_source(c)
            if src is None:
                src = Chunk(f"SOURCE {self.source_type}")
                c.children.append(src)
            src.set("FILE", [self.file])
        return c

    @classmethod
    def new(cls, file: str, position: float, length: float, name: str = "") -> Item:
        ext = os.path.splitext(file)[1].lower()
        it = cls(position=position, length=length, name=name or os.path.splitext(os.path.basename(file))[0],
                 file=file, source_type=AUDIO_EXT.get(ext, "WAVE"))
        c = it.chunk
        c.children = [Line("POSITION 0"), Line("LENGTH 1"), Line("LOOP 0"), Line("FADEIN 1 0.01 0 1 0 0 0"),
                      Line("FADEOUT 1 0.01 0 1 0 0 0"), Line("MUTE 0 0"), Line("IGUID " + guid()),
                      Line("NAME " + rpp.quote(it.name)), Line("VOLPAN 1 0 1 -1"), Line("SOFFS 0"),
                      Line("PLAYRATE 1 1 0 -1 0 0.0025"), Line("GUID " + guid()),
                      Chunk(f"SOURCE {it.source_type}", [Line("FILE " + rpp.quote(file))])]
        it.sync_chunk()
        return it


def _find_source(c: Chunk) -> Chunk | None:
    """The SOURCE chunk that names a file: directly in the item, or nested
    (a SECTION source wraps the real one)."""
    for s in c.chunks("SOURCE"):
        if s.get("FILE") is not None:
            return s
        inner = _find_source(s)
        if inner is not None:
            return inner
    return None


@dataclass
class Track:
    name: str = ""
    vol: float = 1.0
    pan: float = 0.0
    mute: bool = False
    solo: bool = False
    items: list[Item] = field(default_factory=list)
    chunk: Chunk = field(default_factory=lambda: Chunk("TRACK"), repr=False, compare=False)
    uid: str = field(default_factory=lambda: uuid.uuid4().hex, compare=False)

    @classmethod
    def from_chunk(cls, c: Chunk) -> Track:
        t = cls(chunk=c)
        t.name = c.string("NAME", "")
        t.vol, t.pan = c.floats("VOLPAN", [1.0, 0.0])
        ms = c.floats("MUTESOLO", [0, 0])
        t.mute, t.solo = bool(ms[0]), bool(ms[1])
        t.items = [Item.from_chunk(ic) for ic in c.chunks("ITEM")]
        return t

    def sync_chunk(self) -> Chunk:
        c = self.chunk
        c.set("NAME", [self.name], defaults=[""])
        c.set("VOLPAN", [self.vol, self.pan], defaults=[1.0, 0.0], after="NAME")
        c.set("MUTESOLO", [int(self.mute), int(self.solo)], defaults=[0, 0], after="VOLPAN")
        _replace_chunks(c, "ITEM", [it.sync_chunk() for it in self.items])
        return c

    @classmethod
    def new(cls, name: str) -> Track:
        t = cls(name=name)
        t.chunk.children = [Line("NAME " + rpp.quote(name)), Line("TRACKID " + guid()), Line("VOLPAN 1 0 -1 -1 1"),
                            Line("MUTESOLO 0 0 0")]
        t.sync_chunk()
        return t

    def sorted_items(self) -> list[Item]:
        return sorted(self.items, key=lambda i: i.position)


def _replace_chunks(parent: Chunk, name: str, new: list[Chunk]) -> None:
    """Replace parent's `name` chunks with `new`, in order, where the first
    one stood (or at the end); other children keep their places."""
    first = next((i for i, c in enumerate(parent.children) if isinstance(c, Chunk) and c.name == name), None)
    keep = [c for c in parent.children if not (isinstance(c, Chunk) and c.name == name)]
    if first is None:
        parent.children = keep + list(new)
        return
    # index in `keep` where the first removed chunk used to be
    at = sum(1 for c in parent.children[:first] if not (isinstance(c, Chunk) and c.name == name))
    parent.children = keep[:at] + list(new) + keep[at:]


@dataclass
class Project:
    bpm: float = 120.0
    ts_num: int = 4
    ts_den: int = 4
    tracks: list[Track] = field(default_factory=list)
    root: Chunk = field(default_factory=lambda: Chunk('REAPER_PROJECT 0.1 "7.0" 0'), repr=False, compare=False)
    path: str | None = None
    newline: str = "\n"

    # -- files -------------------------------------------------------------
    @classmethod
    def load(cls, path: str) -> Project:
        with open(path, encoding="utf-8", errors="surrogateescape", newline="") as fh:
            text = fh.read()
        p = cls.from_text(text)
        p.path = os.path.abspath(path)
        p.newline = "\r\n" if "\r\n" in text else "\n"
        return p

    @classmethod
    def from_text(cls, text: str) -> Project:
        root = rpp.parse(text)
        p = cls(root=root)
        tempo = root.floats("TEMPO", [120.0, 4, 4])
        p.bpm, p.ts_num, p.ts_den = tempo[0], int(tempo[1]), int(tempo[2])
        p.tracks = [Track.from_chunk(c) for c in root.chunks("TRACK")]
        return p

    @classmethod
    def new(cls) -> Project:
        p = cls()
        p.root.children = [Line("TEMPO 120 4 4")]
        return p

    def to_text(self) -> str:
        self.root.set("TEMPO", [self.bpm, self.ts_num, self.ts_den])
        _replace_chunks(self.root, "TRACK", [t.sync_chunk() for t in self.tracks])
        return rpp.dump(self.root)

    def save(self, path: str | None = None) -> None:
        path = path or self.path
        if not path:
            raise ValueError("no path")
        text = self.to_text()
        if os.path.abspath(path) != self.path:
            # moving the project: make relative file paths follow it
            old_dir = self.dir
            self.path = os.path.abspath(path)
            for t in self.tracks:
                for it in t.items:
                    if it.file and not os.path.isabs(it.file):
                        it.file = self.relpath(os.path.join(old_dir, it.file))
            text = self.to_text()
        with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
            fh.write(text.replace("\n", self.newline))
        self.path = os.path.abspath(path)

    @property
    def dir(self) -> str:
        return os.path.dirname(self.path) if self.path else os.getcwd()

    @property
    def title(self) -> str:
        return os.path.splitext(os.path.basename(self.path))[0] if self.path else "Untitled"

    def resolve(self, file: str | None) -> str | None:
        if not file:
            return None
        return file if os.path.isabs(file) else os.path.normpath(os.path.join(self.dir, file))

    def relpath(self, abspath: str) -> str:
        """How to write a file into this project: relative when it lives
        under the project folder, absolute otherwise."""
        abspath = os.path.abspath(abspath)
        base = os.path.abspath(self.dir)
        if self.path and (abspath == base or abspath.startswith(base + os.sep)):
            return os.path.relpath(abspath, base)
        return abspath

    # -- tempo -------------------------------------------------------------
    @property
    def beat(self) -> float:
        """Seconds per beat (a quarter note scaled by the signature's denominator)."""
        return 60.0 / self.bpm * (4.0 / self.ts_den)

    @property
    def bar(self) -> float:
        return self.beat * self.ts_num

    def length(self) -> float:
        return max((it.end for t in self.tracks for it in t.items), default=0.0)

    # -- lookups -----------------------------------------------------------
    def find_item(self, uid: str) -> tuple[Track, Item] | None:
        for t in self.tracks:
            for it in t.items:
                if it.uid == uid:
                    return t, it
        return None

    def track_of(self, item: Item) -> Track | None:
        for t in self.tracks:
            if item in t.items:
                return t
        return None

    # -- edits (each returns nothing; callers snapshot for undo first) ------
    def add_track(self, name: str | None = None) -> Track:
        t = Track.new(name or f"Track {len(self.tracks) + 1}")
        self.tracks.append(t)
        return t

    def remove_track(self, track: Track) -> None:
        self.tracks.remove(track)

    def add_item(self, track: Track, abspath: str, position: float, length: float) -> Item:
        it = Item.new(self.relpath(abspath), position, length)
        track.items.append(it)
        return it

    def delete_item(self, item: Item) -> None:
        t = self.track_of(item)
        if t:
            t.items.remove(item)

    def move_item(self, item: Item, position: float, track: Track | None = None) -> None:
        item.position = max(0.0, position)
        if track is not None:
            cur = self.track_of(item)
            if cur is not track:
                cur.items.remove(item)
                track.items.append(item)

    def trim_start(self, item: Item, new_start: float, min_length: float = MIN_ITEM_LENGTH) -> None:
        new_start = max(0.0, min(new_start, item.end - min_length))
        delta = new_start - item.position
        if item.soffs + delta < 0:  # can't reach before the source's start
            delta = -item.soffs
            new_start = item.position + delta
        item.soffs += delta
        item.position = new_start
        item.length -= delta

    def trim_end(self, item: Item, new_end: float, min_length: float = MIN_ITEM_LENGTH) -> None:
        item.length = max(min_length, new_end - item.position)

    def split_item(self, item: Item, t: float) -> Item | None:
        """Cut `item` at timeline time t; returns the new right-hand item."""
        if not (item.position + MIN_ITEM_LENGTH < t < item.end - MIN_ITEM_LENGTH):
            return None
        track = self.track_of(item)
        right = Item.from_chunk(copy.deepcopy(item.chunk))
        right.uid = uuid.uuid4().hex
        for key in ("GUID", "IGUID"):
            if right.chunk.get(key) is not None:
                right.chunk.set(key, [guid()])
        right.position = t
        right.length = item.end - t
        right.soffs = item.source_offset_at(t)
        right.fadein = (right.fadein[0], 0.0)
        item.length = t - item.position
        item.fadeout = (item.fadeout[0], 0.0)
        track.items.insert(track.items.index(item) + 1, right)
        return right

    def snapshot(self) -> Project:
        return copy.deepcopy(self)

    def restore(self, snap: Project) -> None:
        """Take over snap's state (keeps this object identity for the UI)."""
        self.bpm, self.ts_num, self.ts_den = snap.bpm, snap.ts_num, snap.ts_den
        self.tracks = snap.tracks
        self.root = snap.root


class History:
    """Undo/redo as whole-project snapshots (projects are small)."""

    def __init__(self, project: Project, limit: int = 200):
        self.project = project
        self.undo_stack: list[Project] = []
        self.redo_stack: list[Project] = []
        self.limit = limit

    def push(self) -> None:
        """Call before changing the project."""
        self.undo_stack.append(self.project.snapshot())
        del self.undo_stack[:-self.limit]
        self.redo_stack.clear()

    def undo(self) -> bool:
        if not self.undo_stack:
            return False
        self.redo_stack.append(self.project.snapshot())
        self.project.restore(self.undo_stack.pop())
        return True

    def redo(self) -> bool:
        if not self.redo_stack:
            return False
        self.undo_stack.append(self.project.snapshot())
        self.project.restore(self.redo_stack.pop())
        return True

    @property
    def can_undo(self) -> bool:
        return bool(self.undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self.redo_stack)

    def clear(self) -> None:
        self.undo_stack.clear()
        self.redo_stack.clear()
