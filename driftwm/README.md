# Noctalia DriftWM Minimap Plugin

A native **Noctalia (v5+)** plugin for the **DriftWM** infinite-canvas Wayland compositor: a bar widget that
reports zoom and camera position, and a panel whose map is a live `ui.pixelStream` — painted by a small
Python companion and shown by the shell with no SVG, no image cache and no repaint lag.

---

## Layout

```
driftwm/
├── widget.luau                 bar widget: zoom, camera, click/scroll actions
├── panel.luau                  panel: pixel stream, pointer mapping, toolbar, window list
├── driftwm.luau                driftwm IPC helpers (state file, camera, actions)
├── theme.luau                  palette roles read from the shell theme
└── scripts/
    ├── minimap_stream.py       companion entry point (CLI, lifecycle, --dump)
    └── minimap/                the frame source, stdlib only
        ├── units.py            colours, grid steps, atomic JSON publish
        ├── canvas.py           RGBA surface: spans, rounded rects, dashed rects, diamonds
        ├── png.py              stdlib PNG reader
        ├── raster.py           svg (and any other non-png) icon to png, off-thread
        ├── icons.py            icon decoding and pre-composited sprites
        ├── palette.py          theme roles pushed by the panel
        ├── state.py            DriftWM snapshot, subscribe stream, state-file fallback
        ├── view.py             world<->frame transform and its containment rules
        ├── painter.py          draws one frame
        └── stream.py           Noctalia's pixel-stream protocol
```

## What the map shows

Geometry and icons only — no text anywhere in the image. At map scale icons read faster than labels, and it
keeps the companion free of any font dependency. Everything the panel needs in words — camera, zoom, status —
is real Noctalia UI next to the map.

- gridded background, brighter inside **every output's viewport** - DriftWM keeps one camera per monitor, so a
  two-monitor setup paints two viewport regions and more monitors paint more - with the origin axes as a fixed
  landmark;
- one rectangle per canvas window, dimmed when it falls outside your viewport, thick-bordered when focused,
  flat when suspended;
- the app icon centred in each window — **one consistent size for every window**, scaled down only when the
  rectangle cannot hold it, and replaced by a title-bar divider when the window is too small for either;
- icons in whatever the theme ships: PNG is decoded in-process, and an SVG (all of KDE, most of GNOME) goes
  through `raster.py` — one worker thread, one converter subprocess, one cached PNG per icon.
- bookmark diamonds and a dashed viewport frame with corner brackets, one per output.

There is no pointer marker in the image. Drawing one meant forwarding every motion event through a file write
and repainting a crosshair on top of the map, which is a lot of ceremony to say "the cursor is here" — the
real cursor already does that.

## The view always contains everything

`minimap/view.py` holds the one rule the map is built around: the painted region must contain **every window
and bookmark**, always. The framing the camera would prefer (viewport + padding + a minimum span) is eased,
but it is unioned with the bounds of all content on every frame, so a window opening 40 000 units away
appears in the same frame it was reported in rather than being scrolled into over the next half second. The
rect also keeps the frame's aspect ratio, so the shell shows the image with no letterboxing and a pointer
position maps to canvas coordinates linearly.

## Streaming, and when it repaints

The companion is event-driven end to end:

