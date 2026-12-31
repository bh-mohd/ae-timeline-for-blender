"""What an open layer shows: groups of properties that depend on the type of its object.

The lists are short on purpose: the values people animate most, the rest is in Blender's own tabs. They are read from
Blender whenever they are needed, so they follow the type of a light, the lens of a camera or the chosen material. A
value that would do nothing right now is left out, unless it has keyframes: nothing animated is ever hidden. Whatever
else has keyframes, set anywhere in Blender, is in the group "Other".
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .anchor import ANCHOR_TYPES
from .channels import (
    SEPARATED_POSITION,
    SPLIT_ROTATION,
    animated_rows,
    block_fcurves,
    block_name,
    bone_row,
    find_row,
    holder_of,
    key_channels,
    pose_bones,
    row_label,
    row_spec,
)
from .materials import shader_inputs
from .opacity import can_fade

TRANSFORM, SHAPE_KEYS, MATERIAL, OTHER = "Transform", "Shape Keys", "Material", "Other"
LIGHT, CAMERA, TEXT, PATH, AUDIO, LAYERS = "Light Options", "Camera Options", "Text", "Path", "Audio", "Layers"
BONES = "Bones"
_TITLES = frozenset({TRANSFORM, SHAPE_KEYS, MATERIAL, OTHER, LIGHT, CAMERA, TEXT, PATH, AUDIO, LAYERS, BONES})

TRANSFORM_PROPERTIES: tuple[str, ...] = (
    "Anchor Point",
    "Position",
    "Scale",
    "Rotation",
    "Opacity",
)
_POWER = "DATA|energy"


@dataclass(frozen=True)
class Group:
    """A heading below an open layer with its properties, and what is next to it."""

    title: str
    rows: tuple[str, ...] = ()
    choice: str = ""  # shown in a list to choose from, e.g. the type of a light
    note: str = ""    # just shown
    button: str = ""


def is_group(row: str) -> bool:
    return row in _TITLES


def is_indented(rows: tuple[str, ...], row: str) -> bool:
    """Below a heading; after a shortcut like P, transform properties are right below their layer."""
    return is_group(next(shown for shown in rows if shown == row or is_group(shown)))


def rows_of(obj, prop_names: tuple[str, ...]) -> tuple[str, ...]:
    """The transform properties without those that do nothing on this kind of object."""
    missing = set()
    if obj.type not in ANCHOR_TYPES:
        missing.add("Anchor Point")
    if not can_fade(obj):
        missing.add("Opacity")
    return tuple(name for name in prop_names if name not in missing) if missing else prop_names


def expand_property_names(names: Iterable[str], separate_position: bool) -> tuple[str, ...]:
    """Expand grouped names into the rows that are shown.

    Rotation always becomes X/Y/Z Rotation rows (like a 3D layer in After Effects); Position
    becomes X/Y/Z Position rows only when dimensions are separated.
    """
    out: list[str] = []
    for name in names:
        if name == "Position" and separate_position:
            out.extend(SEPARATED_POSITION)
        elif name == "Rotation":
            out.extend(SPLIT_ROTATION)
        else:
            out.append(name)
    return tuple(out)


# ---------------------------------------------------------------- the groups of each type


def layer_groups(obj) -> tuple[Group, ...]:
    """The groups of a layer from top to bottom."""
    animated = animated_rows(obj)
    groups = [Group(TRANSFORM, rows_of(obj, TRANSFORM_PROPERTIES), button="Reset")]
    options = _OPTIONS.get(obj.type)
    if options is not None and obj.data is not None:
        groups.append(options(obj, animated))
    bones = _bones(obj, animated)
    if bones:
        groups.append(Group(BONES, bones))
    keys = _shape_keys(obj)
    if keys:
        groups.append(Group(SHAPE_KEYS, keys))
    if can_fade(obj) and obj.data is not None:
        groups.append(_material(obj, animated))
    listed = {row for group in groups for row in group.rows}
    rest = tuple(row for row in animated if row not in listed and row_spec(obj, row) is not None)
    if rest:
        groups.append(Group(OTHER, rest))
    return tuple(groups)


def _data_rows(animated: dict[str, None], *paths: tuple[str, bool]) -> tuple[str, ...]:
    """Rows of the object's data: (path, whether it does something right now)."""
    return tuple(f"DATA|{path}" for path, works in paths if works or f"DATA|{path}" in animated)


def _light_options(obj, animated) -> Group:
    light = obj.data
    kind = light.type
    rows = _data_rows(
        animated, ("energy", True), ("color", True), ("temperature", light.use_temperature),
        *{
            "SUN": (("angle", True),),
            "SPOT": (("shadow_soft_size", True), ("spot_size", True), ("spot_blend", True)),
            "AREA": (("size", True), ("size_y", kind == "AREA" and light.shape in {"RECTANGLE", "ELLIPSE"})),
        }.get(kind, (("shadow_soft_size", True),)),
    )
    return Group(LIGHT, rows, choice=light.bl_rna.properties["type"].enum_items[kind].name)


def _camera_options(obj, animated) -> Group:
    camera = obj.data
    focus = camera.dof
    uses_focus = focus.use_dof or "DATA|dof.use_dof" in animated
    return Group(CAMERA, _data_rows(
        animated, ("lens", camera.type == "PERSP"), ("ortho_scale", camera.type == "ORTHO"), ("dof.use_dof", True),
        ("dof.focus_distance", uses_focus and focus.focus_object is None), ("dof.aperture_fstop", uses_focus),
    ))


def _text_options(obj, animated) -> Group:
    return Group(TEXT, _data_rows(
        animated, ("size", True), ("space_character", True), ("space_line", True), ("extrude", True),
        ("bevel_depth", obj.data.bevel_mode != "OBJECT"),
    ))


