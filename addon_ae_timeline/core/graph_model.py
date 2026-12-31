"""Graph Editor data model: F-Curve channels, value-axis view, transform box and drag math.

Everything here is independent from GPU drawing. Blender objects are only touched through
duck-typed ``scene.objects`` / F-Curve access so the maths stays unit-testable.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

from .channels import block_fcurves, find_object, key_channels, row_spec
from .keyframe_model import find_fcurve, is_locked_curve, property_fcurves

GRAPH_MARGIN_PX = 18.0
KEY_HIT_RADIUS = 7.0
HANDLE_HIT_RADIUS = 6.0
BOX_HANDLE_RADIUS = 6.0


@dataclass
class GraphKey:
    frame: int
    value: float                      # displayed (scaled) value
    hl: tuple[float, float]           # left handle (frame, displayed value)
    hr: tuple[float, float]           # right handle (frame, displayed value)
    interpolation: str
    point_index: int
    selected: bool
    has_left: bool = True   # False on the first key: no segment before it
    has_right: bool = True  # False on the last key: no segment after it


@dataclass
class GraphChannel:
    layer: str
    prop: str
    index: int                        # Blender array index
    comp: int                         # position inside the AE property (0 = X)
    ndims: int                        # number of channels of the AE property
    data_path: str
    scale: float
    keys: list[GraphKey] = field(default_factory=list)
    samples: list[tuple[float, float]] = field(default_factory=list)
    base: float | None = None         # value the view always includes (0 in the speed graph)

    @property
    def selected(self) -> bool:
        return any(k.selected for k in self.keys)


@dataclass(frozen=True)
class GraphView:
    """Visible value range of the (auto-zoomed) graph."""

    vmin: float
    vmax: float

    @property
    def span(self) -> float:
        return max(self.vmax - self.vmin, 1e-9)

    def to_y(self, value: float, plot_y: float, plot_h: float) -> float:
        return plot_y + (value - self.vmin) / self.span * plot_h

    def from_y(self, y: float, plot_y: float, plot_h: float) -> float:
        if plot_h <= 0.0:
            return self.vmin
        return self.vmin + (y - plot_y) / plot_h * self.span


def plot_area(track_y: float, track_h: float, margin: float = GRAPH_MARGIN_PX) -> tuple[float, float]:
    """Return (plot_y, plot_h) of the value plot inside the track body."""
    return track_y + margin, max(10.0, track_h - 2.0 * margin)


def shown_properties(selected_props, selected_keyframes) -> list[tuple[str, str]]:
    """(layer, property) pairs the graph displays: selected properties + props with selected keys."""
    shown: list[tuple[str, str]] = sorted(selected_props)
    for layer, prop, _frame in sorted(selected_keyframes):
        if (layer, prop) not in shown:
            shown.append((layer, prop))
    return shown


def graph_spec(obj, prop: str):
    """Spec of a property that has curves to show, else None.

    X, Y and Z rotation curves do nothing on an object that turns by quaternion.
    """
    spec = row_spec(obj, prop)
    return spec if spec is not None and spec.data_path and key_channels(obj, prop).data_path == spec.data_path else None


def channel_fcurve(scene, channel: GraphChannel):
    """The F-Curve behind a channel; None when it is gone."""
    obj = find_object(scene, channel.layer)
    place = key_channels(obj, channel.prop) if obj is not None else None
    return find_fcurve(place.block, channel.data_path, channel.index) if place is not None else None


def collect_graph_channels(
    scene,
    shown: list[tuple[str, str]],
    selected_keyframes,
    frame_lo: float = 0.0,
    frame_hi: float = 0.0,
    pixels_per_frame: float = 0.0,
) -> list[GraphChannel]:
    """Build channels (with optional curve samples) for the shown properties."""
    channels: list[GraphChannel] = []
    for layer, prop in shown:
        obj = find_object(scene, layer)
        spec = graph_spec(obj, prop) if obj is not None else None
        if spec is None:
            continue
        fcurves = {(fc.data_path, fc.array_index): fc for fc in block_fcurves(key_channels(obj, prop).block)}
        for comp, idx in enumerate(spec.curves):
            fc = fcurves.get((spec.data_path, idx))
            if fc is None or len(fc.keyframe_points) == 0:
                continue
            ch = GraphChannel(layer, prop, idx, comp, len(spec.curves), spec.data_path, spec.scale)
            for pi, kp in enumerate(fc.keyframe_points):
                frame = int(round(kp.co.x))
                interp = kp.interpolation if kp.interpolation in {"LINEAR", "BEZIER", "CONSTANT"} else "BEZIER"
                ch.keys.append(
                    GraphKey(
                        frame=frame,
                        value=float(kp.co.y) * spec.scale,
                        hl=(float(kp.handle_left.x), float(kp.handle_left.y) * spec.scale),
                        hr=(float(kp.handle_right.x), float(kp.handle_right.y) * spec.scale),
                        interpolation=interp,
                        point_index=pi,
                        selected=(layer, prop, frame) in selected_keyframes,
                    )
                )
            ch.keys[0].has_left = False
            ch.keys[-1].has_right = False
            if pixels_per_frame > 0.0 and len(ch.keys) >= 2:
                first = min(k.frame for k in ch.keys)
                last = max(k.frame for k in ch.keys)
                f0, f1 = max(float(first), frame_lo), min(float(last), frame_hi)
                if f1 > f0:
                    step = max(2.0 / pixels_per_frame, (f1 - f0) / 600.0)
                    f = f0
                    while f < f1:
                        ch.samples.append((f, float(fc.evaluate(f)) * spec.scale))
                        f += step
                    ch.samples.append((f1, float(fc.evaluate(f1)) * spec.scale))
            channels.append(ch)
    return channels


def compute_graph_view(channels: list[GraphChannel]) -> GraphView:
    """Auto-zoom the value axis to every shown key and curve sample (AE auto-zoom)."""
    values: list[float] = []
    for ch in channels:
        values.extend(k.value for k in ch.keys)
        values.extend(v for _, v in ch.samples)
        if ch.base is not None:
            values.append(ch.base)
    if not values:
        return GraphView(0.0, 1.0)
    lo, hi = min(values), max(values)
    if hi - lo < 1e-6:
        pad = max(1.0, abs(hi) * 0.1)
        return GraphView(lo - pad, hi + pad)
    pad = (hi - lo) * 0.12
    return GraphView(lo - pad, hi + pad)


GRAPH_MIN_SPAN = 1e-3
GRAPH_MAX_SPAN_FACTOR = 200.0


def resolve_view(
    channels: list[GraphChannel],
    lock: tuple[float, float] | None,
    manual: tuple[float, float] | None = None,
) -> GraphView:
    """Value range shown by the graph.

    ``lock`` freezes the view while dragging. Otherwise auto-height (``manual`` is None) fits every
    shown key and curve sample; with auto-height off the user's own range (``manual``) is used.
    """
    if lock:
        return GraphView(lock[0], lock[1])
    if manual is not None:
        return GraphView(manual[0], manual[1])
    return compute_graph_view(channels)


def zoom_manual_view(
    current: GraphView,
    factor: float,
    anchor_t: float,
    fit: GraphView | None = None,
) -> tuple[float, float]:
    """Ctrl+Scroll zoom of the value axis that keeps the value under the pointer fixed.

    ``factor`` > 1 zooms in. ``anchor_t`` is the pointer height inside the plot (0 = bottom,
    1 = top). ``fit`` (the auto-fit range) bounds how far the view can zoom out.
    Returns the new (vmin, vmax).
    """
    span = max(current.span, GRAPH_MIN_SPAN)
    new_span = span / factor
    if fit is not None:
        new_span = min(new_span, max(fit.span, GRAPH_MIN_SPAN) * GRAPH_MAX_SPAN_FACTOR)
    new_span = max(new_span, GRAPH_MIN_SPAN)
    anchor_value = current.vmin + anchor_t * span
    vmin = anchor_value - anchor_t * new_span
    return vmin, vmin + new_span


def pan_manual_view(current: GraphView, delta: float) -> tuple[float, float]:
    """Scroll the value axis by ``delta`` spans (positive moves the view up / shows higher values).

    Returns the new (vmin, vmax) without changing the zoom span.
    """
    shift = current.span * delta
    return current.vmin + shift, current.vmax + shift


def nice_grid_values(vmin: float, vmax: float, target: int = 5) -> list[float]:
    """Round horizontal grid line values inside [vmin, vmax]."""
    span = vmax - vmin
    if span <= 0.0:
        return []
    raw = span / max(1, target)
    mag = 10.0 ** math.floor(math.log10(raw))
    step = mag * 10.0
    for m in (1.0, 2.0, 2.5, 5.0, 10.0):
        if m * mag >= raw:
            step = m * mag
            break
    first = math.ceil(vmin / step)
    last = math.floor(vmax / step)
    return [i * step for i in range(first, last + 1)]


def format_axis_value(value: float) -> str:
    """Compact label for a value-axis tick."""
    if abs(value) >= 100.0 or abs(value - round(value)) < 1e-9:
        return f"{value:.0f}"
    return f"{value:.2f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------- hit testing


def hit_key(
    channels: list[GraphChannel],
    mx: float,
    my: float,
    to_x: Callable[[float], float],
    to_y: Callable[[float], float],
    radius: float = KEY_HIT_RADIUS,
) -> tuple[GraphChannel, GraphKey] | None:
    """Closest keyframe point within radius of the mouse."""
    best: tuple[float, GraphChannel, GraphKey] | None = None
    for ch in channels:
        for key in ch.keys:
            d = math.hypot(mx - to_x(key.frame), my - to_y(key.value))
            if d <= radius and (best is None or d < best[0]):
                best = (d, ch, key)
    return (best[1], best[2]) if best else None


CURVE_HIT_RADIUS = 6.0


def hit_curve(
    scene,
    channels: list[GraphChannel],
    mx: float,
    my: float,
    to_y: Callable[[float], float],
    x_to_frame: Callable[[float], float],
    radius: float = CURVE_HIT_RADIUS,
) -> tuple[GraphChannel, int] | None:
    """Closest graph line within ``radius`` pixels of the pointer: (channel, integer frame).

    The curves are evaluated live (channels from hit-testing carry no samples). The frame is
    the one under the pointer, rounded to a whole frame.
    """
    best: tuple[float, GraphChannel] | None = None
    for ch in channels:
        fc = channel_fcurve(scene, ch)
        if fc is None or len(fc.keyframe_points) == 0:
            continue
        # Walk the pixels around the pointer so steep segments are caught too
        dist = None
        px = mx - radius
        while px <= mx + radius:
            f = x_to_frame(px)
            d = math.hypot(px - mx, to_y(float(fc.evaluate(f)) * ch.scale) - my)
            if dist is None or d < dist:
                dist = d
            px += 1.0
        if dist is not None and dist <= radius and (best is None or dist < best[0]):
            best = (dist, ch)
    if best is None:
        return None
    return best[1], int(round(x_to_frame(mx)))


def insert_key_on_curve(scene, layer: str, prop: str, frame: int) -> bool:
    """Add a keyframe at ``frame`` on every channel of the property without changing its value.

    Each channel is keyed with the value its own curve already has there, so the curve keeps its
    shape. Returns False when nothing was added (no curve, or a key already exists at the frame).
    """
    obj = find_object(scene, layer)
    if obj is None:
        return False
    added = False
    for fc in property_fcurves(obj, prop):
        if len(fc.keyframe_points) == 0 or is_locked_curve(fc):
            continue
        if any(int(round(kp.co.x)) == frame for kp in fc.keyframe_points):
            continue
        fc.keyframe_points.insert(float(frame), float(fc.evaluate(float(frame))))
        fc.update()
        added = True
    return added


def hit_handle(
    channels: list[GraphChannel],
    mx: float,
    my: float,
    to_x: Callable[[float], float],
    to_y: Callable[[float], float],
    radius: float = HANDLE_HIT_RADIUS,
) -> tuple[GraphChannel, GraphKey, str] | None:
    """Bezier handle dot (of a selected key) under the mouse: side is "L" or "R".

    Handles can be shorter than ``radius``. So the pointer has to be closer to the dot than to any key, or a selected
    key could not be dragged any more.
    """
    to_key = min((math.hypot(mx - to_x(key.frame), my - to_y(key.value)) for ch in channels for key in ch.keys), default=0.0)
    best: tuple[float, GraphChannel, GraphKey, str] | None = None
    for ch in channels:
        for key in ch.keys:
            if not key.selected or key.interpolation != "BEZIER":
                continue
            for side, (hx, hy), shown in (("L", key.hl, key.has_left), ("R", key.hr, key.has_right)):
                distance = math.hypot(mx - to_x(hx), my - to_y(hy)) if shown else math.inf
                if distance <= min(radius, to_key) and (best is None or distance < best[0]):
                    best = distance, ch, key, side
    return best[1:] if best is not None else None


def resting_key_frames(channels: list[GraphChannel], moving: set[tuple[str, str, int]]) -> set[int]:
    """Frames of the shown keys that are not among the dragged ``(layer, property, frame)`` keys."""
    return {key.frame for ch in channels for key in ch.keys if (ch.layer, ch.prop, key.frame) not in moving}


def selected_screen_points(
    channels: list[GraphChannel],
    to_x: Callable[[float], float],
    to_y: Callable[[float], float],
) -> list[tuple[float, float]]:
    return [(to_x(k.frame), to_y(k.value)) for ch in channels for k in ch.keys if k.selected]


def screen_box(points: list[tuple[float, float]]) -> tuple[float, float, float, float] | None:
    """Bounding box (x1, y1, x2, y2) of the selected keys; needs at least two keys."""
    if len(points) < 2:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def box_handle_points(box: tuple[float, float, float, float]) -> dict[str, tuple[float, float]]:
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) * 0.5, (y1 + y2) * 0.5
    return {
        "BL": (x1, y1), "B": (cx, y1), "BR": (x2, y1),
        "L": (x1, cy), "R": (x2, cy),
        "TL": (x1, y2), "T": (cx, y2), "TR": (x2, y2),
    }


def hit_box_handle(box, mx: float, my: float, radius: float = BOX_HANDLE_RADIUS) -> str | None:
    for name, (hx, hy) in box_handle_points(box).items():
        if abs(mx - hx) <= radius and abs(my - hy) <= radius:
            return name
    return None


def point_in_box(box, mx: float, my: float) -> bool:
    x1, y1, x2, y2 = box
    return x1 <= mx <= x2 and y1 <= my <= y2


def box_anchor(box, handle: str) -> tuple[float, float]:
    """Screen point that stays fixed while scaling from ``handle`` (the opposite edge/corner)."""
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) * 0.5, (y1 + y2) * 0.5
    ax = x2 if "L" in handle else x1 if "R" in handle else cx
    ay = y2 if "B" in handle else y1 if "T" in handle else cy
    return ax, ay


def handle_scales_time(handle: str) -> bool:
    return "L" in handle or "R" in handle


def handle_scales_value(handle: str) -> bool:
    return "T" in handle or "B" in handle


# ---------------------------------------------------------------- bezier handles


def clamp_handle_to_neighbour(
    key_x: float,
    key_y: float,
    handle_x: float,
    handle_y: float,
    side: str,
    neighbour_x: float | None,
) -> tuple[float, float]:
    """Keep a handle on its own side of the key and no further than the neighbouring keyframe.

    When the handle is cut short its direction is preserved (the value offset is scaled with the
    horizontal offset) so the curve slope does not jump while dragging past the neighbour.
    """
    if side == "R":
        x = max(handle_x, key_x)
        if neighbour_x is not None:
            x = min(x, neighbour_x)
    else:
        x = min(handle_x, key_x)
        if neighbour_x is not None:
            x = max(x, neighbour_x)
    dx = handle_x - key_x
    if abs(dx) > 1e-9 and x != handle_x:
        handle_y = key_y + (handle_y - key_y) * (x - key_x) / dx
    return x, handle_y


def set_key_handle(
    scene,
    channel: GraphChannel,
    point_index: int,
    side: str,
    frame_x: float,
    display_y: float,
) -> None:
    """Drag one bezier handle (the opposite handle stays aligned by Blender)."""
    fc = channel_fcurve(scene, channel)
    if fc is None or point_index >= len(fc.keyframe_points):
        return
    kp = fc.keyframe_points[point_index]
    key_x = float(kp.co.x)
    key_y = float(kp.co.y)
    value = display_y / channel.scale
    # A handle may reach at most the neighbouring keyframe on its side.
    if side == "R":
        limit = float(fc.keyframe_points[point_index + 1].co.x) if point_index + 1 < len(fc.keyframe_points) else None
    else:
        limit = float(fc.keyframe_points[point_index - 1].co.x) if point_index > 0 else None
    x, value = clamp_handle_to_neighbour(key_x, key_y, frame_x, value, side, limit)
    kp.interpolation = "BEZIER"
    # Broken (FREE) handles stay independent; otherwise keep them aligned.
    if "FREE" not in (kp.handle_left_type, kp.handle_right_type):
        kp.handle_left_type = "ALIGNED"
        kp.handle_right_type = "ALIGNED"
    # Blender re-aligns the *unselected* handle to the selected one on update(); mark the dragged
    # side as selected, otherwise a dragged left handle is snapped back to the right handle.
    kp.select_control_point = False
    kp.select_left_handle = side == "L"
    kp.select_right_handle = side == "R"
    if side == "R":
        kp.handle_right = (x, value)
    else:
        kp.handle_left = (x, value)
    fc.update()


def toggle_handle_break(scene, channel: GraphChannel, point_index: int) -> bool:
    """Alt+click on a handle: toggle between independent (broken, FREE) and straight (ALIGNED).

    Returns True when the handles are independent afterwards.
    """
    fc = channel_fcurve(scene, channel)
    if fc is None or point_index >= len(fc.keyframe_points):
        return False
    kp = fc.keyframe_points[point_index]
    broken = "FREE" in (kp.handle_left_type, kp.handle_right_type)
    new_type = "ALIGNED" if broken else "FREE"
    kp.interpolation = "BEZIER"
    kp.handle_left_type = new_type
    kp.handle_right_type = new_type
    fc.update()
    return not broken


def constrain_handle_axis(
    key_xy: tuple[float, float],
    mouse_xy: tuple[float, float],
) -> tuple[float, float]:
    """Shift+drag: snap the handle onto the horizontal or vertical axis through its key.

    The axis the pointer is closer to wins (horizontal when |dy| <= |dx|).
    """
    kx, ky = key_xy
    mx, my = mouse_xy
    if abs(my - ky) <= abs(mx - kx):
        return mx, ky
    return kx, my
