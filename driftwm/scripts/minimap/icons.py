"""app_id -> icon file (from the panel), decoded and pre-composited.

Decoding and resampling are the expensive parts, so both are cached and a frame
only decodes a couple of new icons. Sprites are flattened over the solid colour
they will be drawn on, which turns per-frame drawing into a per-row memcpy.
"""

from __future__ import annotations

import json
import math
import os

from .png import decode_png
from .units import MAX_SPRITE, clamp

class IconStore:
    """app_id -> icon file from the panel, decoded and composited on demand.

    Decoding and scaling are the expensive parts, so both are cached and the
    per-frame decode budget keeps a burst of new app ids from stalling frames.
    Sprites are composited over the solid colour they will sit on, which turns
    drawing into a per-row memcpy.
    """

    def __init__(self, path, budget=2):
        self.path = path
        self.mtime = 0
        self.sources = {}
        self.decoded = {}
        self.sprites = {}
        self.budget = budget
        self.refresh()

    def refresh(self):
        if not self.path:
            return False
        try:
            stamp = os.stat(self.path).st_mtime_ns
        except OSError:
            return False
        if stamp == self.mtime:
            return False
        self.mtime = stamp
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return False
        sources = {}
        if isinstance(data, dict):
            for app_id, icon_path in data.items():
                if isinstance(icon_path, str) and icon_path:
                    sources[str(app_id)] = icon_path
        self.sources = sources
        self.decoded.clear()
        self.sprites.clear()
        return True

    def _decode(self, app_id):
        if app_id in self.decoded:
            return self.decoded[app_id]
        path = self.sources.get(app_id)
        if not path:
            return None
        try:
            with open(path, "rb") as handle:
                icon = decode_png(handle.read(6_000_000))
        except (OSError, ValueError, MemoryError):
            self.decoded[app_id] = None
            return None
        self.decoded[app_id] = icon
        return icon

    def pump(self):
        """Decode a few pending icons; True when something new landed."""
        done = 0
        for app_id in self.sources:
            if app_id in self.decoded:
                continue
            self._decode(app_id)
            done += 1
            if done >= self.budget:
                break
        return done > 0

    def known(self, app_id):
        """True once an icon path is mapped and decoded for this app id."""
        return bool(self.sources.get(app_id)) and self.decoded.get(app_id) is not None

    def sprite(self, app_id, size, bg):
        """A cached tuple of `size` RGBA rows, already flattened over `bg`."""
        size = int(size)
        if size < 4 or size > MAX_SPRITE:
            return None
        key = (app_id, size, bg)
        cached = self.sprites.get(key)
        if cached is not None:
            return cached or None
        icon = self._decode(app_id)
        if icon is None:
            self.sprites[key] = ()
            return None
        rows = build_sprite(icon, size, bg)
        self.sprites[key] = rows
        return rows


def build_sprite(icon, size, bg):
    """Bilinear-resample an RGBA icon to size x size, flattened over `bg`.

    Returns a tuple of `size` byte strings (one row each, opaque).
    """
    src_w, src_h, src = icon
    flat = bytes((bg[0], bg[1], bg[2], 255))
    out = []
    for py in range(size):
        fy = (py + 0.5) * src_h / size - 0.5
        wy = fy - math.floor(fy)
        y0 = clamp(int(math.floor(fy)), 0, src_h - 1)
        y1 = min(y0 + 1, src_h - 1)
        base0 = y0 * src_w * 4
        base1 = y1 * src_w * 4
        row = bytearray(size * 4)
        for px in range(size):
            fx = (px + 0.5) * src_w / size - 0.5
            wx = fx - math.floor(fx)
            x0 = clamp(int(math.floor(fx)), 0, src_w - 1)
            x1 = min(x0 + 1, src_w - 1)
            taps = ((base0 + x0 * 4, (1 - wx) * (1 - wy)), (base0 + x1 * 4, wx * (1 - wy)),
                    (base1 + x0 * 4, (1 - wx) * wy), (base1 + x1 * 4, wx * wy))
            alpha = 0.0
            red = green = blue = 0.0
            for index, weight in taps:
                a = src[index + 3]
                if not a or weight <= 0.0:
                    continue
                # Weight by alpha, so a colour bleeds only as far as it is opaque.
                red += src[index] * a * weight
                green += src[index + 1] * a * weight
                blue += src[index + 2] * a * weight
                alpha += a * weight
            at = px * 4
            if alpha < 1.0:
                row[at:at + 4] = flat
                continue
            alpha = min(alpha, 255.0)
            leftover = 1.0 - alpha / 255.0
            row[at] = clamp(int(red / 255.0 + bg[0] * leftover), 0, 255)
            row[at + 1] = clamp(int(green / 255.0 + bg[1] * leftover), 0, 255)
            row[at + 2] = clamp(int(blue / 255.0 + bg[2] * leftover), 0, 255)
            row[at + 3] = 255
        out.append(bytes(row))
    return tuple(out)
