#!/bin/bash
# Install Chopshop for this user: checks the prerequisites (asks for your
# password if any are missing, via sudo pacman), links the `chopshop` command
# into ~/.local/bin, adds a launcher entry (Super+Space, and "Open With" for
# .RPP files), the .RPP MIME type and the icon. Re-run any time; it only
# (re)writes its own files. Nothing here runs when the plugin is added or
# enabled: it runs only when you run it, or click the bar button.
#
#   ./install.sh              install
#   ./install.sh --check      just report missing prerequisites
#   ./install.sh --uninstall  remove the command, launcher entry and icon
set -euo pipefail

here="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
app=com.blairwilliams.Chopshop
apps=~/.local/share/applications
icons=~/.local/share/icons/hicolor/scalable/apps
mimes=~/.local/share/mime/packages

usage() { sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; }

mode=install
case "${1:-}" in
  "") ;;
  --check) mode=check ;;
  --uninstall) mode=uninstall ;;
  -h|--help) usage; exit 0 ;;
  *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
esac

if [[ $mode == uninstall ]]; then
  rm -f ~/.local/bin/chopshop "$apps/$app.desktop" "$icons/$app.svg" "$mimes/chopshop-rpp.xml"
  update-desktop-database "$apps" 2>/dev/null || true
  update-mime-database ~/.local/share/mime 2>/dev/null || true
  echo "Chopshop uninstalled (the project folder and ~/.cache/chopshop are untouched)."
  exit 0
fi

# Prerequisites: an Arch package per import/binary we need.
declare -A need=(
  [python-gobject]='import gi'
  [gtk4]='import gi; gi.require_version("Gtk","4.0"); from gi.repository import Gtk'
  [libadwaita]='import gi; gi.require_version("Adw","1"); from gi.repository import Adw'
  [gstreamer]='import gi; gi.require_version("Gst","1.0"); from gi.repository import Gst'
  [gst-plugins-base-libs]='import gi; gi.require_version("GstPbutils","1.0"); from gi.repository import GstPbutils'
  [python-cairo]='import cairo'
  [python-numpy]='import numpy'
)
missing=()
for pkg in "${!need[@]}"; do
  python3 -c "${need[$pkg]}" >/dev/null 2>&1 || missing+=("$pkg")
done
for pkg in gst-plugins-base gst-plugins-good gst-plugin-pipewire gst-libav; do
  pacman -Q "$pkg" >/dev/null 2>&1 || missing+=("$pkg")
done
if [[ $mode == check ]]; then
  if ((${#missing[@]})); then echo "missing: ${missing[*]}"; exit 1; fi
  echo "all prerequisites present"; exit 0
fi
if ((${#missing[@]})); then
  echo "Installing missing prerequisites: ${missing[*]}"
  if ! sudo pacman -S --needed "${missing[@]}"; then
    echo "Couldn't install the prerequisites, so Chopshop wasn't installed." >&2
    exit 1
  fi
fi

mkdir -p ~/.local/bin "$apps" "$icons" "$mimes"
ln -sf "$here/bin/chopshop" ~/.local/bin/chopshop
cp "$here/data/icons/hicolor/scalable/apps/$app.svg" "$icons/$app.svg"
cat > "$mimes/chopshop-rpp.xml" <<'XML'
<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="application/x-reaper-project">
    <comment>Reaper project</comment>
    <glob pattern="*.RPP"/>
    <glob pattern="*.rpp"/>
  </mime-type>
</mime-info>
XML
cat > "$apps/$app.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Chopshop
GenericName=Audio Arranger
Comment=Arrange, chop and mix audio tracks; opens Reaper .RPP projects
Exec=$HOME/.local/bin/chopshop %f
Icon=$app
Terminal=false
Categories=AudioVideo;Audio;AudioVideoEditing;
Keywords=audio;music;daw;arrange;mix;reaper;rpp;wav;
MimeType=application/x-reaper-project;
StartupWMClass=$app
DESKTOP
update-mime-database ~/.local/share/mime 2>/dev/null || true
update-desktop-database "$apps" 2>/dev/null || true
gtk4-update-icon-cache -q ~/.local/share/icons/hicolor 2>/dev/null || true

echo "Installed: chopshop (~/.local/bin), launcher entry, icon."
echo "Run: chopshop path/to/project.RPP"
