"""Where Blender keeps a property: its data-block, its path in there, and how its value is shown.

Transform properties have a name of their own ("Position"). Everything else is known by its data-block and its path,
the way Blender's animation system names it: "DATA|energy" is the power of a light, and
"NODES Gold|nodes[...].inputs[2].default_value" the roughness of a material named Gold. So whatever can have keyframes
in Blender can be a row of the timeline, and nothing about it is stored a second time.

A bone is one row for everything that is animated on it: OBJECT|pose.bones["Hand.L"]
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import NamedTuple


@dataclass(frozen=True)
class PropSpec:
    """Maps one property row onto Blender's data and describes how its value is shown."""

    data_path: str
    indices: tuple[int, ...]
    scale: float = 1.0       # displayed value = raw value * scale
    decimals: int = 1
    suffix: str = ""
    step: float = 0.0        # displayed units changed per dragged pixel, 0 = depends on the value
    min_raw: float | None = None
    max_raw: float | None = None
    soft_min: float | None = None  # dragging stops here, typing does not
    soft_max: float | None = None
    kind: str = "NUMBER"     # or "COLOR", "SWITCH" (on or off), "CHOICE" (one of a list), "BONE" (no value of its own)
    is_array: bool = True
    is_linear: bool = True   # a color as light, like nearly all in Blender, not as it looks on screen

    @property
    def curves(self) -> tuple[int, ...]:
        """The indices with a curve in the graph editor: no alpha, nobody can see or change it here."""
        return self.indices[:3] if self.kind == "COLOR" else self.indices


_DEG = math.degrees(1.0)

PROP_SPECS: dict[str, PropSpec] = {
    "Anchor Point": PropSpec("", (0, 1, 2), 1.0, 2, "", 0.05),  # not a Blender channel, see core/anchor.py
    "Position": PropSpec("location", (0, 1, 2), 1.0, 2, "", 0.05),
    "X Position": PropSpec("location", (0,), 1.0, 2, "", 0.05),
    "Y Position": PropSpec("location", (1,), 1.0, 2, "", 0.05),
    "Z Position": PropSpec("location", (2,), 1.0, 2, "", 0.05),
    "Scale": PropSpec("scale", (0, 1, 2), 100.0, 1, "%", 1.0),
    "Rotation": PropSpec("rotation_euler", (0, 1, 2), _DEG, 1, "\u00b0", 1.0),
    "X Rotation": PropSpec("rotation_euler", (0,), _DEG, 1, "\u00b0", 1.0),
    "Y Rotation": PropSpec("rotation_euler", (1,), _DEG, 1, "\u00b0", 1.0),
    "Z Rotation": PropSpec("rotation_euler", (2,), _DEG, 1, "\u00b0", 1.0),
    "Opacity": PropSpec("color", (3,), 100.0, 1, "%", 1.0, 0.0, 1.0),
}

SEPARATED_POSITION: tuple[str, ...] = ("X Position", "Y Position", "Z Position")
SPLIT_ROTATION: tuple[str, ...] = ("X Rotation", "Y Rotation", "Z Rotation")

_TRANSFORM_PATHS = {"location", "scale", "rotation_euler", "rotation_quaternion", "rotation_axis_angle"}

# (factor, decimals, sign) for Blender's units and subtypes
_UNITS: dict[str, tuple[float, int, str]] = {
    "ROTATION": (_DEG, 1, "\u00b0"),
    "PERCENTAGE": (1.0, 1, "%"),
    "CAMERA": (1.0, 1, " mm"),
    "COLOR_TEMPERATURE": (1.0, 0, " K"),
    "POWER": (1.0, 1, " W"),
    "LENGTH": (1.0, 3, " m"),
    "SHARE": (100.0, 1, "%"),  # not one of Blender's: a part of 1
}
# Shown as a percentage, like in After Effects, although Blender counts from 0 to 1
_PERCENTAGES = {
    ("ShapeKey", "value"), ("SpotLight", "spot_blend"), ("Curve", "bevel_factor_start"), ("Curve", "bevel_factor_end"),
    ("Speaker", "volume"), ("GreasePencilLayer", "opacity"),
}
_NO_LIMIT = 1e9

