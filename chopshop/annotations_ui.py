"""Annotations UI: the side panel listing every annotation, and the small inline entry
that A opens at the playhead."""
from __future__ import annotations

import os
import sys

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from .annotations import Annotation  # noqa: E402

PANEL_W = 330


class AnnotationPanel(Gtk.Box):
    """win must offer: annotations (AnnotationStore), arrange, annotations_changed(), new_annotation(timed)."""

    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win
        self.add_css_class("cs-annotations")
        self.set_size_request(PANEL_W, -1)
        self.set_hexpand(False)
        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        head.add_css_class("cs-annotations-head")
        title = Gtk.Label(label="Annotations", xalign=0, hexpand=True)
        title.add_css_class("cs-annotations-title")
        head.append(title)
        self.count = Gtk.Label(label="")
        self.count.add_css_class("cs-dim")
        head.append(self.count)
        add = Gtk.MenuButton(icon_name="list-add-symbolic", tooltip_text="Add an annotation")
        add.add_css_class("cs-btn")
        add.set_focusable(False)
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for label, timed in (("At the playhead / on the range (A)", True), ("On the selected track, no time", False),
                             ("On the whole project", None)):
            b = Gtk.Button(label=label)
            b.add_css_class("flat")
            b.connect("clicked", self._add_clicked, pop, timed)
            box.append(b)
        pop.set_child(box)
        add.set_popover(pop)
        head.append(add)
        close = Gtk.Button.new_from_icon_name("window-close-symbolic")
        close.add_css_class("cs-btn")
        close.add_css_class("flat")
        close.set_tooltip_text("Hide the annotations (Shift+A)")
        close.set_focusable(False)
        close.connect("clicked", lambda *_a: win.toggle_annotation_panel(False))
        head.append(close)
        self.append(head)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list.add_css_class("cs-annotations-list")
        self.list.connect("row-activated", self._activated)
        sw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        sw.set_child(self.list)
        self.append(sw)
        self.hint = Gtk.Label(label="A: annotation at the playhead · drag the ruler or a lane for a range · "
                                    "the list is <project>.RPP.annotations.md", wrap=True, xalign=0)
        self.hint.set_max_width_chars(40)
        self.hint.add_css_class("cs-status")
        self.append(self.hint)
        self.rows: list[AnnotationRow] = []
        self._pending = False

    def _add_clicked(self, _b, pop, timed):
        pop.popdown()
        if timed is None:
            self.win.new_annotation(timed=False, project=True)
        else:
            self.win.new_annotation(timed=timed)

    def _activated(self, _list, row):
        if isinstance(row, AnnotationRow):
            self.win.arrange.jump_to_annotation(row.annotation)

    def editing(self) -> bool:
        return any(isinstance(r, AnnotationRow) and r.text.get_editing() for r in self.rows)

    def rebuild(self) -> None:
        if self.editing():
            # never pull a text field out from under the user; the row's
            # editing-end handler rebuilds afterwards
            self._pending = True
            return
        self._pending = False
        for r in self.rows:
            self.list.remove(r)
        self.rows = []
        annotations = sorted(self.win.annotations.annotations, key=Annotation.sort_key)
        for n in annotations:
            row = AnnotationRow(self, n)
            self.list.append(row)
            self.rows.append(row)
        for m in self.win.foreign_markers():
            row = MarkerRow(m)
            self.list.append(row)
            self.rows.append(row)
        done = sum(1 for n in annotations if n.done)
        self.count.set_text(f"{done}/{len(annotations)} done" if annotations else "")
        if not annotations and not self.win.foreign_markers():
            empty = Gtk.ListBoxRow(activatable=False, selectable=False)
            lab = Gtk.Label(label="No annotations yet. Press A at a spot in the song.", xalign=0, wrap=True,
                            margin_top=8, margin_bottom=8, margin_start=10, margin_end=10)
            lab.add_css_class("cs-dim")
            empty.set_child(lab)
            self.list.append(empty)
            self.rows.append(empty)


