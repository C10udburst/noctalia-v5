"""RGBA canvas with span-oriented primitives.

Every draw call fills horizontal runs, so a window is one slice assignment per
row and the whole background is a couple of bulk copies - no per-pixel Python.
Nothing here draws text: the minimap is icons and geometry only.
"""

from __future__ import annotations

import math

from .units import rgba32

class Canvas:
    def __init__(self, width, height):
        self.w = width
        self.h = height
        self.px = bytearray(width * height * 4)

    def row_bytes(self, color):
        """One full row of a single colour, ready to tile vertically."""
        return rgba32(color) * self.w

    def hspan(self, y, x0, x1, pix):
        """Fill row y over [x0, x1) with a 4-byte pixel value."""
        if y < 0 or y >= self.h or x1 <= x0:
            return
        if x0 < 0:
            x0 = 0
        if x1 > self.w:
            x1 = self.w
        if x1 <= x0:
            return
        base = y * self.w * 4
        self.px[base + x0 * 4 : base + x1 * 4] = pix * (x1 - x0)

    def rect(self, x0, y0, x1, y1, pix):
        if x1 <= x0 or y1 <= y0:
            return
        for y in range(max(0, y0), min(self.h, y1)):
            self.hspan(y, x0, x1, pix)

    def rounded_rect(self, x0, y0, x1, y1, radius, fill, stroke=None, thickness=2):
        """Paint the stroked silhouette, then punch the fill inside it."""
        width = x1 - x0
        height = y1 - y0
        if width <= 0 or height <= 0:
            return
        radius = int(max(0, min(radius, width // 2, height // 2)))
        if stroke is not None:
            self._rounded_fill(x0, y0, x1, y1, radius, stroke)
            if width > 2 * thickness and height > 2 * thickness:
                self._rounded_fill(x0 + thickness, y0 + thickness,
                                   x1 - thickness, y1 - thickness,
                                   max(0, radius - thickness), fill)
        else:
            self._rounded_fill(x0, y0, x1, y1, radius, fill)

    def _rounded_fill(self, x0, y0, x1, y1, radius, pix):
        height = y1 - y0
        for row in range(height):
            y = y0 + row
            if y >= self.h:
                break
            if y < 0:
                continue
            inset = 0
            if radius > 0:
                if row < radius:
                    dist = radius - row
                elif row >= height - radius:
                    dist = row - (height - 1 - radius)
                else:
                    dist = 0
                if dist > 0:
                    inset = radius - int(math.floor(math.sqrt(max(0, radius * radius - dist * dist))))
            self.hspan(y, x0 + inset, x1 - inset, pix)

    def dashed_rect(self, x0, y0, x1, y1, thickness, pix, dash=12, gap=8):
        x = x0
        while x < x1:
            end = min(x1, x + dash)
            self.rect(x, y0, end, y0 + thickness, pix)
            self.rect(x, y1 - thickness, end, y1, pix)
            x = end + gap
        y = y0
        while y < y1:
            end = min(y1, y + dash)
            for row in range(y, end):
                self.hspan(row, x0, x0 + thickness, pix)
                self.hspan(row, x1 - thickness, x1, pix)
            y = end + gap

    def crosshair(self, cx, cy, arm, pix, gap=3):
        self.hspan(cy, cx - arm, cx - gap, pix)
        self.hspan(cy, cx + gap, cx + arm, pix)
        for y in range(max(0, cy - arm), min(self.h, cy + arm + 1)):
            if abs(y - cy) > gap:
                self.hspan(y, cx, cx + 1, pix)

    def diamond(self, cx, cy, radius, pix):
        for offset in range(-radius, radius + 1):
            inset = radius - abs(offset)
            self.hspan(cy + offset, cx - inset, cx + inset + 1, pix)

    def blit_row(self, y, x0, data):
        """Copy a pre-composited row of RGBA pixels into the canvas."""
        if y < 0 or y >= self.h or not data:
            return
        skip = 0
        if x0 < 0:
            skip = -x0
            x0 = 0
        room = self.w - x0
        if room <= 0:
            return
        if skip:
            data = data[skip * 4:]
        if len(data) > room * 4:
            data = data[: room * 4]
        base = y * self.w * 4
        self.px[base + x0 * 4 : base + x0 * 4 + len(data)] = data