# Names for values whose name in Blender's data is not the one of its own tabs, or hard to understand
_NAMES = {
    "shadow_soft_size": "Radius", "spot_blend": "Blend", "bevel_factor_start": "Start", "bevel_factor_end": "End",
    "space_character": "Character Spacing", "space_word": "Word Spacing", "space_line": "Line Spacing",
    "use_shadow": "Cast Shadow",
}
_NAMES_IN = {("TextCurve", "size"): "Size", ("Curve", "bevel_depth"): "Thickness", ("Object", "color"): "Object Color"}
_SOCKET_NAMES = {"Base Color": "Color", "Emission Strength": "Emission"}

_CUSTOM_PROPERTY = re.compile(r'(.*)\["((?:[^"\\]|\\.)*)"\]')
_FIRST_NAME = re.compile(r'\["((?:[^"\\]|\\.)*)"\]')
_BONE = re.compile(r'pose\.bones\["(?:[^"\\]|\\.)*"\]')  # how the path of everything on a bone starts


class Channels(NamedTuple):
    """The F-Curves of a property: one for every index of a path in a data-block. Without indices: all of a bone."""

    block: object
    data_path: str
    indices: tuple[int, ...]
    is_array: bool = True

    def fcurves(self) -> list:
        """Those that exist."""
        curves = block_fcurves(self.block)
        if not self.indices:
            return [fcurve for fcurve in curves if fcurve.data_path.startswith(self.data_path)]
        return [fc for fc in curves if fc.data_path == self.data_path and fc.array_index in self.indices]


# ---------------------------------------------------------------- data-blocks


def find_object(scene, name: str):
    """The object of a layer, None when it is gone. Layers are known by the full name of their object.

    One that is linked from another file can have the same name as another layer. Its full name is "Cube [props.blend]".
    """
    obj = scene.objects.get(name)
    if obj is None and not name.endswith("]"):
        return None
    if obj is not None and getattr(obj, "name_full", name) == name:
        return obj
    return next((other for other in scene.objects if other.name_full == name), None)


def is_linked(block) -> bool:
    """Whether it belongs to another file, so that Blender would not save what is changed on it here.

    With a library override it can be changed, except for those that Blender only makes along with another one.
    """
    override = getattr(block, "override_library", None)
    return not getattr(block, "is_editable", True) or (override is not None and override.is_system_override)


def has_linked_keys(block) -> bool:
    """The same for the keyframes of a data-block: an object can use an action of another file."""
    animation = getattr(block, "animation_data", None)
    action = animation.action if animation is not None else None
    return is_linked(block) or (action is not None and is_linked(action))


def used_materials(obj) -> list:
    slots = getattr(obj, "material_slots", ())
    return list(dict.fromkeys(slot.material for slot in slots if slot.material is not None))


def block_name(kind: str, block) -> str:
    """Name in rows of a data-block there can be several of. Only the end of it is a line, before the path."""
    return f"{kind} {block.name_full}".replace("|", "\u00a6")


def data_blocks(obj) -> Iterator[tuple[str, object]]:
    """Everything in Blender that belongs to a layer: (name in its rows, data-block)."""
    yield "OBJECT", obj
    data = getattr(obj, "data", None)
    if data is None:
        return
    yield "DATA", data
    keys = getattr(data, "shape_keys", None)
    if keys is not None:
        yield "KEYS", keys
    nodes = getattr(data, "node_tree", None)  # a light can have one
    if nodes is not None:
        yield "DATA NODES", nodes
    for material in used_materials(obj):
        yield block_name("MATERIAL", material), material
        if material.node_tree is not None:
            yield block_name("NODES", material), material.node_tree
    for system in getattr(obj, "particle_systems", ()):
        yield block_name("PARTICLES", system.settings), system.settings


def channelbags(block) -> list:
    """What holds the F-Curves of a data-block: that of its slot. Others in the same action belong to something else."""
    animation = getattr(block, "animation_data", None)
    action = animation.action if animation is not None else None
    slot = animation.action_slot if action is not None else None
    if slot is None:
        return []
    return [bag for layer in action.layers for strip in layer.strips if (bag := strip.channelbag(slot)) is not None]


