"""The speed graph: how fast a property changes, in displayed units per second.

It shows the same keys as the value graph. Every key has a speed on each side (one point when both are
equal), and the handle of a side sits at its influence: the part of the way to the next key over which
that speed is felt. Position has one curve, the speed along its path; other properties one per value.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

from .easing import INFLUENCE, make_curved
from .channels import find_object, key_channels
from .graph_model import GraphChannel, GraphKey, channel_fcurve, graph_spec
from .keyframe_model import find_fcurve, is_locked_curve, property_fcurves

MIN_INFLUENCE = 0.001
_JOINED = 1e-3  # relative difference up to which both sides count as one speed


class _Curve:
    """Slopes of one F-Curve, per frame and in Blender's own units."""

    def __init__(self, fcurve) -> None:
        self.keys = [
            (tuple(kp.co), tuple(kp.handle_left), tuple(kp.handle_right), kp.interpolation)
            for kp in fcurve.keyframe_points
        ]
        self.places = [key[0][0] for key in self.keys]
        self.fcurve = fcurve

    def segment(self, index: int):
        """The four Bezier points after key ``index``, as Blender draws them (long handles are cut)."""
        p0, _left, p1, _interpolation = self.keys[index]
        p3, p2 = self.keys[index + 1][0], self.keys[index + 1][1]
        length = p3[0] - p0[0]
        if abs(p1[0] - p0[0]) > length:
            fac = length / abs(p1[0] - p0[0])
            p1 = (p0[0] + (p1[0] - p0[0]) * fac, p0[1] + (p1[1] - p0[1]) * fac)
        if abs(p3[0] - p2[0]) > length:
            fac = length / abs(p3[0] - p2[0])
            p2 = (p3[0] + (p2[0] - p3[0]) * fac, p3[1] + (p2[1] - p3[1]) * fac)
        return p0, p1, p2, p3

    def slope(self, frame: float, after: bool) -> float:
        """Change per frame; at a key ``after`` picks the side."""
        index = (bisect_right(self.places, frame + 1e-4) if after else bisect_left(self.places, frame - 1e-4)) - 1
        if not 0 <= index < len(self.keys) - 1:
            return 0.0
        interpolation = self.keys[index][3]
        p0, p1, p2, p3 = self.segment(index)
        length = p3[0] - p0[0]
        if interpolation == "CONSTANT" or length <= 0.0:
            return 0.0
        if interpolation == "LINEAR":
            return (p3[1] - p0[1]) / length
        if interpolation != "BEZIER":  # bounce, elastic...
            step = min(0.05, length * 0.1)
            a = max(p0[0], frame - step)
            b = min(p3[0] - 1e-3, frame + step)
            return (self.fcurve.evaluate(b) - self.fcurve.evaluate(a)) / max(1e-6, b - a)
        t = _time_on_segment(p0[0], p1[0], p2[0], p3[0], frame)
        dx, dy = _derivative(p0, p1, p2, p3, t)
        if dx <= length * 1e-5:  # a handle without length: look a little further into the segment
            dx, dy = _derivative(p0, p1, p2, p3, min(max(t, 1e-3), 1.0 - 1e-3))
        return dy / dx if dx > length * 1e-7 else 0.0


def _derivative(p0, p1, p2, p3, t: float) -> tuple[float, float]:
    u = 1.0 - t
    a, b, c = 3.0 * u * u, 6.0 * u * t, 3.0 * t * t
    return tuple(a * (p1[i] - p0[i]) + b * (p2[i] - p1[i]) + c * (p3[i] - p2[i]) for i in (0, 1))


def _time_on_segment(x0: float, x1: float, x2: float, x3: float, x: float) -> float:
    if x <= x0:
        return 0.0
    if x >= x3:
        return 1.0
    low, high = 0.0, 1.0
    for _ in range(22):
        t = (low + high) * 0.5
        u = 1.0 - t
        if u * u * u * x0 + 3.0 * u * u * t * x1 + 3.0 * u * t * t * x2 + t * t * t * x3 < x:
            low = t
        else:
            high = t
    return (low + high) * 0.5


def is_combined(prop: str) -> bool:
    return prop == "Position"


