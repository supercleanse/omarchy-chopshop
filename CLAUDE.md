# Chopshop — dev notes

A lean multitrack audio arranger for Omarchy (Arch + Hyprland). System
`python3` + PyGObject + GTK 4 + libadwaita + GStreamer + PipeWire + numpy.
App id `com.blairwilliams.Chopshop`. Packaged as an Omarchy plugin the same way
as Seerstone (github.com/SuperCleanse/omarchy-seerstone): `manifest.json`, a
bar-widget QML that runs the app or its installer, `install.sh` with
`--check` / `--uninstall`, `bin/<app>` launcher that sets `PYTHONPATH` and runs
`python3 -m chopshop`, Omarchy palette read from
`~/.local/state/omarchy/current/theme/colors.toml`.

## Layout

```
chopshop/rpp.py             .RPP text <-> Chunk/Line tree; unknown lines preserved verbatim
chopshop/project.py         Project/Track/Item over the tree; edits (move/trim/split/delete); History (snapshots)
chopshop/audio.py           GStreamer decode -> float32 cache (memmap); peaks sidecar; pixel_peaks(); Library (bg thread)
chopshop/engine.py          numpy Mixer; appsrc Player (play/stop/seek/scrub); render_wav (24-bit)
chopshop/arrange.py         View (zoom/scroll/selection/range), Ruler, Canvas (cairo), HeadersColumn/TrackHeader
chopshop/annotations.py     Annotation model; <project>.RPP.annotations.md parse/render; Reaper MARKER mirroring; AnnotationStore (watched)
chopshop/annotations_ui.py  AnnotationPanel (tick/edit/delete/jump), AnnotationEntry (the popover A opens)
chopshop/app.py             Window, menus, dialogs, keys, export thread, --render-png / --fake-data / --dev
chopshop/theme.py           palette + CSS (always dark)
tests/fixtures.py           synthetic audio: make_fake_session (mixer tests), make_demo_session (shots, preview, --fake-data)
tests/                      test_rpp.py, test_annotations.py, test_audio.py; shots.py/.sh; keytyping.py + broadway_keys.js + typing.sh; preview.py/.sh
docs/shots/                 screenshots from tests/shots.sh and tests/typing.sh
```

## Engine choice

numpy mixing from memory-mapped float32 sources, pushed into
`appsrc ! audioconvert ! audioresample ! pipewiresink` (not GStreamer Editing
Services). One mixing function serves playback, scrubbing and export, so the
export is exactly what you heard; starting from anywhere is instant (scrubbing
is mixing from where the pointer is); per-track volume/pan/mute/solo are
trivial; and it is all testable without a sound card (`fakesink`). Cost: each
source is decoded once into `~/.cache/chopshop/audio/` (the size of a float32
stereo WAV). Nothing caps that cache yet.

## Annotations design

- Canonical store: `<project>.RPP.annotations.md`, the Seerstone checklist
  convention (`- [ ] HH:MM:SS.mmm: text`) extended with `-END` ranges and a
  `[Track]` prefix; whole-track `- [ ] [Track]: text`; project `- [ ] text`.
  Written atomically on every change; watched with Gio.FileMonitor, debounced
  250 ms, and a reload is skipped when the text equals what we last wrote. A
  legacy `.notes.md` (v0.2) is renamed on open.
- Song annotations are mirrored into the RPP on project save as
  `MARKER <id> <pos> "[ ] text" 0 0` (marker) and `MARKER <id> <start> "[ ] text" 1 0`
  + `MARKER <id> <end> "" 1` (region). Ownership is the `[ ] `/`[x] ` name
  prefix; color stays 0 because RPP color ints are platform-dependent. Marker
  and region ids are separate namespaces; ours continue after the highest
  foreign id. Owned lines are removed and rewritten after the last foreign
  MARKER (else after the last TRACK); foreign ones are untouched and shown gray.
- Ruler drag = song range; Shift+drag or grabbing within 8 px of the playhead =
  scrub; plain click = move the playhead and clear the range. Lane drag on empty
  space (or Alt+drag over items) = track range. Esc clears selection + range.
- Annotations are not in the undo stack (separate file). Track rename calls
  `AnnotationStore.rename_track`; save-as calls `rebind(new_path)`.

