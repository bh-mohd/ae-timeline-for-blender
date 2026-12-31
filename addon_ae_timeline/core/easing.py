"""Easy Ease and the other keyframe interpolations of After Effects.

Blender stores the interpolation on the key that starts a segment, After Effects on both sides of every
key. Easing one side here never changes the motion on the other side of the key.
"""

from __future__ import annotations

from .channels import can_animate
from .keyframe_model import is_locked_curve, property_fcurves

INFLUENCE = 1.0 / 3.0  # After Effects' Easy Ease: speed 0, influence 33.33%


def set_interpolation(obj, prop_name: str, frames, mode: str) -> int:
    """Change the keys of the property on these frames; returns how many frames had one."""
    found = set()
    for fcurve in property_fcurves(obj, prop_name) if can_animate(obj, prop_name) else ():
        if is_locked_curve(fcurve):
            continue
        points = fcurve.keyframe_points
        touched = [i for i, kp in enumerate(points) if int(round(kp.co.x)) in frames]
        for index in touched:
            _change(points, index, mode)
            found.add(int(round(points[index].co.x)))
        if touched:
            fcurve.update()
    return len(found)


def _change(points, index: int, mode: str) -> None:
    key = points[index]
    before = points[index - 1] if index > 0 else None
    after = points[index + 1] if index + 1 < len(points) else None
    if mode == "HOLD":
        key.interpolation = "CONSTANT"
        return
    if mode == "LINEAR":
        key.interpolation = "LINEAR"
        key.handle_left_type = "VECTOR"  # straight towards the key before it
        return

    if mode in {"EASE", "EASE_OUT"} or key.interpolation != "CONSTANT":
        make_curved(key, after)
    if mode in {"EASE", "EASE_IN"} and before is not None and before.interpolation != "CONSTANT":
        make_curved(before, key)

    x, y = key.co
    if mode == "EASE":
        key.handle_left_type = key.handle_right_type = "ALIGNED"
    elif mode == "EASE_IN":
        key.handle_left_type = "FREE"
        if key.handle_right_type != "VECTOR":
            key.handle_right_type = "FREE"
    else:
        key.handle_right_type = "FREE"
        if key.handle_left_type != "VECTOR":
            key.handle_left_type = "FREE"
    room_before = x - before.co[0] if before is not None else (after.co[0] - x if after is not None else 10.0)
    room_after = after.co[0] - x if after is not None else room_before
    if mode in {"EASE", "EASE_IN"}:
        key.handle_left = (x - room_before * INFLUENCE, y)
    if mode in {"EASE", "EASE_OUT"}:
        key.handle_right = (x + room_after * INFLUENCE, y)


def make_curved(start, end) -> None:
    """Let handles shape the segment after ``start``, for now without changing a straight one."""
    if start.interpolation == "BEZIER":
        return
    start.interpolation = "BEZIER"
    start.handle_right_type = "VECTOR"
    if end is not None:
        end.handle_left_type = "VECTOR"
