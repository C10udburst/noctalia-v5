"""DriftWM canvas minimap frame source.

A companion for Noctalia's `ui.pixelStream`: it reads DriftWM compositor state,
paints the infinite canvas as RGBA frames, and serves them over the shell's
pixel-stream socket. The panel side lives in ../panel.luau.

Modules:
    units    - colour/geometry helpers shared by everything
    canvas   - the RGBA surface and its span primitives
    png      - stdlib PNG reader
    raster   - svg and other non-png icons, made into png off-thread
    icons    - icon decoding and pre-composited sprites
    palette  - theme roles pushed by the panel
    state    - DriftWM snapshot, subscribe stream, state-file fallback
    view     - the world<->frame transform and its containment rules
    painter  - draws one frame
    stream   - the Noctalia pixel-stream protocol
"""

__all__ = [
    "canvas", "icons", "palette", "painter", "png", "raster", "state", "stream", "units", "view",
]
