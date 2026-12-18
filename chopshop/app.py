"""Chopshop: a lean multitrack audio arranger for Omarchy.

Open a Reaper .RPP project (or start an empty one), lay audio files out on
tracks, move, trim and split them, set each track's volume, pan, mute and
solo, play it back, and export the mix to a 24-bit WAV. Projects are saved
as Reaper .RPP files, with everything Chopshop doesn't understand kept as
it was, so a session moves between Reaper and Chopshop without loss.

Keys: Space play/stop, Home start, click the ruler to seek, drag it to scrub,
S split the selected item at the playhead, Delete remove it, Ctrl+Z / Ctrl+Shift+Z
undo / redo, Ctrl+wheel zoom, Shift+wheel scroll, Ctrl+O / Ctrl+S / Ctrl+Shift+S.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Graphene", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gtk, Pango  # noqa: E402

from . import annotations, audio, engine, theme  # noqa: E402
from .arrange import RULER_H, TRACK_H, ArrangeView, fmt_bars, fmt_time  # noqa: E402
from .annotations import Annotation, AnnotationStore  # noqa: E402
from .annotations_ui import AnnotationEntry, AnnotationPanel  # noqa: E402
from .project import History, Project  # noqa: E402

APP_ID = "com.blairwilliams.Chopshop"
ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "icons")
AUDIO_PATTERNS = ["*.wav", "*.WAV", "*.mp3", "*.MP3", "*.flac", "*.FLAC", "*.ogg", "*.OGG", "*.aif", "*.aiff"]

SHORTCUTS = [
    ("Space", "Play / stop"),
    ("Home", "Go to the start"),
    ("Click the ruler", "Move the playhead"),
    ("Drag the ruler", "Scrub"),
    ("Click an item", "Select it (click empty space: move the playhead there)"),
    ("Drag an item", "Move it in time, or onto another track"),
    ("Drag an item's edge", "Trim its start or end"),
    ("S", "Split the selected item at the playhead"),
    ("Delete", "Remove the selected item"),
    ("Ctrl+Z / Ctrl+Shift+Z", "Undo / redo"),
    ("Drag the ruler", "Select a time range in the song (Shift+drag, or drag the playhead: scrub)"),
    ("Drag a lane's empty space (Alt+drag anywhere)", "Select a time range on that track"),
    ("Click a track header", "Select the track"),
    ("A", "New annotation at the playhead: on the selected range, track or item's track, else the song"),
    ("Shift+A", "Show / hide the annotations panel"),
    ("Esc", "Clear the selection and range"),
    ("Ctrl+wheel", "Zoom (around the pointer)"),
    ("Shift+wheel", "Scroll in time"),
    ("+ / −  (Ctrl+0)", "Zoom in / out (fit the project)"),
    ("G", "Snap to grid on / off"),
    ("Ctrl+T", "Add a track"),
    ("Ctrl+I", "Add an audio file"),
    ("Ctrl+O / Ctrl+S / Ctrl+Shift+S", "Open / save / save as"),
    ("Ctrl+E", "Export the mix to a 24-bit WAV"),
    ("?", "These shortcuts"),
]


def _in_text_field(focus) -> bool:
    """True when the focus widget is a text field or lives inside one (an
    Entry's Text, an EditableLabel being edited, a SpinButton, a popover entry)."""
    w = focus
    while w is not None:
        if isinstance(w, (Gtk.Text, Gtk.Entry, Gtk.SpinButton, Gtk.TextView, Gtk.Popover)):
            return True
        if isinstance(w, Gtk.EditableLabel) and w.get_editing():
            return True
        w = w.get_parent()
    return False


def icon_button(icon: str, tooltip: str, cb=None, *css) -> Gtk.Button:
    b = Gtk.Button.new_from_icon_name(icon)
    b.add_css_class("cs-btn")
    for c in css:
        b.add_css_class(c)
    b.set_tooltip_text(tooltip)
    b.set_focusable(False)
    if cb:
        b.connect("clicked", lambda *_a: cb())
    return b


class Window(Adw.ApplicationWindow):
    def __init__(self, app: App):
        super().__init__(application=app, title="Chopshop")
        self.app = app
        self.pal = app.pal
        self.sink = "fakesink" if app.opts.no_audio else "pipewiresink"
        self.project = Project.new()
        self.history = History(self.project)
        self.rate = audio.DEFAULT_RATE
        self.library = audio.Library(self.rate, on_ready=self._source_ready)
        self.player = engine.Player(engine.Mixer(self.project, self.library, self.rate), sink=self.sink)
        self.annotations = AnnotationStore(on_change=self._annotations_reloaded)
        self._entry: AnnotationEntry | None = None
        self.dirty = False
        self._tick = None
        self._exporting = False
        self.set_icon_name(APP_ID)
        self.set_default_size(1280, 760)
        self._build()
        self._actions()
        self.arrange.refresh()
        self._update_title()

    # -- ui ----------------------------------------------------------------
    def _build(self):
        tv = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.pack_start(icon_button("document-open-symbolic", "Open a project (Ctrl+O)", self.open_dialog))
        header.pack_start(icon_button("document-save-symbolic", "Save (Ctrl+S)", self.save))
        self.title_label = Gtk.Label(label="Chopshop")
        self.title_label.add_css_class("title")
        header.set_title_widget(self.title_label)
        menu = Gio.Menu()
        s1 = Gio.Menu()
        s1.append("New project", "win.new")
        s1.append("Open…", "win.open")
        s1.append("Save", "win.save")
        s1.append("Save as…", "win.save-as")
        menu.append_section(None, s1)
        s2 = Gio.Menu()
        s2.append("Add track", "win.add-track")
        s2.append("Add audio file…", "win.add-audio")
        s2.append("Export mix…", "win.export")
        menu.append_section(None, s2)
        s3 = Gio.Menu()
        s3.append("Keyboard shortcuts", "win.shortcuts")
        s3.append("Quit", "win.quit")
        menu.append_section(None, s3)
        mb = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu")
        mb.set_focusable(False)
        header.pack_end(mb)
        header.pack_end(icon_button("document-send-symbolic", "Export mix to WAV (Ctrl+E)", self.export_dialog))
        self.annotations_btn = Gtk.ToggleButton(icon_name="accessories-text-editor-symbolic", tooltip_text="Annotations (Shift+A)")
        self.annotations_btn.add_css_class("cs-btn")
        self.annotations_btn.set_focusable(False)
        self.annotations_btn.connect("toggled", lambda b: self.toggle_annotation_panel(b.get_active()))
        header.pack_end(self.annotations_btn)
        tv.add_top_bar(header)

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        bar.add_css_class("cs-transport")
        bar.append(icon_button("media-skip-backward-symbolic", "Go to start (Home)", self.go_home))
        self.play_btn = icon_button("media-playback-start-symbolic", "Play / stop (Space)", self.toggle_play, "play")
        bar.append(self.play_btn)
        self.time_label = Gtk.Label(label="1.1.00")
        self.time_label.add_css_class("cs-time")
        self.time_label.set_size_request(90, -1)
        bar.append(self.time_label)
        self.secs_label = Gtk.Label(label="00:00.000")
        self.secs_label.add_css_class("cs-time-dim")
        bar.append(self.secs_label)
        bar.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_start=4, margin_end=4))
        bpm_lab = Gtk.Label(label="BPM")
        bpm_lab.add_css_class("cs-dim")
        bar.append(bpm_lab)
        self.bpm = Gtk.SpinButton.new_with_range(20, 400, 1)
        self.bpm.set_digits(2)
        self.bpm.add_css_class("cs-spin")
        self.bpm.set_value(self.project.bpm)
        self.bpm.connect("value-changed", self._bpm_changed)
        bar.append(self.bpm)
        self.snap_btn = Gtk.ToggleButton(label="Snap", active=True, tooltip_text="Snap to the beat grid (G)")
        self.snap_btn.add_css_class("cs-mini")
        self.snap_btn.add_css_class("snap")
        self.snap_btn.set_focusable(False)
        self.snap_btn.connect("toggled", self._snap_toggled)
        bar.append(self.snap_btn)
        spacer = Gtk.Box(hexpand=True)
        bar.append(spacer)
        bar.append(icon_button("zoom-out-symbolic", "Zoom out (−)", lambda: self.arrange.zoom(0.7)))
        bar.append(icon_button("zoom-fit-best-symbolic", "Fit the project (Ctrl+0)", lambda: self.arrange.fit()))
        bar.append(icon_button("zoom-in-symbolic", "Zoom in (+)", lambda: self.arrange.zoom(1.4)))
        bar.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_start=4, margin_end=4))
        add_audio = Gtk.Button(label="Add audio…", tooltip_text="Add an audio file at the playhead (Ctrl+I)")
        add_audio.add_css_class("cs-btn")
        add_audio.set_focusable(False)
        add_audio.connect("clicked", lambda *_a: self.add_audio_dialog())
        bar.append(add_audio)
        add_track = Gtk.Button(label="Add track", tooltip_text="Add a track (Ctrl+T)")
        add_track.add_css_class("cs-btn")
        add_track.set_focusable(False)
        add_track.connect("clicked", lambda *_a: self.add_track())
        bar.append(add_track)
        tv.add_top_bar(bar)

        self.arrange = ArrangeView(self)
        self.panel = AnnotationPanel(self)
        self.annotations_revealer = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT, reveal_child=False)
        self.annotations_revealer.set_child(self.panel)
        # Explicit, or the panel's hexpand children propagate up and the box
        # hands the hidden revealer a third of the window (see CLAUDE.md).
        self.annotations_revealer.set_hexpand(False)
        main = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        main.append(self.arrange)
        main.append(self.annotations_revealer)
        self.arrange.set_hexpand(True)
        self.toast = Adw.ToastOverlay()
        self.toast.set_child(main)
        tv.set_content(self.toast)

        status = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        status.add_css_class("cs-status")
        self.status_label = Gtk.Label(label="", xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        status.append(self.status_label)
        self.progress = Gtk.ProgressBar(visible=False, valign=Gtk.Align.CENTER)
        self.progress.set_size_request(160, -1)
        status.append(self.progress)
        self.hint_label = Gtk.Label(label="Space play · S split · Del delete · Ctrl+wheel zoom · ? help", xalign=1)
        status.append(self.hint_label)
        tv.add_bottom_bar(status)
        self.set_content(tv)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)
        self.connect("close-request", self._close_request)

    def _actions(self):
        for name, cb, accel in [
            ("new", self.new_project, "<Control>n"), ("open", self.open_dialog, "<Control>o"),
            ("save", self.save, "<Control>s"), ("save-as", self.save_as_dialog, "<Control><Shift>s"),
            ("add-track", self.add_track, "<Control>t"), ("add-audio", self.add_audio_dialog, "<Control>i"),
            ("export", self.export_dialog, "<Control>e"), ("shortcuts", self.show_shortcuts, None),
            ("quit", self.close, "<Control>q"), ("undo", self.undo, "<Control>z"),
            ("redo", self.redo, "<Control><Shift>z"),
        ]:
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda _a, _p, cb=cb: cb())
            self.add_action(a)
            if accel:
                self.app.set_accels_for_action("win." + name, [accel])

    def _key(self, _c, keyval, _code, state):
        k = Gdk.keyval_name(keyval) or ""
        ctrl = state & Gdk.ModifierType.CONTROL_MASK
        focus = self.get_focus()
        if _in_text_field(focus):
            return False  # typing: every single-key shortcut is inert
        if os.environ.get("CHOPSHOP_DEBUG_KEYS"):
            print(f"key {k!r} focus={type(focus).__name__ if focus else None} entry={self._entry is not None} "
                  f"entry_text={self._entry.entry.get_text()!r} entry_focus={self._entry.entry.has_focus()}"
                  if self._entry else f"key {k!r} focus={type(focus).__name__ if focus else None} entry=None", file=sys.stderr, flush=True)
        if ctrl:
            if k == "0":
                self.arrange.fit()
                return True
            return False
        if k == "space":
            self.toggle_play()
        elif k == "Home":
            self.go_home()
        elif k in ("s", "S"):
            self.arrange.split_selected()
        elif k in ("Delete", "BackSpace"):
            self.arrange.delete_selected()
        elif k in ("plus", "equal", "KP_Add"):
            self.arrange.zoom(1.4)
        elif k in ("minus", "KP_Subtract"):
            self.arrange.zoom(0.7)
        elif k in ("g", "G"):
            self.snap_btn.set_active(not self.snap_btn.get_active())
        elif k == "a":
            self.new_annotation(timed=True)
        elif k == "A":
            self.toggle_annotation_panel()
        elif k in ("question", "F1"):
            self.show_shortcuts()
        elif k == "Escape":
            self.arrange.clear_selection()
        else:
            return False
        return True

    # -- project -----------------------------------------------------------
    def load_project(self, path: str) -> bool:
        try:
            project = Project.load(path)
        except Exception as e:
            self.notify_text(f"Can't open {os.path.basename(path)}: {e}")
            return False
        self.player.close()
        self.project = project
        self.history = History(project)
        first = next((project.resolve(it.file) for t in project.tracks for it in t.items if it.file), None)
        self.rate = audio.probe_rate(first) if first and os.path.exists(first) else audio.DEFAULT_RATE
        self.library.set_rate(self.rate)
        self.player = engine.Player(engine.Mixer(project, self.library, self.rate), sink=self.sink)
        for t in project.tracks:
            for it in t.items:
                self.library.get(project.resolve(it.file))
        self.dirty = False
        self.arrange.view.selected = None
        self.arrange.view.selected_track = None
        self.arrange.view.range = None
        self.arrange.view.scroll = 0.0
        self.annotations.bind(project.path, fallback=annotations.annotations_from_markers(project.root))
        self.bpm.set_value(project.bpm)
        self.arrange.refresh()
        self.arrange.fit()
        self._update_title()
        self.time_changed()
        self.annotations_changed()
        self.set_status(f"{len(project.tracks)} tracks · {project.bpm:g} BPM · {fmt_time(project.length())} · {self.rate} Hz")
        return True

    def new_project(self):
        def go():
            self.player.close()
            self.project = Project.new()
            self.project.add_track("Track 1")
            self.history = History(self.project)
            self.rate = audio.DEFAULT_RATE
            self.library.set_rate(self.rate)
            self.player = engine.Player(engine.Mixer(self.project, self.library, self.rate), sink=self.sink)
            self.dirty = False
            self.arrange.view.selected = None
            self.arrange.view.selected_track = None
            self.arrange.view.range = None
            self.annotations.bind(None)
            self.bpm.set_value(self.project.bpm)
            self.arrange.refresh()
            self.arrange.fit()
            self._update_title()
            self.time_changed()
            self.annotations_changed()
        self.confirm_discard(go)

    def mark_dirty(self):
        self.dirty = True
        self._update_title()
        self.arrange.redraw()

    def _update_title(self):
        t = self.project.title + (" •" if self.dirty else "")
        self.title_label.set_text(t)
        self.set_title(f"{t} — Chopshop")

    def set_status(self, text: str):
        self.status_label.set_text(text)

    def notify_text(self, text: str):
        self.toast.add_toast(Adw.Toast(title=text, timeout=4))

    def _source_ready(self, src):
        GLib.idle_add(self._source_ready_cb, src)

    def _source_ready_cb(self, src):
        if src.error:
            self.notify_text(f"Can't read {os.path.basename(src.path)}: {src.error}")
        self.arrange.redraw()
        return False

    def _bpm_changed(self, spin):
        v = spin.get_value()
        if abs(v - self.project.bpm) > 1e-9:
            self.history.push()
            self.project.bpm = v
            self.mark_dirty()
            self.time_changed()

    def _snap_toggled(self, btn):
        self.arrange.view.snap = btn.get_active()

    def undo(self):
        if self.history.undo():
            self._after_history()

    def redo(self):
        if self.history.redo():
            self._after_history()

    def _after_history(self):
        self.dirty = True
        self.bpm.set_value(self.project.bpm)
        self.arrange.refresh()
        self.annotations_changed()
        self._update_title()
        found = self.arrange.selected_item()
        self.set_status(self.arrange.describe(found[1]) if found else "")

    # -- transport ---------------------------------------------------------
    def toggle_play(self):
        if self.player.playing:
            self.player.stop()
        else:
            self.player.play()
        self._playing_changed()

    def _playing_changed(self):
        """Keep the play button and the 33 ms playhead timer in step with the player."""
        playing = self.player.playing and not self.player.scrubbing
        self.play_btn.set_icon_name("media-playback-stop-symbolic" if playing else "media-playback-start-symbolic")
        if playing:
            self.play_btn.add_css_class("playing")
        else:
            self.play_btn.remove_css_class("playing")
        if playing and self._tick is None:
            self._tick = GLib.timeout_add(33, self._on_tick)
        elif not playing and self._tick is not None:
            GLib.source_remove(self._tick)
            self._tick = None
        self.time_changed()

    playing_changed = _playing_changed

    def _on_tick(self):
        if not self.player.playing or self.player.scrubbing:
            self._tick = None
            self._playing_changed()
            return False
        t = self.player.current()
        self.arrange.ensure_visible(t)
        self.time_changed()
        return True

    def go_home(self):
        self.set_position(0.0)
        self.arrange.scroll_to(0.0)

    def set_position(self, t: float):
        self.player.seek(t)
        self.time_changed()

    def time_changed(self):
        t = self.player.current()
        self.time_label.set_text(fmt_bars(t, self.project.beat, self.project.bar))
        self.secs_label.set_text(fmt_time(t))
        self.arrange.redraw()

    # -- tracks and files --------------------------------------------------
    def add_track(self):
        self.history.push()
        self.project.add_track()
        self.mark_dirty()
        self.arrange.refresh()

    def add_files(self, paths: list[str], track_index: int, t: float):
        """Add each file as an item at t on the track (a new one when
        track_index is -1), each after the previous."""
        if not paths:
            return
        self.history.push()
        if track_index < 0 or not self.project.tracks:
            track = self.project.add_track(os.path.splitext(os.path.basename(paths[0]))[0])
        else:
            track = self.project.tracks[track_index]
        if not any(it.file for tr in self.project.tracks for it in tr.items):
            # the first audio in an empty project sets its sample rate
            rate = audio.probe_rate(paths[0])
            if rate != self.rate:
                self.rate = rate
                self.library.set_rate(rate)
                self.player.close()
                self.player = engine.Player(engine.Mixer(self.project, self.library, self.rate), sink=self.sink)
        pos = max(0.0, t)
        last = None
        for path in paths:
            src = self.library.load_sync(path)
            if src.error:
                self.notify_text(f"Can't read {os.path.basename(path)}: {src.error}")
                continue
            last = self.project.add_item(track, path, pos, max(src.duration, 0.05))
            pos += last.length
        self.mark_dirty()
        self.arrange.refresh()
        self.arrange.select(last)

    def add_audio_dialog(self):
        dlg = Gtk.FileDialog(title="Add audio file")
        f = Gtk.FileFilter()
        f.set_name("Audio")
        for pat in AUDIO_PATTERNS:
            f.add_pattern(pat)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(f)
        dlg.set_filters(filters)
        dlg.set_default_filter(f)
        if self.project.path:
            dlg.set_initial_folder(Gio.File.new_for_path(self.project.dir))

        def done(d, res):
            try:
                files = d.open_multiple_finish(res)
            except GLib.Error:
                return
            paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
            paths = [p for p in paths if p]
            found = self.arrange.selected_item()
            idx = self.project.tracks.index(found[0]) if found else (0 if self.project.tracks else -1)
            self.add_files(paths, idx, self.player.current())
        dlg.open_multiple(self, None, done)

    # -- open / save -------------------------------------------------------
    def _rpp_filters(self):
        f = Gtk.FileFilter()
        f.set_name("Reaper project (*.RPP)")
        f.add_pattern("*.RPP")
        f.add_pattern("*.rpp")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(f)
        return filters, f

    def open_dialog(self):
        def go():
            dlg = Gtk.FileDialog(title="Open project")
            filters, f = self._rpp_filters()
            dlg.set_filters(filters)
            dlg.set_default_filter(f)
            if self.project.path:
                dlg.set_initial_folder(Gio.File.new_for_path(self.project.dir))

            def done(d, res):
                try:
                    file = d.open_finish(res)
                except GLib.Error:
                    return
                if file and file.get_path():
                    self.load_project(file.get_path())
            dlg.open(self, None, done)
        self.confirm_discard(go)

    def save(self):
        if not self.project.path:
            self.save_as_dialog()
            return
        try:
            self.annotations.sync_to_project(self.project.root)
            self.project.save()
        except OSError as e:
            self.notify_text(f"Couldn't save: {e}")
            return
        self.dirty = False
        self._update_title()
        self.set_status(f"Saved {self.project.path}")

    def save_as_dialog(self, then=None):
        dlg = Gtk.FileDialog(title="Save project as")
        filters, f = self._rpp_filters()
        dlg.set_filters(filters)
        dlg.set_default_filter(f)
        dlg.set_initial_name((self.project.title if self.project.path else "untitled") + ".RPP")
        if self.project.path:
            dlg.set_initial_folder(Gio.File.new_for_path(self.project.dir))

        def done(d, res):
            try:
                file = d.save_finish(res)
            except GLib.Error:
                return
            path = file.get_path() if file else None
            if not path:
                return
            if not path.lower().endswith(".rpp"):
                path += ".RPP"
            try:
                self.annotations.sync_to_project(self.project.root)
                self.project.save(path)
            except OSError as e:
                self.notify_text(f"Couldn't save: {e}")
                return
            if self.annotations.project_path != self.project.path:
                self.annotations.rebind(self.project.path)
            self.dirty = False
            self._update_title()
            self.set_status(f"Saved {path}")
            if then:
                then()
        dlg.save(self, None, done)

    def confirm_discard(self, go):
        """Run go() now, or after asking about unsaved edits."""
        if not self.dirty:
            go()
            return
        dlg = Adw.AlertDialog(heading="Unsaved changes", body=f"Save the changes to {self.project.title}?")
        dlg.add_response("discard", "Discard")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("save", "Save")
        dlg.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("save")
        dlg.set_close_response("cancel")

        def on_response(_d, r):
            if r == "discard":
                self.dirty = False
                go()
            elif r == "save":
                if self.project.path:
                    self.save()
                    if not self.dirty:
                        go()
                else:
                    self.save_as_dialog(then=go)
        dlg.connect("response", on_response)
        dlg.present(self)

    def _close_request(self, _w):
        if self._exporting:
            self.notify_text("Still exporting…")
            return True
        if not self.dirty:
            self.player.close()
            self.annotations.close()
            return False
        self.confirm_discard(self._force_close)
        return True

    def _force_close(self):
        self.dirty = False
        self.player.close()
        self.annotations.close()
        self.close()

    # -- annotations -------------------------------------------------------------
    def foreign_markers(self):
        """Reaper markers/regions in the project that Chopshop doesn't own."""
        return annotations.foreign_markers(self.project.root)

    def annotations_changed(self):
        """After any change to the annotations list (ours or from disk)."""
        self.panel.rebuild()
        self.arrange.headers.sync_selection()
        self.arrange.redraw()

    def _annotations_reloaded(self):
        self.annotations_changed()
        self.set_status("Annotations reloaded from " + os.path.basename(annotations.annotations_path(self.project.path or "")))

    def toggle_annotation_panel(self, show: bool | None = None):
        if show is None:
            show = not self.annotations_revealer.get_reveal_child()
        self.annotations_revealer.set_reveal_child(show)
        if self.annotations_btn.get_active() != show:
            self.annotations_btn.set_active(show)

    def new_annotation(self, timed: bool = True, project: bool = False, text: str | None = None):
        """Open the inline entry for an annotation where the selection puts it
        (see ArrangeView.annotation_scope); `text` skips the entry (tests)."""
        if self._entry is not None:
            return None
        annotation = Annotation("") if project else self.arrange.annotation_scope(timed)
        if annotation.timed:
            self.arrange.ensure_visible(annotation.start)
        v = self.arrange.view
        if annotation.timed and annotation.track is not None:
            idx = next((i for i, t in enumerate(self.project.tracks) if t.name == annotation.track), 0)
            parent, x, y = self.arrange.canvas, v.t2x(annotation.start), idx * TRACK_H + TRACK_H - 10
        elif annotation.timed:
            parent, x, y = self.arrange.ruler, v.t2x(annotation.start), RULER_H - 2
        elif annotation.track is not None:
            idx = next((i for i, t in enumerate(self.project.tracks) if t.name == annotation.track), 0)
            parent, x, y = self.arrange.canvas, 8, idx * TRACK_H + 20
        else:
            parent, x, y = self.arrange.ruler, 8, RULER_H - 2
        where = annotation.scope_text() + (" " + annotation.time_text(short=True) if annotation.timed else "")

        def done(value):
            self._entry = None
            if value:
                annotation.text = value
                self.annotations.add(annotation)
                self.annotations_changed()
                self.set_status(f"Annotation added: {where}: {value}")
                if not self.project.path:
                    self.notify_text("Annotations are kept in memory until the project is saved")
        if text is not None:
            done(text)
            return annotation
        self._entry = AnnotationEntry(parent, x, y, f"Annotation on {where}", done)
        self._entry.open()
        return annotation

    # -- export ------------------------------------------------------------
    def export_dialog(self):
        if self._exporting:
            return
        if self.project.length() <= 0:
            self.notify_text("Nothing to export: the project is empty")
            return
        dlg = Gtk.FileDialog(title="Export mix to WAV")
        f = Gtk.FileFilter()
        f.set_name("WAV")
        f.add_pattern("*.wav")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(f)
        dlg.set_filters(filters)
        dlg.set_initial_name(self.project.title + "-mix.wav")
        if self.project.path:
            dlg.set_initial_folder(Gio.File.new_for_path(self.project.dir))

        def done(d, res):
            try:
                file = d.save_finish(res)
            except GLib.Error:
                return
            path = file.get_path() if file else None
            if path:
                if not path.lower().endswith(".wav"):
                    path += ".wav"
                self.export(path)
        dlg.save(self, None, done)

    def export(self, path: str, on_done=None):
        """Render the mix to path on a worker thread."""
        self.player.stop()
        self._playing_changed()
        self._exporting = True
        self.progress.set_visible(True)
        self.progress.set_fraction(0)
        self.set_status("Exporting " + os.path.basename(path))
        for t in self.project.tracks:
            for it in t.items:
                self.library.get(self.project.resolve(it.file))
        mixer = engine.Mixer(self.project.snapshot(), self.library, self.rate)

        def progress(frac):
            GLib.idle_add(self.progress.set_fraction, frac)
            return True

        def work():
            err = None
            try:
                self.library.wait()
                engine.render_wav(mixer, path, progress=progress)
            except Exception as e:  # report, don't crash
                err = str(e)
            GLib.idle_add(finish, err)

        def finish(err):
            self._exporting = False
            self.progress.set_visible(False)
            if err:
                self.notify_text(f"Export failed: {err}")
                self.set_status("Export failed")
            else:
                self.notify_text(f"Exported {os.path.basename(path)}")
                self.set_status(f"Exported {path}")
            if on_done:
                on_done(err)
            return False
        threading.Thread(target=work, name="chopshop-export", daemon=True).start()

    # -- help --------------------------------------------------------------
    def show_shortcuts(self):
        dlg = Adw.Dialog(title="Keyboard shortcuts", content_width=560)
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        grid = Gtk.Grid(row_spacing=4, column_spacing=18, margin_top=10, margin_bottom=14, margin_start=16, margin_end=16)
        for i, (k, what) in enumerate(SHORTCUTS):
            kl = Gtk.Label(label=k, xalign=1)
            kl.add_css_class("cs-time-dim")
            grid.attach(kl, 0, i, 1, 1)
            grid.attach(Gtk.Label(label=what, xalign=0, wrap=True), 1, i, 1, 1)
        sw = Gtk.ScrolledWindow(propagate_natural_height=True, max_content_height=600)
        sw.set_child(grid)
        tv.set_content(sw)
        dlg.set_child(tv)
        dlg.present(self)

    # -- dev: offscreen screenshot -------------------------------------------
    def render_png(self, path: str, cb=None, tries: int = 0) -> bool:
        w, h = self.get_width(), self.get_height()
        paintable = Gtk.WidgetPaintable.new(self)
        snap = Gtk.Snapshot()
        paintable.snapshot(snap, w, h)
        node = snap.to_node()
        if node is None or w < 2:
            if tries < 30:
                GLib.timeout_add(200, self.render_png, path, cb, tries + 1)
                return False
            print(f"render failed: the window never painted ({path})", file=sys.stderr)
            if cb:
                cb(False)
            return False
        tex = self.get_renderer().render_texture(node, Graphene.Rect().init(0, 0, w, h))
        tex.save_to_png(path)
        print(f"rendered {path} ({w}x{h})")
        if cb:
            cb(True)
        return False


