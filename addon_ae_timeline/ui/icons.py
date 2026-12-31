"""The timeline's own icons, drawn as smooth shapes in the style of After Effects.

Every icon is described around (0, 0) by a function that adds shapes to a ``Shape``. The finished icon stays on
the graphics card, so drawing it again only moves it: there can be thousands of keyframes on screen. Centres are
placed on whole pixels to stay crisp.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from functools import lru_cache

import gpu

from . import scale
from .aa_geometry import build_circle_mesh, build_polygon_mesh, build_polyline_mesh
from .gpu_primitives import draw_smooth_batch, draw_smooth_mesh, smooth_batch
from .theme import RGBA, AETheme


class Shape:
    """Collects smooth shapes into one mesh."""

    def __init__(self) -> None:
        self.verts: list = []
        self.cols: list = []
        self.tris: list = []

    def _add(self, mesh) -> None:
        verts, cols, tris = mesh
        base = len(self.verts)
        self.verts += verts
        self.cols += cols
        self.tris += [(a + base, b + base, c + base) for a, b, c in tris]

    def line(self, points, color: RGBA, width: float = 1.3, closed: bool = False) -> None:
        self._add(build_polyline_mesh(points, color, width, 1.0 / scale.factor, closed))

    def fill(self, points, color: RGBA, center: tuple[float, float] | None = None) -> None:
        """A convex shape, or one that is seen completely from its ``center``."""
        self._add(build_polygon_mesh(points, color, 1.0 / scale.factor, center))

    def dot(self, x: float, y: float, radius: float, color: RGBA) -> None:
        self._add(build_circle_mesh(x, y, radius, color, 20, 1.0 / scale.factor))

    def draw(self) -> None:
        draw_smooth_mesh(self.verts, self.cols, self.tris)


def arc(x: float, y: float, radius: float, start: float, end: float, steps: int = 16) -> list[tuple[float, float]]:
    """Points of an arc, angles in degrees."""
    angles = (math.radians(start + (end - start) * i / steps) for i in range(steps + 1))
    return [(x + math.cos(a) * radius, y + math.sin(a) * radius) for a in angles]


def ring(x: float, y: float, radius: float, steps: int = 24) -> list[tuple[float, float]]:
    return arc(x, y, radius, 0.0, 360.0, steps)[:-1]


def rounded_box(x0: float, y0: float, x1: float, y1: float, radius: float) -> list[tuple[float, float]]:
    r = min(radius, (x1 - x0) * 0.5, (y1 - y0) * 0.5)
    return [
        *arc(x1 - r, y1 - r, r, 0, 90, 5), *arc(x0 + r, y1 - r, r, 90, 180, 5),
        *arc(x0 + r, y0 + r, r, 180, 270, 5), *arc(x1 - r, y0 + r, r, 270, 360, 5),
    ]


@lru_cache(maxsize=512)
def _batch(_factor: float, build: Callable, *args):
    shape = Shape()
    build(shape, *args)
    return smooth_batch(shape.verts, shape.cols, shape.tris)


def _draw(cx: float, cy: float, build: Callable, *args) -> None:
    with gpu.matrix.push_pop():
        s = scale.factor
        gpu.matrix.translate(((math.floor(cx * s) + 0.5) / s, (math.floor(cy * s) + 0.5) / s))
        draw_smooth_batch(_batch(s, build, *args))


def forget_icons() -> None:
    """The add-on is switched off: leave nothing on the graphics card."""
    _batch.cache_clear()


# ---------------------------------------------------------------- kinds of layers

def _square(x: float, y: float, half: float) -> list[tuple[float, float]]:
    return [(x - half, y - half), (x + half, y - half), (x + half, y + half), (x - half, y + half)]


def _layer(s: Shape, kind: str, color: RGBA) -> None:
    line, fill, dot = s.line, s.fill, s.dot
    if kind == "MESH":  # cube
        line([(0.0, 5.4), (4.8, 2.7), (4.8, -2.7), (0.0, -5.4), (-4.8, -2.7), (-4.8, 2.7)], color, 1.1, closed=True)
        line([(-4.8, 2.7), (0.0, 0.0), (4.8, 2.7)], color, 1.1)
        line([(0.0, 0.0), (0.0, -5.4)], color, 1.1)
    elif kind == "EMPTY":  # null object: a frame with handles
        line(_square(0.0, 0.0, 4.0), color, 1.0, closed=True)
        for x, y in _square(0.0, 0.0, 4.0):
            fill(_square(x, y, 1.4), color)
    elif kind == "FONT":
        fill([(-4.6, 4.8), (-4.6, 2.2), (-3.4, 2.2), (-3.0, 3.4), (3.0, 3.4), (3.4, 2.2), (4.6, 2.2), (4.6, 4.8)], color)
        fill([(-0.9, 3.6), (-0.9, -3.8), (0.9, -3.8), (0.9, 3.6)], color)
        fill([(-2.2, -3.6), (-2.2, -4.8), (2.2, -4.8), (2.2, -3.6)], color)
    elif kind == "CURVE":  # shape: a star
        points = []
        for index in range(10):
            radius, angle = (2.3 if index % 2 else 5.6), math.radians(90.0 + 36.0 * index)
            points.append((math.cos(angle) * radius, math.sin(angle) * radius - 0.4))
        line(points, color, 1.1, closed=True)
    elif kind == "CAMERA":
        fill(rounded_box(-5.6, -3.4, 2.2, 3.4, 1.0), color)
        fill([(2.9, 0.0), (5.6, 2.8), (5.6, -2.8)], color)
    elif kind == "LIGHT":  # bulb
        line([(-1.6, -2.0), *arc(0.0, 1.7, 3.6, 238, -58, 20), (1.6, -2.0)], color, 1.1, closed=True)
        line([(-1.6, -3.7), (1.6, -3.7)], color, 1.1)
        line([(-0.8, -5.2), (0.8, -5.2)], color, 1.1)
    elif kind == "ARMATURE":  # bone
        line([(-3.0, -3.0), (-0.9, 1.7), (3.0, 3.0), (1.7, -0.9)], color, 1.1, closed=True)
        dot(-3.8, -3.8, 1.7, color)
        dot(3.8, 3.8, 1.7, color)
    elif kind == "LATTICE":
        for at in (-4.4, 0.0, 4.4):
            line([(-4.4, at), (4.4, at)], color, 1.0)
            line([(at, -4.4), (at, 4.4)], color, 1.0)
    elif kind in {"GREASEPENCIL", "GPENCIL"}:  # pencil
        line([(-5.0, -5.0), (-3.9, -1.7), (2.7, 4.9), (4.9, 2.7), (-1.7, -3.9)], color, 1.1, closed=True)
        fill([(-5.2, -5.2), (-4.4, -2.9), (-2.9, -4.4)], color)
    elif kind == "SPEAKER":
        fill([(-5.2, -1.7), (-5.2, 1.7), (-2.9, 1.7), (0.4, 4.6), (0.4, -4.6), (-2.9, -1.7)], color)
        line(arc(0.6, 0.0, 2.7, -48, 48, 8), color, 1.1)
        line(arc(0.6, 0.0, 5.0, -48, 48, 10), color, 1.1)
    elif kind == "META":  # two drops
        dot(-2.2, -1.2, 3.2, color)
        dot(2.8, 2.0, 2.4, color)
    elif kind == "SURFACE":  # bent sheet
        lower = [(-5.2, -3.6), (-2.6, -1.8), (0.4, -3.0), (3.0, -4.4), (5.2, -3.0)]
        upper = [(5.2, 3.6), (3.0, 2.2), (0.4, 3.6), (-2.6, 4.8), (-5.2, 3.0)]
        line(lower + upper, color, 1.1, closed=True)
    elif kind == "CURVES":  # hair
        for x in (-3.4, 0.0, 3.4):
            line([(x - 0.9, -4.8), (x + 0.6, -1.6), (x - 0.6, 1.6), (x + 0.9, 4.8)], color, 1.2)
    elif kind == "POINTCLOUD":
        for x, y in ((-3.8, -2.8), (0.2, -4.0), (3.8, -1.4), (-1.6, 0.6), (-4.0, 3.6), (1.8, 2.4), (4.4, 4.2)):
            dot(x, y, 1.15, color)
    elif kind == "VOLUME":  # cloud
        dot(-2.8, -0.8, 2.5, color)
        dot(0.4, 1.2, 3.3, color)
        dot(3.5, -1.0, 2.1, color)
        fill([(-2.8, -3.3), (3.5, -3.1), (3.5, 0.0), (-2.8, 0.0)], color)
    elif kind == "LIGHT_PROBE":
        line(ring(0.0, 0.0, 4.6), color, 1.1, closed=True)
        dot(0.0, 0.0, 1.9, color)
    elif kind == "IMAGE":  # picture
        line([(-5.4, -4.2), (5.4, -4.2), (5.4, 4.2), (-5.4, 4.2)], color, 1.1, closed=True)
        fill([(-4.4, -3.2), (-1.4, 1.0), (0.6, -1.4), (2.0, 0.2), (4.4, -3.2)], color)
        dot(2.6, 2.0, 1.0, color)
    elif kind == "COLLECTION":  # like a composition: a strip of frames
        line([(-5.4, -4.2), (5.4, -4.2), (5.4, 4.2), (-5.4, 4.2)], color, 1.1, closed=True)
        for x in (-3.0, 3.0):
            line([(x, -4.2), (x, 4.2)], color, 1.0)
        for x in (-4.2, 4.2):
            for y in (-2.2, 0.0, 2.2):
                fill(_square(x, y, 0.55), color)
    else:
        line(_square(0.0, 0.0, 4.0), color, 1.1, closed=True)


def draw_icon_layer(cx: float, cy: float, kind: str, color: RGBA) -> None:
    """What a layer is: mesh, null, text, camera..."""
    _draw(cx, cy, _layer, kind, color)


# ---------------------------------------------------------------- layer switches

def _eye(s: Shape, color: RGBA) -> None:
    half, lift = 5.5, 3.2  # two arcs that meet in the corners
    radius = (half * half + lift * lift) / (2.0 * lift)
    side = math.degrees(math.asin(half / radius))
    top = arc(0.0, lift - radius, radius, 90.0 + side, 90.0 - side)
    s.fill(top + [(x, -y) for x, y in reversed(top[1:-1])], color)
    s.dot(0.0, 0.0, 2.4, AETheme.BOX)
    s.dot(1.0, 0.7, 0.7, color)


def _solo(s: Shape, color: RGBA) -> None:
    s.dot(0.0, 0.0, 3.6, color)


def _lock(s: Shape, color: RGBA) -> None:
    s.fill(rounded_box(-4.2, -4.6, 4.2, 1.2, 0.8), color)
    s.line([(-2.7, 1.0), *arc(0.0, 2.3, 2.7, 180, 0, 10), (2.7, 1.0)], color, 1.4)
    s.dot(0.0, -1.1, 1.0, AETheme.BOX)
    s.line([(0.0, -1.3), (0.0, -2.9)], AETheme.BOX, 1.1)


def _ghost(s: Shape, shy: bool, color: RGBA) -> None:
    width, top, hem = 4.0, 0.7, -3.3
    head = arc(0.0, top, width, 0, 180, 18)
    if shy:  # solid, with dark eyes
        s.fill([*head, (-width, hem), (width, hem)], color)
        for x in (-2.65, 0.0, 2.65):
            s.dot(x, hem, 1.35, color)
        for x in (-1.45, 1.45):
            s.dot(x, 1.0, 0.95, AETheme.BOX)
        return
    folds = [(x, hem + (0.3 if index % 2 else -1.1)) for index, x in enumerate((-width, -2.65, -1.35, 0.0, 1.35, 2.65, width))]
    s.line([*head, *folds], color, 1.15, closed=True)
    for x in (-1.45, 1.45):
        s.dot(x, 1.0, 0.8, color)


def _label(s: Shape, color: RGBA) -> None:
    s.line([(-4.5, 1.2), (-4.5, 4.5), (-1.2, 4.5), (4.6, -1.3), (1.3, -4.6)], color, 1.2, closed=True)
    s.dot(-2.4, 2.4, 0.9, color)


def draw_icon_label(cx: float, cy: float, color: RGBA) -> None:
    """Tag in the header of the label colors."""
    _draw(cx, cy, _label, color)


_SWITCH_ICONS = {"EYE": _eye, "SOLO": _solo, "LOCK": _lock}


def _box_colors(hovered: bool) -> tuple[RGBA, RGBA]:
    """Fill and border of the dark box behind a switch or button."""
    return (AETheme.BOX_HOVER, AETheme.BOX_BORDER_HOVER) if hovered else (AETheme.BOX, AETheme.BOX_BORDER)


def _switch(s: Shape, kind: str, is_on: bool, is_dimmed: bool, hovered: bool) -> None:
    box = rounded_box(-6.0, -6.0, 6.0, 6.0, 1.5)
    fill, border = _box_colors(hovered)
    s.fill(box, fill)
    if hovered:
        s.line(box, border, 1.0, closed=True)
    if is_on:
        color = AETheme.ICON_HOVER if hovered else AETheme.ICON_OFF if is_dimmed else AETheme.ICON
    else:
        color = AETheme.ICON if hovered and kind == "SHY" else AETheme.ICON_OFF
    if kind == "SHY":
        _ghost(s, is_on, color)
    elif is_on or hovered:
        _SWITCH_ICONS[kind](s, color)


def draw_switch(cx: float, cy: float, kind: str, is_on: bool, hovered: bool, is_dimmed: bool = False) -> None:
    """Dark box of a layer switch. One that is off is empty; under the pointer it shows what it is for.

    The ghost is always there: solid for shy layers, which can vanish from the list, an outline for the others.
    """
    _draw(cx, cy, _switch, kind, is_on, is_dimmed, hovered)


def draw_switch_icon(cx: float, cy: float, kind: str, color: RGBA, is_on: bool = True) -> None:
    """The icon alone, for the header and the button above it."""
    if kind == "SHY":
        _draw(cx, cy, _ghost, is_on, color)
    else:
        _draw(cx, cy, _SWITCH_ICONS[kind], color)


# ---------------------------------------------------------------- property rows

def _button(s: Shape, is_on: bool, hovered: bool, half_width: float = 6.5) -> RGBA:
    """Dark box around an icon that is on or under the pointer. Returns the color of the icon."""
    if is_on or hovered:
        box = rounded_box(-half_width, -6.5, half_width, 6.5, 3.8)
        fill, border = _box_colors(hovered)
        s.fill(box, fill)
        s.line(box, border, 1.0, closed=True)
    if is_on:
        return AETheme.ACCENT_HOVER if hovered else AETheme.TEXT_ACCENT
    return AETheme.ICON_HOVER if hovered else AETheme.ICON


def _stopwatch(s: Shape, active: bool, hovered: bool) -> None:
    color = _button(s, active, hovered)
    s.line(ring(0.0, -0.9, 4.5), color, 1.2, closed=True)
    s.line([(0.0, 3.6), (0.0, 5.0)], color, 1.5)
    s.line([(-1.8, 5.3), (1.8, 5.3)], color, 1.4)
    s.line([(3.7, 2.9), (4.6, 3.8)], color, 1.4)
    s.line([(0.0, -0.9), (0.0, 1.8)] if not active else [(0.0, -0.9), (2.0, 1.1)], color, 1.2)
    s.dot(0.0, -0.9, 0.8, color)


def _chain(s: Shape, linked: bool, hovered: bool) -> None:
    color = _button(s, False, hovered, 8.5)
    if linked:
        color = AETheme.ACCENT_HOVER if hovered else AETheme.TEXT_ACCENT
    gap = 0.0 if linked else 1.4
    for side in (-1.0, 1.0):
        near, far = side * (1.0 + gap), side * (6.0 + gap * 0.4)
        s.line(rounded_box(min(near, far), -2.3, max(near, far), 2.3, 2.3), color, 1.2, closed=True)
    if linked:
        s.line([(-3.0, 0.0), (3.0, 0.0)], color, 1.4)


def _pickwhip(s: Shape, is_dragged: bool, hovered: bool) -> None:
    color = _button(s, False, hovered)
    if is_dragged:
        color = AETheme.TEXT_ACCENT
    turns, steps = 2.0, 44
    points = []
    for i in range(steps + 1):
        t = i / steps
        angle, radius = t * turns * math.tau, 0.8 + 4.9 * t
        points.append((math.cos(angle) * radius, math.sin(angle) * radius))
    s.line(points, color, 1.15)


def draw_icon_stopwatch(cx: float, cy: float, active: bool, hovered: bool) -> None:
    """Blue while the property is animated."""
    _draw(cx, cy, _stopwatch, active, hovered)


def draw_icon_chain(cx: float, cy: float, linked: bool, hovered: bool) -> None:
    """Scale chain toggle: joined links when linked, two separate ones when not."""
    _draw(cx, cy, _chain, linked, hovered)


def draw_disclosure(cx: float, cy: float, is_open: bool, color: RGBA) -> None:
    """Arrow that opens and closes a layer."""
    _draw(cx, cy, _chevron, "DOWN" if is_open else "RIGHT", 1.9, color)


def draw_icon_pickwhip(cx: float, cy: float, is_dragged: bool, hovered: bool) -> None:
    """The spiral "rope" of the parent pick whip."""
    _draw(cx, cy, _pickwhip, is_dragged, hovered)


# ---------------------------------------------------------------- keyframes and markers

def _upside_down(points) -> list[tuple[float, float]]:
    """The same points below the middle, going on downwards."""
    return [(x, -y) for x, y in reversed(points)]


# Right half of a keyframe from top to bottom: a diamond, an hourglass with soft sides, or a square
_HOURGLASS = [(4.6, 4.5), (4.6, 3.5), (4.2, 2.9), (3.35, 2.2), (2.4, 1.5), (1.9, 1.0), (1.7, 0.4)]
_KEY_HALVES = {
    "LINEAR": [(0.0, 4.7), (4.7, 0.0), (0.0, -4.7)],
    "BEZIER": _HOURGLASS + _upside_down(_HOURGLASS),
    "CONSTANT": [(4.5, 4.5), (4.5, -4.5)],
}
# The blue line around a selected one
_HOURGLASS_LINE = [
    (5.0, 6.9), (5.9, 6.65), (6.45, 6.1), (6.7, 5.2), (6.7, 3.9), (6.45, 2.85), (5.95, 1.95), (5.1, 1.0), (4.2, 0.0),
]
_KEY_LINES = {
    "LINEAR": [*arc(0.0, 4.7, 2.2, 90, 45, 4), *arc(4.7, 0.0, 2.2, 45, -45, 6), *arc(0.0, -4.7, 2.2, -45, -90, 4)],
    "BEZIER": _HOURGLASS_LINE + _upside_down(_HOURGLASS_LINE)[1:],
    "CONSTANT": [*arc(4.5, 4.5, 2.4, 90, 0, 5), *arc(4.5, -4.5, 2.4, 0, -90, 5)],
}


def _both_halves(halves: dict, left: str, right: str) -> list[tuple[float, float]]:
    return halves[right] + [(-x, y) for x, y in reversed(halves[left])]


def _keyframe(s: Shape, left: str, right: str, has_left: bool, has_right: bool, selected: bool) -> None:
    middle = (0.0, 0.0)
    if selected:
        line = _both_halves(_KEY_LINES, left, right)
        s.fill(line, AETheme.ICON_OFF, middle)
        s.line(line, AETheme.TEXT_ACCENT, 1.5, closed=True)
    s.fill(_both_halves(_KEY_HALVES, left, right), AETheme.ICON if has_left and has_right else AETheme.ICON_OFF, middle)
    if has_left != has_right:
        side, half = (-1.0, _KEY_HALVES[left]) if has_left else (1.0, _KEY_HALVES[right])
        top = half[0][1]
        s.fill([(0.0, top), *((side * x, y) for x, y in half), (0.0, -top)], AETheme.ICON, (side * 0.5, 0.0))


def _key_dot(s: Shape) -> None:
    s.dot(0.0, 0.0, 1.8, AETheme.ICON)


def _key_arrow(s: Shape, direction: int, has_key: bool, hovered: bool) -> None:
    color = _button(s, False, hovered and has_key) if has_key else AETheme.ICON_OFF
    s.fill([(-2.9 * direction, 3.8), (-2.9 * direction, -3.8), (3.0 * direction, 0.0)], color)


def _key_button(s: Shape, on_key: bool, hovered: bool) -> None:
    color = _button(s, on_key, hovered)
    s.fill([(0.0, 4.6), (4.6, 0.0), (0.0, -4.6), (-4.6, 0.0)], color)


def _marker(s: Shape, color: RGBA) -> None:
    shape = [(-4.0, 0.0), (4.0, 0.0), (4.0, 5.0), (0.0, 9.0), (-4.0, 5.0)]
    s.line(shape, AETheme.BORDER_DARK, 2.2, closed=True)
    s.fill(shape, color)


def draw_ae_keyframe(cx: float, cy: float, key, selected: bool) -> None:
    """Each half shows its side of a KeyframeMarker: diamond, hourglass or square, dark when there is no motion."""
    _draw(cx, cy, _keyframe, key.left, key.right, key.has_left, key.has_right, selected)


def draw_key_dot(cx: float, cy: float) -> None:
    """A keyframe of a property that is not on screen, next to the closed heading above it."""
    _draw(cx, cy, _key_dot)


def draw_key_arrow(cx: float, cy: float, direction: int, has_key: bool, hovered: bool) -> None:
    """Goes to the previous (-1) or next (1) keyframe; dark when there is none."""
    _draw(cx, cy, _key_arrow, direction, has_key, hovered)


def draw_key_button(cx: float, cy: float, on_key: bool, hovered: bool) -> None:
    """Adds a keyframe, or removes the one the playhead is on."""
    _draw(cx, cy, _key_button, on_key, hovered)


def draw_marker(cx: float, bottom: float, color: RGBA) -> None:
    _draw(cx, bottom, _marker, color)


# ---------------------------------------------------------------- buttons

def _graph(s: Shape, color: RGBA) -> None:
    curve = [(-5.0 + 10.0 * t, -3.5 + 7.0 * t * t * (3.0 - 2.0 * t)) for t in (i / 16 for i in range(17))]
    s.line(curve, color, 1.5)
    for x, y in (curve[0], curve[-1]):
        s.fill([(x - 1.7, y - 1.7), (x + 1.7, y - 1.7), (x + 1.7, y + 1.7), (x - 1.7, y + 1.7)], color)


def _graph_auto_height(s: Shape, color: RGBA) -> None:
    s.line(ring(3.5, 1.5, 3.4), color, 1.3, closed=True)
    s.line([(6.0, -1.0), (8.6, -3.6)], color, 1.7)
    s.line([(-5.5, -4.0), (-5.5, 4.0)], color, 1.2)
    s.fill([(-8.1, 2.4), (-2.9, 2.4), (-5.5, 6.0)], color)
    s.fill([(-8.1, -2.4), (-2.9, -2.4), (-5.5, -6.0)], color)


def _mountains(s: Shape, large: bool, color: RGBA) -> None:
    k = 1.0 if large else 0.58
    base = -3.6 if large else -2.2
    s.fill([(-8.0 * k, base), (-3.2 * k, base + 6.0 * k), (1.6 * k, base)], color)
    s.fill([(-3.4 * k, base), (2.6 * k, base + 8.6 * k), (8.6 * k, base)], color)


def draw_icon_mountains(cx: float, cy: float, large: bool, color: RGBA) -> None:
    """Ends of the zoom slider: small mountains zoom out, large ones zoom in."""
    _draw(cx, cy, _mountains, large, color)


def _range_handle(s: Shape, side: int, height: float, color: RGBA) -> None:
    half, r = height * 0.5, 3.0  # round on the outside, straight at the frame
    outer = [*arc(5.0 - r, half - r, r, 90, 0, 5), *arc(5.0 - r, r - half, r, 0, -90, 5)]
    s.fill([(x * side, y) for x, y in [(0.0, half), *outer, (0.0, -half)]], color)


def draw_range_handle(x: float, cy: float, side: int, height: float, color: RGBA) -> None:
    """Blue end of the work area, just outside its first (-1) or last (1) frame."""
    _draw(x, cy, _range_handle, side, height, color)


def _search(s: Shape, color: RGBA) -> None:
    s.line(ring(-1.0, 1.0, 3.9), color, 1.4, closed=True)
    s.line([(1.9, -1.9), (5.0, -5.0)], color, 1.8)


def _chevron(s: Shape, direction: str, width: float, color: RGBA) -> None:
    points = [(-3.5, 1.75), (0.0, -1.75), (3.5, 1.75)]
    s.line(points if direction == "DOWN" else [(-y, -x) for x, y in points], color, width)


def draw_icon_graph(cx: float, cy: float, color: RGBA) -> None:
    _draw(cx, cy, _graph, color)


def draw_icon_graph_auto_height(cx: float, cy: float, color: RGBA) -> None:
    """A magnifying glass with up/down arrows on its left."""
    _draw(cx, cy, _graph_auto_height, color)


def draw_icon_search(cx: float, cy: float, color: RGBA) -> None:
    _draw(cx, cy, _search, color)


def draw_icon_chevron_down(cx: float, cy: float, color: RGBA) -> None:
    _draw(cx, cy, _chevron, "DOWN", 1.6, color)


def _box(s: Shape, w: float, h: float, fill: RGBA, border: RGBA) -> None:
    s.fill(rounded_box(0.0, 0.0, w - 1.0, h - 1.0, 3.0), fill)
    s.line(rounded_box(0.0, 0.0, w - 1.0, h - 1.0, 3.0), border, 1.0, closed=True)


def draw_dark_box(x: float, y: float, w: float, h: float, hovered: bool) -> None:
    draw_box(x, y, w, h, *_box_colors(hovered))


def draw_button(x: float, y: float, w: float, h: float, is_on: bool, hovered: bool) -> RGBA:
    """Button without a frame: only while it is on or under the pointer. Returns the color for its icon or text."""
    if is_on:
        draw_dark_box(x, y, w, h, hovered)
        return AETheme.ACCENT_HOVER if hovered else AETheme.TEXT_ACCENT
    if hovered:
        draw_box(x, y, w, h, AETheme.BTN_HOVER, AETheme.BTN_HOVER)
    return AETheme.ICON_HOVER if hovered else AETheme.ICON


def draw_box(x: float, y: float, w: float, h: float, fill: RGBA, border: RGBA) -> None:
    """Rounded button or input field."""
    if w > 2.0 and h > 2.0:
        _draw(x, y, _box, round(w), round(h), fill, border)
