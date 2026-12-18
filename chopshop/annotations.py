"""Annotations on a project, kept in a Markdown checklist beside it:

    song.RPP  ->  song.RPP.annotations.md

One annotation per line, so a person or an AI can read the list, act on it, and
tick items off (the same convention as Seerstone's median annotations):

    - [ ] 00:01:23.456: text                         a point in the song
    - [ ] 00:01:23.456-00:01:40.000: text            a range of the song
    - [ ] [Drums] 00:01:23.456: text                 a point on one track
    - [ ] [Drums] 00:01:23.456-00:01:40.000: text    a range on one track
    - [ ] [Drums]: text                              a whole track
    - [ ] text                                       the whole project

Times are HH:MM:SS.mmm on the project timeline; `[x]` marks an annotation done;
`[Drums]` is the track's NAME in the .RPP. The sidecar is canonical. Song
annotations (the first two forms) are also mirrored into the .RPP as Reaper
markers/regions named `[ ] text` / `[x] text`, so they show in Reaper; those
are the only MARKER lines Chopshop rewrites. Other markers are kept verbatim
and shown read-only.

AnnotationStore owns the list, writes the sidecar atomically on every change, and
watches it so an edit from outside (an AI ticking items) reloads live.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib  # noqa: E402

from . import rpp  # noqa: E402
from .rpp import Chunk, Line  # noqa: E402

ANNOTATIONS_SUFFIX = ".annotations.md"
LEGACY_SUFFIX = ".notes.md"  # v0.2 name; renamed on open
OWNED_PREFIXES = ("[ ] ", "[x] ", "[X] ")

FORMAT_COMMENT = (
    "<!-- Chopshop annotations. One annotation per line. \"- [ ] TIME: text\" for a point in the song, "
    "\"- [ ] TIME-TIME: text\" for a range, \"- [ ] [Track] TIME: text\" / \"- [ ] [Track] TIME-TIME: text\" "
    "for a point / range on one track, \"- [ ] [Track]: text\" for a whole track, \"- [ ] text\" for the whole "
    "project. TIME is HH:MM:SS.mmm from the start of the project; [Track] is the track's name. "
    "\"- [x]\" marks an annotation as done. -->"
)

_TIME = r"\d{1,3}:\d{2}:\d{2}(?:\.\d{1,6})?|\d{1,3}:\d{2}(?:\.\d{1,6})?"
_BULLET = re.compile(r"^\s*[-*+]\s+(?:\[(?P<done>[ xX])\]\s+)?(?P<rest>.*?)\s*$")
_ANCHOR = re.compile(
    r"^(?:\[(?P<track>[^\]]+)\]\s*)?"
    rf"(?:(?P<start>{_TIME})(?:\s*[-–]\s*(?P<end>{_TIME}))?\s*)?"
    r":\s*(?P<text>.*?)\s*$"
)


@dataclass
class Annotation:
    text: str
    done: bool = False
    start: float | None = None  # seconds on the timeline
    end: float | None = None  # seconds; a range when set
    track: str | None = None  # track NAME; None = the song
    _order: int = field(default=0, compare=False)

    @property
    def is_song(self) -> bool:
        return self.track is None and self.start is not None

    @property
    def is_range(self) -> bool:
        return self.start is not None and self.end is not None

    @property
    def timed(self) -> bool:
        return self.start is not None

    def scope_text(self) -> str:
        """'Song', 'Drums', 'Project'."""
        if self.track is not None:
            return self.track
        return "Song" if self.timed else "Project"

    def time_text(self, short: bool = False) -> str:
        if self.start is None:
            return ""
        if self.end is not None:
            return f"{fmt_time(self.start, short)}–{fmt_time(self.end, short)}"
        return fmt_time(self.start, short)

    def sort_key(self):
        return (0 if self.start is None else 1, self.start or 0.0, self.end or 0.0, self.track or "", self._order)

    def covers(self, t: float, slack: float = 0.0) -> bool:
        if self.start is None:
            return False
        end = self.end if self.end is not None else self.start
        return self.start - slack <= t <= end + slack


def annotations_path(project_path: str) -> str:
    return project_path + ANNOTATIONS_SUFFIX


def fmt_time(seconds: float, short: bool = False) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    s, ms = divmod(ms_total, 1000)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    if short:
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}.{ms // 100}"
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def parse_time(text: str) -> float:
    parts = text.split(":")
    secs = float(parts[-1])
    mins = int(parts[-2]) if len(parts) >= 2 else 0
    hours = int(parts[-3]) if len(parts) >= 3 else 0
    return hours * 3600 + mins * 60 + secs


def parse(content: str) -> list[Annotation]:
    annotations: list[Annotation] = []
    in_comment = False
    for raw in content.splitlines():
        stripped = raw.strip()
        if in_comment:
            if "-->" in stripped:
                in_comment = False
            continue
        if stripped.startswith("<!--"):
            in_comment = "-->" not in stripped
            continue
        if not stripped or stripped.startswith("#"):
            continue
        m = _BULLET.match(raw)
        if m is None:
            # Free text: continues the annotation above when indented, else a project annotation.
            if annotations and raw[:1].isspace():
                annotations[-1].text = (annotations[-1].text + " " + stripped).strip()
            else:
                annotations.append(Annotation(text=stripped, _order=len(annotations)))
            continue
        annotation = Annotation(text="", done=(m.group("done") or " ").lower() == "x", _order=len(annotations))
        rest = m.group("rest")
        a = _ANCHOR.match(rest)
        if a and (a.group("track") or a.group("start")):
            annotation.track = a.group("track").strip() if a.group("track") else None
            if a.group("start"):
                annotation.start = parse_time(a.group("start"))
                if a.group("end"):
                    annotation.end = parse_time(a.group("end"))
                    if annotation.end < annotation.start:
                        annotation.start, annotation.end = annotation.end, annotation.start
            annotation.text = a.group("text") or ""
        else:
            annotation.text = rest
        annotations.append(annotation)
    return annotations


def render_line(n: Annotation) -> str:
    box = "[x]" if n.done else "[ ]"
    text = " ".join(n.text.split())
    anchor = ""
    if n.track is not None:
        anchor = f"[{n.track}]"
    if n.start is not None:
        anchor += (" " if anchor else "") + fmt_time(n.start)
        if n.end is not None:
            anchor += "-" + fmt_time(n.end)
    if anchor:
        return f"- {box} {anchor}: {text}"
    return f"- {box} {text}"


def render(project_name: str, annotations: list[Annotation]) -> str:
    lines = [f"# Annotations on {project_name}", "", FORMAT_COMMENT, ""]
    lines += [render_line(n) for n in sorted(annotations, key=Annotation.sort_key)]
    return "\n".join(lines) + "\n"


def load(project_path: str) -> list[Annotation]:
    try:
        with open(annotations_path(project_path), encoding="utf-8") as fh:
            return _ordered(parse(fh.read()))
    except (OSError, UnicodeDecodeError):
        return []


def _ordered(annotations: list[Annotation]) -> list[Annotation]:
    annotations.sort(key=Annotation.sort_key)
    for i, n in enumerate(annotations):
        n._order = i
    return annotations


def write(project_path: str, annotations: list[Annotation]) -> str:
    """Write the sidecar atomically (removed when there are no annotations);
    returns the text written ('' when removed)."""
    path = annotations_path(project_path)
    if not annotations:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return ""
    text = render(os.path.basename(project_path), annotations)
    d, name = os.path.split(path)
    tmp = os.path.join(d, f".{name}.chopshop-tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)
    return text


# -- Reaper markers ------------------------------------------------------------

@dataclass
class Marker:
    """A MARKER line pair as Reaper writes it:
        MARKER <id> <pos> "<name>" <0 marker|1 region> [color ...]
        MARKER <id> <end> "" 1                      (closes a region)
    """
    id: int
    start: float
    name: str
    region: bool
    end: float | None = None
    lines: list = field(default_factory=list, compare=False)  # the Line objects

    @property
    def owned(self) -> bool:
        return self.name.startswith(OWNED_PREFIXES)


def read_markers(root: Chunk) -> list[Marker]:
    markers: list[Marker] = []
    open_regions: dict[int, Marker] = {}
    for line in root.lines():
        if line.key != "MARKER":
            continue
        t = line.tokens()
        try:
            mid, pos = int(float(t[1])), float(t[2])
            name = t[3] if len(t) > 3 else ""
            flag = int(float(t[4])) if len(t) > 4 else 0
        except (IndexError, ValueError):
            continue
        is_region = bool(flag & 1)
        if is_region and mid in open_regions and name == "":
            m = open_regions.pop(mid)
            m.end = pos
            m.lines.append(line)
            continue
        m = Marker(mid, pos, name, is_region, lines=[line])
        markers.append(m)
        if is_region:
            open_regions[mid] = m
    return markers


def foreign_markers(root: Chunk) -> list[Marker]:
    return [m for m in read_markers(root) if not m.owned]


def annotations_from_markers(root: Chunk) -> list[Annotation]:
    """Song annotations rebuilt from Chopshop's own markers (when the sidecar is gone)."""
    out = []
    for m in read_markers(root):
        if m.owned:
            out.append(Annotation(text=m.name[4:], done=m.name[1] in "xX", start=m.start, end=m.end))
    return out


