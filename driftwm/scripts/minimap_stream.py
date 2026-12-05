#!/usr/bin/env python3
"""DriftWM canvas minimap frame source for Noctalia's ``ui.pixelStream``.

Started by the panel (../panel.luau) when the minimap opens and stopped when it
closes. Everything it needs from the shell arrives as files the panel keeps
current: palette.json (theme), input.json (hover, drag, frame size) and
icons.json (app id -> icon file). Everything it publishes goes to view.json:
the world transform it is drawing with plus the window and bookmark inventory,
which is how a click on the map becomes a ``driftwm msg camera X Y``.

    python3 minimap_stream.py --socket PATH --width W --height H \\
        --palette PATH --input PATH --icons PATH --view-out PATH \\
        --pidfile PATH --heartbeat PATH

Standard library only, so it runs under any CPython >= 3.9. Use --dump to write
a single frame as raw RGBA and exit, which is how the painter gets tested
without a shell.
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from minimap import view as view_lib  # noqa: E402  (path set above)
from minimap.painter import Painter  # noqa: E402
from minimap.state import StateStore  # noqa: E402
from minimap.stream import Stream  # noqa: E402
from minimap.units import DEFAULT_STATE_FILE, MAX_DIM, clamp, write_json_atomic  # noqa: E402


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--socket", required=True, help="SOCK_SEQPACKET path Noctalia connects to")
    ap.add_argument("--width", type=int, default=1480)
    ap.add_argument("--height", type=int, default=960)
    ap.add_argument("--palette", help="JSON file of palette roles written by the panel")
    ap.add_argument("--input", help="JSON file with hover/drag/frame state from the panel")
    ap.add_argument("--icons",
                    help="JSON file mapping app ids to icon files, png or svg to rasterise")
    ap.add_argument("--icon-cache",
                    help="cache dir for rasterised icons ($XDG_CACHE_HOME/driftwm-minimap/icons)")
    ap.add_argument("--view-out", help="JSON file publishing the world<->frame transform")
    ap.add_argument("--pidfile", help="write our pid here so the panel can stop us")
    ap.add_argument("--heartbeat", help="rewritten while alive, so the panel spots a dead companion")
    ap.add_argument("--state-file", default=DEFAULT_STATE_FILE)
    ap.add_argument("--idle-exit", type=float, default=20.0,
                    help="seconds without a client before exiting (0 disables)")
    ap.add_argument("--no-subscribe", action="store_true", help="only poll the state file")
    ap.add_argument("--dump", help="render one frame to this path as raw RGBA8888 and exit")
    return ap.parse_args(argv)


def dump_frame(args):
    """Render one frame offline; handy for checking the painter without Noctalia."""
    store = StateStore(args)
    store._refresh_sizes()  # noqa: SLF001 - state files carry no output sizes
    store._poll_state_file()  # noqa: SLF001 - deliberate one-shot read
    snap = store.snapshot
    painter = Painter(args)
    painter.update_view(snap)
    for _ in range(20):  # let the icon decoder settle
        if not painter.pump_icons():
            break
    # SVG icons arrive from the raster worker whenever it gets there, so a
    # one-shot frame waits for them (bounded) rather than shipping them missing.
    deadline = time.monotonic() + 8.0
    icons = painter.icons
    while (icons is not None and (icons.rasterizing or icons.raster.pending())
           and time.monotonic() < deadline):
        painter.pump_icons()
        time.sleep(0.05)
    painter.pump_icons()
    data, rect = painter.render(snap)
    with open(args.dump, "wb") as handle:
        handle.write(data)
    write_json_atomic(args.view_out, {
        "view": rect,
        "camera": [snap.cam_x, snap.cam_y],
        "zoom": snap.zoom,
        "viewports": [
            {"name": vp.name, "x": vp.cam_x, "y": vp.cam_y, "zoom": vp.zoom,
             "w": vp.out_w, "h": vp.out_h, "active": bool(vp.active)}
            for vp in snap.viewports
        ],
        "windows": len(snap.windows),
        "bookmarks": list(snap.bookmarks),
        "contains_every_window": contains_all(rect, snap),
    })
    print(f"{args.dump}: {painter.w}x{painter.h} {len(snap.windows)} windows", file=sys.stderr)
    return 0


def contains_all(rect, snap):
    """True when the painted frame shows every window (the map's core rule)."""
    for item in snap.windows:
        _, _, _, wx, wy, ww, wh = item[:7]
        box = view_lib.Rect(wx - ww / 2.0, wy - wh / 2.0, wx + ww / 2.0, wy + wh / 2.0)
        if not (rect["left"] <= box.left and box.right <= rect["right"]
                and rect["bottom"] <= box.bottom and box.top <= rect["top"]):
            return False
    return True


def main(argv=None):
    args = parse_args(argv)
    args.width = clamp(args.width, 64, MAX_DIM)
    args.height = clamp(args.height, 64, MAX_DIM)

    if args.pidfile:
        try:
            with open(args.pidfile, "w", encoding="utf-8") as handle:
                handle.write(f"{os.getpid()}\n")
        except OSError:
            pass

    if args.dump:
        return dump_frame(args)

    store = StateStore(args)
    painter = Painter(args)
    stream = Stream(args, store, painter)

    def handle_signal(signum, _frame):
        print(f"signal {signum}, shutting down", file=sys.stderr)
        stream.stop = True
        stream.wake()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGHUP, handle_signal)

    threading.Thread(target=store.run, name="driftwm-state", daemon=True).start()
    try:
        stream.run()
    finally:
        store._stop_sub()  # noqa: SLF001
        if painter.icons is not None:
            painter.icons.raster.stop()
        drop_our_pidfile(args)
    return 0


def drop_our_pidfile(args):
    """Remove the pidfile, but only while it still names this process."""
    if not args.pidfile:
        return
    try:
        with open(args.pidfile, "r", encoding="utf-8") as handle:
            owner = handle.read().strip()
    except OSError:
        return
    if owner == str(os.getpid()):
        try:
            os.unlink(args.pidfile)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
