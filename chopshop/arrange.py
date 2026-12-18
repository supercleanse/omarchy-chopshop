"""The arrange view: a ruler, a column of track headers and the item canvas.

All three share one View (zoom, scroll, selection, range). The canvas and
the headers scroll vertically together inside one Gtk.ScrolledWindow; the
ruler stays put. Horizontal scrolling and zoom are the View's own (a
Scrollbar below the canvas, Ctrl+wheel over it).

One time->x mapping: View.t2x() is pixels from the LEFT EDGE OF THE RULER
AND THE CANVAS, which a Gtk.SizeGroup keeps at the same window x as the
header column's right edge (the corner above the headers is in the group).
Everything that draws or hit-tests time (ticks, labels, playhead, items,
annotations, ranges, clicks, scrubs) goes through it. ArrangeView.origins() reports
both widgets' window x for the alignment test.

Drawing is cairo on Gtk.DrawingArea. Waveforms come from Source.pixel_peaks
(one min/max per pixel column), so a redraw costs the same at every zoom.

Annotations (annotations.py) are drawn on the ruler (song annotations: flags and bands in the
top lane, foreign Reaper markers in gray) and in the lanes (track annotations:
translucent tags and bands over the waveform); hovering one shows its text.
"""
from __future__ import annotations

import math
import os
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gtk, Pango, PangoCairo  # noqa: E402

from . import theme  # noqa: E402
from .annotations import Marker, Annotation  # noqa: E402
from .project import MIN_ITEM_LENGTH, Item, Track  # noqa: E402

TRACK_H = 84
HEADER_W = 196
RULER_H = 50
ANNOTATION_LANE_H = 16  # the ruler's top strip, for song annotations and markers
EDGE = 8  # px from an item's edge that trims instead of moves
MIN_PPS, MAX_PPS = 0.5, 6000.0
AUDIO_EXTS = (".wav", ".mp3", ".flac", ".ogg", ".oga", ".aif", ".aiff")
FLAG_W = 9  # the point-annotation flag's width, px


def fmt_time(t: float) -> str:
    t = max(0.0, t)
    m, s = divmod(t, 60)
    return f"{int(m):02d}:{s:06.3f}"


