"""app_id -> icon file (from the panel), decoded and pre-composited.

Decoding and resampling are the expensive parts, so both are cached and a frame
only decodes a couple of new icons. Sprites are flattened over the solid colour
they will be drawn on, which turns per-frame drawing into a per-row memcpy.

Icon themes are not all bitmaps - KDE ships SVG and nothing else - so a source
that is not a PNG is handed to `raster.py`, whose worker thread makes a PNG in
the background and whose on-disk cache keeps that wait a once-per-icon cost.
With no rasteriser installed the window is drawn bare, as it always was.
"""

from __future__ import annotations

import json
import math
import os
import struct
import zlib

from .png import PNG_MAGIC, decode_png
from .raster import Rasterizer
from .units import MAX_SPRITE, clamp

# Icons are small; a source bigger than this is a mistake or a bomb, not an icon.
READ_LIMIT = 6_000_000


class IconStore:
    """app_id -> icon file from the panel, decoded and composited on demand.

    Decoding and scaling are the expensive parts, so both are cached and the
    per-frame decode budget keeps a burst of new app ids from stalling frames.
    Sprites are composited over the solid colour they will sit on, which turns
    drawing into a per-row memcpy.
    """

    def __init__(self, path, budget=2, rasterizer=None):
        self.path = path
        self.mtime = 0
        self.sources = {}
        self.decoded = {}
        self.sprites = {}
        self.rasterizing = set()
        self.budget = budget
        self.raster = rasterizer if rasterizer is not None else Rasterizer()
        self.refresh()

    def refresh(self):
        """Re-read icons.json; True when the mapping changed.

        Incremental: an app id whose path is unchanged keeps its decode and
        sprites, so the panel's per-batch rewrites never throw away work.
        """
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
        fresh = {}
        if isinstance(data, dict):
            for app_id, icon_path in data.items():
                if isinstance(icon_path, str) and icon_path:
                    fresh[str(app_id)] = icon_path
        if fresh == self.sources:
            return False
        for app_id in list(self.sources):
            if self.sources[app_id] != fresh.get(app_id):
                del self.sources[app_id]
                self.decoded.pop(app_id, None)
                self.rasterizing.discard(app_id)
                for key in [key for key in self.sprites if key[0] == app_id]:
                    del self.sprites[key]
        for app_id, icon_path in fresh.items():
            if app_id not in self.sources:
                self.sources[app_id] = icon_path
        return True

    # ── decoding ──────────────────────────────────────────────────────────
    def _publish(self, app_id, icon):
        """Record a decode result and drop sprites built without it."""
        self.decoded[app_id] = icon
        if icon is not None:
            for key in [key for key in self.sprites if key[0] == app_id]:
                del self.sprites[key]

    def _read(self, path):
        try:
            with open(path, "rb") as handle:
                return handle.read(READ_LIMIT)
        except OSError:
            return None

    def _decode_png(self, data):
        try:
            return decode_png(data)
        except (ValueError, zlib.error, struct.error, MemoryError):
            return None

    def pump(self):
        """Re-read the icon map, finish landed rasters, decode pending icons.

        True when something new is drawable, so the frame loop knows to repaint.
        """
        changed = self.refresh()
        ready = self.raster.take_ready()
        for source, png_path in ready:
            icon = self._decode_png(self._read(png_path)) if png_path else None
            for app_id, mapped in list(self.sources.items()):
                if mapped != source:
                    continue
                self.rasterizing.discard(app_id)
                self._publish(app_id, icon)

        decoded = 0
        for app_id, source in list(self.sources.items()):
            if app_id in self.decoded or app_id in self.rasterizing:
                continue
            data = self._read(source)
            if data is None or len(data) < 16:
                self._publish(app_id, None)
            elif not data.startswith(PNG_MAGIC):
                # Vector (or some other bitmap the painter cannot read): let the
                # worker thread make it a PNG and answer on the next pump.
                if self.raster.available():
                    self.rasterizing.add(app_id)
                    self.raster.request(source)
                else:
                    self._publish(app_id, None)
                continue
            else:
                self._publish(app_id, self._decode_png(data))
            decoded += 1
            if decoded >= self.budget:
                break
        return changed or bool(ready) or decoded > 0

    def known(self, app_id):
        """True once an icon path is mapped and decoded for this app id."""
        return self.decoded.get(app_id) is not None

    def sprite(self, app_id, size, bg):
        """A cached tuple of `size` RGBA rows, already flattened over `bg`."""
        size = int(size)
        if size < 4 or size > MAX_SPRITE:
            return None
        key = (app_id, size, bg)
        cached = self.sprites.get(key)
        if cached is not None:
            return cached or None
        icon = self.decoded.get(app_id)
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
