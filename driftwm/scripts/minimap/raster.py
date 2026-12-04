"""Vector icons to PNG, for themes that ship nothing but SVG.

KDE (Breeze, and hicolor's `scalable/` entries) and most GNOME themes carry no
bitmap at any size, so an icon path from the shell can be XML and the painter,
which decodes PNG and nothing else, has to get a bitmap made first. librsvg's
own converter is the first choice and ImageMagick and Inkscape the fallbacks;
whichever is on `PATH` wins, and with none of them the caller keeps its
existing "draw the window bare" behaviour.

Making a bitmap costs 70-300 ms, so it never happens on the frame loop: one
worker thread owns the subprocess and the PNG goes to XDG_CACHE_HOME keyed by
source path, mtime and size, which is what turns it into a once-per-icon cost
that also survives panel restarts.
"""

from __future__ import annotations

import hashlib
import os
import queue
import re
import shutil
import subprocess
import threading

from .png import PNG_MAGIC
from .units import MAX_SPRITE, clamp

# One size for every raster: the largest sprite the painter ever builds, so a
# sprite is never scaled up from a smaller bitmap.
RASTER_PX = MAX_SPRITE

MAX_SOURCE_BYTES = 4_000_000
JOB_TIMEOUT = 12.0
SVG_TAG = re.compile(rb"<svg\b[^>]*>", re.IGNORECASE | re.DOTALL)
ATTR = re.compile(rb"""\b(%s)\s*=\s*["']([^"']+)["']""" % rb"width|height")
VIEW_BOX = re.compile(rb"""\bviewBox\s*=\s*["']([^"']+)["']""")

# CSS absolute lengths, in px. '%' is relative, so it is deliberately absent.
UNITS = {"px": 1.0, "pt": 96.0 / 72.0, "pc": 16.0, "in": 96.0, "cm": 96.0 / 2.54,
         "mm": 96.0 / 25.4, "q": 96.0 / 101.6, "em": 16.0, "ex": 8.0, "": 1.0}


def cache_root(override=None):
    if override:
        return override
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "driftwm-minimap", "icons")


def _length(text):
    """'64', '64px', '0.5in' -> px, or None when it is not an absolute length."""
    text = text.decode("ascii", "ignore").strip().lower()
    if not text:
        return None
    digits = re.match(r"^[-+0-9.eE]+", text)
    if not digits:
        return None
    unit = text[digits.end():]
    if unit not in UNITS or not UNITS[unit]:
        return None
    try:
        return float(digits.group(0)) * UNITS[unit]
    except ValueError:
        return None


def _intrinsic_px(path):
    """The larger intrinsic side of an SVG, in px, used to pick a render density.

    Icon SVGs state a size (`width`/`height`) or a `viewBox`; themes that give
    neither are rare and get a sane default rather than a parse error.
    """
    try:
        with open(path, "rb") as handle:
            head = handle.read(16_384)
    except OSError:
        return 64.0
    match = SVG_TAG.search(head)
    tag = match.group(0) if match else b""
    sides = []
    for found in ATTR.finditer(tag):
        value = _length(found.group(2))
        if value and value > 0:
            sides.append(value)
    if len(sides) < 2:
        box = VIEW_BOX.search(tag)
        if box:
            parts = re.split(rb"[\s,]+", box.group(1).strip())
            if len(parts) == 4:
                width, height = _length(parts[2]), _length(parts[3])
                if width and height and width > 0 and height > 0:
                    sides = [width, height]
    if not sides:
        return 64.0
    return max(sides)


def _cmd_rsvg(exe, src, out, px):
    # No background flag: rsvg-convert leaves the canvas transparent by default,
    # and the one spelling of that flag is not portable across its versions.
    return [exe, "-w", str(px), "-h", str(px), "-f", "png", "-o", out, src]


def _cmd_magick(exe, src, out, px):
    # ImageMagick ignores -size for vectors, so push the render density to the
    # px-per-inch this icon needs and resample to the sprite source size.
    density = clamp(96.0 * px / _intrinsic_px(src), 24.0, 8000.0)
    return [exe, "-background", "none", "-density", f"{density:.1f}", src,
            "-resize", f"{px}x{px}!", out]