def block_fcurves(block) -> list:
    """All F-Curves that animate a data-block."""
    return [fcurve for bag in channelbags(block) for fcurve in bag.fcurves]


def animation_of(block) -> tuple[int, int] | None:
    """What holds the keyframes of a data-block, None without any. Several data-blocks can use the same."""
    animation = getattr(block, "animation_data", None)
    if animation is None or animation.action is None or animation.action_slot is None:
        return None
    action = animation.action
    pointer = action.as_pointer() if hasattr(action, "as_pointer") else id(action)
    return pointer, getattr(animation.action_slot, "handle", 0)


def animated_rows(obj) -> dict[str, None]:
    """The rows with keyframes outside of the Transform group, in Blender's order."""
    rows: dict[str, None] = {}
    for name, block in data_blocks(obj):
        for fcurve in block_fcurves(block):
            path = fcurve.data_path
            if name == "OBJECT":
                if path in _TRANSFORM_PATHS or (path == "color" and fcurve.array_index == 3):
                    continue
                path = bone_path(path) or path
            if len(fcurve.keyframe_points):
                rows[f"{name}|{path}"] = None
    return rows


def animated_blocks(objects) -> list:
    """The data-blocks of these layers that can have keyframes right now, each one once."""
    blocks = (block for obj in objects for _name, block in data_blocks(obj))
    return [block for block in dict.fromkeys(blocks) if getattr(block, "animation_data", None) is not None]


def locate(obj, row: str) -> tuple[object, str] | None:
    """(data-block, path) of a row outside of the Transform group; None when the object has no such data-block."""
    wanted, line, path = row.partition("|")
    return next(((block, path) for name, block in data_blocks(obj) if line and name == wanted), None)


def is_editable(obj, row: str) -> bool:
    """False for something that is linked from another file, or gone."""
    block = _block_of(obj, row)
    return block is not None and not is_linked(block)


def can_animate(obj, row: str) -> bool:
    """False for properties without a Blender channel to keyframe (Anchor Point), and for linked ones."""
    block = _block_of(obj, row) if row != "Anchor Point" else None
    return block is not None and not has_linked_keys(block)


def _block_of(obj, row: str):
    place = (obj, "") if row in PROP_SPECS else locate(obj, row)
    return place[0] if place is not None else None


# ---------------------------------------------------------------- bones


def bone_path(path: str) -> str | None:
    """The bone that a path of an object belongs to, None when it is not on a bone."""
    found = _BONE.match(path) if path.startswith("pose.") else None
    return found[0] if found is not None else None


def bone_row(bone) -> str:
    """The row of a pose bone."""
    return "OBJECT|" + bone.path_from_id()


def is_bone(row: str) -> bool:
    name, _line, path = row.partition("|")
    return name == "OBJECT" and _BONE.fullmatch(path) is not None


def pose_bones(obj):
    """All bones of a rig, parents first. There are none on other objects, and on a rig Blender has not updated yet."""
    pose = getattr(obj, "pose", None)
    return pose.bones if pose is not None else ()


def find_bone(obj, row: str):
    """The pose bone of a row, None when this object does not have it."""
    from bpy.utils import unescape_identifier

    bones = pose_bones(obj)
    return bones.get(unescape_identifier(_FIRST_NAME.search(row)[1])) if bones else None


# ---------------------------------------------------------------- one property


def holder_of(block, path: str) -> tuple[object, str, bool]:
    """(what has the value, its name there, whether it is a custom property). Raises ValueError when it is gone.

    A curve stays when what it moved is removed, a rigid body for example. And any path can be typed for a curve in Blender.
    """
    custom = _CUSTOM_PROPERTY.fullmatch(path)
    if custom is None:
        head, _dot, name = path.rpartition(".")
    else:
        from bpy.utils import unescape_identifier

        head, name = custom[1], unescape_identifier(custom[2])
    holder = block.path_resolve(head) if head else block
    if not hasattr(holder, "bl_rna" if custom is None else "id_properties_ui"):
        raise ValueError(path)
    return holder, name, custom is not None


