"""AE-style layer parenting on top of Blender object parenting.

Like After Effects, changing a parent never makes a layer jump: its world transform at the current
frame stays the same. While the new parent is a layer, the compensation is stored in
``matrix_parent_inverse`` so the child's values and keyframes are left untouched. Setting the parent
back to "None" has no parent matrix to hold it, so the offset is applied to the values and keyframes.
"""

from __future__ import annotations

import math

from .channels import find_object, non_euler_path
from .keyframe_model import find_fcurve
from .visibility import shown_for_a_moment

_EPSILON = 1e-6


def is_same_or_descendant(obj, ancestor) -> bool:
    """True when ``obj`` is ``ancestor`` or sits anywhere below it (so it cannot become its parent)."""
    while obj is not None:
        if obj == ancestor:
            return True
        obj = obj.parent
    return False


def parent_targets(source: str, selected: set[str], order: list[str]) -> list[str]:
    """Layers affected by a parent change made on ``source``'s row, in timeline order.

    As in After Effects, using the pick whip or dropdown of a selected layer changes every selected
    layer; on an unselected layer it changes only that one.
    """
    names = selected if source in selected else {source}
    return [name for name in order if name in names]


def parent_menu_entries(ordered, obj) -> list[tuple[str, str, bool]]:
    """Dropdown rows (label, parent name, enabled) for ``obj``; an empty name means "None".

    ``ordered`` are the layers top first. The layer itself and its children are disabled.
    """
    entries = [("None", "", True)]
    entries.extend(
        (f"{number}. {other.name_full}", other.name_full, not is_same_or_descendant(other, obj))
        for number, other in enumerate(ordered, start=1)
    )
    return entries


def set_layer_parents(scene, names: list[str], parent_name: str | None) -> list[str]:
    """Parent the layers to ``parent_name`` (None = no parent). Returns the layers that changed.

    Layers that would create a loop (the new parent itself or one of its ancestors) are skipped.
    """
    parent = find_object(scene, parent_name) if parent_name else None
    if parent_name and parent is None:
        return []
    children = [
        obj for obj in (find_object(scene, name) for name in names)
        if obj is not None and obj.parent != parent
        and (parent is None or not is_same_or_descendant(parent, obj))
    ]
    if not children:
        return []

    involved = [*children, parent] if parent is not None else children
    with shown_for_a_moment(other for obj in involved for other in _with_ancestors(obj)):
        scene.frame_set(scene.frame_current)
        scene.view_layers[0].update()
        # Read every offset before changing anything: one child may sit below another one
        offsets = [_parent_offset(obj) for obj in children]
        parent_world = parent.matrix_world.copy() if parent is not None else None
        for obj, offset in zip(children, offsets):
            obj.parent = parent
            obj.parent_type = "OBJECT"
            if parent is None:
                obj.matrix_parent_inverse.identity()
                _apply_offset(obj, offset, scene.frame_current)
            else:
                obj.matrix_parent_inverse = parent_world.inverted_safe() @ offset
    scene.frame_set(scene.frame_current)
    return [obj.name_full for obj in children]


def _with_ancestors(obj):
    while obj is not None:
        yield obj
        obj = obj.parent


def _parent_offset(obj):
    """The matrix currently applied on top of the object's own transform by its parent."""
    from mathutils import Matrix

    if obj.parent is None:
        return Matrix.Identity(4)
    if obj.parent_type == "OBJECT":
        return obj.parent.matrix_world @ obj.matrix_parent_inverse
    return obj.matrix_world @ obj.matrix_basis.inverted_safe()  # bone / vertex parents


def _apply_offset(obj, offset, frame: int) -> None:
    """Move ``offset`` into the object's own values and keyframes (used when unparenting).

    Every keyframe gets the pose it had. Between two of them, angles can take another way than before: then all of
    them are shifted by the little that is missing in the current ``frame``, where nothing may move.
    """
    from mathutils import Matrix, Vector

    if all(abs(a - b) < _EPSILON for row, ref in zip(offset, Matrix.Identity(4)) for a, b in zip(row, ref)):
        return
    path = non_euler_path(obj) or "rotation_euler"
    location, scale, rotation, turned = obj.location.copy(), obj.scale.copy(), tuple(getattr(obj, path)), _quaternion(obj)
    obj.matrix_basis = offset @ obj.matrix_basis  # Blender takes care of delta transforms
    turn = _quaternion(obj) @ turned.inverted()
    setattr(obj, path, _rotation_near(obj, rotation))

    linear = offset.to_3x3()
    shift = obj.location - linear @ location
    mixes_axes = any(abs(linear[i][j]) > _EPSILON for i in range(3) for j in range(3) if i != j)
    _change_keys(
        obj, "location", location, lambda values: linear @ Vector(values) + shift,
        None if mixes_axes else lambda axis, value: linear[axis][axis] * value + shift[axis],
    )
    _change_rotation_keys(obj, path, rotation, turn)
    _shift_keys(obj, "location", frame, lambda _now: obj.location)
    _shift_keys(obj, path, frame, lambda now: _rotation_near(obj, now))
    for axis in range(3):
        ratio = obj.scale[axis] / scale[axis] if abs(scale[axis]) > _EPSILON else 1.0
        map_keys(obj, "scale", axis, lambda value, ratio=ratio: value * ratio)


def _euler(angles, mode: str):
    from mathutils import Euler

    return Euler(angles, mode)


def _quaternion(obj):
    """The object's own rotation, whatever it is made of."""
    if obj.rotation_mode == "QUATERNION":
        return obj.rotation_quaternion.normalized()
    if obj.rotation_mode == "AXIS_ANGLE":
        return _around_axis(obj.rotation_axis_angle)
    return obj.rotation_euler.to_quaternion()


