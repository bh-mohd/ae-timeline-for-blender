"""Copying keyframes and pasting them at the playhead, on the same or on other layers."""

from __future__ import annotations

from dataclasses import dataclass

from .channels import (
    PROP_SPECS,
    SEPARATED_POSITION,
    Channels,
    bone_path,
    can_animate,
    find_bone,
    find_object,
    is_bone,
    key_channels,
    non_euler_path,
    row_label,
)
from .groups import counterpart, layer_groups
from .key_drag import Keys, snapshot_curves
from .keyframe_model import find_fcurve, is_locked_curve
from .opacity import can_fade, connect_opacity


@dataclass(frozen=True)
class CopiedCurve:
    layer: str
    prop: str
    data_path: str
    index: int
    keys: Keys


@dataclass(frozen=True)
class KeyClipboard:
    curves: tuple[CopiedCurve, ...]
    markers: tuple[tuple[str, str, int], ...]  # the copied (layer, property, frame) keys
    layers: tuple[str, ...]                    # layers they come from, top first
    places: dict[tuple[str, str], tuple[str, str]]  # (layer, property) -> its (group, name), to find it elsewhere

    @property
    def first_frame(self) -> int:
        return min(frame for _layer, _prop, frame in self.markers)


def copy_keys(scene, selected_keyframes, layer_order) -> KeyClipboard | None:
    """Copy the selected ``(layer, property, frame)`` keys; None when there is nothing to copy."""
    curves = tuple(
        CopiedCurve(snap.layer, snap.prop, snap.data_path, snap.index, snap.keys.pick(snap.positions))
        for snap in snapshot_curves(scene, selected_keyframes)
    )
    copied = {(curve.layer, _path_in_row(curve.data_path), frame) for curve in curves for frame in curve.keys.frames}
    sources = {curve.layer: find_object(scene, curve.layer) for curve in curves}
    markers = tuple(sorted(
        (layer, prop, frame) for layer, prop, frame in selected_keyframes
        if layer in sources and (layer, _path_of(sources[layer], prop), frame) in copied
    ))
    if not markers:
        return None
    places = {}
    for layer, obj in sources.items():
        places.update({(layer, row): (group.title, row_label(obj, row)) for group in layer_groups(obj) for row in group.rows})
    return KeyClipboard(curves, markers, tuple(name for name in layer_order if name in sources), places)


def _path_of(obj, prop: str) -> str | None:
    channels = key_channels(obj, prop)
    return channels.data_path if channels is not None else None


def _path_in_row(data_path: str) -> str:
    """What ``_path_of`` says about the property a curve belongs to."""
    return bone_path(data_path) or data_path


def paste_pairs(sources, targets) -> list[tuple[str, str]]:
    """(source layer, target layer) pairs: one copied layer goes to every target, several go in order."""
    if len(sources) == 1:
        return [(sources[0], target) for target in targets]
    return list(zip(sources, targets))


def paste_keys(scene, clip: KeyClipboard, pairs, frame: int, bones=()) -> tuple[set[tuple[str, str, int]], bool]:
    """Paste each (source, target) layer pair with the first key at ``frame``; a pasted key replaces the one already on its frame.

    The keys of a single bone go to the selected ``bones`` (layer, row) of the target, if there are any.

    Returns the pasted keys and whether some had to be left out: rotation keys only fit layers and bones with the
    same kind of rotation (Euler angles, quaternion or axis-angle), opacity keys only layers that can fade,
    and the keys of a light, a text and so on only layers that have the same property.
    """
    shift = frame - clip.first_frame
    pasted: set[tuple[str, str, int]] = set()
    skipped = False
    for source, target in pairs:
        obj = find_object(scene, target)
        if obj is None:
            continue
        written = set()
        for curve in clip.curves:
            if curve.layer != source:
                continue
            for place in _places_for(obj, clip, curve, bones) or [None]:
                if place is not None and _paste_curve(place, curve, shift):
                    written.add(_path_in_row(place.data_path))
                    if curve.prop == "Opacity":
                        connect_opacity(obj)
                else:
                    skipped = True
        for layer, prop, key_frame in clip.markers:
            if layer == source:
                rows = _shown_rows(obj, clip, layer, prop, bones)
                pasted |= {(target, row, key_frame + shift) for row in rows if _path_of(obj, row) in written}
    return pasted, skipped


def _places_for(obj, clip: KeyClipboard, curve: CopiedCurve, bones) -> list[Channels | None]:
    """Where the keys of a copied curve go on this object, None for places they do not fit."""
    path = curve.data_path
    if curve.prop in PROP_SPECS:
        fits = can_fade(obj) if path == "color" else not path.startswith("rotation_") or _path_of(obj, "Rotation") == path
        return [Channels(obj, path, (curve.index,)) if fits and can_animate(obj, curve.prop) else None]
    return [_place_in(obj, row, curve) for row in _rows_on(obj, clip, curve.layer, curve.prop, bones)]


def _place_in(obj, row: str, curve: CopiedCurve) -> Channels | None:
    if not can_animate(obj, row):
        return None
    if is_bone(row):  # the same value of this bone
        value = curve.data_path.removeprefix(bone_path(curve.data_path))
        path = _path_of(obj, row) + value
        used = non_euler_path(find_bone(obj, row)) or "rotation_euler"
        is_unused = value.startswith(".rotation_") and value not in {"." + used, ".rotation_mode"}
        if is_unused and find_fcurve(obj, path, curve.index) is None:
            return None
        row = "OBJECT|" + path
    place = key_channels(obj, row)
    return place if place is not None and curve.index in place.indices else None


def _rows_on(obj, clip: KeyClipboard, layer: str, prop: str, bones) -> tuple[str, ...]:
    """The rows of a layer that get the keys of a copied property."""
    if is_bone(prop) and len({curve.prop for curve in clip.curves if curve.layer == layer and is_bone(curve.prop)}) == 1:
        chosen = tuple(row for name, row in sorted(bones) if name == obj.name_full)
        if chosen:
            return chosen
    row = counterpart(obj, prop, *clip.places.get((layer, prop), ("", "")))
    return (row,) if row is not None else ()


def _paste_curve(place: Channels, curve: CopiedCurve, shift: int) -> bool:
    block, path, _indices, is_array = place
    new = curve.keys.moved(dict.fromkeys(range(len(curve.keys)), shift))
    fc = find_fcurve(block, path, curve.index)
    if fc is None:
        owner = bone_path(path)
        group = find_bone(block, "OBJECT|" + owner).name if owner is not None else ""  # as Blender does it itself
        try:
            block.keyframe_insert(data_path=path, index=curve.index if is_array else -1, frame=new.frames[0], group=group)
        except (RuntimeError, TypeError):  # not editable, e.g. linked from another file
            return False
        fc = find_fcurve(block, path, curve.index)
    if fc is None or is_locked_curve(fc):
        return False
    old, taken = Keys.of(fc), set(new.frames)
    old.pick([position for position, frame in enumerate(old.frames) if frame not in taken]).joined(new).write(fc)
    return True


def _shown_rows(obj, clip: KeyClipboard, layer: str, prop: str, bones) -> tuple[str, ...]:
    """Rows that show this property on ``obj``, whose Position may be separated differently."""
    if prop not in PROP_SPECS:
        return _rows_on(obj, clip, layer, prop, bones)
    separate = obj.ae_timeline.separate_position
    if prop == "Position" and separate:
        return SEPARATED_POSITION
    if prop in SEPARATED_POSITION and not separate:
        return ("Position",)
    return (prop,)
