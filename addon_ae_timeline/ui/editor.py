"""AE Timeline as an editor of its own, listed in Blender's editor type menu.

Blender has no Python API for new editors, but every node tree type gets its own entry in that menu. This
one never holds nodes: the timeline is drawn over the whole (empty) node editor, with its own header.
"""

from __future__ import annotations

import traceback

import bpy
import gpu

from ..core.layer_model import (
    apply_stack_order, changes_are_counted, layer_objects, matches_search, prepare_overrides, sort_by_stack_order, view_layer_of,
)
from ..core.state import get_runtime_state
from . import scale
from .gpu_primitives import draw_text
from .icons import forget_icons
from .layout import layout_for
from .renderer import draw_timeline

EDITOR_ID = "AETimelineEditor"
_SIDE_ARROW = 10.0  # width of the arrows Blender draws at both edges
_draw_handler = None
_watcher = object()  # owner of the subscriptions of watch_quiet_changes
_clipped: set[int] = set()  # regions without these arrows
_last_error = ""  # while drawing
_ID_TYPES = tuple(item.identifier for item in bpy.types.ID.bl_rna.properties["id_type"].enum_items)


class AETimelineEditor(bpy.types.NodeTree):
    """After Effects style timeline"""

    bl_idname = EDITOR_ID
    bl_label = "AE Timeline"
    bl_icon = "TIME"


def is_editor(area) -> bool:
    """True for an area that shows the AE Timeline editor."""
    if area is None or area.type != "NODE_EDITOR":
        return False
    space = area.spaces.active
    return space is not None and getattr(space, "tree_type", "") == EDITOR_ID


def visible_editors():
    """(window, area) of every AE Timeline editor on screen."""
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if is_editor(area):
                yield window, area


def editor_exists() -> bool:
    """True while any workspace has an AE Timeline editor, also one that is not shown right now."""
    return any(is_editor(area) for screen in bpy.data.screens for area in screen.areas)


def redraw_editors() -> None:
    """The same things are at another place, or lit up. Nothing else has changed."""
    for _window, area in visible_editors():
        area.tag_redraw()


def tag_editors() -> None:
    """Something that the timeline shows has changed."""
    get_runtime_state().changes += 1
    redraw_editors()


def _side_regions(area) -> list[str]:
    space = area.spaces.active
    return [name for name in ("show_region_toolbar", "show_region_ui") if getattr(space, name, False)]


def hide_side_regions(area) -> None:
    """The node editor's own toolbar and sidebar would lie on top of the timeline."""
    for name in _side_regions(area):
        setattr(area.spaces.active, name, False)


def _leave_out_side_arrows(context) -> None:
    """Blender draws its small arrows for the hidden toolbar and sidebar last. They do nothing here: clip both edges."""
    if context.screen.show_fullscreen and not context.space_data.show_region_header:
        return  # without any panels there are no arrows, but a button in the corner to go back
    region, edge = context.region, round(_SIDE_ARROW * scale.factor)
    gpu.state.scissor_test_set(True)
    gpu.state.scissor_set(edge, 0, max(1, region.width - 2 * edge), region.height)
    _clipped.add(region.as_pointer())


def _take_back_clipping(region) -> None:
    """Another node editor is shown in the region now. Blender 5.0 would still leave out the edges."""
    if region is not None and region.as_pointer() in _clipped:
        _clipped.discard(region.as_pointer())
        gpu.state.scissor_set(0, 0, region.width, region.height)
        bpy.app.timers.register(_redraw_node_editors, first_interval=0.0)  # tags set while drawing are lost


def _redraw_node_editors() -> None:
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "NODE_EDITOR":
                area.tag_redraw()


def _draw_editor() -> None:
    context = bpy.context
    if not is_editor(context.area) or context.region is None:
        _take_back_clipping(context.region)
        return
    settings = getattr(context.scene, "ae_timeline", None)
    if settings is None:
        return
    from ..operators.timeline_modal import operator_is_alive, schedule_resume

    state = get_runtime_state()
    if state.is_running and not operator_is_alive():
        state.is_running = False  # Blender ended it without telling
    if not state.is_running or not settings.is_active or _side_regions(context.area):
        schedule_resume()  # nothing can be changed or started while drawing
    scale.refresh()
    layout = layout_for(context.region, settings)
    try:
        draw_timeline(context, layout)
    except Exception as error:  # an empty editor would not tell what is wrong
        _draw_error(error)
    _leave_out_side_arrows(context)