def _path_options(obj, animated) -> Group:
    curve = obj.data
    by_object = curve.bevel_mode == "OBJECT"
    has_body = curve.extrude > 0.0 or (curve.bevel_object is not None if by_object else curve.bevel_depth > 0.0)
    has_body = has_body or not animated.keys().isdisjoint({"DATA|bevel_depth", "DATA|extrude"})
    return Group(PATH, _data_rows(
        animated, ("bevel_factor_start", has_body), ("bevel_factor_end", has_body), ("bevel_depth", not by_object),
    ))


def _audio(_obj, animated) -> Group:
    return Group(AUDIO, _data_rows(animated, ("volume", True), ("pitch", True)))


def _drawing_layers(obj, _animated) -> Group:
    return Group(LAYERS, tuple(f"DATA|{layer.path_from_id('opacity')}" for layer in reversed(obj.data.layers)))


_OPTIONS = {
    "LIGHT": _light_options, "CAMERA": _camera_options, "FONT": _text_options, "CURVE": _path_options,
    "SPEAKER": _audio, "GREASEPENCIL": _drawing_layers,
}


def shows_data(obj) -> bool:
    """Whether values of the object's data are among its properties, so that two layers cannot share it."""
    return obj.type in _OPTIONS or getattr(obj.data, "shape_keys", None) is not None


def _bones(obj, animated) -> tuple[str, ...]:
    """The bones with keyframes, one row for each, parents first."""
    return tuple(row for row in map(bone_row, pose_bones(obj)) if row in animated) if animated else ()


def _shape_keys(obj) -> tuple[str, ...]:
    keys = getattr(obj.data, "shape_keys", None)
    if keys is None or not keys.use_relative:
        return ()
    return tuple(f"KEYS|{key.path_from_id('value')}" for key in keys.key_blocks if key != keys.reference_key)


def _material(obj, animated) -> Group:
    """Color and surface of the chosen material. A value that comes from a texture or another node does nothing here."""
    material = obj.active_material
    has_list = len(obj.material_slots) > 1
    if material is None:
        if has_list:
            return Group(MATERIAL, choice="Empty Slot")
        return Group(MATERIAL, button="New") if obj.data.is_editable else Group(MATERIAL, note="None")
    prefix = block_name("NODES", material) + "|"
    sockets = [(prefix + socket.path_from_id("default_value"), socket.is_linked) for socket in shader_inputs(material)]
    rows = tuple(row for row, is_linked in sockets if not is_linked or row in animated)
    return Group(MATERIAL, rows, choice=material.name) if has_list else Group(MATERIAL, rows, note=material.name)


# ---------------------------------------------------------------- which rows are on screen


def shown_rows(
    groups: Iterable[Group], wanted: Iterable[str] | None, opened: Iterable[str], separate_position: bool
) -> tuple[str, ...]:
    """The rows below an open layer, headings included.

    ``wanted`` None: every heading, and the properties of the ``opened`` ones. Otherwise only these properties, as the
    shortcuts P, S, R, T, A and U show them; a heading among them stands for its whole group.
    """
    rows: list[str] = []
    wanted = frozenset(wanted) if wanted is not None else None
    for group in groups:
        if wanted is None or group.title in wanted:
            rows.append(group.title)
            shown = group.rows if group.title in opened else ()
        else:
            shown = [row for row in group.rows if row in wanted]
            if shown and group.title != TRANSFORM:
                rows.append(group.title)
        rows += expand_property_names(shown, separate_position)
    return tuple(rows)


def shortcut_property(obj, prop_name: str) -> str | None:
    """What P, S, R, T or A shows on this layer. T is the power of a light, as in After Effects."""
    if prop_name == "Opacity" and obj.type == "LIGHT":
        return _POWER
    return prop_name if rows_of(obj, (prop_name,)) else None


def animated_properties(obj) -> tuple[str, ...]:
    """Everything with keyframes in the groups of a layer."""
    moving = {(curve.data_path, curve.array_index) for curve in block_fcurves(obj) if len(curve.keyframe_points)}

    def moves(name: str) -> bool:
        channels = key_channels(obj, name)
        return any((channels.data_path, index) in moving for index in channels.indices)

    transform, *others = layer_groups(obj)
    animated = animated_rows(obj)
    return (
        *(name for name in transform.rows if moves(name)),
        *(row for group in others for row in group.rows if row in animated),
    )


def counterpart(obj, row: str, title: str, label: str) -> str | None:
    """The same property on another layer. Its own material has another name, for example."""
    if row_spec(obj, row) is not None:
        return row
    rows = (other for group in layer_groups(obj) if group.title == title for other in group.rows)
    return next((other for other in rows if row_label(obj, other) == label), None)


# ---------------------------------------------------------------- lists


def choices(obj, row: str) -> tuple[list[tuple[str, object]], object]:
    """(entries as (text, value), the chosen value) of the list next to a heading, or of a property like that."""
    if row == MATERIAL:
        slots = enumerate(obj.material_slots)
        return [(slot.material.name if slot.material else "Empty Slot", i) for i, slot in slots], obj.active_material_index
    found = find_row(obj, list_property(row))
    if found is None:  # it is gone by now
        return [], None
    holder, name, _is_custom = holder_of(found[0], found[1].data_path)
    items = holder.bl_rna.properties[name].enum_items
    return [(item.name, item.identifier) for item in items], getattr(holder, name)


def list_property(row: str) -> str:
    """The property behind a list: that of a light is next to the heading of its group."""
    return "DATA|type" if row == LIGHT else row
