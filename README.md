# Noctalia Plugins

A collection of native **Noctalia (v5+)** plugins designed for the Noctalia desktop shell.

---

## Included Plugins

| Plugin                                  | ID                           | Type               | Description                                                                   |
| :-------------------------------------- | :--------------------------- | :----------------- | :---------------------------------------------------------------------------- |
| [**DriftWM Minimap**](#driftwm-minimap) | `cloudburst/driftwm`         | Bar Widget & Panel | Infinite canvas viewport widget and declarative UI minimap panel for DriftWM. |
| [**DriftWM Windows**](#driftwm-windows) | `cloudburst/driftwm-windows` | Launcher Provider  | Window switcher and search action (`/win`) for open DriftWM windows.          |
| [**Unicode Search**](#unicode-search)   | `cloudburst/unicode`         | Launcher Provider  | Fast Python-powered Unicode character search and clipboard picker (`/uni`).   |
| [**Nix Launcher**](#nix-launcher)       | `cloudburst/nix`             | Launcher Provider  | Search, build, and launch Nixpkgs desktop applications (`/nix`).              |
| [**Screen Toolkit Fork**](screen-toolkit/) | `cloudburst/screen-toolkit` | Bar Widget, Panel & Service | Unified screen tools: DriftWM window capture, region/fullscreen screenshot, OCR, QR, and recording. |

---

## DriftWM Minimap

A clickable bar widget plus a panel whose map is a live [`ui.pixelStream`](driftwm/) for the **DriftWM**
infinite canvas: a stdlib-Python companion paints RGBA frames and the shell displays them, so the map is
realtime and cannot go stale behind an image cache.


<div align="center">
<img width="687" height="552" alt="image" src="https://github.com/user-attachments/assets/c1ec59eb-f038-4cb6-9c1d-72240d9827bc" />
</div>

### Features

- **Live map, no SVG**: frames are painted into sealed memfds and handed to Noctalia over a `SOCK_SEQPACKET`
  companion socket (`plugin_api = 42`). Grid, origin axes, dashed viewport with corner brackets and bookmark
  diamonds — icons and geometry only, no text and no pointer marker baked into the image.
- **Nothing around the map**: the panel is a header (zoom, camera, status), a toolbar, and the stream surface
  sized to its content.
- **Always shows everything**: the painted region is held to contain every window and bookmark on every frame,
  so a window opening far away appears at once instead of being scrolled into.
- **App icons in the windows**, resolved by the shell and composited by the companion at one consistent size,
  scaled down only when a window's rectangle cannot hold it.
- **Redraws only on change**: subscribes to `driftwm msg --json subscribe`, diffs snapshots by signature and
  repaints when something actually moved; a static canvas with a connected client measured 20 ms of CPU over
  3 seconds and sent no frames, and pointer motion is not forwarded at all. Falls back to the throttled state
  file without subscribe.
- **Click the map to move**: click aims the camera, drag grabs the canvas, scroll zooms, right-click fits,
  middle-click resets zoom — all mapped through the transform the companion is actually drawing with.
- **Clickable bar widget**: live zoom (`0.85x`) and camera coordinates `(X, Y)`; auto-hides while DriftWM is
  unreachable and reappears when it answers. Left click toggles the panel, right click fits, middle click
  resets zoom, scroll zooms in and out.
- **Top bar only**: zoom, camera and status in the header, zoom/fit/origin/restart buttons below it — no hint
  footer, no window list competing with the map.

---

## DriftWM Windows

A launcher action provider that enables switching and focusing open windows across the DriftWM canvas directly from the Noctalia launcher.

### Features

- **Launcher Action (`/wind`)**:
  - Type `/wind` followed by your search query to find open windows by title or application ID.
  - Optionally included in global launcher searches.
- **DriftWM IPC Integration**:
  - Queries `driftwm msg state --json` dynamically over the compositor IPC socket.
  - Automatically filters out internal widget windows.
- **Rich Window Information**:
  - Displays window title, application ID, coordinate position `(X, Y)`, dimensions `WIDTHxHEIGHT`, and focus status.
  - Resolves application icon themes natively.
- **Instant Focus**:
  - Pressing `Enter` or clicking a window immediately focuses it in DriftWM.

---

## Unicode Search

A fast, Python-powered Unicode search provider for the Noctalia launcher.

### Features

- **Launcher Action (`/uni`)**:
  - Type `/uni` followed by a search query to search all Unicode characters.
  - Type `/uni` without a query to browse recently used characters and popular symbols (arrows, math symbols, currency, stars, checkmarks).
- **Multiple Search Modes**:
  - **By Name**: e.g., `/uni right arrow`, `/uni fire`, `/uni heart`, `/uni check mark`, `/uni lambda`, `/uni degree`, `/uni infinity`.
  - **By Hex Codepoint**: e.g., `/uni U+2192`, `/uni 2192`, `/uni 0x1F525`.
  - **By Decimal Codepoint**: e.g., `/uni #8594`.
  - **By Character**: Type or paste any character (e.g. `/uni →` or `/uni €`) to find its official Unicode name.
- **High Performance**:
  - Uses Python standard library `unicodedata` with local indexing and caching in `~/.cache/noctalia/unicode_chars.json` (~15–20ms searches).
  - Emits minimal data directly into Luau to keep memory and CPU overhead negligible.
- **Instant Clipboard Copy**:
  - Pressing `Enter` or clicking on a result copies the character directly to your clipboard.
  - Tracks recently used characters in `~/.cache/noctalia/unicode_recent.json`.

---

## Nix Launcher

A native Noctalia launcher provider that indexes all Nixpkgs packages containing `.desktop` files using `nix-locate`, and allows instant searching, building, and launching with progress notifications.

### Features

- **Launcher Action (`/nix`)**:
  - Type `/nix` followed by your query to search desktop apps across Nixpkgs.
  - Matches against both package names and desktop file names using Noctalia's native fuzzy matcher.
- **Fast Local Caching**:
  - Caches `nix-locate` results in `/tmp/nix-desktop-locate.cache` and pre-parsed packages in `/tmp/nix-desktop-index.json`.
- **Live Build Notifications**:
  - Builds on demand via `nix build --no-link --print-out-paths nixpkgs#<pkg>`.
  - Streams build and download progress into desktop notifications via `notify-send`.
- **Automated Desktop Launching & Disambiguation**:
  - Single desktop file: immediately launches the application.
  - Multiple desktop files: displays a picker menu (`noctalia dmenu` / `rofi`) showing application `Name` as title and `.desktop` file as subtitle.
  - No desktop file: falls back to `nix run nixpkgs#<pkg>`.

---

## Installation

Add this repository as a local plugin source in Noctalia:

```bash
noctalia msg plugins source add local-plugins path /path/to/noctalia-v5
noctalia msg plugins update local-plugins
```

Enable individual plugins:

```bash
noctalia msg plugins enable cloudburst/driftwm
noctalia msg plugins enable cloudburst/driftwm-windows
noctalia msg plugins enable cloudburst/unicode
noctalia msg plugins enable cloudburst/nix
noctalia msg plugins enable cloudburst/screen-toolkit
```