def sync_markers(root: Chunk, annotations: list[Annotation]) -> None:
    """Rewrite Chopshop's markers/regions in the project from the song annotations;
    every other MARKER line stays where it is."""
    owned_lines = {id(line) for m in read_markers(root) if m.owned for line in m.lines}
    root.children = [c for c in root.children if not (isinstance(c, Line) and id(c) in owned_lines)]
    foreign = read_markers(root)
    next_marker = max([m.id for m in foreign if not m.region], default=0) + 1
    next_region = max([m.id for m in foreign if m.region], default=0) + 1
    new: list[Line] = []
    for n in sorted((n for n in annotations if n.is_song), key=Annotation.sort_key):
        name = ("[x] " if n.done else "[ ] ") + " ".join(n.text.split())
        if n.end is not None:
            new.append(Line(f"MARKER {next_region} {rpp.fmt(float(n.start))} {rpp.quote(name)} 1 0"))
            new.append(Line(f"MARKER {next_region} {rpp.fmt(float(n.end))} \"\" 1"))
            next_region += 1
        else:
            new.append(Line(f"MARKER {next_marker} {rpp.fmt(float(n.start))} {rpp.quote(name)} 0 0"))
            next_marker += 1
    if not new:
        return
    # after the last MARKER line, else after the last TRACK chunk, else at the end
    at = None
    for i, c in enumerate(root.children):
        if isinstance(c, Line) and c.key == "MARKER":
            at = i + 1
    if at is None:
        for i, c in enumerate(root.children):
            if isinstance(c, Chunk) and c.name == "TRACK":
                at = i + 1
    if at is None:
        at = len(root.children)
    root.children[at:at] = new