def _draw_error(error: Exception) -> None:
    """In place of the timeline. The details are in Blender's console, but not again with every drawing."""
    global _last_error
    text = f"{type(error).__name__}: {error}"
    if text != _last_error:
        _last_error = text
        traceback.print_exc()
    with gpu.matrix.push_pop():
        gpu.matrix.scale_uniform(scale.factor)
        draw_text("The timeline cannot be drawn. Undo the last change, or look into the console (Window menu)", 14.0, 40.0)
        draw_text(text, 14.0, 20.0)


def _draw_header(self, context: bpy.types.Context) -> None:
    layout = self.layout
    layout.template_header()
    layout.menu("AE_TIMELINE_MT_columns")

    layout.separator_spacer()
    scene, screen = context.scene, context.screen
    layout.prop(context.tool_settings, "use_keyframe_insert_auto", text="", toggle=True)
    row = layout.row(align=True)
    row.operator("screen.frame_jump", text="", icon="REW").end = False
    row.operator("screen.keyframe_jump", text="", icon="PREV_KEYFRAME").next = False
    if screen.is_animation_playing:
        row.scale_x = 2.0
        row.operator("screen.animation_play", text="", icon="PAUSE")
        row.scale_x = 1.0
    else:
        row.operator("screen.animation_play", text="", icon="PLAY_REVERSE").reverse = True
        row.operator("screen.animation_play", text="", icon="PLAY")
    row.operator("screen.keyframe_jump", text="", icon="NEXT_KEYFRAME").next = True
    row.operator("screen.frame_jump", text="", icon="FF").end = True

    layout.separator_spacer()
    row = layout.row()
    row.scale_x = 0.95
    row.prop(scene, "frame_current", text="")
    row = layout.row(align=True)
    row.prop(scene, "use_preview_range", text="", toggle=True)
    sub = row.row(align=True)
    sub.scale_x = 0.8
    prefix = "frame_preview_" if scene.use_preview_range else "frame_"
    sub.prop(scene, prefix + "start", text="Start")
    sub.prop(scene, prefix + "end", text="End")


def _install_header() -> None:
    """Give the timeline its own header, around everything that draws the header of a node editor.

    Other add-ons with such an editor (Kease) exchange functions in the list inside it. Doing the same
    here made both headers call each other without end, after switching the add-ons off and on again.
    """
    header = bpy.types.NODE_HT_header
    find_functions = getattr(header, "_dyn_ui_initialize", None)  # not official: another version of Blender can do without
    functions = find_functions() if find_functions is not None else []
    original = header.draw

    def draw(self, context):
        if is_editor(context.area):
            _draw_header(self, context)
        else:
            original(self, context)

    draw._draw_funcs = functions  # where Blender looks for that list
    draw.ae_timeline_original = original
    header.draw = draw


def _remove_header() -> None:
    header = bpy.types.NODE_HT_header
    header.draw = getattr(header.draw, "ae_timeline_original", header.draw)


def _leave_editors() -> None:
    """The add-on is switched off: show something else instead of an editor type that no longer exists."""
    for _window, area in list(visible_editors()):
        area.ui_type = "TIMELINE"
    for screen in bpy.data.screens:
        for area in screen.areas:
            if is_editor(area):
                area.spaces.active.tree_type = "ShaderNodeTree"


def _names(scene) -> dict[int, str]:
    return {obj.session_uid: obj.name_full for obj in scene.objects}


def remember_layers() -> None:
    """Take the objects of every scene as known."""
    get_runtime_state().known_layers = {scene.session_uid: _names(scene) for scene in bpy.data.scenes}


def _follow_names(before: dict[int, str], now: dict[int, str]) -> None:
    """Objects can be renamed anywhere in Blender: their layers stay open and selected."""
    renamed = {name: now[uid] for uid, name in before.items() if now.get(uid, name) != name}
    if renamed:
        get_runtime_state().rename_layers(renamed)


