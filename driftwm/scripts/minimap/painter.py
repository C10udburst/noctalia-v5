"""Paint one minimap frame.

Layout of an image, back to front: gridded background (brighter inside every
output's viewport, dimmer outside), the origin axes, window rectangles with
their app icon centred inside, bookmark diamonds, and a dashed viewport frame
with corner brackets per output - DriftWM keeps a camera per monitor, so a two-
monitor setup paints two viewports.

No text anywhere: at minimap scale icons and geometry read better, and it keeps
the companion free of any font dependency.
"""

from __future__ import annotations

import json
import math
import os

from .canvas import Canvas
from .icons import IconStore
from .palette import Palette
from .raster import Rasterizer
from .units import MAX_DIM, MAX_PIXELS, clamp, grid_step, mix, rgba32
from . import view as view_lib

# Every window gets the same icon size, in logical pixels; a rect that cannot
# hold it gets the sprite scaled down instead of a bigger icon.
ICON_LOGICAL = 32
ICON_EDGE_PAD = 2


class Painter:
    """Owns the frame size, the eased view and the icon cache."""

    def __init__(self, args):
        self.args = args
        self.w = clamp(int(args.width), 64, MAX_DIM)
        self.h = clamp(int(args.height), 64, MAX_DIM)
        self.palette = Palette(args.palette)
        self.icons = (IconStore(args.icons, rasterizer=Rasterizer(args.icon_cache))
                      if args.icons else None)
        self.view = None
        self.animating = False
        self.input_mtime = 0
        self.dragging = False
        self.rev = 0

    # ── panel input ───────────────────────────────────────────────────────
    def refresh_input(self):
        """Pick up the drag flag and the requested frame size.

        True only when something *painted* changed. The drag flag alone freezes
        view easing, so re-reading it must not buy a repaint - otherwise every
        input rewrite from the panel would push an identical frame.
        """
        path = self.args.input
        if not path:
            return False
        try:
            stamp = os.stat(path).st_mtime_ns
        except OSError:
            return False
        if not stamp or stamp == self.input_mtime:
            return False
        self.input_mtime = stamp
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        self.dragging = bool(data.get("dragging"))
        before = (self.w, self.h)
        self.apply_frame_size(data.get("frame"))
        return (self.w, self.h) != before

    def apply_frame_size(self, frame):
        if not isinstance(frame, (list, tuple)) or len(frame) < 2:
            return
        try:
            width = clamp(int(float(frame[0])), 64, MAX_DIM)
            height = clamp(int(float(frame[1])), 64, MAX_DIM)
        except (TypeError, ValueError):
            return
        if width * height > MAX_PIXELS:
            ratio = math.sqrt(MAX_PIXELS / float(width * height))
            width = max(64, int(width * ratio))
            height = max(64, int(height * ratio))
        if (width, height) != (self.w, self.h):
            self.w, self.h = width, height
            self.view = None
            self.rev += 1

    def pump_icons(self):
        """Decode a couple of pending icons; True when one landed."""
        return self.icons is not None and self.icons.pump()

    # ── view ──────────────────────────────────────────────────────────────
    def update_view(self, snap):
        """Advance the view; True when it moved and a frame should follow.

        The eased framing is unioned with the bounds of every window, so the
        map can never scroll content off screen while it catches up.
        """
        aspect = self.w / float(self.h)
        target = view_lib.framing(snap, aspect)
        must_show = view_lib.containment(snap, aspect)

        if self.view is None:
            self.view = view_lib.union(target, must_show)
            self.animating = False
            self.rev += 1
            return self.view is not None

        if self.dragging:
            # Freeze while the panel drags the canvas: the pointer deltas it
            # sends assume the transform they started with.
            return False

        goal = view_lib.step(self.view, target, must_show, aspect)
        if goal != self.view:
            self.view = goal
            self.animating = goal != target
            self.rev += 1
            return True
        self.animating = False
        return False

    def world_to_px(self, wx, wy):
        view = self.view
        return (int(round((wx - view.left) * self.w / view.width)),
                int(round((view.top - wy) * self.h / view.height)))

    # ── frame ─────────────────────────────────────────────────────────────
    def render(self, snap):
        if self.view is None:
            self.update_view(snap)
        colors, pix = self.palette.colors, self.palette.pixels
        width, height = self.w, self.h
        # The panel asks for a HiDPI frame, so strokes are sized off the frame
        # height rather than hardcoded in device pixels.
        ui = max(1, int(round(height / 400.0)))
        frame = self.view

        def x_of(wx):
            return (wx - frame.left) * width / frame.width

        def y_of(wy):
            return (frame.top - wy) * height / frame.height

        canvas = Canvas(width, height)
        # One screen-space box per output viewport, kept only while it touches
        # the canvas; overlapping viewports simply paint over each other.
        boxes = []
        for cam in view_lib.viewport_rects(snap):
            vx0 = int(math.floor(x_of(cam.left)))
            vx1 = int(math.ceil(x_of(cam.right)))
            vy0 = int(math.floor(y_of(cam.top)))
            vy1 = int(math.ceil(y_of(cam.bottom)))
            if vx1 > 0 and vy1 > 0 and vx0 < width and vy0 < height:
                boxes.append((vx0, vy0, vx1, vy1))

        self._paint_background(canvas, frame, pix, colors, boxes, ui)

        # Origin axes: the one fixed landmark on an infinite canvas.
        axis = rgba32(colors["axis"])
        origin_x = int(round(x_of(0.0)))
        origin_y = int(round(y_of(0.0)))
        if 0 <= origin_x < width:
            canvas.rect(origin_x, 0, origin_x + 1, height, axis)
        if 0 <= origin_y < height:
            canvas.hspan(origin_y, 0, width, axis)

        def in_viewport(x0, y0, x1, y1):
            for vx0, vy0, vx1, vy1 in boxes:
                if not (x1 < vx0 or x0 > vx1 or y1 < vy0 or y0 > vy1):
                    return True
            return False

        self._paint_windows(canvas, snap, x_of, y_of, in_viewport, ui, pix, colors)
        self._paint_bookmarks(canvas, snap, pix, colors, in_viewport, ui)

        for vx0, vy0, vx1, vy1 in boxes:
            self._paint_viewport(canvas, vx0, vy0, vx1, vy1, pix, ui)

        return bytes(canvas.px), {
            "left": frame.left, "right": frame.right,
            "top": frame.top, "bottom": frame.bottom,
            "frame": [width, height], "rev": self.rev,
        }

    # ── pieces ────────────────────────────────────────────────────────────
    def _paint_background(self, canvas, frame, pix, colors, boxes, ui):
        """Grid in the dim style, then a brighter panel per output viewport."""
        width, height = canvas.w, canvas.h
        step = grid_step(frame.width, width, 40.0 * ui)
        row_out = bytearray(canvas.row_bytes(colors["bg"]))
        row_in = bytearray(canvas.row_bytes(colors["bg_view"]))
        v_lines = []
        world_x = math.floor(frame.left / step) * step
        while world_x <= frame.right:
            px = int(round((world_x - frame.left) * width / frame.width))
            if 0 <= px < width:
                offset = px * 4
                row_out[offset:offset + 4] = pix["grid"]
                row_in[offset:offset + 4] = pix["grid_view"]
                v_lines.append(px)
            world_x += step
        canvas.px[:] = bytes(row_out) * height

        line_out = canvas.row_bytes(colors["grid"])
        line_in = canvas.row_bytes(colors["grid_view"])
        h_lines = []
        world_y = math.floor(frame.top / step) * step
        while world_y >= frame.bottom:
            py = int(round((frame.top - world_y) * height / frame.height))
            if 0 <= py < height:
                canvas.px[py * width * 4:(py + 1) * width * 4] = line_out
                h_lines.append(py)
            world_y -= step

        # Brighter fill plus the grid redrawn in the brighter stroke, so the
        # pattern continues across each viewport. Overlaps just repaint the same
        # pixels, which is exactly right where two monitors share a border.
        for vx0, vy0, vx1, vy1 in boxes:
            x0, x1 = max(0, vx0), min(width, vx1)
            y0, y1 = max(0, vy0), min(height, vy1)
            if x1 <= x0 or y1 <= y0:
                continue
            seg_len = (x1 - x0) * 4
            bright = bytes(row_in[x0 * 4:x1 * 4])
            for y in range(y0, y1):
                start = y * width * 4 + x0 * 4
                canvas.px[start:start + seg_len] = bright
            for px in v_lines:
                if x0 <= px < x1:
                    # One pixel column: per-row writes, since a bytearray slice
                    # assignment of a different length would resize the buffer.
                    col = line_in[px * 4:px * 4 + 4]
                    for y in range(y0, y1):
                        start = y * width * 4 + px * 4
                        canvas.px[start:start + 4] = col
            for py in h_lines:
                if y0 <= py < y1:
                    start = py * width * 4 + x0 * 4
                    canvas.px[start:start + seg_len] = line_in[x0 * 4:x1 * 4]

    def _paint_windows(self, canvas, snap, x_of, y_of, in_viewport, ui, pix, colors):
        """Window rectangles with the app icon centred, focused one last."""
        for item in sorted(snap.windows, key=lambda w: (w[7], w[8], w[0])):
            wid, app_id, _title, wx, wy, ww, wh, focused, suspended, _widget = item
            if ww <= 0 or wh <= 0:
                continue
            x0 = int(math.floor(x_of(wx - ww / 2.0)))
            x1 = int(math.ceil(x_of(wx + ww / 2.0)))
            y0 = int(math.floor(y_of(wy + wh / 2.0)))
            y1 = int(math.ceil(y_of(wy - wh / 2.0)))
            if x1 < 0 or x0 > canvas.w or y1 < 0 or y0 > canvas.h:
                continue
            inside = in_viewport(x0, y0, x1, y1)
            if focused:
                fill = "focused_fill" if inside else "focused_fill_dim"
                edge = "focused"
            elif suspended:
                fill = "window_dim"
                edge = "suspended_edge"
            else:
                fill = "window" if inside else "window_dim"
                edge = "window_edge" if inside else "window_edge_dim"
            thickness = max(2, int(round(1.4 * ui))) if focused else max(1, ui // 2 + 1)
            canvas.rounded_rect(x0, y0, x1, y1, 3 * ui, pix[fill], pix[edge], thickness)

            inner_w = x1 - x0 - 2 * thickness
            inner_h = y1 - y0 - 2 * thickness
            if inner_w < 6 * ui or inner_h < 6 * ui:
                continue

            # One size for all, so the map reads as a list of tiles rather than
            # a scatter of differently scaled logos.
            room = min(ICON_LOGICAL, inner_w // ui - ICON_EDGE_PAD, inner_h // ui - ICON_EDGE_PAD)
            sprite = None
            if self.icons is not None and room >= 6:
                sprite = self.icons.sprite(app_id, room * ui, colors[fill])
            if sprite:
                size = len(sprite)
                top = (y0 + y1) // 2 - size // 2
                left = (x0 + x1) // 2 - size // 2
                for offset, row in enumerate(sprite):
                    canvas.blit_row(top + offset, left, row)
            elif inner_h >= 14 * ui:
                # No icon: a title-bar divider still makes it read as a window.
                divider = "primary_soft" if focused else "axis"
                canvas.hspan(y0 + 5 * ui, x0 + thickness, x1 - thickness, pix[divider])

    def _paint_bookmarks(self, canvas, snap, pix, colors, in_viewport, ui):
        for bx, by in (snap.bookmarks or {}).values():
            px, py = self.world_to_px(bx, by)
            if not (-30 <= px <= canvas.w + 30 and -30 <= py <= canvas.h + 30):
                continue
            radius = 3 * ui
            inside = in_viewport(px - radius, py - radius, px + radius, py + radius)
            # A dark plate keeps the marker legible over any window it lands on.
            canvas.rect(px - radius - ui, py - radius - ui,
                        px + radius + 2 * ui, py + radius + 2 * ui,
                        rgba32(mix(colors["bg"], (0, 0, 0), 0.3)))
            canvas.diamond(px, py, radius, pix["secondary"] if inside else pix["secondary_dim"])

    def _paint_viewport(self, canvas, vx0, vy0, vx1, vy1, pix, ui):
        accent = pix["primary"]
        stroke = max(2, ui)
        canvas.dashed_rect(vx0, vy0, vx1, vy1, stroke, accent, 7 * ui, 5 * ui)
        arm = int(round(clamp(min(vx1 - vx0, vy1 - vy0) * 0.09, 7.0 * ui, 16.0 * ui)))
        for cx, cy, dx, dy in ((vx0, vy0, 1, 1), (vx1, vy0, -1, 1),
                               (vx0, vy1, 1, -1), (vx1, vy1, -1, -1)):
            canvas.rect(min(cx, cx + dx * arm), cy,
                        max(cx, cx + dx * arm) + stroke, cy + dy * stroke + stroke, accent)
            canvas.rect(cx, min(cy, cy + dy * arm),
                        cx + dx * stroke + stroke, max(cy, cy + dy * arm) + stroke, accent)