class AnnotationRow(Gtk.ListBoxRow):
    def __init__(self, panel: AnnotationPanel, annotation: Annotation):
        super().__init__()
        self.panel = panel
        self.annotation = annotation
        self.add_css_class("cs-annotation-row")
        if annotation.done:
            self.add_css_class("done")
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.check = Gtk.CheckButton(active=annotation.done, valign=Gtk.Align.START)
        self.check.set_focusable(False)
        self.check.connect("toggled", self._toggled)
        box.append(self.check)
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
        scope = annotation.scope_text() + ("  " + annotation.time_text(short=True) if annotation.timed else "")
        self.scope = Gtk.Label(label=scope, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.scope.add_css_class("cs-annotation-scope")
        if annotation.track is not None:
            self.scope.add_css_class("track")
        col.append(self.scope)
        self.text = Gtk.EditableLabel(text=annotation.text, xalign=0)
        self.text.add_css_class("cs-annotation-text")
        self.text.connect("notify::editing", self._edited)
        col.append(self.text)
        box.append(col)
        delete = Gtk.Button.new_from_icon_name("user-trash-symbolic")
        delete.add_css_class("flat")
        delete.add_css_class("cs-btn")
        delete.set_tooltip_text("Delete this annotation")
        delete.set_valign(Gtk.Align.START)
        delete.set_focusable(False)
        delete.connect("clicked", self._delete)
        box.append(delete)
        self.set_child(box)

    def _toggled(self, check):
        self.annotation.done = check.get_active()
        self.panel.win.annotations.changed()
        self.panel.win.annotations_changed()

    def _edited(self, label, _pspec):
        if label.get_editing():
            return
        new = label.get_text().strip()
        if new and new != self.annotation.text:
            self.annotation.text = new
            self.panel.win.annotations.changed()
            GLib.idle_add(self.panel.win.annotations_changed)  # after the label has finished, not from its signal
        elif self.panel._pending:
            GLib.idle_add(self.panel.rebuild)

    def _delete(self, _b):
        self.panel.win.annotations.remove(self.annotation)
        self.panel.win.annotations_changed()


class MarkerRow(Gtk.ListBoxRow):
    """A Reaper marker/region Chopshop doesn't own: shown, not editable."""

    def __init__(self, marker):
        super().__init__(activatable=False)
        self.marker = marker
        self.add_css_class("cs-annotation-row")
        self.add_css_class("foreign")
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        icon = Gtk.Image.new_from_icon_name("flag-symbolic" if not marker.region else "view-continuous-symbolic")
        icon.set_valign(Gtk.Align.START)
        box.append(icon)
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
        from .annotations import fmt_time
        when = fmt_time(marker.start, True) + (f"–{fmt_time(marker.end, True)}" if marker.end is not None else "")
        scope = Gtk.Label(label=f"Reaper {'region' if marker.region else 'marker'}  {when}", xalign=0)
        scope.add_css_class("cs-annotation-scope")
        col.append(scope)
        col.append(Gtk.Label(label=marker.name or "(unnamed)", xalign=0, wrap=True))
        box.append(col)
        self.set_child(box)


class AnnotationEntry(Gtk.Popover):
    """The inline entry A opens: Enter (or clicking away) saves, Escape cancels.

    Gotcha that ate a user's typing: `GLib.idle_add(entry.grab_focus)` keeps
    the idle alive (grab_focus returns True), and every re-grab on a
    Gtk.Entry selects all its text, so each keystroke replaced the last one.
    The idle must return False."""

    def __init__(self, parent: Gtk.Widget, x: float, y: float, title: str, on_done):
        super().__init__()
        self.set_parent(parent)
        self.set_position(Gtk.PositionType.BOTTOM)
        self.set_pointing_to(Gdk.Rectangle(x=int(x), y=int(y), width=1, height=1))
        self.set_autohide(True)
        self.on_done = on_done
        self._done = False
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        lab = Gtk.Label(label=title, xalign=0)
        lab.add_css_class("cs-annotation-scope")
        box.append(lab)
        self.entry = Gtk.Entry(placeholder_text="Annotation… (Enter saves, Esc cancels)", width_chars=36)
        self.entry.connect("activate", self._commit)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._key)
        self.entry.add_controller(keys)
        self._cancelled = False
        if os.environ.get("CHOPSHOP_DEBUG_KEYS"):
            self.entry.connect("changed", lambda e: print(f"entry changed -> {e.get_text()!r}", file=sys.stderr, flush=True))
            self.connect("closed", lambda p: print("popover closed", file=sys.stderr, flush=True))
        box.append(self.entry)
        self.set_child(box)
        self.connect("closed", self._closed)

    def open(self):
        self.popup()

        def focus():
            self.entry.grab_focus()
            return False  # once: a live idle would re-select the text on every tick
        GLib.idle_add(focus)

    def _key(self, _c, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            self._cancelled = True
            self._done = True
            self.popdown()
            self.on_done(None)
            return True
        return False

    def _commit(self, _e):
        if self._done:
            return
        text = self.entry.get_text().strip()
        self._done = True
        self.popdown()
        self.on_done(text or None)

    def _closed(self, _p):
        # clicking away (focus-out) keeps what was typed; Escape already cancelled
        if not self._done:
            self._done = True
            self.on_done(self.entry.get_text().strip() or None)
        GLib.idle_add(self.unparent)