def fmt_bars(t: float, beat: float, bar: float) -> str:
    """Reaper-style bar.beat.percent (1-based)."""
    t = max(0.0, t)
    b = int(t // bar)
    rem = t - b * bar
    bt = int(rem // beat)
    frac = (rem - bt * beat) / beat
    return f"{b + 1}.{bt + 1}.{int(frac * 100):02d}"


class View:
    """Zoom/scroll/selection shared by the ruler, canvas and headers."""

    def __init__(self):
        self.pps = 40.0  # pixels per second
        self.scroll = 0.0  # time at the canvas's left edge, seconds
        self.snap = True
        self.selected: str | None = None  # item uid
        self.selected_track: str | None = None  # track uid
        self.range: tuple[float, float] | None = None  # time selection, seconds
        self.range_track: str | None = None  # track uid the range is on; None = the song
        self.width = 800

    def t2x(self, t: float) -> float:
        return (t - self.scroll) * self.pps

    def x2t(self, x: float) -> float:
        return self.scroll + x / self.pps


class ArrangeView(Gtk.Box):
    """win must offer: project, history, library, player, pal, annotations (AnnotationStore),
    mark_dirty(), set_status(text), add_files(paths, track_index, t), set_position(t),
    playing_changed(), annotations_changed()."""

    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win
        self.view = View()
        self.ruler = Ruler(self)
        self.canvas = Canvas(self)
        self.headers = HeadersColumn(self)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.corner = Gtk.Box()
        self.corner.set_size_request(HEADER_W, RULER_H)
        self.corner.add_css_class("cs-headers")
        top.append(self.corner)
        top.append(self.ruler)
        self.append(top)
        # The one thing that keeps the ruler's x origin equal to the canvas's.
        self.size_group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        self.size_group.add_widget(self.corner)
        self.size_group.add_widget(self.headers)

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        body.append(self.headers)
        body.append(self.canvas)
        self.scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                           vscrollbar_policy=Gtk.PolicyType.AUTOMATIC, vexpand=True)
        self.scroller.set_child(body)
        self.append(self.scroller)

        self.hadj = Gtk.Adjustment(lower=0, upper=100, step_increment=1, page_increment=10, page_size=10)
        self.hadj.connect("value-changed", self._on_hscroll)
        self.hbar = Gtk.Scrollbar(orientation=Gtk.Orientation.HORIZONTAL, adjustment=self.hadj)
        self.append(self.hbar)
        self._updating = False

    # -- state -------------------------------------------------------------
    @property
    def project(self):
        return self.win.project

    def origins(self) -> tuple[float, float]:
        """Window x of time 0's pixel column on the ruler and on the canvas
        (equal when the mapping is consistent)."""
        out = []
        for w in (self.ruler, self.canvas):
            ok, b = w.compute_bounds(self.win)
            out.append(b.get_x() if ok else float("nan"))
        return out[0], out[1]

    def grid(self) -> float:
        """The grid division (seconds) at this zoom: the finest of a 16th,
        8th, beat, bar, 2/4/8... bars that is at least 14 px wide."""
        p = self.project
        beat, bar = p.beat, p.bar
        candidates = [beat / 4, beat / 2, beat, bar]
        n = 2
        while candidates[-1] * self.view.pps < 14 and n < 4096:
            candidates.append(bar * n)
            n *= 2
        for c in candidates:
            if c * self.view.pps >= 14:
                return c
        return candidates[-1]

    def snap_time(self, t: float) -> float:
        if not self.view.snap:
            return max(0.0, t)
        g = self.grid()
        return max(0.0, round(t / g) * g)

    def redraw(self) -> None:
        self.canvas.queue_draw()
        self.ruler.queue_draw()

    def refresh(self) -> None:
        """After the project changed structurally (load, undo, add/remove track)."""
        self.headers.rebuild()
        self.canvas.update_size()
        self.update_scroll()
        self.redraw()

    def update_scroll(self) -> None:
        w = max(self.view.width, 1)
        page = w / self.view.pps
        upper = max(self.project.length() + page * 0.5, self.view.scroll + page, page)
        self._updating = True
        self.hadj.configure(self.view.scroll, 0, upper, page / 10, page * 0.9, page)
        self._updating = False

    def _on_hscroll(self, adj) -> None:
        if self._updating:
            return
        self.view.scroll = max(0.0, adj.get_value())
        self.redraw()

    def scroll_to(self, t: float) -> None:
        self.view.scroll = max(0.0, t)
        self.update_scroll()
        self.redraw()

    def zoom(self, factor: float, at_x: float | None = None) -> None:
        v = self.view
        if at_x is None:
            at_x = v.width / 2
        t_at = v.x2t(at_x)
        v.pps = max(MIN_PPS, min(MAX_PPS, v.pps * factor))
        v.scroll = max(0.0, t_at - at_x / v.pps)
        self.update_scroll()
        self.redraw()

    def fit(self) -> None:
        length = max(self.project.length(), 1.0)
        self.view.pps = max(MIN_PPS, min(MAX_PPS, (self.view.width - 20) / length))
        self.view.scroll = 0.0
        self.update_scroll()
        self.redraw()

    def ensure_visible(self, t: float) -> None:
        """Page the view so time t is on screen (playback follow)."""
        v = self.view
        page = v.width / v.pps
        if t < v.scroll or t > v.scroll + page:
            self.scroll_to(max(0.0, t - (page * 0.1 if t > v.scroll else page * 0.9)))

    # -- selection ---------------------------------------------------------
    def selected_item(self) -> tuple[Track, Item] | None:
        if self.view.selected is None:
            return None
        found = self.project.find_item(self.view.selected)
        if found is None:
            self.view.selected = None
        return found

    def track_by_uid(self, uid: str | None) -> Track | None:
        return next((t for t in self.project.tracks if t.uid == uid), None) if uid else None

    def selected_track(self) -> Track | None:
        """The track a track-scoped annotation would go on: the selected track,
        else the selected item's track."""
        t = self.track_by_uid(self.view.selected_track)
        if t is None:
            found = self.selected_item()
            t = found[0] if found else None
        return t

    def select(self, item: Item | None) -> None:
        self.view.selected = item.uid if item else None
        if item is not None:
            self.view.selected_track = None
        self.win.set_status(self.describe(item) if item else "")
        self.headers.sync_selection()
        self.redraw()

    def select_track(self, track: Track | None) -> None:
        self.view.selected_track = track.uid if track else None
        if track is not None:
            self.view.selected = None
            self.win.set_status(f"Track: {track.name}")
        self.headers.sync_selection()
        self.redraw()

    def set_range(self, start: float | None, end: float | None = None, track: Track | None = None) -> None:
        if start is None or end is None or abs(end - start) < 1e-9:
            self.view.range = None
            self.view.range_track = None
        else:
            self.view.range = (min(start, end), max(start, end))
            self.view.range_track = track.uid if track else None
            p = self.project
            where = f"on {track.name}" if track else "in the song"
            self.win.set_status(f"Range {where}: {fmt_bars(self.view.range[0], p.beat, p.bar)} – "
                                f"{fmt_bars(self.view.range[1], p.beat, p.bar)}  ({fmt_time(self.view.range[1] - self.view.range[0])})")
        self.redraw()

    def clear_selection(self) -> None:
        self.view.selected = None
        self.view.selected_track = None
        self.set_range(None)
        self.headers.sync_selection()
        self.win.set_status("")

    def describe(self, item: Item) -> str:
        p = self.project
        return (f"{item.name or os.path.basename(item.file or '')}   {fmt_bars(item.position, p.beat, p.bar)} – "
                f"{fmt_bars(item.end, p.beat, p.bar)}   ({fmt_time(item.length)})")

    # -- annotations -------------------------------------------------------------
    def annotation_scope(self, timed: bool = True) -> Annotation:
        """A new, empty annotation where A would put it: on the selected range
        (song or track), else at the playhead on the selected track or item's
        track, else in the song. timed=False: a whole-track / project annotation."""
        v = self.view
        track = self.selected_track()
        if not timed:
            return Annotation("", track=track.name if track else None)
        if v.range is not None:
            rt = self.track_by_uid(v.range_track)
            return Annotation("", start=v.range[0], end=v.range[1], track=rt.name if rt else None)
        t = self.win.player.current()
        return Annotation("", start=t, track=track.name if track else None)

    def jump_to_annotation(self, annotation: Annotation) -> None:
        track = next((t for t in self.project.tracks if t.name == annotation.track), None) if annotation.track else None
        if track is not None:
            self.select_track(track)
        if annotation.start is not None:
            self.win.set_position(annotation.start)
            self.ensure_visible(annotation.start)
            if annotation.end is not None:
                self.set_range(annotation.start, annotation.end, track)
            else:
                self.set_range(None)
        self.redraw()

    def split_selected(self) -> bool:
        found = self.selected_item()
        if not found:
            return False
        _track, item = found
        t = self.win.player.current()
        if not (item.position + MIN_ITEM_LENGTH < t < item.end - MIN_ITEM_LENGTH):
            self.win.set_status("The playhead is not inside the selected item")
            return False
        self.win.history.push()
        right = self.project.split_item(item, t)
        self.win.mark_dirty()
        self.select(right)
        return True

    def delete_selected(self) -> bool:
        found = self.selected_item()
        if not found:
            return False
        self.win.history.push()
        self.project.delete_item(found[1])
        self.win.mark_dirty()
        self.select(None)
        return True


def _annotation_color(pal, annotation: Annotation | None, foreign: bool = False):
    if foreign:
        return theme.rgb(pal.get("light_foreground", "#8a8a8d"))
    if annotation is not None and annotation.done:
        return theme.rgb(pal.get("green", "#8fbf5a"))
    return theme.rgb(pal.get("yellow", pal["accent"]))


def _draw_flag(cr, x, y, h, color, alpha=1.0):
    """A small pennant at x: a line down and a triangle to the right."""
    cr.set_source_rgba(*color, alpha)
    cr.set_line_width(1.5)
    cr.move_to(x + 0.5, y)
    cr.line_to(x + 0.5, y + h)
    cr.stroke()
    cr.move_to(x + 0.5, y)
    cr.line_to(x + FLAG_W, y + 4)
    cr.line_to(x + 0.5, y + 8)
    cr.close_path()
    cr.fill()


def _label(cr, layout, text, x, y, max_w, color, alpha=1.0):
    if max_w < 12:
        return
    layout.set_text(text, -1)
    layout.set_width(int(max_w * Pango.SCALE))
    layout.set_ellipsize(Pango.EllipsizeMode.END)
    cr.set_source_rgba(*color, alpha)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, layout)
    layout.set_width(-1)


