"""Duplicating, copying, splitting, deleting and arranging whole layers."""

from __future__ import annotations

from dataclasses import dataclass

from .channels import block_fcurves
from .groups import shows_data
from .layer_model import apply_stack_order, reorder_names, sort_by_stack_order
from .markers import remove_marker
from .parenting import set_layer_parents
from .visibility import mark_trimmed_ends


@dataclass(frozen=True)
class LayerClipboard:
    """Layers that were copied or cut, top first: {session id of the object: names of the collections it was in}."""

    places: dict[int, tuple[str, ...]]
    is_cut: bool


def duplicate_layers(scene, objects) -> list:
    """Independent copies of the layers, each right above its original."""
    copies = {obj: _copy_layer(scene, obj, copy_data=True) for obj in objects}
    for copy in copies.values():
        if copy.parent in copies:  # a copied child follows the copy of its parent
            _swap_parent(copy, copies[copy.parent])
    _stack_above(scene, copies)
    return list(copies.values())


def split_layers(scene, objects, frame: int) -> list:
    """Cut the layers at ``frame``, which becomes the first frame of the new, second part.

    Both parts keep all keyframes and share their mesh, like two layers of one source in After Effects. Whatever can
    be changed in the timeline is their own. Layers that do not reach over ``frame`` are left alone. Returns the
    second parts.
    """
    parts = {}
    for obj in objects:
        ae = obj.ae_timeline
        if not ae.frame_in < frame <= ae.frame_out:
            continue
        part = parts[obj] = _copy_layer(scene, obj, copy_data=shows_data(obj))
        part.ae_timeline.frame_in = frame
        ae.frame_out = frame - 1
        _keep_markers(ae, lambda marker_frame: marker_frame < frame)
        _keep_markers(part.ae_timeline, lambda marker_frame: marker_frame >= frame)
        mark_trimmed_ends(ae, scene)
        mark_trimmed_ends(part.ae_timeline, scene)
    _stack_above(scene, parts)
    return list(parts.values())


def copy_layers(scene, objects) -> LayerClipboard:
    return LayerClipboard({obj.session_uid: _collection_names(scene, obj) for obj in objects}, is_cut=False)


def can_remove(obj) -> bool:
    """False when it is in a collection of another file: Blender would bring it back when the file is opened again."""
    return all(map(_is_own, obj.users_collection))


def cut_layers(scene, objects) -> LayerClipboard:
    """Take the layers out of the scene. They stay in Blender's memory until they are pasted, or the file is closed."""
    clip = LayerClipboard({obj.session_uid: _collection_names(scene, obj) for obj in objects}, is_cut=True)
    delete_layers(scene, objects, keep=True)
    if scene.camera in objects:
        scene.camera = None
    return clip


def paste_layers(scene, clip: LayerClipboard, selected) -> list:
    """Put copied layers into the scene as one block, above the ``selected`` ones as in After Effects, or on top.

    Layers that were cut come back themselves, so everything that belongs to them is still there; pasted once more,
    they are copied. A layer whose parent is in another scene stays where it is without it.
    """
    import bpy

    known = {obj.session_uid: obj for obj in bpy.data.objects}
    pasted, copied = [], []
    for uid, places in clip.places.items():
        obj = known.get(uid)
        if obj is None:  # deleted since then
            continue
        if not clip.is_cut or scene in obj.users_scene:
            copied.append(obj)
            continue
        for collection in _with_room(scene, [c for c in _all_collections(scene) if c.name_full in places]):
            collection.objects.link(obj)
        pasted.append(obj)
    pasted += duplicate_layers(scene, copied)
    bpy.context.view_layer.update()  # it does not know them yet
    lost = [obj.name_full for obj in pasted if obj.parent is not None and scene not in obj.parent.users_scene]
    if lost:
        set_layer_parents(scene, lost, None)
    if scene.camera is None:
        scene.camera = next((obj for obj in pasted if obj.type == "CAMERA"), None)
    names, block = [obj.name_full for obj in sort_by_stack_order(scene.objects)], {obj.name_full for obj in pasted}
    apply_stack_order(scene, reorder_names(names, block, min((names.index(obj.name_full) for obj in selected), default=0)))
    return pasted


def delete_layers(scene, objects, keep: bool = False) -> None:
    """Remove the layers from the scene, or only take them out (``keep``); the layers parented to them stay where they are."""
    import bpy

    going = set(objects)
    orphans = [obj.name_full for obj in scene.objects if obj.parent in going and obj not in going]
    if orphans:
        set_layer_parents(scene, orphans, None)
    for obj in objects:
        if keep or any(other != scene for other in obj.users_scene):
            for collection in _collections(scene, obj):
                collection.objects.unlink(obj)
        else:
            bpy.data.objects.remove(obj)


