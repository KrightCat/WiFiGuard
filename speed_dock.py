"""Taskbar-aware snap geometry and hover state, in Windows desktop coordinates."""
from dataclasses import dataclass

EDGES = ('left', 'right', 'top', 'bottom')
SNAP_DISTANCE = 14
LEAVE_DELAY = .55


def nearest_edge(rect, area, scale, movement=(0, 0)):
    """Called only on release. A free window near an edge is never auto-docked on launch."""
    x, y, w, h = rect
    left, top, right, bottom = area
    gaps = (x-left, right-x-w, y-top, bottom-y-h)
    dx, dy = movement
    # At a corner prefer the edge the pointer was moving towards.
    directions = (-dx, dx, -dy, dy)
    index = min(range(4), key=lambda n: (abs(gaps[n]), -directions[n]))
    return EDGES[index] if abs(gaps[index]) <= round(SNAP_DISTANCE * scale) else ''


def align(rect, area, edge):
    """Anchor the expanded (not the handle) rectangle, even after a size change."""
    x, y, w, h = rect
    left, top, right, bottom = area
    if edge == 'left':
        x = left
    elif edge == 'right':
        x = right-w
    elif edge == 'top':
        y = top
    elif edge == 'bottom':
        y = bottom-h
    return x, y, w, h


def compact_size(edge):
    """Logical size of the two rows at the sides, or one row at top/bottom."""
    return (94, 46) if edge in ('left', 'right') else (180, 30)


def handle_rect(rect, edge, scale, progress=1.0):
    """Pin the outer edge for every animation frame. Never shrink past legibility
    unless the expanded widget itself is too small to contain the compact one."""
    if edge not in EDGES or progress <= 0:
        return rect
    x, y, w, h = rect
    cw, ch = compact_size(edge)
    factor = min(w/cw, h/ch, max(scale, min(w/248, h/76)))
    width = max(1, round(w + (cw*factor - w)*progress))
    height = max(1, round(h + (ch*factor - h)*progress))
    if edge in ('left', 'right'):
        return x if edge == 'left' else x+w-width, y+(h-height)//2, width, height
    return x+(w-width)//2, y if edge == 'top' else y+h-height, width, height


FOLD_SECONDS = .23
OPEN_SECONDS = .18


@dataclass
class DockState:
    edge: str = ''
    collapsed: bool = False  # target, independent of the current visual frame
    away_since: float | None = None
    phase: float = 0.
    _last_tick: float | None = None

    @property
    def progress(self):
        # Smoothstep keeps both endpoints still and is reversible mid-flight.
        return self.phase * self.phase * (3 - 2*self.phase)

    @property
    def moving(self):
        return self.phase != float(self.collapsed)

    def settle(self):
        self.phase = float(self.collapsed)
        self._last_tick = None

    def advance(self, now):
        if not self.moving:
            return False
        elapsed = max(0., now - self._last_tick)
        if self.collapsed:
            self.phase = min(1., self.phase + elapsed/FOLD_SECONDS)
        else:
            self.phase = max(0., self.phase - elapsed/OPEN_SECONDS)
        self._last_tick = now if self.moving else None
        return True

    def select(self, edge, *, initial=False):
        if self.edge != edge:
            self.edge = edge
            self.collapsed = bool(edge and initial)
            self.away_since = None
            self.settle()

    def observe(self, inside, now):
        """Return true on a target change, preserving the last painted frame."""
        if not self.edge:
            return False
        previous = self.collapsed
        if inside:
            self.away_since = None
            self.collapsed = False
        elif not self.collapsed:
            if self.away_since is None:
                self.away_since = now
            elif now - self.away_since >= LEAVE_DELAY:
                self.collapsed = True
                self.away_since = None
        if self.collapsed == previous:
            return False
        self._last_tick = now if self.moving else None
        return True
