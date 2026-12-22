"""Noctalia's pixel-stream protocol: HELLO/REQUEST in, BUFFER/FRAME out.

Frames live in sealed memfds handed over the socket with SCM_RIGHTS, so pixel
data never passes through the shell's plugin script. One client is served at a
time and a replacement companion rebounding our socket path retires this one.

The loop is event-driven rather than a fixed animation clock: the state reader
pokes a self-pipe when DriftWM publishes anything new, pointer input and theme
changes come through file mtimes, and the only thing that ever needs a short
select timeout is the view easing toward its target. With a static canvas and a
connected client the companion sleeps through its whole timeout.
"""

from __future__ import annotations

import fcntl
import os
import select
import socket
import struct
import sys
import threading
import time

from .state import snapshot_payload
from .units import write_json_atomic

HELLO, REQUEST = 1, 2  # Noctalia -> companion
BUFFER, FRAME = 1, 2  # companion -> Noctalia
PROTOCOL_VERSION = 1

MFD_ALLOW_SEALING = 0x0002
F_ADD_SEALS = 1033  # F_LINUX_SPECIFIC_BASE (1024) + 9
F_SEAL_SHRINK = 0x0002

MIN_FRAME_GAP = 0.033  # 30 fps ceiling: an overview map gains nothing above it
EASE_TICK = 0.03  # view animation is running
IDLE_TICK = 1.0  # nothing to do: heartbeat, ownership and idle-exit checks
ICON_POLL = 0.15  # icons.json stat cadence: a fresh icon repaints within one poll
HEARTBEAT_EVERY = 1.0
OWNERSHIP_EVERY = 1.0


def make_buffer(width, height):
    """A sealed memfd big enough for one RGBA frame."""
    fd = os.memfd_create("driftwm-minimap", MFD_ALLOW_SEALING)
    size = width * height * 4
    try:
        os.ftruncate(fd, size)
        fcntl.fcntl(fd, F_ADD_SEALS, F_SEAL_SHRINK)
    except OSError:
        os.close(fd)
        raise
    return fd, size