class App(Adw.Application):
    def __init__(self, opts):
        dev = bool(opts.render_png or opts.fake_data or getattr(opts, "dev", False))
        super().__init__(application_id=APP_ID + (".Dev" if dev else ""),
                         flags=Gio.ApplicationFlags.HANDLES_OPEN | (Gio.ApplicationFlags.NON_UNIQUE if dev else 0))
        self.opts = opts
        self.pal = theme.FALLBACK if opts.dark else theme.load_palette()
        self.css = Gtk.CssProvider()
        self.win: Window | None = None
        GLib.set_application_name("Chopshop")

    def do_startup(self):
        Adw.Application.do_startup(self)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        Gtk.Window.set_default_icon_name(APP_ID)
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(os.path.normpath(ICON_DIR))
        self.css.load_from_string(theme.build_css(self.pal))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self.css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        if self.opts.render_png:
            Gtk.Settings.get_default().set_property("gtk-enable-animations", False)

    def do_activate(self):
        self._open(None)

    def do_open(self, files, _n, _hint):
        self._open(files[0].get_path() if files else None)

    def _open(self, path):
        if self.win is None:
            self.win = Window(self)
            if self.opts.size:
                w, h = (int(v) for v in self.opts.size.lower().split("x"))
                self.win.set_default_size(w, h)
            if self.opts.fake_data:
                d = tempfile.mkdtemp(prefix="chopshop-fake-")
                from tests.fixtures import make_demo_session
                path = make_demo_session(d)
            if path:
                self.win.load_project(path)
            else:
                self.win.project.add_track("Track 1")
                self.win.arrange.refresh()
            self.win.present()
            if self.opts.render_png:
                GLib.timeout_add(int(self.opts.render_delay), self._render)
        elif path:
            self.win.confirm_discard(lambda: self.win.load_project(path))
            self.win.present()

    def _render(self):
        def done(_ok):
            self.win.player.close()
            self.quit()
        self.win.render_png(self.opts.render_png, done)
        return False


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="chopshop", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("path", nargs="?", help="a Reaper .RPP project to open")
    p.add_argument("--no-audio", action="store_true", help="play to a fakesink (tests: nothing audible)")
    p.add_argument("--fake-data", action="store_true", help="dev: open the synthetic demo song (separate app id)")
    p.add_argument("--dev", action="store_true", help="dev: separate, non-unique app id (tests)")
    p.add_argument("--render-png", metavar="PATH", help="dev: render the window to a PNG and quit")
    p.add_argument("--size", help="dev: window size, e.g. 1280x760")
    p.add_argument("--dark", action="store_true", help="dev: the fallback dark palette instead of the Omarchy theme")
    p.add_argument("--render-delay", default="1200", help="dev: ms to wait before rendering")
    opts = p.parse_args(argv)
    if opts.path and not os.path.exists(os.path.expanduser(opts.path)):
        print(f"chopshop: not found: {opts.path}", file=sys.stderr)
        return 1
    if opts.fake_data:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    app = App(opts)
    args = [sys.argv[0]] + ([os.path.abspath(os.path.expanduser(opts.path))] if opts.path else [])
    return app.run(args)