def _cmd_inkscape(exe, src, out, px):
    return [exe, "--export-type=png", f"--export-filename={out}",
            f"--export-width={px}", f"--export-height={px}",
            "--export-background-opacity=0", src]


BUILDERS = {"rsvg-convert": _cmd_rsvg, "magick": _cmd_magick, "convert": _cmd_magick,
            "inkscape": _cmd_inkscape}


def discover():
    """[(argv builder, executable)] in preference order, for what is installed."""
    found = []
    for name in ("rsvg-convert", "magick", "convert", "inkscape"):
        exe = shutil.which(name)
        if exe:
            found.append((BUILDERS[name], exe))
    return found


class Rasterizer:
    """Turns one icon path into a cached PNG, off the calling thread."""

    def __init__(self, cache_dir=None, px=RASTER_PX):
        self.px = int(px)
        self.cache_dir = cache_root(cache_dir)
        self.builders = discover()
        self.notifier = None  # set by the frame loop: called after any result
        self._jobs = queue.Queue()
        self._results = queue.SimpleQueue()
        self._thread = None
        self._guarded = threading.Lock()
        self._in_flight = 0

    def available(self):
        return bool(self.builders)

    def cache_path(self, src):
        """Where this source's PNG lives (whether or not it has been made)."""
        try:
            info = os.stat(src)
            stamp = f"{info.st_mtime_ns}:{info.st_size}"
        except OSError:
            stamp = "0:0"
        key = f"{os.path.abspath(src)}\0{stamp}\0{self.px}"
        digest = hashlib.sha1(key.encode("utf-8", "surrogateescape")).hexdigest()[:20]
        return os.path.join(self.cache_dir, f"{digest}.png")

    def request(self, src):
        """Queue a rasterisation; returns at once. Call only when available()."""
        out = self.cache_path(src)
        if os.path.exists(out):
            self._results.put((src, out))
            self._notify()
            return
        with self._guarded:
            self._in_flight += 1
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="driftwm-raster",
                                                daemon=True)
                self._thread.start()
        self._jobs.put((src, out))

    def pending(self):
        with self._guarded:
            return self._in_flight > 0

    def take_ready(self):
        """[(source, png path or None)] finished since the last call."""
        done = []
        while True:
            try:
                done.append(self._results.get_nowait())
            except queue.Empty:
                return done

    def stop(self):
        """Retire the worker thread; nothing is queued behind the sentinel."""
        self._jobs.put(None)

    # ── worker ────────────────────────────────────────────────────────────
    def _notify(self):
        callback = self.notifier
        if callback is not None:
            try:
                callback()
            except Exception:  # a wake-up is best effort, never a crash
                pass

    def _run(self):
        while True:
            job = self._jobs.get()
            if job is None:
                return
            src, out = job
            made = self._render(src, out)
            self._results.put((src, made))
            with self._guarded:
                self._in_flight -= 1
            self._notify()

    def _render(self, src, out):
        try:
            if os.path.getsize(src) > MAX_SOURCE_BYTES:
                return None
        except OSError:
            return None
        os.makedirs(self.cache_dir, exist_ok=True)
        # Converters pick their output format off the file extension, so the
        # scratch name has to keep the .png or ImageMagick happily writes SVG.
        stem = os.path.splitext(os.path.basename(out))[0]
        tmp = os.path.join(self.cache_dir, f"{stem}.{os.getpid()}.tmp.png")
        for build, exe in self.builders:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            try:
                done = subprocess.run(build(exe, src, tmp, self.px),
                                      stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL,
                                      timeout=JOB_TIMEOUT,
                                      check=False)
            except (OSError, subprocess.SubprocessError):
                continue
            try:
                if done.returncode != 0 or os.path.getsize(tmp) <= 32:
                    continue
                with open(tmp, "rb") as handle:
                    magic = handle.read(8)
                if magic != PNG_MAGIC:
                    continue
                os.replace(tmp, out)
                return out
            except OSError:
                continue
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return None