def find_row(obj, row: str) -> tuple[object, PropSpec] | None:
    """(data-block, spec) of a property; None when this object does not have it (any more)."""
    if row in PROP_SPECS:
        return obj, PROP_SPECS[row]
    place = locate(obj, row)
    if place is None:
        return None
    block, path = place
    if is_bone(row):
        return (block, PropSpec(path, (), kind="BONE")) if find_bone(obj, row) is not None else None
    try:
        holder, name, is_custom = holder_of(block, path)
        if is_custom:
            spec = _custom_spec(holder, name, path)
        else:
            spec = _rna_spec(holder, holder.bl_rna.properties[name], path)
    except (KeyError, TypeError, ValueError):  # removed, or another kind of light by now
        return None
    return (block, spec) if spec is not None else None


def row_spec(obj, row: str) -> PropSpec | None:
    found = find_row(obj, row)
    return found[1] if found is not None else None


def _rna_spec(holder, prop, path: str) -> PropSpec | None:
    struct = holder.bl_rna.identifier
    if prop.type not in {"FLOAT", "INT", "BOOLEAN", "ENUM"}:
        return None
    count = 0 if prop.type == "ENUM" else prop.array_length
    if prop.type == "ENUM" or (prop.type == "BOOLEAN" and not count):
        if prop.type == "ENUM" and prop.is_enum_flag:
            return None
        return PropSpec(path, (0,), decimals=0, kind="CHOICE" if prop.type == "ENUM" else "SWITCH", is_array=False)
    if prop.type == "BOOLEAN":
        limits, unit = (0, 1, 0, 1), ""
    else:
        limits = prop.hard_min, prop.hard_max, prop.soft_min, prop.soft_max
        if struct == "ShapeKey" and prop.identifier == "value":  # each one has its own range
            limits = (holder.slider_min, holder.slider_max) * 2
        unit = prop.unit  # first, because Blender warns in its console when it is asked for the subtype of some lengths
        if unit == "NONE":
            unit = prop.subtype
    if (struct, prop.identifier) in _PERCENTAGES:
        unit = "SHARE"
    elif prop.identifier == "energy" and struct != "SunLight":
        unit = "POWER"
    return _number_spec(path, count, unit, limits, prop.type != "FLOAT")


def _custom_spec(holder, name: str, path: str) -> PropSpec | None:
    """A custom property, or in Blender 5.0 and 5.1 also an input of a Geometry Nodes modifier."""
    value = holder[name]
    if isinstance(value, bool):
        return PropSpec(path, (0,), decimals=0, kind="SWITCH", is_array=False)
    count = len(value) if hasattr(value, "typecode") else 0
    first = value[0] if count else value
    if not isinstance(first, (int, float)):  # a text or an object, for example
        return None
    info = holder.id_properties_ui(name).as_dict()
    limits = tuple(info.get(key, default) for key, default in (
        ("min", -_NO_LIMIT), ("max", _NO_LIMIT), ("soft_min", -_NO_LIMIT), ("soft_max", _NO_LIMIT),
    ))
    unit = {"ANGLE": "ROTATION", "EULER": "ROTATION", "DISTANCE": "LENGTH", "TRANSLATION": "LENGTH"}
    subtype = info.get("subtype", "NONE")
    return _number_spec(path, count, unit.get(subtype, subtype), limits, isinstance(first, int))


def _number_spec(path: str, count: int, unit: str, limits, is_whole: bool) -> PropSpec:
    indices = tuple(range(count)) if count else (0,)
    if path == "color":  # of an object: its alpha is the Opacity
        indices = indices[:3]
    low, high, soft_low, soft_high = (None if abs(limit) >= _NO_LIMIT else float(limit) for limit in limits)
    is_color = unit in {"COLOR", "COLOR_GAMMA"} and count in {3, 4}
    factor, decimals, sign = _UNITS.get(unit, (1.0, 0 if is_whole else 2, ""))
    if unit == "LENGTH" and not _is_metric():
        sign = ""
    step = 1.0 if sign in {"%", "\u00b0"} else 0.1 if is_whole else 0.0
    return PropSpec(
        path, indices, factor, decimals, sign, step, low, high, soft_low, soft_high,
        "COLOR" if is_color else "NUMBER", bool(count), unit != "COLOR_GAMMA",
    )


