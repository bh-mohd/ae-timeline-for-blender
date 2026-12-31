"""Blender's own selection of the objects behind the layers, and of the bones behind their rows.

Blender's select operators only work in Object Mode, and objects outside the view layer cannot be selected
at all. Everything that selects layers goes through here, so it works in every mode.
"""

from __future__ import annotations

from .channels import bone_row, pose_bones
from .layer_model import native_selection
from .state import get_runtime_state


def follow_blender(context) -> bool:
    """Take over what was selected in the viewport, the Outliner and so on. True when there was something new."""
    state = get_runtime_state()
    is_new = state.follow_native_selection(*native_selection(context.view_layer))
    return state.follow_native_bones(posed_bones(context)) or is_new


def remember_selection(context) -> None:
    """What the timeline itself selected in Blender is nothing new."""
    state = get_runtime_state()
    state.native_selection = native_selection(context.view_layer)
    state.native_bones = posed_bones(context)


def save_selection(context) -> None:
    """Put the selection into the scene: the next undo step has it, and brings it back."""
    remember_selection(context)
    context.scene.ae_timeline.layer_selection = get_runtime_state().selection_text()


def posed_bones(context) -> frozenset[tuple[str, str]] | None:
    """The bones selected in Pose Mode as (layer, row), None when no rig is in this mode."""
    bones = getattr(context, "selected_pose_bones", None)
    if bones is None:
        return None
    return frozenset((bone.id_data.name_full, bone_row(bone)) for bone in bones if not bone.id_data.hide_select)


def pass_on_bones(context) -> None:
    """Let Blender select the bones whose rows are selected in the timeline."""
    state = get_runtime_state()
    rows, before = state.selected_bones(), state.passed_on_bones
    if rows == before:
        return
    state.passed_on_bones = rows
    rigs = {layer for layer, _row in rows}
    objects = context.view_layer.objects
    is_posing = objects.active is not None and objects.active.mode == "POSE"  # and not painting weights, for example
    for obj in objects:
        if obj is None or obj.type != "ARMATURE" or obj.hide_select or (obj.mode != "POSE" and obj.name_full not in rigs):
            continue
        clicked = None
        for bone in pose_bones(obj):
            row = obj.name_full, bone_row(bone)
            if bone.select != (row in rows):
                bone.select = row in rows
            if clicked is None and row in rows and row not in before:
                clicked = bone
        if clicked is not None:  # becomes the active one, as with a click in the viewport
            obj.data.bones.active = clicked.bone
            if is_posing and obj.mode == "POSE":
                objects.active = obj


def leave_mode(context) -> None:
    """Back to Object Mode from Edit Mode, Pose Mode and so on."""
    import bpy

    active = context.view_layer.objects.active
    if active is not None and active.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except RuntimeError:  # Blender refuses, e.g. for a hidden object: selecting still works
            pass


def deselect_object(context, obj) -> None:
    if context.view_layer.objects.active == obj:
        leave_mode(context)
    obj.select_set(False)


def select_objects(context, objects, active=None, extend: bool = False) -> None:
    """Select these objects, as far as Blender can: hidden ones stay unselected there.

    An object that is being edited or posed stays as it is, until another one gets selected. ``active``
    becomes the active object if it can be; without any objects there is none.
    """
    view_layer = context.view_layer
    current = view_layer.objects.active
    if current is not None and current.mode != "OBJECT":
        if all(obj == current for obj in objects):
            return
        leave_mode(context)
    if not extend:
        for obj in list(view_layer.objects.selected):
            obj.select_set(False)
    present = set(view_layer.objects) if objects else ()
    selectable = [obj for obj in objects if not obj.hide_viewport and obj in present]
    for obj in selectable:
        obj.select_set(True)
    if active in selectable:
        view_layer.objects.active = active
    elif not objects and not extend:
        view_layer.objects.active = None