- `driftwm msg --json subscribe` pushes a whole `StateInfo` snapshot per rendered frame while anything moves.
  Snapshots are compared by signature (every output's camera and zoom, window geometry, focus, bookmarks), so
  DriftWM re-announcing identical state costs nothing. The state-file fallback carries no output sizes, so the
  companion learns them from a one-shot `driftwm msg --json state` query.
- A signature change pokes a self-pipe; the frame loop wakes and paints. Nothing changed and no view
  animation is running? The loop sleeps through its whole 1 s timeout: measured against a compositor
  re-announcing the same state at 60 Hz, 3 seconds with a connected client cost 20 ms of CPU and 0 frames.
- Theme changes arrive by file mtime; icon decodes are budgeted to a couple per loop, so a new app appearing
  never stalls a repaint. Vector icons are rasterised on their own thread and finish with a poke of the same
  self-pipe, so waiting ~300 ms for a raster never holds a frame. `input.json` carries only the frame size and
  whether the pointer is holding the canvas, and re-reading it is deliberately *not* a reason to paint: an
  identical frame is never pushed.
- Repaints are capped at 30 fps. A pan makes DriftWM emit a snapshot per rendered frame, and painting a
  1480x960 frame costs ~10 ms — uncapped that is a core spent on a small overview. Measured while faking a
  60 Hz pan: 23 fps of frames, 28% of one core; with a static canvas, 0 frames and ~7 ms/s.
- When no client is attached the companion closes its subscribe child (the compositor stops serialising
  snapshots for nobody), slows to a crawl, reopens the stream when a client returns, and exits after
  `--idle-exit` seconds as a safety net if the panel never comes back.
- If `subscribe` is unavailable, it falls back to polling the throttled `$XDG_RUNTIME_DIR/driftwm/state` file
  at 4 Hz — the same parser shape, since both representations share `WindowInfo`.

## Interaction

The panel is the top bar and the map: header (zoom, camera, status glyph), toolbar, stream surface. No hint
line under the map, no window or bookmark list beside it — the bookmarks are on the map as diamonds and
clicking near them jumps there. Status lives in the header glyph: a triangle when the frame source itself is
missing, `wifi-off` when DriftWM is not answering.

| On the map | Action |
| --- | --- |
| Click | `driftwm msg camera X Y` at the point you aimed at |
| Drag | Grab the canvas: the camera moves opposite the pointer |
| Scroll | `zoom-in` / `zoom-out` |
| Right click | `zoom-to-fit` |
| Middle click | `zoom-reset` |
| Toolbar | zoom out / 1.0 / zoom in / fit / jump to origin / restart the stream |

The companion publishes the exact transform it is drawing with (`view.json`), and the panel reads it before
mapping a click, so aiming stays correct while the view eases and needs no duplicated math.

## Requirements

- Noctalia with `plugin_api = 42` — `ui.pixelStream` is 40 and `height = "content"` is 42, both shipped in
  v5.4.0, so this costs no compatibility.
- `driftwm` on `PATH` (state, subscribe, camera, actions, bookmarks).
- `python3` ≥ 3.9 on `PATH`. The companion is standard library only — no Pillow, no NumPy, no pip installs.
- **Optional**, for themes that ship SVG icons (KDE's Breeze, hicolor's `scalable/`): one of `rsvg-convert`,
  `magick`/`convert` or `inkscape` on `PATH`, tried in that order. Without one, only bitmap icons are drawn
  and the rest keep their title-bar divider. A raster costs 70 ms with `rsvg-convert`, ~300 ms with
  ImageMagick, ~1 s with Inkscape, and is paid once per icon: the PNG is kept at
  `$XDG_CACHE_HOME/driftwm-minimap/icons` keyed by source path, mtime and size.

## Files it exchanges

The panel and the companion talk through the plugin data directory (`noctalia.pluginDataDir()`), which keeps
both sides asynchronous and restart-safe:

| File | Direction | Contents |
| --- | --- | --- |
| `minimap.sock` | companion → shell | `SOCK_SEQPACKET`: `HELLO`/`REQUEST` in, `BUFFER`/`FRAME` out |
| `palette.json` | panel → companion | theme roles; reloaded by mtime, so theme switches repaint |
| `input.json` | panel → companion | frame size and whether the pointer is dragging the canvas |
| `icons.json` | panel → companion | `app_id` → icon file, resolved with `noctalia.appIconPath` |
| `view.json` | companion → panel | world transform plus the window and bookmark inventory |
| `minimap.pid`, `minimap.alive` | companion | pidfile and a heartbeat the panel uses to spot a dead companion |

Rasterised icons are the one thing the companion writes outside that directory: PNGs go to
`$XDG_CACHE_HOME/driftwm-minimap/icons` (override with `--icon-cache`).

Frames live in sealed memfds passed over the socket with `SCM_RIGHTS`, so pixel data never crosses the
shell's plugin script. A companion from an earlier session notices it lost its socket inode and retires
itself without unlinking the replacement's socket — there is no `pkill -f` anywhere in this plugin.

## Installation

```bash
mkdir -p ~/.config/noctalia/plugins
cp -r /path/to/noctalia-v5/driftwm ~/.config/noctalia/plugins/driftwm
```

Enable **DriftWM Minimap** in Noctalia Settings → Plugins, then add `cloudburst/driftwm:widget` to your bar.
The companion starts when the panel opens and stops when it closes.

## Checking the painter without Noctalia

```bash
python3 scripts/minimap_stream.py --socket /tmp/m.sock --state-file "$XDG_RUNTIME_DIR/driftwm/state" \
    --no-subscribe --width 1480 --height 960 --icons icons.json --dump /tmp/frame.rgba
magick -depth 8 -size 1480x960 rgba:/tmp/frame.rgba /tmp/frame.png
```

Writes one raw RGBA8888 frame and a `view.json` next to it, including a `contains_every_window` assertion.

## Manifest

```toml
id = "cloudburst/driftwm"
name = "DriftWM Minimap"
version = "2.3.0"
plugin_api = 42
dependencies = ["driftwm", "python3"]

[[panel]]
id = "minimap"
width = 764          # 740 map + padding
height = "content"   # no dead space under the map
max_height = 600
```

## Known limits

- An SVG icon needs a converter on `PATH` (see Requirements); if `noctalia.appIconPath()` resolves nothing at
  all, or resolves a format none of the installed converters can read, that window falls back to the
  title-bar divider.
- A vector icon that has never been rasterised appears ~0.1–1 s after the window does, once per icon ever.
- Screen-space windows (fullscreen, pinned to a monitor) are not canvas objects and are deliberately not drawn.

## License

MIT.
