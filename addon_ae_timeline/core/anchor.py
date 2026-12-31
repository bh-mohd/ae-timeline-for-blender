"""Anchor Point: the pivot (origin) of an object, moved without moving the object itself.

Blender has no separate anchor value. The geometry is shifted against the origin and the position is
compensated, so the object looks the same and only turns and scales around another point. The value is
the distance from the original origin, in the object's own axes. It cannot be keyframed.
"""

from __future__ import annotations

from .parenting import map_keys

ANCHOR_TYPES = {"MESH", "CURVE", "SURFACE", "FONT", "META", "LATTICE", "ARMATURE"}
_SHAPE_KEY_TYPES = {"MESH", "CURVE", "SURFACE", "LATTICE"}
_PARENTED_TO_GEOMETRY = {"BONE", "VERTEX", "VERTEX_3"}


def get_anchor(obj) -> tuple[float, float, float] | None:
    """The anchor point, or None for objects without movable geometry (cameras, lights, empties)."""
    if getattr(obj, "type", None) not in ANCHOR_TYPES:
        return None
    return tuple(float(v) for v in obj.ae_timeline.anchor_point)


def anchor_in_the_middle(obj) -> dict[int, float]:
    """The anchor point in the middle of what the layer shows, as {axis: value}. Empty when it shows nothing or has none."""
    anchor = get_anchor(obj)
    corners = {tuple(corner) for corner in obj.bound_box}
    if anchor is None or corners == {(-1.0, -1.0, -1.0)}:  # what Blender says about an object without any geometry
        return {}
    axes = range(2 if obj.type == "FONT" else 3)
    return {axis: anchor[axis] + (min(c[axis] for c in corners) + max(c[axis] for c in corners)) * 0.5 for axis in axes}


def set_anchor_axis(obj, axis: int, value: float) -> bool:
    """Move the pivot along one local axis. Returns False when it cannot be moved right now."""
    if get_anchor(obj) is None or (obj.type == "FONT" and axis == 2):
        return False  # text is flat: Blender can only offset it in X and Y
    import bpy
    from mathutils import Vector

    data = obj.data
    # Linked duplicates share the geometry, so their pivot moves too and each one is kept in place
    users = [other for other in bpy.data.objects if other.data == data]
    if not data.is_editable or any(u.mode not in {"OBJECT", "POSE"} or not u.is_editable for u in users):
        return False

    step = Vector()
    step[axis] = value - obj.ae_timeline.anchor_point[axis]
    if step[axis] == 0.0:
        return True
    _shift_geometry(obj, -step)
    moved_curves: set[int] = set()
    for user in users:
        _shift_origin(user, step, moved_curves)
        user.ae_timeline.anchor_point[axis] += step[axis]
    obj.ae_timeline.anchor_point[axis] = value
    return True


def _shift_geometry(obj, offset) -> None:
    from mathutils import Matrix

    data = obj.data
    if obj.type == "FONT":
        data.offset_x += offset.x
        data.offset_y += offset.y
    elif obj.type in _SHAPE_KEY_TYPES:
        data.transform(Matrix.Translation(offset), shape_keys=True)
    else:
        data.transform(Matrix.Translation(offset))
    if obj.type == "MESH":
        data.update()
    data.update_tag()


def _shift_origin(obj, step, moved_curves: set[int]) -> None:
    """Move the origin by ``step`` (local axes) and keep the children where they are."""
    from mathutils import Matrix

    from .keyframe_model import find_fcurve

    shift = obj.matrix_basis.to_3x3() @ step
    obj.location += shift
    for axis in range(3):
        fcurve = find_fcurve(obj, "location", axis)
        if fcurve is not None and fcurve.as_pointer() not in moved_curves:  # duplicates can share an action
            moved_curves.add(fcurve.as_pointer())
            map_keys(obj, "location", axis, lambda v, d=shift[axis]: v + d)
    for child in obj.children:
        if child.parent_type not in _PARENTED_TO_GEOMETRY:
            child.matrix_parent_inverse = Matrix.Translation(-step) @ child.matrix_parent_inverse
            child.update_tag()
    obj.update_tag()