# -- ruler ---------------------------------------------------------------------

class Ruler(Gtk.DrawingArea):
    def __init__(self, arrange: ArrangeView):
        super().__init__(hexpand=True)
        self.arrange = arrange
        self.set_content_height(RULER_H)
        self.set_draw_func(self._draw)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self.add_controller(drag)
        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll.connect("scroll", self.arrange_scroll)
        self.add_controller(scroll)
        self.set_has_tooltip(True)
        self.connect("query-tooltip", self._tooltip)
        self._x0 = 0.0
        self._mode = None  # 'scrub' | 'range' | None
        self._moved = False
        self._anchor = 0.0
        self._resume = False
        self._flags: list[tuple[float, float, Annotation | None, Marker | None]] = []  # (x0, x1, annotation, marker) as drawn

    def arrange_scroll(self, ctrl, dx, dy):
        return self.arrange.canvas.on_scroll(ctrl, dx, dy)

    def _drag_begin(self, g, x, _y):
        a = self.arrange
        state = g.get_current_event_state() if g is not None else 0
        px = a.view.t2x(a.win.player.current())
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        self._mode = "scrub" if shift or abs(x - px) <= 8 else "range"
        self._x0 = x
        self._moved = False
        self._resume = a.win.player.playing
        self._anchor = a.snap_time(a.view.x2t(x))
        if self._mode == "scrub":
            a.win.set_position(a.view.x2t(x))

    def _drag_update(self, _g, dx, _dy):
        a = self.arrange
        if not self._moved and abs(dx) < 3:
            return
        self._moved = True
        t = max(0.0, a.view.x2t(self._x0 + dx))
        if self._mode == "scrub":
            a.win.player.scrub(t)
            a.win.time_changed()
        else:
            a.set_range(self._anchor, a.snap_time(t), None)

    def _drag_end(self, _g, dx, _dy):
        a = self.arrange
        if self._mode == "scrub" and self._moved:
            player = a.win.player
            t = max(0.0, a.view.x2t(self._x0 + dx))
            player.end_scrub()
            player.position = t
            if self._resume:
                player.play(t)
            a.win.playing_changed()
        elif self._mode == "range" and not self._moved:
            # a plain click: move the playhead there, drop any range
            a.set_range(None)
            a.win.set_position(a.snap_time(a.view.x2t(self._x0)))
        self._mode = None

    def _tooltip(self, _w, x, y, _kb, tooltip):
        for x0, x1, annotation, marker in self._flags:
            if x0 - 2 <= x <= x1 + 2:
                if annotation is not None:
                    tooltip.set_text(("✓ " if annotation.done else "") + annotation.text + f"\n{annotation.time_text()}")
                else:
                    tooltip.set_text(f"Reaper {'region' if marker.region else 'marker'} (read-only): {marker.name}")
                return True
        return False

    def _draw(self, _area, cr, w, h):
        a = self.arrange
        v = a.view
        v.width = w
        pal = a.win.pal
        cr.set_source_rgb(*theme.rgb(pal.get("dark_background", "#0d0d0d")))
        cr.rectangle(0, 0, w, h)
        cr.fill()
        p = a.project
        beat, bar = p.beat, p.bar
        g = a.grid()
        fg = theme.rgb(pal["foreground"])
        dim = theme.rgb(pal.get("light_foreground", "#8a8a8d"))
        accent = theme.rgb(pal["accent"])
        # label bars every k bars so labels are >= 48 px apart
        k = 1
        while bar * k * v.pps < 48:
            k *= 2
        t0 = v.scroll
        t1 = v.x2t(w)
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(Pango.FontDescription("Sans 9"))
        # song range band
        if v.range is not None and v.range_track is None:
            x0, x1 = v.t2x(v.range[0]), v.t2x(v.range[1])
            cr.set_source_rgba(*accent, 0.18)
            cr.rectangle(x0, ANNOTATION_LANE_H, x1 - x0, h - ANNOTATION_LANE_H)
            cr.fill()
        # grid ticks
        i = int(t0 // g)
        cr.set_line_width(1)
        while True:
            t = i * g
            if t > t1:
                break
            x = round(v.t2x(t)) + 0.5
            is_bar = abs((t / bar) - round(t / bar)) < 1e-6
            is_beat = abs((t / beat) - round(t / beat)) < 1e-6
            cr.set_source_rgba(*fg, 0.9 if is_bar else 0.5 if is_beat else 0.25)
            top = h - 16 if is_bar else h - 10 if is_beat else h - 6
            cr.move_to(x, top)
            cr.line_to(x, h)
            cr.stroke()
            i += 1
        # bar numbers
        b = int(t0 // (bar * k))
        while True:
            t = b * bar * k
            if t > t1:
                break
            x = v.t2x(t)
            layout.set_text(str(b * k + 1), -1)
            cr.set_source_rgb(*fg)
            cr.move_to(x + 3, ANNOTATION_LANE_H + 1)
            PangoCairo.show_layout(cr, layout)
            b += 1
        # seconds, at a nice step >= 70 px apart
        step = next((s for s in (0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600) if s * v.pps >= 70), 600)
        layout.set_font_description(Pango.FontDescription("Sans 8"))
        s = int(t0 // step)
        while True:
            t = s * step
            if t > t1:
                break
            x = v.t2x(t)
            layout.set_text(fmt_time(t)[:-4] if step >= 1 else fmt_time(t)[:-2], -1)
            cr.set_source_rgba(*dim, 0.9)
            cr.move_to(x + 3, ANNOTATION_LANE_H + 14)
            PangoCairo.show_layout(cr, layout)
            cr.set_source_rgba(*dim, 0.5)
            cr.move_to(round(x) + 0.5, ANNOTATION_LANE_H + 14)
            cr.line_to(round(x) + 0.5, ANNOTATION_LANE_H + 24)
            cr.stroke()
            s += 1
        # annotations lane: foreign markers (gray) then song annotations (ranges first, points on top)
        self._flags = []
        layout.set_font_description(Pango.FontDescription("Sans 8"))
        cr.set_source_rgba(*theme.rgb(pal.get("muted", "#333333")), 1)
        cr.move_to(0, ANNOTATION_LANE_H - 0.5)
        cr.line_to(w, ANNOTATION_LANE_H - 0.5)
        cr.stroke()
        entries: list[tuple[float, float | None, str, Annotation | None, Marker | None]] = []
        for m in a.win.foreign_markers():
            entries.append((m.start, m.end, m.name, None, m))
        for n in a.win.annotations.song_annotations():
            entries.append((n.start, n.end, n.text, n, None))
        entries.sort(key=lambda e: (0 if e[1] is not None else 1, e[0]))
        for start, end, text, annotation, marker in entries:
            if (end if end is not None else start) < t0 - 1 or start > t1 + 1:
                continue
            color = _annotation_color(pal, annotation, marker is not None)
            x0 = v.t2x(start)
            if end is not None:
                x1 = v.t2x(end)
                cr.set_source_rgba(*color, 0.22)
                cr.rectangle(x0, 0, x1 - x0, ANNOTATION_LANE_H - 1)
                cr.fill()
                cr.set_source_rgba(*color, 0.7)
                cr.rectangle(x0, 0, x1 - x0, 2)
                cr.fill()
                _label(cr, layout, text, max(x0, 0) + 3, 1, x1 - max(x0, 0) - 6, fg, 0.9)
                self._flags.append((x0, x1, annotation, marker))
            else:
                _draw_flag(cr, x0, 0, ANNOTATION_LANE_H - 1, color)
                nxt = next((e[0] for e in entries if e[0] > start and e[1] is None), None)
                max_w = (v.t2x(nxt) - x0 - FLAG_W - 4) if nxt is not None else (w - x0 - FLAG_W - 4)
                _label(cr, layout, text, x0 + FLAG_W + 2, 1, min(max_w, 240), fg, 0.9)
                self._flags.append((x0, x0 + FLAG_W, annotation, marker))
        # playhead
        x = v.t2x(a.win.player.current())
        if -8 <= x <= w + 8:
            cr.set_source_rgb(*accent)
            cr.move_to(x - 6, h - 12)
            cr.line_to(x + 6, h - 12)
            cr.line_to(x, h - 1)
            cr.close_path()
            cr.fill()
        cr.set_source_rgba(*theme.rgb(pal.get("muted", "#333333")), 1)
        cr.move_to(0, h - 0.5)
        cr.line_to(w, h - 0.5)
        cr.stroke()


# -- canvas --------------------------------------------------------------------

class Canvas(Gtk.DrawingArea):
    def __init__(self, arrange: ArrangeView):
        super().__init__(hexpand=True, vexpand=True)
        self.arrange = arrange
        self.set_draw_func(self._draw)
        self.set_focusable(True)
        self._peak_cache: dict = {}
        self.drag = None  # dict while an item is being moved/trimmed or a range dragged
        self._pointer = (0.0, 0.0)
        self._hover_zone = None
        self._tags: list[tuple[float, float, float, float, Annotation]] = []  # (x0, y0, x1, y1, annotation) as drawn

        click = Gtk.GestureClick()
        click.set_button(1)
        click.connect("pressed", self._pressed)
        self.add_controller(click)
        drag = Gtk.GestureDrag()
        drag.set_button(1)
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self.add_controller(drag)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._motion)
        self.add_controller(motion)
        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll.connect("scroll", self.on_scroll)
        self.add_controller(scroll)
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._drop)
        self.add_controller(drop)
        self.connect("resize", self._resized)
        self.set_has_tooltip(True)
        self.connect("query-tooltip", self._tooltip)

    # -- geometry ----------------------------------------------------------
    def update_size(self) -> None:
        n = len(self.arrange.project.tracks)
        self.set_content_height(n * TRACK_H + 48)

    def _resized(self, _area, w, _h):
        self.arrange.view.width = max(w, 1)
        self.arrange.update_scroll()

    def track_at(self, y: float) -> int:
        """Track index under y, or -1 below the last track."""
        i = int(y // TRACK_H)
        return i if 0 <= i < len(self.arrange.project.tracks) else -1

    def hit(self, x: float, y: float):
        """(track, item, zone) under the pointer; zone is 'left', 'right' or 'move'."""
        i = self.track_at(y)
        if i < 0:
            return None
        track = self.arrange.project.tracks[i]
        v = self.arrange.view
        for item in reversed(track.items):
            x0, x1 = v.t2x(item.position), v.t2x(item.end)
            if x0 - 1 <= x <= x1 + 1:
                zone = "move"
                if x1 - x0 > EDGE * 3:
                    if x < x0 + EDGE:
                        zone = "left"
                    elif x > x1 - EDGE:
                        zone = "right"
                return track, item, zone
        return None

    # -- input -------------------------------------------------------------
    def _pressed(self, g, _n, x, y):
        self.grab_focus()
        alt = bool(g.get_current_event_state() & Gdk.ModifierType.ALT_MASK)
        h = None if alt else self.hit(x, y)
        if h:
            self.arrange.select(h[1])
        else:
            i = self.track_at(y)
            self.arrange.view.selected = None
            self.arrange.view.selected_track = self.arrange.project.tracks[i].uid if i >= 0 else None
            self.arrange.set_range(None)
            self.arrange.headers.sync_selection()
            self.arrange.win.set_position(self.arrange.snap_time(self.arrange.view.x2t(x)))

    def _motion(self, _c, x, y):
        self._pointer = (x, y)
        if self.drag:
            return
        h = self.hit(x, y)
        zone = h[2] if h else None
        if zone != self._hover_zone:
            self._hover_zone = zone
            self.set_cursor_from_name({"left": "w-resize", "right": "e-resize", "move": "grab"}.get(zone, "default"))

    def _drag_begin(self, g, x, y):
        a = self.arrange
        alt = bool(g.get_current_event_state() & Gdk.ModifierType.ALT_MASK) if g is not None else False
        h = None if alt else self.hit(x, y)
        if not h:
            i = self.track_at(y)
            if i < 0:
                self.drag = None
                return
            self.drag = {"zone": "range", "x": x, "y": y, "track": i, "anchor": a.snap_time(a.view.x2t(x)),
                         "pushed": False, "changed": False, "item": None}
            return
        track, item, zone = h
        self.drag = {"item": item, "zone": zone, "x": x, "y": y, "pushed": False, "changed": False,
                     "position": item.position, "length": item.length, "soffs": item.soffs,
                     "track": a.project.tracks.index(track)}
        self.set_cursor_from_name("grabbing" if zone == "move" else "col-resize")

    def _drag_update(self, _g, dx, dy):
        d = self.drag
        if not d:
            return
        a = self.arrange
        p = a.project
        if d["zone"] == "range":
            if not d["changed"] and abs(dx) < 3:
                return
            d["changed"] = True
            t = a.snap_time(a.view.x2t(d["x"] + dx))
            a.set_range(d["anchor"], t, p.tracks[d["track"]] if d["track"] < len(p.tracks) else None)
            return
        if not d["pushed"]:
            if abs(dx) < 2 and abs(dy) < 2:
                return
            a.win.history.push()
            d["pushed"] = True
        item: Item = d["item"]
        dt = dx / a.view.pps
        if d["zone"] == "move":
            new_pos = a.snap_time(d["position"] + dt)
            ti = max(0, min(len(p.tracks) - 1, self.track_at(max(0.0, min(d["y"] + dy, len(p.tracks) * TRACK_H - 1)))))
            p.move_item(item, new_pos, p.tracks[ti])
        else:
            item.position, item.length, item.soffs = d["position"], d["length"], d["soffs"]
            if d["zone"] == "left":
                p.trim_start(item, a.snap_time(d["position"] + dt))
            else:
                p.trim_end(item, a.snap_time(d["position"] + d["length"] + dt))
        d["changed"] = True
        a.win.set_status(a.describe(item))
        self.queue_draw()

    def _drag_end(self, _g, _dx, _dy):
        d = self.drag
        self.drag = None
        self._hover_zone = None
        self.set_cursor_from_name("default")
        if not d or d["zone"] == "range":
            return
        if d["pushed"] and not d["changed"]:
            self.arrange.win.history.undo_stack.pop()
        if d["changed"]:
            self.arrange.win.mark_dirty()
            self.arrange.update_scroll()
        self.queue_draw()

    def on_scroll(self, ctrl, dx, dy):
        state = ctrl.get_current_event_state()
        a = self.arrange
        if state & Gdk.ModifierType.CONTROL_MASK:
            a.zoom(1.25 if dy < 0 else 0.8, self._pointer[0])
            return True
        if dx or state & Gdk.ModifierType.SHIFT_MASK:
            step = (dx or dy) * (a.view.width / a.view.pps) * 0.1
            a.scroll_to(a.view.scroll + step)
            return True
        return False

    def _drop(self, _target, value, x, y):
        paths = [f.get_path() for f in value.get_files() if f.get_path()]
        paths = [p for p in paths if p.lower().endswith(AUDIO_EXTS)]
        if not paths:
            return False
        self.arrange.win.add_files(paths, self.track_at(y), self.arrange.snap_time(self.arrange.view.x2t(x)))
        return True

    def _tooltip(self, _w, x, y, _kb, tooltip):
        for x0, y0, x1, y1, annotation in self._tags:
            if x0 - 2 <= x <= x1 + 2 and y0 <= y <= y1:
                tooltip.set_text(("✓ " if annotation.done else "") + annotation.text + f"\n{annotation.scope_text()} {annotation.time_text()}".rstrip())
                return True
        return False

    # -- drawing -----------------------------------------------------------
    def _draw(self, _area, cr, w, h):
        a = self.arrange
        v = a.view
        v.width = w
        pal = a.win.pal
        p = a.project
        bg = theme.rgb(pal["background"])
        fg = theme.rgb(pal["foreground"])
        accent = theme.rgb(pal["accent"])
        cr.set_source_rgb(*bg)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        n = len(p.tracks)
        # lanes
        for i, track in enumerate(p.tracks):
            y = i * TRACK_H
            if track.uid == v.selected_track:
                cr.set_source_rgba(*accent, 0.07)
                cr.rectangle(0, y, w, TRACK_H)
                cr.fill()
            elif i % 2:
                cr.set_source_rgba(*fg, 0.025)
                cr.rectangle(0, y, w, TRACK_H)
                cr.fill()
        # grid
        g = a.grid()
        beat, bar = p.beat, p.bar
        t1 = v.x2t(w)
        i = int(v.scroll // g)
        cr.set_line_width(1)
        while True:
            t = i * g
            if t > t1:
                break
            x = round(v.t2x(t)) + 0.5
            is_bar = abs((t / bar) - round(t / bar)) < 1e-6
            is_beat = abs((t / beat) - round(t / beat)) < 1e-6
            cr.set_source_rgba(*fg, 0.16 if is_bar else 0.08 if is_beat else 0.04)
            cr.move_to(x, 0)
            cr.line_to(x, n * TRACK_H)
            cr.stroke()
            i += 1
        for i in range(n):
            y = (i + 1) * TRACK_H
            cr.set_source_rgba(*theme.rgb(pal.get("muted", "#333333")), 1)
            cr.move_to(0, y - 0.5)
            cr.line_to(w, y - 0.5)
            cr.stroke()
        # range band (song: all lanes; track: its lane)
        if v.range is not None:
            x0, x1 = v.t2x(v.range[0]), v.t2x(v.range[1])
            rt = next((i for i, t in enumerate(p.tracks) if t.uid == v.range_track), None)
            y0, y1 = (rt * TRACK_H, TRACK_H) if rt is not None else (0, n * TRACK_H)
            cr.set_source_rgba(*accent, 0.12)
            cr.rectangle(x0, y0, x1 - x0, y1)
            cr.fill()
            cr.set_source_rgba(*accent, 0.6)
            for xx in (round(x0) + 0.5, round(x1) + 0.5):
                cr.move_to(xx, y0)
                cr.line_to(xx, y0 + y1)
                cr.stroke()
        # items
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(Pango.FontDescription("Sans Bold 9"))
        for ti, track in enumerate(p.tracks):
            color = theme.rgb(theme.TRACK_COLORS[ti % len(theme.TRACK_COLORS)])
            for item in track.items:
                self._draw_item(cr, w, ti, track, item, color, layout, pal)
        # annotations: song annotations as faint lines through all lanes, track annotations as tags/bands in their lane
        self._tags = []
        self._draw_annotations(cr, w, n, layout, pal)
        # playhead
        x = round(v.t2x(a.win.player.current())) + 0.5
        if 0 <= x <= w:
            cr.set_source_rgba(*accent, 0.95)
            cr.set_line_width(1)
            cr.move_to(x, 0)
            cr.line_to(x, h)
            cr.stroke()
        if n == 0:
            layout.set_font_description(Pango.FontDescription("Sans 11"))
            layout.set_text("No tracks. Add a track, then drop audio files here or use Add audio.", -1)
            cr.set_source_rgba(*fg, 0.6)
            cr.move_to(24, 24)
            PangoCairo.show_layout(cr, layout)
        if len(self._peak_cache) > 256:
            self._peak_cache.clear()

    def _draw_annotations(self, cr, w, n, layout, pal):
        a = self.arrange
        v = a.view
        p = a.project
        fg = theme.rgb(pal["foreground"])
        bg = theme.rgb(pal["background"])
        t0, t1 = v.scroll, v.x2t(w)
        layout.set_font_description(Pango.FontDescription("Sans 8"))
        cr.set_line_width(1)
        for annotation in a.win.annotations.song_annotations():
            if annotation.start > t1 or (annotation.end or annotation.start) < t0:
                continue
            color = _annotation_color(pal, annotation)
            x0 = round(v.t2x(annotation.start)) + 0.5
            if annotation.end is not None:
                x1 = round(v.t2x(annotation.end)) + 0.5
                cr.set_source_rgba(*color, 0.05)
                cr.rectangle(x0, 0, x1 - x0, n * TRACK_H)
                cr.fill()
                xs = (x0, x1)
            else:
                xs = (x0,)
            cr.set_source_rgba(*color, 0.45)
            cr.set_dash([3, 3])
            for xx in xs:
                cr.move_to(xx, 0)
                cr.line_to(xx, n * TRACK_H)
                cr.stroke()
            cr.set_dash([])
        for ti, track in enumerate(p.tracks):
            y = ti * TRACK_H
            for annotation in a.win.annotations.for_track(track.name):
                if annotation.start is None:
                    continue  # whole-track annotations live in the header and the panel
                if annotation.start > t1 or (annotation.end or annotation.start) < t0:
                    continue
                color = _annotation_color(pal, annotation)
                x0 = v.t2x(annotation.start)
                text = ("✓ " if annotation.done else "") + annotation.text
                if annotation.end is not None:
                    x1 = v.t2x(annotation.end)
                    cr.set_source_rgba(*color, 0.14)
                    cr.rectangle(x0, y + 1, x1 - x0, TRACK_H - 3)
                    cr.fill()
                    cr.set_source_rgba(*color, 0.8)
                    cr.rectangle(x0, y + TRACK_H - 17, x1 - x0, 1.5)
                    cr.fill()
                    layout.set_text(text, -1)
                    _ink, lg = layout.get_pixel_extents()
                    bw = min(lg.width + 8, max(x1 - x0, 20))
                    _rounded(cr, max(x0, 0), y + TRACK_H - 16, bw, 13, 3)
                    cr.set_source_rgba(*color, 0.85)
                    cr.fill()
                    _label(cr, layout, text, max(x0, 0) + 4, y + TRACK_H - 16, bw - 6, bg, 1.0)
                    self._tags.append((x0, y + TRACK_H - 17, x1, y + TRACK_H - 2, annotation))
                else:
                    layout.set_text(text, -1)
                    _ink, lg = layout.get_pixel_extents()
                    bw = min(lg.width + 8, 220)
                    cr.set_source_rgba(*color, 0.55)
                    cr.move_to(round(x0) + 0.5, y + 1)
                    cr.line_to(round(x0) + 0.5, y + TRACK_H - 2)
                    cr.stroke()
                    _rounded(cr, x0, y + TRACK_H - 16, bw + FLAG_W, 13, 3)
                    cr.set_source_rgba(*color, 0.85)
                    cr.fill()
                    _label(cr, layout, text, x0 + 4, y + TRACK_H - 16, bw, bg, 1.0)
                    self._tags.append((x0, y + TRACK_H - 17, x0 + bw + FLAG_W, y + TRACK_H - 2, annotation))

    def _draw_item(self, cr, w, ti, track, item, color, layout, pal):
        a = self.arrange
        v = a.view
        x0, x1 = v.t2x(item.position), v.t2x(item.end)
        if x1 < 0 or x0 > w:
            return
        y = ti * TRACK_H + 2
        ih = TRACK_H - 5
        selected = item.uid == v.selected
        quiet = item.mute or track.mute
        fg = theme.rgb(pal["foreground"])
        # body
        cr.save()
        _rounded(cr, x0, y, max(x1 - x0, 2), ih, 4)
        cr.clip_preserve()
        cr.set_source_rgba(*color, 0.16 if quiet else 0.5 if selected else 0.3)
        cr.fill()
        # name strip
        cr.set_source_rgba(*color, 0.5 if quiet else 0.9 if selected else 0.7)
        cr.rectangle(x0, y, x1 - x0, 15)
        cr.fill()
        # waveform
        src = a.win.library.get(a.project.resolve(item.file)) if item.file else None
        px0, px1 = max(int(math.floor(x0)), 0), min(int(math.ceil(x1)), w)
        npx = px1 - px0
        if src is not None and src.ready and src.data is not None and npx > 0:
            rate = src.rate
            fpp = rate / v.pps
            first = (item.soffs + (v.x2t(px0) - item.position)) * rate
            key = (src.path, round(first), round(fpp, 4), npx)
            got = self._peak_cache.get(key)
            if got is None:
                got = src.pixel_peaks(first, fpp, npx)
                self._peak_cache[key] = got
            lo, hi = got
            top, bottom = y + 16, y + ih - 2
            ch_h = (bottom - top) / 2
            cr.set_line_width(1)
            cr.set_source_rgba(*fg, 0.35 if quiet else 0.85)
            for ch in range(2):
                cy = top + ch_h * ch + ch_h / 2
                amp = ch_h / 2 - 1
                col_lo, col_hi = lo[:, ch], hi[:, ch]
                for k in range(npx):
                    xx = px0 + k + 0.5
                    cr.move_to(xx, cy - col_hi[k] * amp)
                    cr.line_to(xx, cy - col_lo[k] * amp + 0.0001)
                cr.stroke()
            # past the source's end: hatch
            src_end_x = v.t2x(item.position + src.duration - item.soffs)
            if src_end_x < x1:
                cr.set_source_rgba(*fg, 0.06)
                cr.rectangle(max(src_end_x, x0), y + 15, x1 - max(src_end_x, x0), ih - 15)
                cr.fill()
        elif src is not None and src.error:
            layout.set_text("can't read: " + os.path.basename(item.file or ""), -1)
            cr.set_source_rgba(*theme.rgb(pal.get("red", "#d35f5f")), 0.9)
            cr.move_to(max(x0, 0) + 4, y + 30)
            PangoCairo.show_layout(cr, layout)
        elif src is not None:
            layout.set_text("loading…", -1)
            cr.set_source_rgba(*fg, 0.5)
            cr.move_to(max(x0, 0) + 4, y + 30)
            PangoCairo.show_layout(cr, layout)
        # fades
        fin_x = v.t2x(item.position + item.fadein[1])
        fout_x = v.t2x(item.end - item.fadeout[1])
        cr.set_source_rgba(*fg, 0.5)
        cr.set_line_width(1)
        if item.fadein[1] > 0.02:
            cr.move_to(x0, y + ih)
            cr.line_to(min(fin_x, x1), y + 15)
            cr.stroke()
        if item.fadeout[1] > 0.02:
            cr.move_to(x1, y + ih)
            cr.line_to(max(fout_x, x0), y + 15)
            cr.stroke()
        # label
        name = item.name or os.path.splitext(os.path.basename(item.file or ""))[0]
        if item.mute:
            name = "[muted] " + name
        layout.set_text(name, -1)
        layout.set_width(int(max(x1 - max(x0, 0) - 8, 1) * Pango.SCALE))
        layout.set_ellipsize(Pango.EllipsizeMode.END)
        cr.set_source_rgba(*theme.rgb(pal["background"]), 0.95)
        cr.move_to(max(x0, 0) + 4, y + 1)
        PangoCairo.show_layout(cr, layout)
        layout.set_width(-1)
        cr.restore()
        # outline
        _rounded(cr, x0 + 0.5, y + 0.5, max(x1 - x0, 2) - 1, ih - 1, 4)
        if selected:
            cr.set_source_rgba(*theme.rgb(pal["accent"]), 1)
            cr.set_line_width(2)
        else:
            cr.set_source_rgba(*color, 0.8)
            cr.set_line_width(1)
        cr.stroke()
        # drag readout
        d = self.drag
        if d and d.get("item") is item and d["changed"]:
            p = a.project
            if d["zone"] == "right":
                text = f"end {fmt_bars(item.end, p.beat, p.bar)}  ({fmt_time(item.length)})"
            else:
                text = f"{fmt_bars(item.position, p.beat, p.bar)}  {fmt_time(item.position)}"
            layout.set_text(text, -1)
            _ink, logical = layout.get_pixel_extents()
            bx = min(max(x0, 0) + 6, w - logical.width - 12)
            by = y + ih - logical.height - 6
            _rounded(cr, bx - 4, by - 2, logical.width + 8, logical.height + 4, 3)
            cr.set_source_rgba(*theme.rgb(pal["accent"]), 0.95)
            cr.fill()
            cr.set_source_rgb(*theme.rgb(pal["background"]))
            cr.move_to(bx, by)
            PangoCairo.show_layout(cr, layout)


def _rounded(cr, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


# -- headers -------------------------------------------------------------------

class HeadersColumn(Gtk.Box):
    def __init__(self, arrange: ArrangeView):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.arrange = arrange
        self.add_css_class("cs-headers")
        self.set_size_request(HEADER_W, -1)
        # Set explicitly so the sliders' hexpand doesn't propagate up and
        # widen the column (GTK4 only stops propagation at an explicit value).
        self.set_hexpand(False)
        self.set_halign(Gtk.Align.START)
        self.rows: list[TrackHeader] = []

    def rebuild(self) -> None:
        for r in self.rows:
            self.remove(r)
        self.rows = []
        for i, track in enumerate(self.arrange.project.tracks):
            row = TrackHeader(self.arrange, track, i)
            self.append(row)
            self.rows.append(row)
        pad = Gtk.Box()
        pad.set_size_request(HEADER_W, 48)
        self.append(pad)
        self.rows.append(pad)  # removed with the rest on the next rebuild
        self.sync_selection()

    def sync(self) -> None:
        """Push model values into the widgets (after undo/redo)."""
        for r in self.rows:
            if isinstance(r, TrackHeader):
                r.sync()

    def sync_selection(self) -> None:
        sel = self.arrange.view.selected_track
        for r in self.rows:
            if isinstance(r, TrackHeader):
                if r.track.uid == sel:
                    r.add_css_class("selected")
                else:
                    r.remove_css_class("selected")
                r.sync_annotations()


class TrackHeader(Gtk.Box):
    def __init__(self, arrange: ArrangeView, track: Track, index: int):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.arrange = arrange
        self.track = track
        self.add_css_class("cs-track")
        self.set_size_request(HEADER_W, TRACK_H)
        self.set_hexpand(False)
        self._syncing = False
        self._last_push = 0.0

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)
        swatch = Gtk.Box()
        swatch.set_size_request(4, 16)
        prov = Gtk.CssProvider()
        prov.load_from_string(f"box {{ background: {theme.TRACK_COLORS[index % len(theme.TRACK_COLORS)]}; border-radius: 2px; }}")
        swatch.get_style_context().add_provider(prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        row.append(swatch)
        self.name = Gtk.EditableLabel(text=track.name or f"Track {index + 1}", hexpand=True)
        self.name.add_css_class("cs-track-name")
        self.name.connect("notify::editing", self._name_edited)
        row.append(self.name)
        self.annotation_badge = Gtk.Label(label="", tooltip_text="")
        self.annotation_badge.add_css_class("cs-annotation-badge")
        self.annotation_badge.set_visible(False)
        row.append(self.annotation_badge)
        self.mute = Gtk.ToggleButton(label="M", active=track.mute, tooltip_text="Mute")
        self.mute.add_css_class("cs-mini")
        self.mute.add_css_class("mute")
        self.mute.set_focusable(False)
        self.mute.connect("toggled", self._toggled, "mute")
        self.solo = Gtk.ToggleButton(label="S", active=track.solo, tooltip_text="Solo")
        self.solo.add_css_class("cs-mini")
        self.solo.add_css_class("solo")
        self.solo.set_focusable(False)
        self.solo.connect("toggled", self._toggled, "solo")
        row.append(self.mute)
        row.append(self.solo)
        self.append(row)

        self.vol = self._slider("Vol", 0.0, 2.0, track.vol, self._vol_changed)
        self.pan = self._slider("Pan", -1.0, 1.0, track.pan, self._pan_changed)
        click = Gtk.GestureClick()
        click.set_button(1)
        click.connect("pressed", self._clicked)
        self.add_controller(click)
        self.sync()

    def _clicked(self, _g, _n, _x, _y):
        """Clicking the header (not a control) selects the track."""
        self.arrange.select_track(self.track)

    def _slider(self, label, lo, hi, value, cb):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        lab = Gtk.Label(label=label, xalign=0)
        lab.add_css_class("cs-slider-label")
        row.append(lab)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, 0.01)
        scale.set_value(value)
        scale.set_hexpand(True)
        scale.set_draw_value(False)
        scale.add_css_class("cs-slider")
        scale.set_focusable(False)
        scale.connect("value-changed", cb)
        row.append(scale)
        val = Gtk.Label(xalign=1)
        val.add_css_class("cs-slider-label")
        val.set_size_request(44, -1)
        row.append(val)
        self.append(row)
        row.scale, row.value_label = scale, val
        return row

    def _push_undo(self):
        """Slider drags produce many changes: one undo step per burst."""
        now = time.monotonic()
        if now - self._last_push > 0.8:
            self.arrange.win.history.push()
        self._last_push = now

    def _vol_changed(self, scale):
        if self._syncing:
            return
        self._push_undo()
        self.track.vol = scale.get_value()
        self._labels()
        self.arrange.win.mark_dirty()

    def _pan_changed(self, scale):
        if self._syncing:
            return
        self._push_undo()
        self.track.pan = scale.get_value()
        self._labels()
        self.arrange.win.mark_dirty()

    def _toggled(self, button, which):
        if self._syncing:
            return
        self.arrange.win.history.push()
        setattr(self.track, which, button.get_active())
        self.arrange.win.mark_dirty()
        self.arrange.redraw()

    def _name_edited(self, label, _pspec):
        if self._syncing or label.get_editing():
            return
        new = label.get_text().strip()
        if new and new != self.track.name:
            self.arrange.win.history.push()
            old = self.track.name
            self.track.name = new
            self.arrange.win.annotations.rename_track(old, new)
            self.arrange.win.mark_dirty()
            self.arrange.win.annotations_changed()

    def _labels(self):
        v = self.track.vol
        self.vol.value_label.set_text("-inf" if v <= 0.0005 else f"{20 * math.log10(v):+.1f}")
        p = self.track.pan
        self.pan.value_label.set_text("C" if abs(p) < 0.005 else f"{abs(p) * 100:.0f}{'L' if p < 0 else 'R'}")

    def sync_annotations(self):
        """The badge: how many annotations this track has (whole-track ones in the tooltip)."""
        ns = self.arrange.win.annotations.for_track(self.track.name)
        open_n = [n for n in ns if not n.done]
        self.annotation_badge.set_visible(bool(ns))
        if ns:
            self.annotation_badge.set_text(f"{len(open_n)}/{len(ns)}" if open_n != ns else str(len(ns)))
            self.annotation_badge.set_tooltip_text("\n".join(("✓ " if n.done else "• ") + (n.time_text(True) + " " if n.timed else "") + n.text for n in ns))

    def sync(self):
        self._syncing = True
        try:
            self.vol.scale.set_value(self.track.vol)
            self.pan.scale.set_value(self.track.pan)
            self.mute.set_active(self.track.mute)
            self.solo.set_active(self.track.solo)
            if not self.name.get_editing():
                self.name.set_text(self.track.name)
            self._labels()
            self.sync_annotations()
        finally:
            self._syncing = False
