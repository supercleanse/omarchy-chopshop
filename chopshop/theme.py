"""Omarchy look: colors from the active theme's colors.toml (Matte Black
when none can be read), and the stylesheet built from them. Always dark."""
from __future__ import annotations

import os
import re
import tomllib

CURRENT_COLORS = os.path.expanduser("~/.local/state/omarchy/current/theme/colors.toml")

# Matte Black, used when no Omarchy theme can be read (or with --dark).
FALLBACK = {
    "accent": "#e68e0d", "background": "#121212", "lighter_background": "#1e1e1e",
    "dark_background": "#0d0d0d", "darker_background": "#090909", "selection": "#2a2a2a", "muted": "#333333",
    "foreground": "#bebebe", "light_foreground": "#8a8a8d", "dark_foreground": "#555555", "red": "#D35F5F",
    "green": "#8fbf5a", "blue": "#5a8fbf", "yellow": "#e0b040",
}

# Item colors by track, cycling (hue only; drawn with the theme's alpha).
TRACK_COLORS = ["#4f8fd6", "#d6894f", "#5fb57a", "#c25fb5", "#d6c04f", "#5fb5b0", "#b56a5f", "#8a6fd6"]


def load_palette(path: str = CURRENT_COLORS) -> dict:
    pal = dict(FALLBACK)
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
        pal.update({k: v for k, v in data.items() if isinstance(v, str) and _is_hex(v)})
    except (OSError, tomllib.TOMLDecodeError):
        pass
    return pal


def _is_hex(v) -> bool:
    return isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v) is not None


def rgb(hex_color: str) -> tuple[float, float, float]:
    h = hex_color.lstrip("#")[:6]
    try:
        return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return (0.5, 0.5, 0.5)


def mix(a: str, b: str, t: float) -> str:
    ra, rb = rgb(a), rgb(b)
    return "#" + "".join(f"{int(round((x + (y - x) * t) * 255)):02x}" for x, y in zip(ra, rb))


def build_css(pal: dict) -> str:
    bg, fg = pal["background"], pal["foreground"]
    panel = pal.get("lighter_background", mix(bg, fg, 0.06))
    dark = pal.get("dark_background", mix(bg, "#000000", 0.3))
    accent = pal["accent"]
    muted = pal.get("muted", mix(bg, fg, 0.15))
    dim = pal.get("light_foreground", mix(fg, bg, 0.4))
    return f"""
    window, .background {{ background: {bg}; color: {fg}; }}
    headerbar, .toolbar {{ background: {dark}; color: {fg}; box-shadow: none; border-bottom: 1px solid {muted}; min-height: 34px; }}
    headerbar {{ padding: 0 4px; }}
    .cs-transport {{ background: {dark}; border-bottom: 1px solid {muted}; padding: 3px 6px; }}
    .cs-status {{ background: {dark}; border-top: 1px solid {muted}; padding: 2px 8px; font-size: 12px; color: {dim}; }}
    .cs-time {{ font-family: monospace; font-size: 14px; font-weight: bold; color: {fg}; padding: 0 8px; }}
    .cs-time-dim {{ font-family: monospace; font-size: 12px; color: {dim}; padding: 0 6px; }}
    .cs-headers {{ background: {panel}; border-right: 1px solid {muted}; }}
    .cs-track {{ border-bottom: 1px solid {muted}; padding: 3px 6px; }}
    .cs-track-name {{ font-weight: bold; font-size: 12px; }}
    .cs-track-name entry, .cs-track-name text {{ font-weight: bold; font-size: 12px; }}
    .cs-mini {{ min-height: 20px; min-width: 20px; padding: 0 5px; font-size: 11px; font-weight: bold; border-radius: 3px; }}
    .cs-mini.mute:checked {{ background: {pal.get("red", "#D35F5F")}; color: {bg}; }}
    .cs-mini.solo:checked {{ background: {pal.get("yellow", accent)}; color: {bg}; }}
    .cs-mini.snap:checked {{ background: {accent}; color: {bg}; }}
    .cs-btn {{ min-height: 26px; min-width: 26px; padding: 0 6px; border-radius: 4px; }}
    .cs-btn.play:checked, .cs-btn.play.playing {{ background: {accent}; color: {bg}; }}
    scale.cs-slider {{ min-height: 14px; padding: 0; margin: 0; }}
    scale.cs-slider trough {{ min-height: 4px; background: {muted}; border: none; }}
    scale.cs-slider highlight {{ background: {mix(accent, bg, 0.3)}; border: none; }}
    scale.cs-slider slider {{ min-height: 12px; min-width: 12px; margin: -4px; background: {fg}; border: none; box-shadow: none; }}
    .cs-slider-label {{ font-size: 10px; color: {dim}; min-width: 22px; }}
    spinbutton.cs-spin {{ min-height: 24px; font-size: 12px; }}
    spinbutton.cs-spin entry, spinbutton.cs-spin text {{ min-height: 24px; min-width: 40px; }}
    spinbutton.cs-spin button {{ min-height: 24px; min-width: 24px; }}
    menubutton > button {{ min-height: 26px; }}
    tooltip {{ background: {dark}; color: {fg}; border: 1px solid {muted}; }}
    .cs-dim {{ color: {dim}; }}
    .cs-track.selected {{ background: {mix(panel, accent, 0.12)}; }}
    .cs-annotation-badge {{ font-size: 10px; font-weight: bold; color: {bg}; background: {pal.get("yellow", accent)}; border-radius: 8px; padding: 0 5px; min-height: 14px; }}
    .cs-annotations {{ background: {panel}; border-left: 1px solid {muted}; }}
    .cs-annotations-head {{ padding: 4px 6px 4px 10px; border-bottom: 1px solid {muted}; }}
    .cs-annotations-title {{ font-weight: bold; }}
    .cs-annotations-list {{ background: transparent; }}
    .cs-annotation-row {{ padding: 5px 6px 5px 8px; border-bottom: 1px solid {muted}; }}
    .cs-annotation-row.done .cs-annotation-text, .cs-annotation-row.done .cs-annotation-text text {{ color: {dim}; text-decoration: line-through; }}
    .cs-annotation-row.foreign {{ color: {dim}; }}
    .cs-annotation-scope {{ font-size: 10px; color: {pal.get("yellow", accent)}; font-weight: bold; }}
    .cs-annotation-scope.track {{ color: {pal.get("blue", "#5a8fbf")}; }}
    .cs-annotation-text, .cs-annotation-text text {{ font-size: 12px; }}
    """