class Stream:
    """Serves one Noctalia client and repaints only when something changed."""

    def __init__(self, args, store, painter):
        self.args = args
        self.store = store
        self.painter = painter
        # A rasterisation finishing in the worker thread is a new icon: poke the
        # loop instead of letting it sleep out its idle timeout waiting for one.
        if painter.icons is not None:
            painter.icons.raster.notifier = self.wake
        self.socket_inode = None
        self.wake_read, self.wake_write = os.pipe()
        # Both ends non-blocking: a drained read must not park the frame loop,
        # and a full pipe must not park the state thread (the pending data is
        # itself the wake-up, so losing a byte only merges two wake-ups).
        os.set_blocking(self.wake_read, False)
        os.set_blocking(self.wake_write, False)
        store.on_change = self.wake
        self.buffers = [None, None]
        self.attached = set()
        self.last_sent = 1
        self.last_frame_at = 0.0
        self.pending_request = False
        self.client = None
        self.listener = None
        self.stop = False
        self.last_client = time.monotonic()
        self.last_heartbeat = 0.0
        self.last_ownership_check = 0.0
        self.published_key = None
        # The panel rewrites icons.json as it resolves icons, and nothing else
        # pokes the wake pipe when that happens: stat the file on a cadence so a
        # fresh icon repaints within one poll instead of out the idle timeout.
        self._icon_stamp = self._stat_icons()
        self._icon_thread = None
        if self.args.icons:
            self._icon_thread = threading.Thread(target=self._watch_icons,
                                                 name="driftwm-icon-watch", daemon=True)
            self._icon_thread.start()

    def _stat_icons(self):
        try:
            return os.stat(self.args.icons).st_mtime_ns
        except OSError:
            return None

    def _watch_icons(self):
        """Wake the frame loop whenever icons.json changes.

        The panel writes the file atomically, so a changed mtime means a
        complete file; the loop does the actual reading on its next pass.
        """
        while not self.stop:
            stamp = self._stat_icons()
            if stamp != self._icon_stamp:
                self._icon_stamp = stamp
                self.wake()
            time.sleep(ICON_POLL)

    # ── wake-up plumbing ──────────────────────────────────────────────────
    def wake(self):
        """Called from the state thread; wakes select() without touching it."""
        try:
            os.write(self.wake_write, b"\x01")
        except BlockingIOError:
            pass
        except OSError:
            pass

    def _drain_wake(self):
        """Clear the pipe; the pending wake-ups are worth one loop iteration."""
        try:
            while os.read(self.wake_read, 4096):
                pass
        except (BlockingIOError, InterruptedError):
            pass
        except OSError:
            pass

    def close(self):
        for fd in (self.wake_read, self.wake_write):
            try:
                os.close(fd)
            except OSError:
                pass

    def timeout_for(self, now):
        if self.client is not None and self.pending_request and self.store.dirty:
            # A frame is owed; wake the moment the repaint ceiling allows it.
            return max(0.0, MIN_FRAME_GAP - (now - self.last_frame_at))
        if self.painter.animating:
            return EASE_TICK
        return IDLE_TICK

    # ── buffers ───────────────────────────────────────────────────────────
    def buffer_for(self, index, width, height):
        want = width * height * 4
        slot = self.buffers[index]
        if slot is None or slot[1] != want:
            if slot is not None:
                try:
                    os.close(slot[0])
                except OSError:
                    pass
            slot = make_buffer(width, height)
            self.buffers[index] = slot
            self.attached.discard(index)
        return slot

    def send_buffer(self, index, width, height):
        fd = self.buffers[index][0]
        ancillary = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("<i", fd))]
        self.client.sendmsg([struct.pack("<IIII", BUFFER, index, width, height)], ancillary)

    def emit_frame(self):
        data, _view = self.painter.render(self.store.snapshot)
        index = 1 - self.last_sent
        width, height = self.painter.w, self.painter.h
        try:
            fd = self.buffer_for(index, width, height)[0]
            os.pwrite(fd, data, 0)
            if index not in self.attached:
                self.send_buffer(index, width, height)
                self.attached.add(index)
            self.client.send(struct.pack("<II", FRAME, index))
        except OSError as exc:
            print(f"send failed: {exc}", file=sys.stderr)
            self.drop_client()
            return
        self.last_sent = index
        self.last_frame_at = time.monotonic()
        self.pending_request = False
        self.store.dirty = False

    # ── socket plumbing ───────────────────────────────────────────────────
    def open_listener(self):
        path = self.args.socket
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        sock.bind(path)
        os.chmod(path, 0o600)
        sock.listen(4)
        self.listener = sock
        # Remember which inode we own: an orphan from an earlier session must not
        # delete the socket its replacement is now serving on.
        try:
            self.socket_inode = os.stat(path).st_ino
        except OSError:
            self.socket_inode = None
        print(f"listening on {path}", file=sys.stderr)

    def close_listener(self):
        if self.listener is not None:
            try:
                self.listener.close()
            except OSError:
                pass
            self.listener = None
        try:
            if self.socket_inode is not None and os.stat(self.args.socket).st_ino == self.socket_inode:
                os.unlink(self.args.socket)
        except OSError:
            pass

    def owns_socket(self):
        if self.socket_inode is None:
            return True
        try:
            return os.stat(self.args.socket).st_ino == self.socket_inode
        except OSError:
            return False

    def drop_client(self):
        if self.client is not None:
            try:
                self.client.close()
            except OSError:
                pass
            self.client = None
            self.store.watching = False  # stop the compositor streaming to nobody
        self.attached = set()
        self.pending_request = False

    def read_client(self):
        """Consume one control message; False when the client went away."""
        try:
            data = self.client.recv(64)
        except (BlockingIOError, InterruptedError):
            return True
        except OSError as exc:
            print(f"client read error: {exc}", file=sys.stderr)
            self.drop_client()
            return False
        if not data:
            print("client disconnected", file=sys.stderr)
            self.drop_client()
            return False
        if len(data) < 8:
            print(f"malformed {len(data)}-byte message, dropping client", file=sys.stderr)
            self.drop_client()
            return False
        kind, value = struct.unpack("<II", data[:8])
        if kind == HELLO:
            if value != PROTOCOL_VERSION:
                print(f"unsupported protocol version {value}", file=sys.stderr)
                self.drop_client()
                return False
            self.store.touch()  # a fresh client always wants the current picture
        elif kind == REQUEST:
            self.pending_request = True
        self.last_client = time.monotonic()
        return True

    # ── main loop ─────────────────────────────────────────────────────────
    def run(self):
        self.open_listener()
        try:
            while not self.stop:
                readers = [self.listener, self.wake_read]
                if self.client is not None:
                    readers.append(self.client)
                now = time.monotonic()
                try:
                    ready, _, _ = select.select(readers, [], [], self.timeout_for(now))
                except (OSError, select.error):
                    break
                now = time.monotonic()

                if self.listener in ready:
                    self.accept()
                if self.client is not None and self.client in ready and not self.read_client():
                    continue
                woke = self.wake_read in ready
                if woke:
                    self._drain_wake()

                changed = woke
                if self.painter.palette.refresh():
                    changed = True
                if self.painter.refresh_input():
                    changed = True
                if self.painter.pump_icons():
                    changed = True
                snap = self.store.snapshot
                if self.painter.update_view(snap):
                    changed = True
                if changed:
                    self.store.touch()

                self.publish_view(snap, now)
                self.beat(now)

                if (self.client is not None and self.pending_request and self.store.dirty
                        and now - self.last_frame_at >= MIN_FRAME_GAP):
                    self.emit_frame()

                if now - self.last_ownership_check > OWNERSHIP_EVERY:
                    self.last_ownership_check = now
                    if not self.owns_socket():
                        print("socket taken over by a newer companion, exiting", file=sys.stderr)
                        break

                if (self.client is None and self.args.idle_exit > 0
                        and now - self.last_client > self.args.idle_exit):
                    print("no client for too long, exiting", file=sys.stderr)
                    break
        finally:
            self.drop_client()
            self.close_listener()
            self.close()

    def accept(self):
        try:
            conn, _ = self.listener.accept()
        except OSError:
            return
        self.drop_client()
        conn.setblocking(False)
        self.client = conn
        self.last_client = time.monotonic()
        self.store.watching = True  # reopen the subscribe stream we paused
        self.store.touch()
        print("client connected", file=sys.stderr)

    def publish_view(self, snap, now):
        """Publish the transform + inventory the panel maps clicks with.

        Written only when the frame or the state actually moved, and only while
        a client is displaying our frames.
        """
        if not self.args.view_out or self.client is None:
            return
        key = (self.painter.rev, id(snap))
        if key == self.published_key:
            return
        self.published_key = key
        rect = self.painter.view
        write_json_atomic(self.args.view_out, snapshot_payload(snap, {
            "left": rect.left if rect else 0.0,
            "right": rect.right if rect else 1.0,
            "top": rect.top if rect else 0.0,
            "bottom": rect.bottom if rect else -1.0,
            "frame": [self.painter.w, self.painter.h],
            "rev": self.painter.rev,
        }, os.getpid()))

    def beat(self, now):
        if not self.args.heartbeat or now - self.last_heartbeat < HEARTBEAT_EVERY:
            return
        self.last_heartbeat = now
        try:
            with open(self.args.heartbeat, "w", encoding="utf-8") as handle:
                handle.write(f"{os.getpid()} {time.time():.3f}\n")
        except OSError:
            pass
