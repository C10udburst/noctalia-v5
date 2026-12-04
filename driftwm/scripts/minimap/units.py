"""Shared constants and tiny pure helpers."""

from __future__ import annotations

import json
import math
import os
import struct

# Pixel-stream limits imposed by Noctalia.
MAX_DIM = 4096
MAX_PIXELS = 4_194_304

# Largest icon sprite we are willing to build (frame pixels).
MAX_SPRITE = 192

RUNTIME_DIR = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
DEFAULT_STATE_FILE = os.path.join(RUNTIME_DIR, "driftwm", "state")


def clamp(value, lo, hi):
    return lo if value < lo else hi if value > hi else value


def parse_hex(value, default):
    """'#rgb' / '#rrggbb' -> (r, g, b)."""
    if not isinstance(value, str):
        return default
    text = value.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(c * 2 for c in text)
    if len(text) < 6:
        return default
    try:
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    except ValueError:
        return default


def mix(a, b, amount):
    """Blend a towards b; 0 keeps a, 1 returns b."""
    return (
        int(a[0] + (b[0] - a[0]) * amount),
        int(a[1] + (b[1] - a[1]) * amount),
        int(a[2] + (b[2] - a[2]) * amount),
    )


def rgba32(color):
    return struct.pack("4B", color[0], color[1], color[2], 255)


def grid_step(world_span, px_span, min_px=42.0):
    """Pick a 1/2/2.5/5-decade grid step in world units, >= min_px apart."""
    if px_span <= 0 or world_span <= 0:
        return 500.0
    raw = world_span * min_px / px_span
    decade = 10.0 ** math.floor(math.log10(raw))
    for mult in (1.0, 2.0, 2.5, 5.0, 10.0):
        if decade * mult >= raw:
            return decade * mult
    return decade * 10.0


def write_json_atomic(path, payload):
    """Publish JSON so a reader never sees a half-written file."""
    if not path:
        return
    tmp = f"{path}.tmp{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, separators=(",", ":")))
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
