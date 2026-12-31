"""Pure-Python mesh builders for anti-aliased lines and circles.

Lines are drawn as thin triangle strips whose outer edges fade to alpha 0 (a 1px feather), which
gives smooth edges on every GPU backend without relying on deprecated line-smoothing state.
"""

from __future__ import annotations

import math

RGBA = tuple[float, float, float, float]
Point = tuple[float, float]

MAX_MITER = 2.5


def _dedupe(points: list[Point] | tuple[Point, ...]) -> list[Point]:
    out: list[Point] = []
    for p in points:
        if not out or abs(p[0] - out[-1][0]) > 1e-6 or abs(p[1] - out[-1][1]) > 1e-6:
            out.append((float(p[0]), float(p[1])))
    return out


def build_polyline_mesh(
    points: list[Point] | tuple[Point, ...],
    color: RGBA,
    width: float = 1.5,
    feather: float = 1.0,
    closed: bool = False,
) -> tuple[list[Point], list[RGBA], list[tuple[int, int, int]]]:
    """Return (vertices, colors, triangle indices) of an anti-aliased polyline (``closed``: a loop)."""
    pts = _dedupe(points)
    if closed and len(pts) > 2:
        # One point more on both ends gives the seam the same joint as every other corner
        pts = [pts[-1], *pts, pts[0], pts[1]]
        verts, cols, indices = build_polyline_mesh(pts, color, width, feather)
        per_segment = 6
        return verts[4:-4], cols[4:-4], [
            (a - 4, b - 4, c - 4) for a, b, c in indices[per_segment:-per_segment]
        ]
    n = len(pts)
    if n < 2:
        return [], [], []

    half = max(0.05, width * 0.5)
    inner = max(0.0, half - feather * 0.5)
    outer = half + feather * 0.5

    seg_normals: list[Point] = []
    for i in range(n - 1):
        dx, dy = pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]
        length = math.hypot(dx, dy)
        seg_normals.append((-dy / length, dx / length))

    r, g, b, a = color
    clear = (r, g, b, 0.0)
    verts: list[Point] = []
    cols: list[RGBA] = []
    for i in range(n):
        if i == 0:
            nx, ny = seg_normals[0]
            miter = 1.0
        elif i == n - 1:
            nx, ny = seg_normals[-1]
            miter = 1.0
        else:
            n1, n2 = seg_normals[i - 1], seg_normals[i]
            mx, my = n1[0] + n2[0], n1[1] + n2[1]
            ml = math.hypot(mx, my)
            if ml < 1e-6:
                nx, ny, miter = n1[0], n1[1], 1.0
            else:
                nx, ny = mx / ml, my / ml
                miter = min(MAX_MITER, 1.0 / max(0.3, nx * n1[0] + ny * n1[1]))
        px, py = pts[i]
        for offset, col in ((-outer, clear), (-inner, color), (inner, color), (outer, clear)):
            verts.append((px + nx * offset * miter, py + ny * offset * miter))
            cols.append(col)

    indices: list[tuple[int, int, int]] = []
    for i in range(n - 1):
        a0, b0 = 4 * i, 4 * (i + 1)
        for k in range(3):
            indices.append((a0 + k, a0 + k + 1, b0 + k + 1))
            indices.append((a0 + k, b0 + k + 1, b0 + k))
    return verts, cols, indices


def build_polygon_mesh(
    points: list[Point] | tuple[Point, ...],
    color: RGBA,
    feather: float = 1.0,
    center: Point | None = None,
) -> tuple[list[Point], list[RGBA], list[tuple[int, int, int]]]:
    """Filled polygon with a faded rim; vertices: inner ring, outer ring, center.

    It has to be convex, or have a ``center`` from which all of its rim can be seen.
    """
    pts = _dedupe(points)
    if len(pts) > 1 and math.dist(pts[0], pts[-1]) < 1e-6:
        pts.pop()
    n = len(pts)
    area = sum(pts[i - 1][0] * pts[i][1] - pts[i][0] * pts[i - 1][1] for i in range(n))
    if n < 3 or abs(area) < 1e-6:
        return [], [], []
    if area < 0.0:
        pts.reverse()

    normals: list[Point] = []  # of the edge from point i to the next one, pointing outwards
    for i in range(n):
        (x0, y0), (x1, y1) = pts[i], pts[(i + 1) % n]
        length = math.hypot(x1 - x0, y1 - y0)
        normals.append(((y1 - y0) / length, (x0 - x1) / length))
    inner: list[Point] = []
    outer: list[Point] = []
    for i, (px, py) in enumerate(pts):
        (ax, ay), (bx, by) = normals[i - 1], normals[i]
        scale = feather * 0.5 / max(0.2, 1.0 + ax * bx + ay * by)
        dx, dy = (ax + bx) * scale, (ay + by) * scale
        inner.append((px - dx, py - dy))
        outer.append((px + dx, py + dy))

    verts, cols = inner + outer, [color] * n + [(*color[:3], 0.0)] * n
    if center is None:
        indices = [(0, i, i + 1) for i in range(1, n - 1)]
    else:
        indices = [(2 * n, i, (i + 1) % n) for i in range(n)]
        verts.append(center)
        cols.append(color)
    for i in range(n):
        j = (i + 1) % n
        indices += [(i, n + i, n + j), (i, n + j, j)]
    return verts, cols, indices


def build_circle_mesh(
    cx: float,
    cy: float,
    radius: float,
    color: RGBA,
    segments: int = 16,
    feather: float = 1.0,
) -> tuple[list[Point], list[RGBA], list[tuple[int, int, int]]]:
    """Filled circle with a faded rim; vertices: center, inner ring, outer ring."""
    segments = max(6, segments)
    clear = (*color[:3], 0.0)
    verts: list[Point] = [(cx, cy)]
    cols: list[RGBA] = [color]
    inner_r = max(0.0, radius - feather * 0.5)
    outer_r = radius + feather * 0.5
    for i in range(segments):
        ang = 2.0 * math.pi * i / segments
        verts.append((cx + math.cos(ang) * inner_r, cy + math.sin(ang) * inner_r))
        cols.append(color)
    for i in range(segments):
        ang = 2.0 * math.pi * i / segments
        verts.append((cx + math.cos(ang) * outer_r, cy + math.sin(ang) * outer_r))
        cols.append(clear)

    indices: list[tuple[int, int, int]] = []
    for i in range(segments):
        j = (i + 1) % segments
        indices.append((0, 1 + i, 1 + j))
        indices.append((1 + i, 1 + segments + i, 1 + segments + j))
        indices.append((1 + i, 1 + segments + j, 1 + j))
    return verts, cols, indices
