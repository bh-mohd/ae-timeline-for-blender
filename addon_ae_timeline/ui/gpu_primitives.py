"""Blender 5.x GPU 2D drawing primitives and BLF text helpers (icons: see icons.py)."""

from __future__ import annotations

import blf
import gpu
from gpu_extras.batch import batch_for_shader

from . import scale
from .aa_geometry import build_circle_mesh, build_polygon_mesh, build_polyline_mesh
from .theme import RGBA

_SHADER_2D = None
_SHADER_SMOOTH = None


def get_uniform_shader():
    """Lazily fetch Blender 5.x built-in UNIFORM_COLOR shader."""
    global _SHADER_2D
    if _SHADER_2D is None:
        _SHADER_2D = gpu.shader.from_builtin("UNIFORM_COLOR")
    return _SHADER_2D


def get_smooth_shader():
    """Lazily fetch Blender 5.x built-in SMOOTH_COLOR shader."""
    global _SHADER_SMOOTH
    if _SHADER_SMOOTH is None:
        _SHADER_SMOOTH = gpu.shader.from_builtin("SMOOTH_COLOR")
    return _SHADER_SMOOTH


def draw_rect(x: float, y: float, w: float, h: float, color: RGBA) -> None:
    """Draw a filled 2D rectangle."""
    if w <= 0.0 or h <= 0.0:
        return
    shader = get_uniform_shader()
    verts = ((x, y), (x + w, y), (x + w, y + h), (x, y + h))
    indices = ((0, 1, 2), (0, 2, 3))
    batch = batch_for_shader(shader, "TRIS", {"pos": verts}, indices=indices)
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


class Boxes:
    """Collects filled rectangles and straight lines, to draw them in one go. Later ones are on top.

    One call for each of them would be most of the time it takes to draw the timeline.
    """

    def __init__(self) -> None:
        self.verts: list = []
        self.cols: list = []
        self.tris: list = []
        gpu.state.line_width_set(scale.line)
        pixels = gpu.state.line_width_get()  # what Blender makes of it
        if gpu.platform.backend_type_get() == "OPENGL":  # there, lines are a whole number of pixels wide
            pixels = max(1, round(pixels))
        self._line_width = pixels / scale.factor

    def rect(self, x: float, y: float, w: float, h: float, color: RGBA, color_top: RGBA | None = None) -> None:
        """With ``color_top`` the color changes smoothly from the lower to the upper edge."""
        if w <= 0.0 or h <= 0.0:
            return
        base, right, top = len(self.verts), x + w, y + h
        self.verts += ((x, y), (right, y), (right, top), (x, top))
        self.cols += (color, color, color_top or color, color_top or color)
        self.tris += ((base, base + 1, base + 2), (base, base + 2, base + 3))

    def line(self, x1: float, x2: float, y: float, color: RGBA) -> None:
        """A horizontal line on the same pixels as one of ``draw_line``."""
        self.rect(x1, y - self._line_width * 0.5, x2 - x1, self._line_width, color)

    def framed(self, x: float, y: float, w: float, h: float, color: RGBA, border: RGBA) -> None:
        """A rectangle with the border that ``draw_rect_outline`` gives it."""
        half = self._line_width * 0.5
        self.rect(x - half, y - half, w + 2.0 * half, h + 2.0 * half, border)
        self.rect(x + half, y + half, w - 2.0 * half, h - 2.0 * half, color)

    def draw(self) -> None:
        draw_smooth_mesh(self.verts, self.cols, self.tris)


def outline(x: float, y: float, w: float, h: float) -> tuple[tuple[float, float], ...]:
    """The border of a rectangle, for ``draw_segments``."""
    return (
        (x, y), (x + w, y),
        (x + w, y), (x + w, y + h),
        (x + w, y + h), (x, y + h),
        (x, y + h), (x, y),
    )


def draw_rect_outline(x: float, y: float, w: float, h: float, color: RGBA, width: float = 1.0) -> None:
    """Draw the border of a rectangle."""
    if w > 0.0 and h > 0.0:
        draw_segments(outline(x, y, w, h), color, width)


