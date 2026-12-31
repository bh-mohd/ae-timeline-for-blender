"""Reading and changing the values of properties, in the units the timeline shows."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from .channels import PROP_SPECS, PropSpec, find_row, holder_of, non_euler_path
from .groups import MATERIAL, TRANSFORM_PROPERTIES, choices, expand_property_names, list_property, rows_of
from .keyframe_model import has_keyframes, insert_property_keyframe
from .opacity import connect_opacity

if TYPE_CHECKING:
    import bpy

_FINEST = 0.01  # of the value, for every dragged pixel
_LONGEST = 4    # values side by side in one row


def _object_quaternion(obj: "bpy.types.Object"):
    from mathutils import Quaternion

    if obj.rotation_mode == "QUATERNION":
        return obj.rotation_quaternion.normalized()
    angle, *axis = obj.rotation_axis_angle
    return Quaternion(axis, angle) if any(axis) else Quaternion()


def _rotation_as_euler(obj: "bpy.types.Object"):
    """Rotation of a quaternion / axis-angle object as X, Y, Z angles.

    Many angle triples describe the same rotation. ``rotation_euler`` is unused in these modes, so it
    keeps the triple the user typed and the numbers do not jump while editing one axis.
    """
    from mathutils import Euler

    quat = _object_quaternion(obj)
    remembered = Euler(tuple(obj.rotation_euler), "XYZ")
    if abs(remembered.to_quaternion().dot(quat)) > 1.0 - 1e-6:
        return remembered
    return quat.to_euler("XYZ", remembered)


def _set_rotation_axis(obj: "bpy.types.Object", axis: int, angle: float) -> None:
    """Turn a quaternion / axis-angle object by changing one of its X, Y, Z angles."""
    old = _object_quaternion(obj)
    euler = _rotation_as_euler(obj)
    euler[axis] = angle
    obj.rotation_euler = tuple(euler)
    quat = euler.to_quaternion()
    if quat.dot(old) < 0.0:
        quat.negate()  # same rotation, but interpolates the short way from the previous one
    if obj.rotation_mode == "QUATERNION":
        obj.rotation_quaternion = quat
    else:
        vector, turn = quat.to_axis_angle()
        obj.rotation_axis_angle = (turn, *vector)


def get_property_values(obj: "bpy.types.Object", row: str) -> tuple | None:
    """Displayed (scaled) values of a property, or None when it has none here, or too many for one row.

    A switch is 0 or 1, and one of a list is the name of the chosen entry.
    """
    if row == "Anchor Point":
        from .anchor import get_anchor

        return get_anchor(obj)
    found = find_row(obj, row)
    if found is None or not 0 < len(found[1].indices) <= _LONGEST:
        return None
    block, spec = found
    if row not in PROP_SPECS:
        value = _read(block, spec)
        if spec.kind == "CHOICE":
            return (value,)
        vec = value if spec.is_array else (value,)
    elif spec.data_path == "rotation_euler" and non_euler_path(obj) is not None:
        vec = _rotation_as_euler(obj)
    else:
        vec = getattr(obj, spec.data_path)
    return tuple(float(vec[i]) * spec.scale for i in spec.indices)


def _read(block, spec: PropSpec):
    holder, name, is_custom = holder_of(block, spec.data_path)
    value = holder[name] if is_custom else getattr(holder, name)
    if spec.kind == "CHOICE":
        items = holder.bl_rna.properties[name].enum_items
        return items[value].name if value in items else str(value)
    return value


def _write(block, spec: PropSpec, index: int, raw: float) -> None:
    holder, name, is_custom = holder_of(block, spec.data_path)
    old = holder[name] if is_custom else getattr(holder, name)
    kind = type(old[index] if spec.is_array else old)
    value = raw if kind is float else kind(round(raw))
    if spec.is_array:
        old[index] = value
    elif is_custom:
        holder[name] = value
    else:
        setattr(holder, name, value)


def linked_scale_values(base: tuple[float, ...], comp: int, new_value: float) -> tuple[float, ...]:
    """Scale chain on: resize every component by the same factor as the edited one.

    ``base`` are the displayed values before the edit. When the edited component was 0 the ratio
    is undefined, so all components simply take the new value.
    """
    old = base[comp]
    if abs(old) < 1e-9:
        return tuple(new_value for _ in base)
    factor = new_value / old
    out = [v * factor for v in base]
    out[comp] = new_value
    return tuple(out)


def set_property_value(obj: "bpy.types.Object", row: str, comp: int, display_value: float) -> bool:
    """Set one displayed component of a property (clamped to the property's range)."""
    found = find_row(obj, row)
    if found is None or not (0 <= comp < len(found[1].indices)):
        return False
    block, spec = found
    raw = display_value / spec.scale
    if spec.min_raw is not None:
        raw = max(spec.min_raw, raw)
    if spec.max_raw is not None:
        raw = min(spec.max_raw, raw)
    index = spec.indices[comp]
    if row == "Anchor Point":
        from .anchor import set_anchor_axis

        return set_anchor_axis(obj, comp, raw)
    if row not in PROP_SPECS:
        _write(block, spec, index, raw)
    elif spec.data_path == "rotation_euler" and non_euler_path(obj) is not None:
        _set_rotation_axis(obj, index, raw)
    else:
        getattr(obj, spec.data_path)[index] = raw
    if row == "Opacity":
        connect_opacity(obj)
    return True


def dragged_value(spec: PropSpec, start: float, distance: float) -> float:
    """The displayed value after dragging a number so many pixels; it stops at the ends of its usual range."""
    value = start + distance * (spec.step or max(0.1 ** spec.decimals, abs(start) * _FINEST))
    if spec.soft_min is not None and start >= spec.soft_min * spec.scale:
        value = max(value, spec.soft_min * spec.scale)
    if spec.soft_max is not None and start <= spec.soft_max * spec.scale:
        value = min(value, spec.soft_max * spec.scale)
    return value


@contextmanager
def relative_editing_paused(context: "bpy.types.Context") -> Iterator[None]:
    """Change values without the add-on Animation Auto Offset joining in.

    While its Relative Editing is on, it moves all keyframes by the change of a value. The timeline sets
    the keyframes itself, so the change would count twice.
    """
    scene = context.scene
    if not getattr(scene, "use_anim_offset_mode", False):
        yield
        return
    scene.use_anim_offset_mode = False
    try:
        yield
        context.view_layer.update()  # the add-on compares the values before and after this
    finally:
        scene.use_anim_offset_mode = True


def change_property(
    context: "bpy.types.Context",
    obj: "bpy.types.Object",
    row: str,
    changes: dict[int, float],
    base: tuple[float, ...] | None = None,
) -> bool:
    """Give a property new values ({component: displayed value}); with the stopwatch on, also key it at the current frame.

    With the Scale chain on, the other components follow ``base`` (the values before the edit
    started) so scrubbing keeps their ratio.
    """
    with relative_editing_paused(context):
        if row == "Scale" and len(changes) == 1 and obj.ae_timeline.link_scale:
            (comp, value), = changes.items()
            changes = dict(enumerate(linked_scale_values(base or get_property_values(obj, row), comp, value)))
        if not all([set_property_value(obj, row, comp, value) for comp, value in changes.items()]):
            return False
        _key_change(context, obj, row)
    return True


def _key_change(context, obj, row: str) -> None:
    if has_keyframes(obj, row):
        insert_property_keyframe(obj, row, int(context.scene.frame_current))
    block, _spec = find_row(obj, row)
    for changed in {obj, block}:
        changed.update_tag()


def choose(context: "bpy.types.Context", obj: "bpy.types.Object", row: str, value) -> bool:
    """Take an entry of a list, see ``groups.choices``. False when it was chosen already."""
    if value == choices(obj, row)[1]:
        return False
    if row == MATERIAL:
        obj.active_material_index = value
        return True
    row = list_property(row)
    block, spec = find_row(obj, row)
    holder, name, _is_custom = holder_of(block, spec.data_path)
    setattr(holder, name, value)
    _key_change(context, obj, row)
    return True


def reset_transform(context: "bpy.types.Context", obj: "bpy.types.Object") -> None:
    """Reset next to Transform: everything in this group as on a new object. What is animated gets a keyframe."""
    names = rows_of(obj, TRANSFORM_PROPERTIES)  # the anchor point first, moving it changes the position
    for row in expand_property_names(names, bool(obj.ae_timeline.separate_position)):
        wanted = 100.0 if row in {"Scale", "Opacity"} else 0.0
        values = get_property_values(obj, row)
        if any(abs(value - wanted) > 1e-4 for value in values):
            change_property(context, obj, row, {comp: wanted for comp in range(len(values))})


def color_on_screen(spec: PropSpec, values: tuple) -> tuple[float, float, float]:
    """Red, green and blue as they are drawn, for a property that is a color."""
    from mathutils import Color

    color = Color(values[:3])
    return tuple(min(1.0, max(0.0, part)) for part in (color.from_scene_linear_to_srgb() if spec.is_linear else color))


def color_as_light(obj: "bpy.types.Object", row: str, picked=None) -> tuple[float, ...]:
    """The color of a property as Blender's color picker counts it, or a ``picked`` one as the property counts it."""
    from mathutils import Color

    _block, spec = find_row(obj, row)
    color = Color((picked if picked is not None else get_property_values(obj, row))[:3])
    if spec.is_linear:
        return tuple(color)
    return tuple(color.from_srgb_to_scene_linear() if picked is None else color.from_scene_linear_to_srgb())


def value_texts(spec: PropSpec | None, values: tuple) -> list[str]:
    """Text of each component; the unit suffix goes on the last one (AE style). A color is shown, not written."""
    if spec is None or spec.kind == "COLOR":
        return []
    if spec.kind == "CHOICE":
        return [str(value) for value in values]
    if spec.kind == "SWITCH":
        return ["On" if value else "Off" for value in values]
    texts = [f"{v:.{spec.decimals}f}" for v in values]
    if texts:
        texts[-1] += spec.suffix
    return texts
