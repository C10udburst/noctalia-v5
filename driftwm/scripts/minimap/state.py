"""DriftWM compositor state: snapshot type, parsers and the reader thread.

Prefers `driftwm msg --json subscribe` (pushed at the compositor's frame rate)
and falls back to polling the throttled $XDG_RUNTIME_DIR/driftwm/state file, so
the map still works against a compositor without the subscribe verb.
"""

from __future__ import annotations

import json
import os
import select
import subprocess
import time

class Snapshot:
    """Immutable compositor snapshot; swapped wholesale between threads."""

    __slots__ = (
        "cam_x", "cam_y", "zoom", "out_w", "out_h", "windows",
        "bookmarks", "alive", "source", "stamp",
    )

    def __init__(self, cam_x=0.0, cam_y=0.0, zoom=1.0, out_w=1920.0, out_h=1080.0,
                 windows=(), bookmarks=None, alive=False, source="startup", stamp=0.0):
        self.cam_x = cam_x
        self.cam_y = cam_y
        self.zoom = zoom
        self.out_w = out_w
        self.out_h = out_h
        self.windows = windows
        self.bookmarks = bookmarks or {}
        self.alive = alive
        self.source = source
        self.stamp = stamp

    def signature(self):
        parts = [self.cam_x, self.cam_y, self.zoom, self.out_w, self.out_h, len(self.windows)]
        for window in self.windows:
            parts.extend(window[:9])
        parts.extend(sorted(self.bookmarks.items()))
        return tuple(parts)


def normalize_windows(raw_windows):
    out = []
    for item in raw_windows or ():
        if not isinstance(item, dict):
            continue
        position = item.get("position") or [0, 0]
        size = item.get("size") or [0, 0]
        try:
            out.append((
                float(item.get("id", 0) or 0),
                str(item.get("app_id") or ""),
                str(item.get("title") or ""),
                float(position[0]), float(position[1]),
                float(size[0]), float(size[1]),
                1 if item.get("is_focused") else 0,
                1 if item.get("suspended") else 0,
                1 if item.get("is_widget") else 0,
            ))
        except (TypeError, ValueError, IndexError):
            continue
    return tuple(out)


def pick_output(outputs):
    if not isinstance(outputs, list):
        return None
    for entry in outputs:
        if isinstance(entry, dict) and entry.get("active"):
            return entry
    for entry in outputs:
        if isinstance(entry, dict):
            return entry
    return None


def snapshot_from_state_dict(data, previous=None):
    """Build a Snapshot from DriftWM's `state` reply payload."""
    camera = data.get("camera") or [0.0, 0.0]
    zoom = float(data.get("zoom") or 1.0)
    out_w, out_h = 1920.0, 1080.0
    output = pick_output(data.get("outputs"))
    if output:
        size = output.get("size")
        if isinstance(size, (list, tuple)) and len(size) >= 2:
            out_w, out_h = float(size[0]), float(size[1])
        camera = output.get("camera") or camera
        zoom = float(output.get("zoom") or zoom)
    return Snapshot(
        cam_x=float(camera[0]), cam_y=float(camera[1]), zoom=max(0.05, zoom),
        out_w=out_w, out_h=out_h,
        windows=normalize_windows(data.get("windows")),
        bookmarks=previous.bookmarks if previous else {},
        alive=True, source="subscribe", stamp=time.time(),
    )


