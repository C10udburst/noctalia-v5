"""Palette roles pushed by the panel, plus the shades derived from them.

The panel writes palette.json whenever the shell theme changes; this reloads on
mtime so a theme switch repaints the map without restarting the companion.
"""

from __future__ import annotations

import json
import os

from .units import mix, parse_hex, rgba32

DEFAULT_PALETTE = {
    "primary": "#36a166",
    "on_surface": "#929181",
    "on_surface_variant": "#6f6e60",
    "surface": "#22221b",
    "surface_container": "#2b2a23",
    "surface_variant": "#302f27",
    "secondary": "#9cbf8f",
    "outline": "#5c5b50",
}


class Palette:
    """Palette roles pushed by the panel, with the derived shades used here."""

    def __init__(self, path=None):
        self.path = path
        self.mtime = 0.0
        self.colors = {}
        self.pixels = {}
        self.load()

    def refresh(self):
        if not self.path:
            return False
        try:
            mtime = os.stat(self.path).st_mtime
        except OSError:
            return False
        if mtime == self.mtime:
            return False
        return self.load()

    def load(self):
        roles = dict(DEFAULT_PALETTE)
        mtime = self.mtime
        if self.path:
            try:
                with open(self.path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                if isinstance(data, dict):
                    for key in roles:
                        if key in data:
                            roles[key] = data[key]
                mtime = os.stat(self.path).st_mtime
            except (OSError, ValueError):
                pass  # keep defaults; the panel rewrites the file on every open
        self.mtime = mtime
        base = {key: parse_hex(value, DEFAULT_PALETTE[key]) for key, value in roles.items()}
        surface = base["surface"]
        view_surface = mix(surface, base["surface_container"], 0.6)
        focused_fill = mix(base["surface_variant"], base["primary"], 0.2)
        self.colors = {
            "primary": base["primary"],
            "primary_soft": mix(base["primary"], surface, 0.4),
            "secondary": base["secondary"],
            "secondary_dim": mix(base["secondary"], surface, 0.5),
            "bg": surface,
            "bg_view": view_surface,
            "grid": mix(surface, base["outline"], 0.25),
            "grid_view": mix(view_surface, base["outline"], 0.32),
            "axis": mix(surface, base["outline"], 0.8),
            "window": base["surface_variant"],
            "window_dim": mix(base["surface_variant"], surface, 0.45),
            "window_edge": mix(base["on_surface"], surface, 0.2),
            "window_edge_dim": mix(base["on_surface"], surface, 0.55),
            "focused": base["primary"],
            "focused_fill": focused_fill,
            "focused_fill_dim": mix(focused_fill, surface, 0.5),
            "suspended_edge": mix(base["on_surface_variant"], surface, 0.4),
            "text": base["on_surface"],
            "text_dim": mix(base["on_surface"], surface, 0.45),
            "title": base["on_surface_variant"],
            "title_dim": mix(base["on_surface_variant"], surface, 0.45),
        }
        self.pixels = {key: rgba32(value) for key, value in self.colors.items()}
        return True