def arranged(names: list[str], moving: set[str], where: str) -> list[str]:
    """New stack order; ``where`` is FRONT, FORWARD, BACKWARD or BACK (the first name is on top)."""
    if where in {"FRONT", "BACK"}:
        moved = [name for name in names if name in moving]
        rest = [name for name in names if name not in moving]
        return moved + rest if where == "FRONT" else rest + moved
    order = list(names) if where == "FORWARD" else names[::-1]
    for index in range(1, len(order)):
        if order[index] in moving and order[index - 1] not in moving:
            order[index - 1], order[index] = order[index], order[index - 1]
    return order if where == "FORWARD" else order[::-1]


def _all_collections(scene) -> list:
    return [scene.collection, *scene.collection.children_recursive]


def _collections(scene, obj) -> list:
    """The collections of this scene the object is in."""
    in_scene = set(_all_collections(scene))
    return [collection for collection in obj.users_collection if collection in in_scene]


def _is_own(collection) -> bool:
    """Objects can be added to it and taken out: it does not come from another file."""
    return collection.library is None and collection.override_library is None


def _with_room(scene, collections) -> list:
    """Those of these collections that can take another object, or else the one of the scene itself."""
    return list(filter(_is_own, collections)) or [scene.collection]


def _collection_names(scene, obj) -> tuple[str, ...]:
    return tuple(collection.name_full for collection in _collections(scene, obj))


def _copy_of(block):
    """A copy that belongs to this file. One with a library override would still be compared with its original in the other file."""
    copy = block.copy()
    if copy.override_library is not None:
        copy.make_local(clear_liboverride=True)
    return copy


def _copy_layer(scene, obj, copy_data: bool):
    obj.update_from_editmode()
    copy = _copy_of(obj)
    blocks = [copy]
    if copy_data and obj.data is not None and obj.data.library is None and obj.type != "EMPTY":  # its data is a picture
        copy.data = _copy_of(obj.data)
        blocks += [copy.data, getattr(copy.data, "shape_keys", None), getattr(copy.data, "node_tree", None)]
    blocks += _copy_materials(copy)
    _copy_actions(blocks)
    for collection in _with_room(scene, _collections(scene, obj)):  # it can be copied from another scene
        collection.objects.link(copy)
    return copy


def _copy_materials(obj) -> list:
    """An animated material gets a copy of its own, or the keyframes of both layers would be the same ones.

    The others stay shared, as usual in Blender, unless its preferences ask for copies. Returns what can have keyframes.
    """
    import bpy

    copy_all = bpy.context.preferences.edit.use_duplicate_material
    copies = {}
    for slot in obj.material_slots:
        material = slot.material
        if material is None or material.library is not None:
            continue
        if material not in copies:
            is_animated = any(block_fcurves(block) for block in (material, material.node_tree))
            copies[material] = _copy_of(material) if is_animated or copy_all else None
        if copies[material] is not None:
            if obj.data.users > 1:
                slot.link = "OBJECT"  # the mesh is shared, its materials are too
            slot.material = copies[material]
    return [block for material in copies.values() if material is not None for block in (material, material.node_tree)]


def _copy_actions(blocks) -> None:
    """Keyframes of a copy can be changed without touching the original."""
    copies = {}
    for block in blocks:
        animation = getattr(block, "animation_data", None)
        action = animation.action if animation is not None else None
        if action is None:
            continue
        slot = animation.action_slot.identifier if animation.action_slot is not None else None
        if action not in copies:
            copies[action] = _copy_of(action)
        animation.action = copies[action]
        if slot is not None:
            animation.action_slot = next((s for s in copies[action].slots if s.identifier == slot), None)


def _swap_parent(obj, parent) -> None:
    kind, bone, offset = obj.parent_type, obj.parent_bone, obj.matrix_parent_inverse.copy()
    obj.parent = parent
    obj.parent_type, obj.parent_bone = kind, bone
    obj.matrix_parent_inverse = offset


def _keep_markers(ae, keep) -> None:
    for index in reversed(range(len(ae.markers))):
        if not keep(ae.markers[index].frame):
            remove_marker(ae, index)


def _stack_above(scene, copies: dict) -> None:
    new, names = set(copies.values()), []
    for obj in sort_by_stack_order(scene.objects):
        if obj not in new:
            names += [copies[obj].name_full, obj.name_full] if obj in copies else [obj.name_full]
    apply_stack_order(scene, names)