def snapshot_from_state_file(raw, previous=None):
    """Build a Snapshot from the throttled $XDG_RUNTIME_DIR/driftwm/state file."""
    cam_x = cam_y = 0.0
    zoom = 1.0
    windows = ()
    per_output = {}
    for line in raw.splitlines():
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key = key.strip()
        value = value.strip()
        try:
            if key == "x":
                cam_x = float(value)
            elif key == "y":
                cam_y = float(value)
            elif key == "zoom":
                zoom = float(value)
            elif key == "windows":
                windows = normalize_windows(json.loads(value))
            elif key.startswith("outputs."):
                name, dot, prop = key[len("outputs."):].rpartition(".")
                if dot:
                    per_output.setdefault(name, {})[prop] = float(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
    if per_output:
        preferred = per_output.get(os.environ.get("DRIFTWM_OUTPUT") or "")
        best = preferred or next(iter(per_output.values()))
        cam_x = best.get("camera_x", cam_x)
        cam_y = best.get("camera_y", cam_y)
        zoom = best.get("zoom", zoom)
    # The state file carries no output size, so keep the last one we learned.
    out_w, out_h = (previous.out_w, previous.out_h) if previous else (1920.0, 1080.0)
    return Snapshot(
        cam_x=cam_x, cam_y=cam_y, zoom=max(0.05, zoom), out_w=out_w, out_h=out_h,
        windows=windows, bookmarks=previous.bookmarks if previous else {},
        alive=True, source="state-file", stamp=time.time(),
    )


class StateStore:
    """The newest compositor snapshot, plus how the frame source hears about it.

    Parsing and polling live on a reader thread. A snapshot only counts as new
    when its signature (camera, zoom, window geometry, focus, bookmarks)
    changes, so a compositor that re-announces identical state - which driftwm
    does while anything animates - costs no repaint, and `on_change` only pokes
    the frame loop when there is something to draw.
    """

    FILE_POLL = 0.25  # state-file cadence when subscribe is unavailable
    STALE_POLL = 2.0  # safety net while subscribe is streaming
    UNWATCHED_POLL = 1.5  # nobody is looking: crawl
    BOOKMARKS_EVERY = 3.0
    SUB_RETRY = 3.0

    def __init__(self, args):
        self.args = args
        self.snapshot = Snapshot()
        self.dirty = True
        self.on_change = None
        # False while no Noctalia client is attached. A subscribe stream costs the
        # compositor a snapshot per rendered frame, so an unwatched companion
        # closes it and crawls instead of keeping the compositor busy.
        self.watching = True
        self._signature = None
        self._bookmarks = {}
        self._sub = None
        self._done = []
        self._file_mtime = 0.0

    # ── publishing ────────────────────────────────────────────────────────
    def publish(self, snap):
        """Replace the snapshot only when the canvas actually changed."""
        if not snap.bookmarks and self._bookmarks:
            snap.bookmarks = self._bookmarks
        signature = snap.signature()
        if signature == self._signature:
            return False
        self._signature = signature
        self.snapshot = snap
        self.dirty = True
        notify = self.on_change
        if notify is not None:
            try:
                notify()
            except Exception:  # a lost wake-up must not kill the reader
                pass
        return True

    def touch(self):
        self.dirty = True

    # ── driftwm plumbing ──────────────────────────────────────────────────
    def _stop_sub(self):
        """Close the subscribe stream, keeping the handle so it can be reaped."""
        sub = self._sub
        if sub is None:
            return
        self._sub = None
        try:
            sub.stdout.close()
        except OSError:
            pass
        try:
            sub.terminate()
        except OSError:
            pass
        self._done.append(sub)

    def _reap(self):
        """Don't leave terminated driftwm clients as zombies."""
        for proc in [p for p in self._done if p.poll() is not None]:
            self._done.remove(proc)

    def _start_sub(self):
        """Ask driftwm to push state; it emits one event per rendered frame."""
        if self.args.no_subscribe:
            return
        try:
            self._sub = subprocess.Popen(
                ["driftwm", "msg", "--json", "subscribe"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL, bufsize=0,
            )
        except OSError:
            self._sub = None

    def _poll_state_file(self):
        """Fallback reader for a compositor without subscribe."""
        try:
            stat = os.stat(self.args.state_file)
        except OSError:
            if self.snapshot.alive:
                self.publish(Snapshot(bookmarks=self._bookmarks, alive=False,
                                      source="state file missing"))
            self._file_mtime = 0.0
            return
        if stat.st_mtime == self._file_mtime and self.snapshot.alive:
            return  # untouched since last read
        self._file_mtime = stat.st_mtime
        try:
            with open(self.args.state_file, "r", encoding="utf-8", errors="replace") as handle:
                raw = handle.read()
        except OSError:
            return
        try:
            self.publish(snapshot_from_state_file(raw, self.snapshot))
        except Exception:  # a half-written file must not kill the reader
            pass

    def _refresh_bookmarks(self):
        """Bookmarks are not in the state stream, so poll them cheaply."""
        try:
            res = subprocess.run(
                ["driftwm", "msg", "--json", "bookmark"],
                capture_output=True, text=True, timeout=1.5, stdin=subprocess.DEVNULL,
            )
            marks = json.loads(res.stdout or "{}").get("Ok", {}).get("Bookmarks")
        except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
            return
        if not isinstance(marks, dict):
            return
        clean = {}
        for name, position in marks.items():
            try:
                clean[str(name)] = (float(position[0]), float(position[1]))
            except (TypeError, ValueError, IndexError):
                continue
        if clean == self._bookmarks:
            return
        self._bookmarks = clean
        old = self.snapshot
        self.publish(Snapshot(
            cam_x=old.cam_x, cam_y=old.cam_y, zoom=old.zoom,
            out_w=old.out_w, out_h=old.out_h, windows=old.windows,
            bookmarks=clean, alive=old.alive, source=old.source, stamp=time.time(),
        ))

    # ── reader thread ─────────────────────────────────────────────────────
    def run(self):
        """Stream subscribe events; fall back to the state file when absent."""
        self._start_sub()
        buffer = bytearray()
        next_sub_try = time.monotonic()
        next_file_poll = 0.0
        next_bookmarks = 0.0
        while True:
            now = time.monotonic()
            self._reap()
            if not self.watching and self._sub is not None:
                self._stop_sub()
            sub = self._sub
            if sub is None:
                if not self.args.no_subscribe and self.watching and now >= next_sub_try:
                    next_sub_try = now + self.SUB_RETRY
                    self._start_sub()
                if now >= next_file_poll:
                    cadence = self.FILE_POLL if self.watching else self.UNWATCHED_POLL
                    next_file_poll = now + cadence
                    self._poll_state_file()
            else:
                try:
                    ready, _, _ = select.select([sub.stdout], [], [], 0.25)
                except (OSError, ValueError):
                    ready = []
                if ready:
                    try:
                        chunk = os.read(sub.stdout.fileno(), 65536)
                    except OSError:
                        chunk = b""
                    if not chunk:
                        buffer.clear()
                        self._stop_sub()
                        next_sub_try = time.monotonic() + 1.0
                        continue
                    buffer += chunk
                    while True:
                        newline = buffer.find(b"\n")
                        if newline < 0:
                            break
                        line = bytes(buffer[:newline])
                        del buffer[: newline + 1]
                        self._handle_event(line)
                    if len(buffer) > 8_000_000:  # runaway guard
                        buffer.clear()
                elif now >= next_file_poll:
                    next_file_poll = now + self.STALE_POLL
                    self._poll_state_file()
            now = time.monotonic()
            if now >= next_bookmarks:
                next_bookmarks = now + self.BOOKMARKS_EVERY
                self._refresh_bookmarks()

    def _handle_event(self, line):
        if not line.strip():
            return
        try:
            payload = json.loads(line)
        except ValueError:
            return
        state = payload.get("State") if isinstance(payload, dict) else None
        if not isinstance(state, dict):
            return
        try:
            self.publish(snapshot_from_state_dict(state, self.snapshot))
        except Exception:
            pass


def snapshot_payload(snap, rect, pid):
    """The view.json body: transform plus the inventory the panel lists."""
    windows = []
    for (wid, app_id, title, wx, wy, ww, wh, focused, suspended, widget) in snap.windows:
        windows.append({
            "id": int(wid), "app_id": app_id, "title": title,
            "x": int(round(wx)), "y": int(round(wy)),
            "w": int(round(ww)), "h": int(round(wh)),
            "focused": bool(focused), "suspended": bool(suspended), "widget": bool(widget),
        })
    return {
        "view": rect,
        "camera": [snap.cam_x, snap.cam_y],
        "zoom": snap.zoom,
        "output": [snap.out_w, snap.out_h],
        "windows": windows,
        "bookmarks": {name: [pos[0], pos[1]] for name, pos in snap.bookmarks.items()},
        "alive": snap.alive,
        "source": snap.source,
        "pid": pid,
        "stamp": time.time(),
    }