def collect_speed_channels(
    scene, shown, selected_keyframes, fps: float, frame_lo: float, frame_hi: float, pixels_per_frame: float
) -> list[GraphChannel]:
    """Channels like those of the value graph, with speeds as values."""
    channels: list[GraphChannel] = []
    for layer, prop in shown:
        obj = find_object(scene, layer)
        spec = graph_spec(obj, prop) if obj is not None else None
        if spec is None:
            continue
        block = key_channels(obj, prop).block
        curves = [
            (comp, index, _Curve(fcurve))
            for comp, index in enumerate(spec.curves)
            if (fcurve := find_fcurve(block, spec.data_path, index)) is not None and len(fcurve.keyframe_points)
        ]
        if not curves:
            continue
        unit = spec.scale * fps
        groups = [curves] if is_combined(prop) else [[curve] for curve in curves]
        for group in groups:
            comp, index, _curve = group[0]
            ndims = 1 if is_combined(prop) else len(spec.curves)
            path = "" if is_combined(prop) else spec.data_path
            channel = GraphChannel(layer, prop, index, comp, ndims, path, spec.scale, base=0.0)
            speed = _speed_function([curve for _comp, _index, curve in group], unit, is_combined(prop))
            _add_keys(channel, [curve for _comp, _index, curve in group], speed, selected_keyframes)
            _add_samples(channel, speed, frame_lo, frame_hi, pixels_per_frame)
            channels.append(channel)
    return channels


def _speed_function(curves: list[_Curve], unit: float, combined: bool):
    if combined:
        return lambda frame, after: math.hypot(*(curve.slope(frame, after) for curve in curves)) * unit
    return lambda frame, after: curves[0].slope(frame, after) * unit


def _add_keys(channel: GraphChannel, curves: list[_Curve], speed, selected_keyframes) -> None:
    frames = sorted({round(key[0][0], 3) for curve in curves for key in curve.keys})
    for position, frame in enumerate(frames):
        has_left = position > 0
        has_right = position + 1 < len(frames)
        incoming = speed(frame, False) if has_left else None
        outgoing = speed(frame, True) if has_right else None
        whole = int(round(frame))
        selected = (channel.layer, channel.prop, whole) in selected_keyframes
        left = (frame - (frame - frames[position - 1]) * _influence(curves, frame, "L"), incoming or 0.0) if has_left else (frame, 0.0)
        right = (frame + (frames[position + 1] - frame) * _influence(curves, frame, "R"), outgoing or 0.0) if has_right else (frame, 0.0)

        def add(value: float, with_left: bool, with_right: bool) -> None:
            channel.keys.append(GraphKey(whole, value, left, right, "BEZIER", position, selected, with_left, with_right))

        if incoming is not None and outgoing is not None and not is_joined(incoming, outgoing):
            add(incoming, _is_curvable(curves, frame, "L"), False)
            add(outgoing, False, _is_curvable(curves, frame, "R"))
        else:
            add(
                outgoing if outgoing is not None else (incoming or 0.0),
                has_left and _is_curvable(curves, frame, "L"),
                has_right and _is_curvable(curves, frame, "R"),
            )


def is_joined(incoming: float, outgoing: float) -> bool:
    return abs(incoming - outgoing) <= _JOINED * max(1.0, abs(incoming), abs(outgoing))


def _segment_index(curve: _Curve, frame: float, side: str) -> int | None:
    """Index of the key that starts the segment on this side of the key at ``frame``."""
    index = bisect_right(curve.places, frame - 0.5)
    if index == len(curve.places) or curve.places[index] >= frame + 0.5:
        return None
    start = index if side == "R" else index - 1
    return start if 0 <= start < len(curve.keys) - 1 else None


def _is_curvable(curves: list[_Curve], frame: float, side: str) -> bool:
    """False next to a hold: nothing moves there."""
    starts = [(curve, _segment_index(curve, frame, side)) for curve in curves]
    return any(start is not None and curve.keys[start][3] != "CONSTANT" for curve, start in starts)


def _influence(curves: list[_Curve], frame: float, side: str) -> float:
    for curve in curves:
        start = _segment_index(curve, frame, side)
        if start is None:
            continue
        if curve.keys[start][3] != "BEZIER":
            return INFLUENCE
        p0, p1, p2, p3 = curve.segment(start)
        reach = p1[0] - p0[0] if side == "R" else p3[0] - p2[0]
        return min(1.0, max(0.0, reach / (p3[0] - p0[0])))
    return INFLUENCE