def _around_axis(values):
    from mathutils import Quaternion

    angle, *axis = values
    return Quaternion(axis, angle) if any(axis) else Quaternion()


def _axis_near(quaternion, values) -> tuple[float, ...]:
    """A rotation as (angle, axis). The other way around the opposite axis is the same one: take what is next to ``values``."""
    axis, angle = quaternion.to_axis_angle()
    length = math.copysign(math.hypot(*values[1:]) or 1.0, axis.dot(values[1:]))
    angle = math.copysign(angle, length)
    return angle + math.tau * round((values[0] - angle) / math.tau), *(axis * length)


def _rotation_near(obj, values):
    """The object's own rotation. Many numbers are the same rotation: take those next to ``values``.

    Between two keyframes, quaternions and axes are shorter than 1.
    """
    rotation = _quaternion(obj)
    if obj.rotation_mode == "QUATERNION":
        return rotation * math.copysign(math.hypot(*values) or 1.0, sum(a * b for a, b in zip(rotation, values)))
    if obj.rotation_mode == "AXIS_ANGLE":
        return _axis_near(rotation, values)
    return rotation.to_euler(obj.rotation_mode, _euler(values, obj.rotation_mode))


def _change_rotation_keys(obj, path: str, before, turn) -> None:
    """Turn the object in all of its rotation keyframes. ``before`` are the values it had."""
    from mathutils import Quaternion

    if path == "rotation_quaternion":
        _change_keys(obj, path, before, lambda values: turn @ Quaternion(values))
    elif path == "rotation_axis_angle":
        _change_keys(obj, path, before, lambda values: _axis_near(turn @ _around_axis(values), values))
    else:
        mode = obj.rotation_mode
        step = [new - old for new, old in zip(obj.rotation_euler, before)]
        # A turn around the axis that comes last is just added. Any other changes all three angles
        is_added = all(abs(turn["WXYZ".index(axis)]) < _EPSILON for axis in mode[:2])

        def angles(values):
            near = _euler([value + more for value, more in zip(values, step)], mode)
            return (turn @ _euler(values, mode).to_quaternion()).to_euler(mode, near)

        _change_keys(obj, path, before, angles, (lambda axis, value: value + step[axis]) if is_added else None)


def map_keys(obj, data_path: str, index: int, convert) -> None:
    """Apply ``convert`` to every key value (and handle) of one channel."""
    fcurve = find_fcurve(obj, data_path, index)
    if fcurve is None:
        return
    for kp in fcurve.keyframe_points:
        kp.co.y = convert(kp.co.y)
        kp.handle_left.y = convert(kp.handle_left.y)
        kp.handle_right.y = convert(kp.handle_right.y)
    fcurve.update()


def _change_keys(obj, data_path: str, rest, together, alone=None) -> None:
    """Give all keyframes of a property new values.

    ``together`` makes them from the old ones of all channels, so each channel gets a key on every keyed frame.
    ``rest`` are the values of channels without any. ``alone`` is for when a channel does not depend on the others.
    """
    curves = [find_fcurve(obj, data_path, index) for index in range(len(rest))]
    if not any(curves):
        return
    if alone is not None:
        for index in range(len(rest)):
            map_keys(obj, data_path, index, lambda value, index=index: alone(index, value))
        return

    shapes = {key.co.x: _shape(key) for curve in curves if curve is not None for key in curve.keyframe_points}
    frames = sorted(shapes)
    for index, curve in enumerate(curves):
        is_new = curve is None
        if is_new:
            obj.keyframe_insert(data_path=data_path, index=index, frame=frames[0])
            curve = curves[index] = find_fcurve(obj, data_path, index)
        points = curve.keyframe_points
        for frame in sorted(shapes.keys() - {key.co.x for key in points}):
            points.insert(frame, rest[index] if is_new else curve.evaluate(frame), options={"FAST"})
        if is_new:  # as flat as the value was, but moving on like the others
            for key in points:
                key.co.y = rest[index]
                _give_shape(key, shapes[key.co.x])
        curve.update()

    keys = [{key.co.x: key for key in curve.keyframe_points} for curve in curves]
    for frame in frames:
        for name in ("handle_left", "handle_right", "co"):
            points = [getattr(of_curve[frame], name) for of_curve in keys]
            for point, value in zip(points, together([point.y for point in points])):
                point.y = value
    for curve in curves:
        curve.update()


def _shift_keys(obj, data_path: str, frame: int, wanted) -> None:
    """Move whole curves up or down so that the property has the ``wanted`` values in this frame."""
    now = list(getattr(obj, data_path))
    curves = [find_fcurve(obj, data_path, index) for index in range(len(now))]
    now = [curve.evaluate(frame) if curve is not None else value for curve, value in zip(curves, now)]
    for index, (curve, old, new) in enumerate(zip(curves, now, wanted(now))):
        if curve is not None and abs(new - old) > _EPSILON:
            map_keys(obj, data_path, index, lambda value, more=new - old: value + more)


_SHAPE = ("interpolation", "easing", "back", "amplitude", "period", "handle_left_type", "handle_right_type")


def _shape(key) -> tuple:
    """How a curve goes on at a key, and how long its handles are."""
    return tuple(getattr(key, name) for name in _SHAPE), key.handle_left.x, key.handle_right.x


def _give_shape(key, shape: tuple) -> None:
    values, left, right = shape
    for name, value in zip(_SHAPE, values):
        setattr(key, name, value)
    key.handle_left, key.handle_right = (left, key.co.y), (right, key.co.y)