def place_new_layers(scene) -> list[str]:
    """Put objects that were added to the scene on top and in sight, as After Effects does with new layers.

    Without it they would end up below all others, often out of view. Returns the names of the new layers.
    """
    state = get_runtime_state()
    known, present = state.known_layers.get(scene.session_uid), _names(scene)
    state.known_layers[scene.session_uid] = present
    if known == present:
        return []
    prepare_overrides(scene.objects)
    if known is None:
        return []
    _follow_names(known, present)
    if present.keys() <= known.keys():
        return []
    ordered = sort_by_stack_order(scene.objects)
    new = [obj.name_full for obj in ordered if obj.session_uid not in known]
    apply_stack_order(scene, new + [obj.name_full for obj in ordered if obj.session_uid in known])
    new = [obj.name_full for obj in layer_objects(scene) if obj.session_uid not in known]
    if new:
        scene.ae_timeline.scroll_y = 0.0
    show_despite_search(new)
    return new


def show_despite_search(names) -> None:
    """Empty the search box when it would leave out one of these new layers."""
    state = get_runtime_state()
    if not all(matches_search(name, state.search_text) for name in names):
        state.search_text = ""


@bpy.app.handlers.persistent
def _on_scene_change(scene=None, *_args) -> None:
    """Unlike the 3D viewport, a node editor does not redraw by itself when objects change."""
    get_runtime_state().changes += 1
    _show_change(scene)


def _show_change(scene) -> None:
    if not changes_are_counted():
        return
    if scene is not None and scene.ae_timeline.is_active:
        place_new_layers(scene)
    redraw_editors()


@bpy.app.handlers.persistent
def _before_frame_change(scene, *_args) -> None:
    """A change that Blender shows together with a new frame is never reported to the handler above."""
    state = get_runtime_state()
    graph = view_layer_of(scene).depsgraph if changes_are_counted() else None
    state.comes_with_frame = graph is None or any(map(graph.id_type_updated, _ID_TYPES))
    state.changes += state.comes_with_frame


@bpy.app.handlers.persistent
def _on_frame_change(scene=None, *_args) -> None:
    if get_runtime_state().comes_with_frame:
        _show_change(scene)
    elif changes_are_counted():
        redraw_editors()


def watch_quiet_changes() -> None:
    """Blender changes these without telling the handler above. Opening a file ends the subscriptions."""
    bpy.msgbus.clear_by_owner(_watcher)
    for owner, name in (
        (bpy.types.Object, "active_material_index"), (bpy.types.Speaker, "volume"), (bpy.types.Speaker, "pitch"),
    ):
        bpy.msgbus.subscribe_rna(key=(owner, name), owner=_watcher, args=(), notify=tag_editors)


def _all_names() -> dict[int, str]:
    return {uid: name for names in get_runtime_state().known_layers.values() for uid, name in names.items()}


@bpy.app.handlers.persistent
def _before_undo(*_args) -> None:
    state = get_runtime_state()
    state.names_before_undo = _all_names()
    state.known_layers.clear()


def after_undo() -> None:
    """A layer that undo brings back is not a new one. Some can have the name back that they had before."""
    get_runtime_state().changes += 1
    remember_layers()
    _follow_names(get_runtime_state().names_before_undo, _all_names())


def _app_handlers():
    return (
        (bpy.app.handlers.depsgraph_update_post, _on_scene_change),
        (bpy.app.handlers.frame_change_pre, _before_frame_change),
        (bpy.app.handlers.frame_change_post, _on_frame_change),
        (bpy.app.handlers.undo_pre, _before_undo),
        (bpy.app.handlers.redo_pre, _before_undo),
    )


def register() -> None:
    global _draw_handler
    bpy.utils.register_class(AETimelineEditor)
    _install_header()
    _draw_handler = bpy.types.SpaceNodeEditor.draw_handler_add(_draw_editor, (), "WINDOW", "POST_PIXEL")
    for handlers, callback in _app_handlers():
        handlers.append(callback)
    watch_quiet_changes()


def unregister() -> None:
    global _draw_handler
    bpy.msgbus.clear_by_owner(_watcher)
    if not bpy.app.background:
        _leave_editors()
    for handlers, callback in _app_handlers():
        if callback in handlers:
            handlers.remove(callback)
    if _draw_handler is not None:
        bpy.types.SpaceNodeEditor.draw_handler_remove(_draw_handler, "WINDOW")
        _draw_handler = None
    forget_icons()
    _remove_header()
    bpy.utils.unregister_class(AETimelineEditor)