def _add_samples(channel: GraphChannel, speed, frame_lo: float, frame_hi: float, pixels_per_frame: float) -> None:
    frames = sorted({key.frame for key in channel.keys})
    if len(frames) < 2 or pixels_per_frame <= 0.0:
        return
    lo, hi = max(float(frames[0]), frame_lo), min(float(frames[-1]), frame_hi)
    if hi <= lo:
        return
    step = max(2.5 / pixels_per_frame, (hi - lo) / 320.0)
    # Both sides of every key, so that jumps are vertical
    points = [(float(frame), side) for frame in frames if lo <= frame <= hi for side in (0, 1)]
    points += [(lo + step * i, 1) for i in range(1, int((hi - lo) / step) + 1)] + [(lo, 1), (hi, 0)]
    for frame, side in sorted(set(points)):
        if (side == 0 and frame <= frames[0]) or (side == 1 and frame >= frames[-1]):
            continue
        channel.samples.append((frame, speed(frame, bool(side))))


def hit_speed_curve(channels, mx: float, my: float, to_x, to_y, x_to_frame, radius: float = 6.0):
    """(channel, whole frame) of a speed curve under the pointer."""
    best = None
    for channel in channels:
        points = [(to_x(frame), to_y(value)) for frame, value in channel.samples]
        for (ax, ay), (bx, by) in zip(points, points[1:]):
            if max(ax, bx) < mx - radius or min(ax, bx) > mx + radius:
                continue
            length = (bx - ax) ** 2 + (by - ay) ** 2
            t = min(1.0, max(0.0, ((mx - ax) * (bx - ax) + (my - ay) * (by - ay)) / length)) if length else 0.0
            distance = math.hypot(ax + (bx - ax) * t - mx, ay + (by - ay) * t - my)
            if distance <= radius and (best is None or distance < best[0]):
                best = (distance, channel)
    return (best[1], int(round(x_to_frame(mx)))) if best else None


# ---------------------------------------------------------------- editing


def path_curves(scene, channel: GraphChannel) -> list[_Curve]:
    """What ``path_direction`` needs to know, read once for all keys of a channel."""
    return [_Curve(fcurve) for fcurve in _fcurves(scene, channel)] if is_combined(channel.prop) else []


def path_direction(channel: GraphChannel, curves: list[_Curve], frame: int, side: str) -> tuple[float, ...]:
    """Unit direction of the movement on one side of a key; (1,) for properties with a curve per value.

    A key at rest has none, so the way to the neighbouring key is taken.
    """
    if not is_combined(channel.prop):
        return (1.0,)
    slopes = [curve.slope(frame, side == "R") for curve in curves]
    if math.hypot(*slopes) < 1e-9:
        slopes = []
        for curve in curves:
            start = _segment_index(curve, frame, side)
            slopes.append(0.0 if start is None else curve.keys[start + 1][0][1] - curve.keys[start][0][1])
    length = math.hypot(*slopes)
    return tuple(slope / length for slope in slopes) if length > 1e-9 else tuple(0.0 for _ in slopes)


# (channel, frame, "L" or "R", displayed units per second, influence 0..1, direction)
SpeedChange = tuple[GraphChannel, int, str, float, float, tuple[float, ...]]


def set_key_speeds(scene, changes: list[SpeedChange], fps: float) -> set[int]:
    """Give sides of keys another speed and influence. Returns the frames of the keys that changed."""
    channels: dict[int, list[SpeedChange]] = {}
    for change in changes:
        channels.setdefault(id(change[0]), []).append(change)
    changed = set()
    for of_channel in channels.values():
        channel, *_change, direction = of_channel[0]
        for number, fcurve in enumerate(_fcurves(scene, channel)[:len(direction)]):
            if not is_locked_curve(fcurve):
                changed |= _change_curve(fcurve, number, of_channel, fps)
    return changed