# -- the store -----------------------------------------------------------------

class AnnotationStore:
    """The project's annotations: in memory, in the sidecar, and watched."""

    def __init__(self, on_change=None):
        self.on_change = on_change  # called (on the main loop) after an external reload
        self.project_path: str | None = None
        self.annotations: list[Annotation] = []
        self._monitor: Gio.FileMonitor | None = None
        self._last_written: str | None = None
        self._pending = None

    def bind(self, project_path: str | None, fallback: list[Annotation] | None = None) -> None:
        """Attach to a project: load its sidecar (or `fallback` annotations, e.g.
        from the .RPP's markers, when there is none) and start watching."""
        self.close()
        self.project_path = project_path
        self.annotations = []
        if project_path:
            legacy = project_path + LEGACY_SUFFIX
            if os.path.exists(legacy) and not os.path.exists(annotations_path(project_path)):
                try:
                    os.rename(legacy, annotations_path(project_path))
                except OSError:
                    pass
            if os.path.exists(annotations_path(project_path)):
                self.annotations = load(project_path)
                try:
                    with open(annotations_path(project_path), encoding="utf-8") as fh:
                        self._last_written = fh.read()
                except OSError:
                    self._last_written = None
            elif fallback:
                self.annotations = _ordered(list(fallback))
            self._watch()

    def rebind(self, project_path: str) -> None:
        """The project was saved under a new path: the annotations follow it."""
        self.close()
        self.project_path = project_path
        self.save()

    def close(self) -> None:
        if self._monitor is not None:
            self._monitor.cancel()
            self._monitor = None
        if self._pending is not None:
            GLib.source_remove(self._pending)
            self._pending = None

    # -- edits (each writes the sidecar) ---------------------------------
    def add(self, annotation: Annotation) -> Annotation:
        annotation._order = len(self.annotations)
        self.annotations.append(annotation)
        self.save()
        return annotation

    def remove(self, annotation: Annotation) -> None:
        if annotation in self.annotations:
            self.annotations.remove(annotation)
            self.save()

    def changed(self) -> None:
        """Call after editing an annotation's fields in place."""
        self.save()

    def rename_track(self, old: str, new: str) -> None:
        hit = False
        for n in self.annotations:
            if n.track == old:
                n.track = new
                hit = True
        if hit:
            self.save()

    def for_track(self, name: str) -> list[Annotation]:
        return [n for n in self.annotations if n.track == name]

    def song_annotations(self) -> list[Annotation]:
        return [n for n in self.annotations if n.is_song]

    def save(self) -> None:
        self.annotations = _ordered(self.annotations)
        if not self.project_path:
            return
        self._last_written = write(self.project_path, self.annotations)
        self._watch()

    def sync_to_project(self, root: Chunk) -> None:
        sync_markers(root, self.annotations)

    # -- watching ----------------------------------------------------------
    def _watch(self) -> None:
        if self._monitor is not None or not self.project_path:
            return
        try:
            f = Gio.File.new_for_path(annotations_path(self.project_path))
            self._monitor = f.monitor_file(Gio.FileMonitorFlags.NONE, None)
            self._monitor.connect("changed", self._on_event)
        except GLib.Error:
            self._monitor = None

    def _on_event(self, _mon, _f, _other, event) -> None:
        if event not in (Gio.FileMonitorEvent.CHANGED, Gio.FileMonitorEvent.CHANGES_DONE_HINT,
                         Gio.FileMonitorEvent.CREATED, Gio.FileMonitorEvent.DELETED):
            return
        if self._pending is not None:
            GLib.source_remove(self._pending)
        self._pending = GLib.timeout_add(250, self._reload)

    def _reload(self) -> bool:
        self._pending = None
        if not self.project_path:
            return False
        path = annotations_path(self.project_path)
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except FileNotFoundError:
            text = ""
        except OSError:
            return False
        if text == (self._last_written or ""):
            return False  # our own write
        self._last_written = text
        self.annotations = _ordered(parse(text))
        if self.on_change:
            self.on_change()
        return False