## Testing (never on a live desktop)

```
tests/run.sh      # unittest: RPP round-trip incl. unknown chunks, annotations sidecar/markers/live reload, peaks, mixer, render, silent playback
tests/shots.sh    # Broadway GUI drive on the synthetic demo song; writes docs/shots/
tests/typing.sh   # real keystrokes through the Broadway web client (mise playwright + /usr/bin/chromium)
tests/preview.sh  # preview.png
```

GUI testing runs on GTK's Broadway backend only: `gtk4-broadwayd :7`, the app
with `GDK_BACKEND=broadway BROADWAY_DISPLAY=:7`, a separate app id (`.Dev`,
set by `--fake-data`, `--render-png` and `--dev`) so a test can never activate
the real single-instance app, and broadwayd killed by PID afterwards. Never
`pkill -f` with a pattern that also matches your own shell. Screenshots are
in-process (`Window.render_png`: `Gtk.WidgetPaintable.snapshot` ->
`get_renderer().render_texture()` -> `save_to_png`, retried until painted).
Broadway caps the window at 1024 px wide. Audio goes to a `fakesink`
(`--no-audio`). All test material is synthesized by `tests/fixtures.py`.

## Gotchas

- **The annotation entry kept only the last letter typed (v0.2):**
  `GLib.idle_add(entry.grab_focus)` — `grab_focus()` returns True, so GLib kept
  the idle alive and re-ran it every tick, and each re-grab on a Gtk.Entry
  selects all its text, so every keystroke replaced the previous one. The idle
  callback must return False. Programmatic `set_text` tests never see this;
  `tests/typing.sh` types real key events through the Broadway web client and
  checks the sidecar. Run it on its own broadwayd and kill that one afterward: a
  display that had a web client attached reports zero-sized layouts later.
- Single-key shortcuts are inert whenever the focus widget is, or sits inside,
  a text field (`app._in_text_field`). The entry commits on Enter or focus-out
  and Escape cancels; the panel never rebuilds while a row is being edited.
- **Ruler/lanes offset (v0.1):** the header column grew past HEADER_W to its
  natural width while the ruler's corner spacer stayed fixed. A
  `Gtk.SizeGroup(HORIZONTAL)` holds the corner and the header column;
  `ArrangeView.origins()` reports both widgets' window x and the shot drive
  asserts they match.
- **GTK4 hexpand propagates up.** Sliders in the track headers widened the
  whole column; the panel's children widened its hidden `Gtk.Revealer` to a
  third of the window. Set `hexpand(False)` explicitly on the container.
- **Broadway's frame clock doesn't tick offscreen**, so a `Gtk.Revealer`
  transition never completes there; the drives turn `gtk-enable-animations` off.
- A Gtk.Box subclass's `do_size_allocate` is never called: the canvas learns
  its width from the DrawingArea's `resize` signal and the draw func.
- Reaper's default item fades are real: a bare `<ITEM>` has `FADEIN 1 0.01`
  and `FADEOUT 1 0.01`; the mixer applies them, and so must any test reference.
- Byte-for-byte round-trips depend on only rewriting a line when its value
  really changed (`Chunk.set` compares numerically) and never adding a line
  whose value is Reaper's default. Floats are written with 14 significant digits.
- Peaks at >= 256 frames/px come from 256-frame bins; a column covers every bin
  it overlaps. Below that, `pixel_peaks` reduces raw samples.
  `np.minimum.reduceat` with `idx[i] >= idx[i+1]` returns `a[idx[i]]`.
- Undo is whole-project snapshots (`copy.deepcopy`); item/track `uid`s survive
  so the selection stays valid. Slider drags coalesce into one undo per 0.8 s.
- The mixer runs on GStreamer's streaming thread while the UI edits the
  project; it iterates `list(track.items)` copies, so the worst case is one
  stale chunk. `need-data` pushes 2048-frame chunks with `max-bytes` = 3 chunks
  (~140 ms lead); `is-live` so running time starts at play; the playhead is the
  pipeline's `query_position` added to the start time.
- Don't name a test script `typing.py`: run as a script it shadows the stdlib
  module and numpy fails to import.
