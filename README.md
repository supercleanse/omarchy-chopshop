# Chopshop

A lean, AI-first multitrack audio arranger for Omarchy. A tiny Reaper: tracks,
waveforms, scrub, chop, move, trim, volume, pan, mute, solo, export. It opens
and saves Reaper `.RPP` projects and preserves everything it doesn't
understand, so a session moves between Reaper and Chopshop without loss.

Annotations are the AI-first part: leave a note on a moment, a range, a
track or the whole song, and it lands in a plain Markdown checklist beside
the project. Tell an AI "read my annotations", let it act on them and tick
them off, and Chopshop picks the changes up live.

![Chopshop with the demo song open: five tracks, an item selected, annotations on the ruler and in the lanes, and the annotations panel](preview.png)

GTK 4 + libadwaita + GStreamer + numpy, on the system Python.

## Features

- **Reaper projects.** Reads `TEMPO`, tracks (`NAME`, `VOLPAN`, `MUTESOLO`) and
  items (`POSITION`, `LENGTH`, `SOFFS`, `VOLPAN`, `FADEIN`/`FADEOUT`, `MUTE`,
  `SOURCE WAVE|MP3|FLAC|VORBIS` + `FILE`). Everything else (FX chains,
  envelopes, GUIDs, notes) is kept verbatim and written back: a Reaper project
  round-trips byte for byte unless you changed something.
- **Arrange view.** Tracks stacked with a header each (name, volume, pan, mute,
  solo), items with waveforms at any zoom, a bars/beats and seconds ruler,
  Ctrl+wheel zoom, Shift+wheel scroll, snap to a beat grid that follows the zoom.
- **Transport.** Space plays and stops, click the ruler to seek, drag the
  playhead to scrub, Home goes to the start. Playback stops at the end.
- **Editing.** Click to select, drag to move (in time and between tracks), drag
  an edge to trim, S splits at the playhead, Delete removes, Ctrl+Z / Ctrl+Shift+Z.
- **Adding audio.** Add audio… (Ctrl+I) or drop WAV/MP3/FLAC/OGG files onto a
  track; dropping below the last track makes a new one. Add track (Ctrl+T).
- **Export.** Export mix… (Ctrl+E) writes a 24-bit WAV of the whole project.
  What you export is exactly what you heard: one mixer serves playback,
  scrubbing and export.
- **Annotations.** A opens a small entry at the playhead; Shift+A opens the
  panel. See below.

## Annotations