def draw_line(x1: float, y1: float, x2: float, y2: float, color: RGBA, width: float = 1.0) -> None:
    """Draw a 2D line segment."""
    draw_segments(((x1, y1), (x2, y2)), color, width)


def smooth_batch(verts, cols, indices):
    """Triangles on the graphics card, ready to be drawn again and again."""
    return batch_for_shader(get_smooth_shader(), "TRIS", {"pos": verts, "color": cols}, indices=indices)


def draw_smooth_batch(batch) -> None:
    shader = get_smooth_shader()
    shader.bind()
    batch.draw(shader)


def draw_smooth_mesh(verts, cols, indices) -> None:
    if verts:
        draw_smooth_batch(smooth_batch(verts, cols, indices))


def draw_aa_polyline(points, color: RGBA, width: float = 1.5) -> None:
    """Anti-aliased polyline (smooth, non-jagged edges); needs alpha blending enabled."""
    draw_smooth_mesh(*build_polyline_mesh(points, color, width, 1.0 / scale.factor))


def draw_aa_line(x1: float, y1: float, x2: float, y2: float, color: RGBA, width: float = 1.5) -> None:
    """Anti-aliased single line segment."""
    draw_aa_polyline(((x1, y1), (x2, y2)), color, width)


def draw_aa_circle(cx: float, cy: float, radius: float, color: RGBA) -> None:
    """Anti-aliased filled circle."""
    draw_smooth_mesh(*build_circle_mesh(cx, cy, radius, color, feather=1.0 / scale.factor))


def draw_segments(verts, color: RGBA, width: float = 1.0) -> None:
    """Draw many independent line segments (pairs of points) in one batch."""
    if not verts:
        return
    shader = get_uniform_shader()
    gpu.state.line_width_set(width * scale.line)
    batch = batch_for_shader(shader, "LINES", {"pos": verts})
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def draw_poly_filled(verts: tuple[tuple[float, float], ...], color: RGBA) -> None:
    """Draw a convex polygon with smooth edges."""
    draw_smooth_mesh(*build_polygon_mesh(verts, color, 1.0 / scale.factor))


def draw_text(
    text: str,
    x: float,
    y: float,
    size: int = 11,
    color: RGBA = (0.85, 0.85, 0.85, 1.0),
    font_id: int = 0,
) -> None:
    """Draw 2D text using Blender 5.x blf API."""
    s = scale.factor
    blf.size(font_id, size * s)
    blf.color(font_id, *color)
    if s == 1.0:
        blf.position(font_id, x, y, 0.0)
        blf.draw(font_id, text)
    else:  # letters are drawn at their real size: enlarging small ones would blur them
        with gpu.matrix.push_pop():
            gpu.matrix.scale_uniform(1.0 / s)
            blf.position(font_id, round(x * s), round(y * s), 0.0)
            blf.draw(font_id, text)
    # blf may leave the GPU blend state changed; re-enable alpha so translucent
    # shapes drawn afterwards (marquee, playhead box, bars) actually blend.
    gpu.state.blend_set("ALPHA")


def measure_text_width(text: str, size: int = 11, font_id: int = 0) -> float:
    """Width of the text in units of the timeline (see scale.py)."""
    blf.size(font_id, size * scale.factor)
    w, _ = blf.dimensions(font_id, text)
    return float(w) / scale.factor


def fit_text(text: str, width: float, size: int = 11) -> str:
    """The text, shortened with an ellipsis when it is wider than ``width`` ("" when nothing fits)."""
    if measure_text_width(text, size) <= width + 0.01:  # it can be exactly as wide
        return text
    fits, too_long = 0, len(text)
    while too_long - fits > 1:
        middle = (fits + too_long) // 2
        if measure_text_width(text[:middle] + "\u2026", size) <= width:
            fits = middle
        else:
            too_long = middle
    return text[:fits].rstrip() + "\u2026" if fits else ""
