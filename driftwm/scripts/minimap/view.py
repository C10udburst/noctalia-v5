"""The world<->frame transform.

Two rules shape the view:

* it always contains every window and bookmark on the canvas. Containment is
  enforced on each frame (the eased target is unioned with the bounds), so a new
  window far away appears immediately instead of being scrolled into over half a
  second, and the first frame after DriftWM state arrives is already correct;
* the rect keeps the frame's aspect ratio, so the shell shows the image with no
  letterboxing and a pointer position maps to canvas coordinates linearly.

A Rect is (left, bottom, right, top) in canvas coordinates with +y up, matching
DriftWM's own convention. Fields are always read by name - mixing positional
order is exactly how a top/bottom swap hides until it is expensive.
"""

from __future__ import annotations

from collections import namedtuple

PAD_RATIO = 0.08
MIN_PAD = 260.0
MIN_SPAN_X = 1400.0
MIN_SPAN_Y = 1000.0
MAX_SPAN = 50_000_000.0
EASE = 0.3
BOOKMARK_HALO = 150.0


class Rect(namedtuple("Rect", "left bottom right top")):
    """An axis-aligned world rectangle, Y up."""

    __slots__ = ()

    @property
    def width(self):
        return self.right - self.left

    @property
    def height(self):
        return self.top - self.bottom

    @property
    def center_x(self):
        return (self.left + self.right) / 2.0

    @property
    def center_y(self):
        return (self.bottom + self.top) / 2.0

    def contains(self, x, y):
        return self.left <= x <= self.right and self.bottom <= y <= self.top


def union(one, other):
    """Smallest rect holding both. Either side may be None."""
    if one is None:
        return other
    if other is None:
        return one
    return Rect(min(one.left, other.left), min(one.bottom, other.bottom),
                max(one.right, other.right), max(one.top, other.top))


def window_bounds(windows):
    """Tight bounds of a list of (id, app, title, x, y, w, h, ...) tuples."""
    box = None
    for item in windows or ():
        _, _, _, wx, wy, ww, wh = item[:7]
        if ww <= 0 or wh <= 0:
            continue
        box = union(box, Rect(wx - ww / 2.0, wy - wh / 2.0, wx + ww / 2.0, wy + wh / 2.0))
    return box


def bookmark_bounds(bookmarks):
    box = None
    for bx, by in (bookmarks or {}).values():
        box = union(box, Rect(bx - BOOKMARK_HALO, by - BOOKMARK_HALO,
                              bx + BOOKMARK_HALO, by + BOOKMARK_HALO))
    return box


def camera_rect(cam_x, cam_y, zoom, out_w, out_h):
    """The region the user is actually looking at."""
    half_w = out_w / (2.0 * max(0.05, zoom))
    half_h = out_h / (2.0 * max(0.05, zoom))
    return Rect(cam_x - half_w, cam_y - half_h, cam_x + half_w, cam_y + half_h)


def viewport_rects(snapshot):
    """One rect per output: DriftWM gives every monitor its own camera."""
    rects = []
    for viewport in getattr(snapshot, "viewports", ()) or ():
        rects.append(camera_rect(viewport.cam_x, viewport.cam_y, viewport.zoom,
                                 viewport.out_w, viewport.out_h))
    if not rects:
        rects.append(camera_rect(snapshot.cam_x, snapshot.cam_y, snapshot.zoom,
                                 snapshot.out_w, snapshot.out_h))
    return rects


def pad(box, ratio=PAD_RATIO, minimum=MIN_PAD):
    if box is None:
        return None
    pad_x = max(box.width * ratio, minimum)
    pad_y = max(box.height * ratio, minimum)
    return Rect(box.left - pad_x, box.bottom - pad_y, box.right + pad_x, box.top + pad_y)


def with_min_span(box, min_span_x=MIN_SPAN_X, min_span_y=MIN_SPAN_Y):
    """Never frame the canvas so tightly that one window fills the map."""
    if box is None:
        return None
    span_x = min(max(box.width, min_span_x), MAX_SPAN)
    span_y = min(max(box.height, min_span_y), MAX_SPAN)
    return Rect(box.center_x - span_x / 2.0, box.center_y - span_y / 2.0,
                box.center_x + span_x / 2.0, box.center_y + span_y / 2.0)


def fit_aspect(box, aspect):
    """Expand whichever axis is short so the image needs no letterboxing."""
    if box is None or aspect <= 0:
        return box
    span_x, span_y = box.width, box.height
    if span_x / span_y < aspect:
        span_x = span_y * aspect
    else:
        span_y = span_x / aspect
    return Rect(box.center_x - span_x / 2.0, box.center_y - span_y / 2.0,
                box.center_x + span_x / 2.0, box.center_y + span_y / 2.0)


def ease(current, goal, factor=EASE, tolerance=1.0):
    """Move current towards goal, snapping the last sliver away."""
    if goal is None:
        return current
    if current is None:
        return goal
    stop = max(tolerance, current.width * 0.0015)
    out = []
    for now, want in ((current.left, goal.left), (current.bottom, goal.bottom),
                      (current.right, goal.right), (current.top, goal.top)):
        delta = want - now
        out.append(want if abs(delta) <= stop else now + delta * factor)
    return Rect(*out)


def content_bounds(snapshot):
    """Everything that must stay on screen: all windows and bookmarks."""
    return union(window_bounds(snapshot.windows), bookmark_bounds(snapshot.bookmarks))


def framing(snapshot, aspect):
    """The frame we want: every window, plus every output's viewport."""
    box = content_bounds(snapshot)
    for rect in viewport_rects(snapshot):
        box = union(box, rect)
    if box is None:
        box = viewport_rects(snapshot)[0]
    return fit_aspect(with_min_span(pad(box)), aspect)


def containment(snapshot, aspect):
    """The frame we must never fall below: every window and bookmark."""
    box = content_bounds(snapshot)
    if box is None:
        return None
    return fit_aspect(with_min_span(pad(box)), aspect)


def step(current, target, must_show, aspect):
    """The next view: ease towards the framing, never below the containment floor.

    The aspect is re-fitted after the union rather than assumed. Two rects of the
    same aspect union into one of a *different* aspect (a wide view and a tall
    target take the width of one and the height of the other), and only fitting
    expands - so containment survives it and the world->pixel scale stays equal
    on both axes, which is what keeps windows the right shape.
    """
    start = current if current is not None else target
    return fit_aspect(union(ease(start, target), must_show), aspect)