def _is_metric() -> bool:
    """One unit of Blender is a metre."""
    import bpy

    units = bpy.context.scene.unit_settings
    return units.system == "METRIC" and abs(units.scale_length - 1.0) < 1e-6


def key_channels(obj, row: str) -> Channels | None:
    """Where the keyframes of a property are on this object, None when it has no such property.

    Quaternion and axis-angle objects ignore ``rotation_euler``. Their rotation is one 4-channel property, so the
    X / Y / Z Rotation rows share its keyframes.
    """
    found = find_row(obj, row)
    if found is None:
        return None
    block, spec = found
    if row in PROP_SPECS and spec.data_path == "rotation_euler":
        path = non_euler_path(obj)
        if path is not None:
            return Channels(obj, path, (0, 1, 2, 3))
    return Channels(block, spec.data_path, spec.indices, spec.is_array)


def single_channels(obj, row: str) -> list[Channels]:
    """Every value of a property on its own; of a bone those that are animated. Without any that are gone by now."""
    channels = key_channels(obj, row)
    if channels is None:
        return []
    block, path, indices, is_array = channels
    if indices:
        return [Channels(block, path, (index,), is_array) for index in indices]
    singles = []
    for fcurve in channels.fcurves():
        spec = row_spec(obj, "OBJECT|" + fcurve.data_path)
        if spec is not None:
            singles.append(Channels(block, fcurve.data_path, (fcurve.array_index,), spec.is_array))
    return singles


def non_euler_path(obj) -> str | None:
    """Data path of the rotation the object (or pose bone) really uses, or None for the Euler modes."""
    return {
        "QUATERNION": "rotation_quaternion",
        "AXIS_ANGLE": "rotation_axis_angle",
    }.get(getattr(obj, "rotation_mode", "XYZ"))


def row_label(obj, row: str, with_owner: bool = False) -> str:
    """Name of a property. ``with_owner`` also says what it belongs to, e.g. "Bevel: Width"."""
    if row in PROP_SPECS:
        return row
    if is_bone(row):
        bone = find_bone(obj, row)
        return bone.name if bone is not None else ""
    place = locate(obj, row)
    if place is None:
        return ""
    block, path = place
    try:
        holder, name, is_custom = holder_of(block, path)
        label = _custom_label(holder, name) if is_custom else _rna_label(holder, name)
    except (KeyError, TypeError, ValueError):
        return ""
    if not with_owner:
        return label
    from bpy.utils import unescape_identifier

    owner = _FIRST_NAME.search(path if not is_custom else path[: path.rindex('["')])
    owners = [unescape_identifier(owner[1])] if owner is not None else [holder.bl_rna.name] if holder != block else []
    kind, _space, material = row.partition("|")[0].partition(" ")
    if kind in {"NODES", "MATERIAL"} and (obj.active_material is None or row.partition("|")[0] != block_name(kind, obj.active_material)):
        owners = [material]
    return ": ".join(dict.fromkeys([*owners, label]))


def _rna_label(holder, name: str) -> str:
    struct, prop = holder.bl_rna.identifier, holder.bl_rna.properties[name]
    if (struct, name) in {("ShapeKey", "value"), ("GreasePencilLayer", "opacity")}:
        return holder.name
    if name == "default_value" and hasattr(holder, "node"):
        return _SOCKET_NAMES.get(holder.name, holder.name)
    known = _NAMES_IN.get((struct, name)) or _NAMES.get(name)
    return known or (prop.name if prop.name != name else name.replace("_", " ").title())


def _custom_label(holder, name: str) -> str:
    group = getattr(holder, "node_group", None)
    if group is not None:
        for item in group.interface.items_tree:
            if getattr(item, "identifier", None) == name:
                return item.name
    return name