Six kinds, one per line in `<project>.RPP.annotations.md` (`[x]` means done,
times are HH:MM:SS.mmm on the project timeline, `[Drums]` is the track's name):

```
- [ ] 00:01:23.456: text                          a point in the song
- [ ] 00:01:23.456-00:01:40.000: text             a range of the song
- [ ] [Drums] 00:01:23.456: text                  a point on one track
- [ ] [Drums] 00:01:23.456-00:01:40.000: text     a range on one track
- [ ] [Drums]: text                               a whole track
- [ ] text                                        the whole project
```

Why this is AI-friendly: it is a plain checklist, one line per item, with the
place encoded in text an agent can parse with one regular expression, and the
same file is the one it ticks off. No API, no database, no export step. The
file is watched: an edit from outside shows up in Chopshop within a second.

- **Making them.** A opens a small entry. With a time range selected (drag on
  the ruler for the song; drag a lane's empty space, or Alt+drag anywhere, for
  one track) the annotation goes on that range. With a track (click its header)
  or an item selected it goes on that track at the playhead; otherwise on the
  song. The panel's + menu adds whole-track and whole-project annotations.
- **Seeing them.** Song annotations are flags and bands in the ruler's top lane
  (and faint dashed lines through the lanes); track annotations are translucent
  tags and bands in their lane. Hover for the text. Track headers show a count.
- **The panel** (Shift+A) lists every annotation: tick, edit the text, delete,
  or click one to jump the playhead and select its range or track.
- **Reaper sees the song ones.** On save they are mirrored into the `.RPP` as
  markers (`MARKER n pos "[ ] text" 0 0`) and regions (`MARKER n start "[ ] text" 1 0`
  + `MARKER n end "" 1`), named with the checkbox so Reaper shows the list too.
  Chopshop rewrites only markers named `[ ] …` / `[x] …`; any other marker or
  region stays exactly as Reaper wrote it and is shown read-only. Track and
  project annotations have no native Reaper home, so they stay in the sidecar.
- Annotations are anchored to the timeline (they don't move with items).
  Renaming a track renames its annotations. The sidecar is written on every
  change, not on project save.

## Keys

| Key | What |
|:--|:--|
| Space | Play / stop |
| Home | Go to the start |
| Click the ruler | Move the playhead |
| Drag the ruler | Select a song range (Shift+drag, or drag the playhead: scrub) |
| Drag a lane's empty space, Alt+drag | Select a range on that track |
| Click an item / a track header | Select it |
| Drag an item / its edge | Move / trim |
| S | Split the selected item at the playhead |
| Delete | Remove the selected item |
| A | New annotation at the playhead / on the selection |
| Shift+A | Annotations panel |
| Ctrl+Z / Ctrl+Shift+Z | Undo / redo |
| Ctrl+wheel, + / −, Ctrl+0 | Zoom (around the pointer), zoom, fit the project |
| Shift+wheel | Scroll in time |
| G | Snap on / off |
| Ctrl+T / Ctrl+I | Add a track / an audio file |
| Ctrl+O / Ctrl+S / Ctrl+Shift+S | Open / save / save as |
| Ctrl+E | Export the mix |
| Esc | Clear the selection and range |
| ? | Shortcuts |

## Install

From the Omarchy plugin marketplace:

    omarchy plugin add https://github.com/SuperCleanse/omarchy-chopshop.git --enable
    ~/.config/omarchy/plugins/supercleanse.chopshop/install.sh

The plugin adds a Chopshop button to the bar (right section; move it with
`omarchy bar move`). Plugins never run install scripts on their own, so the
second line installs the app itself. If you skip it, the first click on the
bar button runs it for you in a terminal.

Or from a clone:

    git clone https://github.com/SuperCleanse/omarchy-chopshop.git
    cd omarchy-chopshop && ./install.sh

`install.sh` installs any missing prerequisites first (asking for your password
via `sudo pacman -S --needed`), then links `~/.local/bin/chopshop`, adds a
launcher entry (Super+Space, and "Open With" for `.RPP` files), the `.RPP` MIME
type and the icon. `./install.sh --check` just lists what is missing. Nothing
runs when the plugin is added or enabled.

Then Super+Space → Chopshop, or:

    chopshop ~/Music/my-song/my-song.RPP

`chopshop` alone opens an empty project. It is a single-instance app: a
second `chopshop other.RPP` opens in the running window.

## Remove

    ./install.sh --uninstall

removes the command, the launcher entry, the MIME type and the icon. The
packages it installed stay (remove them with pacman if you want them gone), as
does `~/.cache/chopshop` (decoded audio; safe to delete at any time) and the
`.chopshop-peaks` files Chopshop writes beside audio files it has shown.

## Dependencies

Arch packages: `python-gobject gtk4 libadwaita gstreamer gst-plugins-base
gst-plugins-good gst-plugin-pipewire gst-libav python-numpy python-cairo`.
GStreamer decodes the audio (WAV, MP3, FLAC, OGG, and whatever gst-libav
adds); PipeWire plays it; numpy mixes it.

## How it works

`chopshop/rpp.py` parses the `.RPP` text into a tree of chunks and lines;
`project.py` maps tracks and items onto that tree and writes known values back
into it on save. `audio.py` decodes each source once with GStreamer into a
float32 file under `~/.cache/chopshop/audio/` and memory-maps it; waveform peaks
(min/max per 256 frames) are kept beside the file as `<file>.chopshop-peaks`
(in the cache when the folder is read-only). `engine.py` mixes the arrangement
with numpy, feeds it to PipeWire through a GStreamer `appsrc`, and renders the
same mix to WAV. `arrange.py` is the cairo-drawn arrange view; `app.py` the
window; `annotations.py` the sidecar model, the Reaper marker mirroring and the
watched store; `annotations_ui.py` the panel and the inline entry.

## Tests

    tests/run.sh      # headless: RPP round-trip, annotations, peaks, mixer, render, silent playback
    tests/shots.sh    # offscreen GUI drive on Broadway; screenshots in docs/shots/
    tests/typing.sh   # types annotations with real key events (Broadway web client + headless Chromium)
    tests/preview.sh  # renders preview.png

Everything runs on a synthetic demo song that `tests/fixtures.py` synthesizes
with numpy (drums, bass, pad, a vocal-ish line, risers), plays through a
`fakesink`, and never opens a window on your desktop: the GUI tests run on
GTK's Broadway backend. `chopshop --fake-data` opens that demo song in a window
with its own app id.

## Limitations and roadmap

Not in 0.3: fade handles, item volume and pan editing in the UI (the values
load, play and save), multiple selection, looping items, record, MIDI, FX,
automation, time-signature changes, tempo maps, undo for annotations (they are
a separate file). Next: fade handles, per-item volume, multi-select, and
AI tools on top of the annotations (ACE-Step for generating and reworking
stems from an annotation's text).

## License

MIT. See LICENSE.