def _change_curve(fcurve, number: int, changes: list[SpeedChange], fps: float) -> set[int]:
    """The same for one F-Curve, which is the ``number``-th of its channel."""
    points = fcurve.keyframe_points
    places = {int(round(key.co.x)): index for index, key in reversed(list(enumerate(points)))}
    sides = []
    for change in changes:
        index = places.get(change[1])
        start = -1 if index is None else index if change[2] == "R" else index - 1
        if 0 <= start < len(points) - 1 and points[start].interpolation != "CONSTANT":
            make_curved(points[start], points[start + 1])
            sides.append((index, points[start + 1].co.x - points[start].co.x, change))
    for index, length, (channel, _frame, side, speed, influence, direction) in sides:
        key = points[index]
        if is_combined(channel.prop):
            speed = max(0.0, speed)  # along the path there is no backwards
        reach = min(1.0, max(MIN_INFLUENCE, influence)) * length * (1.0 if side == "R" else -1.0)
        slope = speed * direction[number] / (channel.scale * fps)
        for name in ("handle_left_type", "handle_right_type"):
            is_own = name == ("handle_right_type" if side == "R" else "handle_left_type")
            if is_own or getattr(key, name) != "VECTOR":
                setattr(key, name, "FREE")  # each side has its own speed
        setattr(key, "handle_right" if side == "R" else "handle_left", (key.co.x + reach, key.co.y + slope * reach))
    if sides:
        fcurve.update()
    return {change[1] for _index, _length, change in sides}


def _fcurves(scene, channel: GraphChannel) -> list:
    if is_combined(channel.prop):
        obj = find_object(scene, channel.layer)
        return property_fcurves(obj, channel.prop) if obj is not None else []
    fcurve = channel_fcurve(scene, channel)
    return [fcurve] if fcurve is not None else []


# ---------------------------------------------------------------- velocity of one key


@dataclass(frozen=True)
class KeyVelocity:
    """Speeds and influence (0..1) on one side of a key; Position has one speed, other properties one per value."""

    speeds: tuple[float, ...]
    influence: float


def key_velocities(scene, layer: str, prop: str, frames, fps: float) -> dict[int, dict[str, KeyVelocity]]:
    """Velocity before ("L") and after ("R") each of these keys; a side without movement of its own is left out."""
    channels = collect_speed_channels(scene, [(layer, prop)], set(), fps, 0.0, 0.0, 0.0)
    found: dict[int, dict[str, KeyVelocity]] = {frame: {} for frame in frames}
    places = sorted({key.frame for channel in channels[:1] for key in channel.keys})
    for side, step in (("L", -1), ("R", 1)):
        moving = [
            {key.frame: key for key in reversed(channel.keys) if (key.has_left if side == "L" else key.has_right)}
            for channel in channels
        ]
        for index, frame in enumerate(places):
            if frame in found and all(frame in keys for keys in moving):
                keys = [of_channel[frame] for of_channel in moving]
                reach = abs((keys[0].hl if side == "L" else keys[0].hr)[0] - frame) / abs(places[index + step] - frame)
                found[frame][side] = KeyVelocity(tuple(key.value for key in keys), reach)
    return found


def set_key_velocities(scene, layer: str, prop: str, wanted: dict[int, dict[str, KeyVelocity]], fps: float) -> int:
    """Apply the wanted velocities; a side that has them already stays exactly as it is. Returns how many keys changed."""
    channels = collect_speed_channels(scene, [(layer, prop)], set(), fps, 0.0, 0.0, 0.0)
    curves = path_curves(scene, channels[0]) if channels else []
    current = key_velocities(scene, layer, prop, wanted, fps)
    todo: list[SpeedChange] = []
    for frame, sides in wanted.items():
        for side, velocity in sides.items():
            if side not in current[frame] or len(velocity.speeds) != len(channels):
                continue
            influence, speeds = current[frame][side].influence, current[frame][side].speeds
            same = abs(velocity.influence - influence) < 1e-4 and all(
                abs(new - old) <= 1e-4 * max(1.0, abs(old)) for new, old in zip(velocity.speeds, speeds)
            )
            if not same:
                todo += [
                    (channel, frame, side, speed, velocity.influence, path_direction(channel, curves, frame, side))
                    for channel, speed in zip(channels, velocity.speeds)
                ]
    return len(set_key_speeds(scene, todo, fps))
