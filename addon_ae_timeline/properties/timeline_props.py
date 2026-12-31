"""Blender custom properties for AE Timeline (Scene & Object levels)."""

from __future__ import annotations

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    StringProperty,
)

from ..core.channels import block_fcurves, find_object
from ..core.layer_model import LABELS, changes_are_counted, find_objects, layer_objects, prepare_overrides, switches
from ..core.render_pause import in_window_thread, stop_watching, watch_renders, window_stands_still
from ..core.state import get_runtime_state
from ..core.values import change_property, color_as_light, get_property_values
from ..core.visibility import (
    adopt_outside_changes,
    apply_visibility,
    ensure_object_ae_range,
    is_in_range,
    is_soloed_out,
    show_linked,
    soloed_kinds,
)


_KEPT = {"LIBRARY_OVERRIDABLE"}  # saved for an object of another file too, when it has a library override


class AETimelineMarker(bpy.types.PropertyGroup):
    """One layer marker."""

    frame: IntProperty(name="Frame", default=0, override=_KEPT)
    comment: StringProperty(name="Comment", description="Text shown next to the marker", default="", override=_KEPT)


def _count_change(_self, _context) -> None:
    """These decide when a layer is shown. A script can change them too, and Blender does not tell."""
    get_runtime_state().changes += 1


class AETimelineObjectSettings(bpy.types.PropertyGroup):
    """Per-object After Effects layer timing and visibility settings."""

    initialized: BoolProperty(
        name="Initialized",
        default=False,
        override=_KEPT,
    )
    enabled: BoolProperty(
        name="Layer Enabled",
        description="AE-style layer visibility switch (eye icon)",
        default=True,
        update=_count_change,
        override=_KEPT,
    )
    solo: BoolProperty(
        name="Solo",
        description="While any layer is soloed, other layers of the same kind are hidden (After Effects)",
        default=False,
        update=_count_change,
        override=_KEPT,
    )
    shy: BoolProperty(
        name="Shy",
        description="Leave this layer out of the timeline list while Hide Shy Layers is on",
        default=False,
        override=_KEPT,
    )
    use_opacity: BoolProperty(
        name="Use Opacity",
        description="The opacity was changed in the timeline: the materials follow it",
        default=False,
        override=_KEPT,
    )
    label: IntProperty(
        name="Label",
        description="Label color of the layer (0 = by object type)",
        default=0,
        min=0,
        max=len(LABELS),
        override=_KEPT,
    )
    markers: CollectionProperty(type=AETimelineMarker, override={*_KEPT, "USE_INSERTION"})
    comment: StringProperty(
        name="Comment",
        description="Note shown in the Comment column of the timeline",
        default="",
        override=_KEPT,
    )
    link_scale: BoolProperty(
        name="Link Scale",
        description="Keep the three Scale values together: changing one changes the others (After Effects chain)",
        default=True,
        override=_KEPT,
    )
    separate_position: BoolProperty(
        name="Separate Dimensions",
        description="Show Position as independent X / Y / Z Position properties (After Effects)",
        default=False,
        override=_KEPT,
    )
    anchor_point: FloatVectorProperty(
        name="Anchor Point",
        description="How far the pivot was moved from the original origin, in the object's own axes",
        size=3,
        default=(0.0, 0.0, 0.0),
        override=_KEPT,
    )
    stack_order: IntProperty(
        name="Stack Order",
        description="Position of the layer in the timeline stack (0 = never reordered, listed on top)",
        default=0,
        min=0,
        override=_KEPT,
    )
    frame_in: IntProperty(
        name="In Frame",
        description="Start frame where this layer becomes visible",
        default=1,
        update=_count_change,
        override=_KEPT,
    )
    frame_out: IntProperty(
        name="Out Frame",
        description="End frame where this layer remains visible",
        default=250,
        update=_count_change,
        override=_KEPT,
    )

    # Bookkeeping, see core/visibility.py
    captured: BoolProperty(default=False, options={"HIDDEN"}, override=_KEPT)
    auto_in: BoolProperty(default=False, options={"HIDDEN"}, update=_count_change, override=_KEPT)
    auto_out: BoolProperty(default=False, options={"HIDDEN"}, update=_count_change, override=_KEPT)
    render_hidden: BoolProperty(default=False, options={"HIDDEN"}, override=_KEPT)
    render_when_disabled: BoolProperty(default=False, options={"HIDDEN"}, override=_KEPT)
    applied_hide_viewport: BoolProperty(default=False, options={"HIDDEN"}, override=_KEPT)
    applied_hide_render: BoolProperty(default=False, options={"HIDDEN"}, override=_KEPT)


def _redraw_timeline(_self, _context) -> None:
    from ..ui.editor import tag_editors

    tag_editors()


def _graph_type_changed(_self, _context) -> None:
    """Values and speeds have nothing in common: start with a fitting height."""
    state = get_runtime_state()
    state.graph_auto_height = True
    state.graph_manual_view = None
    _redraw_timeline(_self, _context)


def _color_target(context):
    """(object, property) the color picker is open for, or None."""
    layer, prop_name = get_runtime_state().color_target or ("", "")
    obj = find_object(context.scene, layer)
    return (obj, prop_name) if obj is not None and get_property_values(obj, prop_name) is not None else None


def _get_picked_color(_self) -> tuple[float, float, float]:
    target = _color_target(bpy.context)
    return color_as_light(*target) if target is not None else (1.0, 1.0, 1.0)


def _set_picked_color(_self, color) -> None:
    target = _color_target(bpy.context)
    if target is not None:
        change_property(bpy.context, *target, dict(enumerate(color_as_light(*target, color))))


class AETimelineSceneSettings(bpy.types.PropertyGroup):
    """Scene-level settings of the timeline."""

    is_active: BoolProperty(
        name="AE Timeline Active",
        description="The AE Timeline editor is open: layers follow their in and out points",
        default=False,
    )
    # Render > Lock Interface, see _lock_renders
    locks_renders: BoolProperty(default=False, options={"HIDDEN"})
    was_locked: BoolProperty(default=False, options={"HIDDEN"})
    split_ratio: FloatProperty(
        name="Layer Panel Ratio",
        description="Width ratio of the left layer stack panel",
        default=0.38,
        min=0.22,
        max=0.65,
    )
    col_switch_w: FloatProperty(
        name="Switches Column Width",
        description="Width of the switches column of the layer panel",
        default=84.0,
        min=84.0,
        max=160.0,
    )
    col_num_w: FloatProperty(
        name="Label Column Width",
        description="Width of the label colour and # column of the layer panel",
        default=41.0,
        min=41.0,
        max=160.0,
    )
    # Columns, see core/columns.py
    column_order: StringProperty(options={"HIDDEN"}, update=_redraw_timeline)
    column_widths: StringProperty(options={"HIDDEN"}, update=_redraw_timeline)
    show_col_av: BoolProperty(
        name="A/V Features",
        description="Eye, solo and lock switches",
        default=True,
        update=_redraw_timeline,
    )
    show_col_label: BoolProperty(
        name="Label",
        description="Label colors",
        default=True,
        update=_redraw_timeline,
    )
    show_col_number: BoolProperty(
        name="#",
        description="Layer numbers",
        default=True,
        update=_redraw_timeline,
    )
    show_col_keys: BoolProperty(
        name="Keys",
        description="Give the keyframe arrows a column of their own",
        default=False,
        update=_redraw_timeline,
    )
    show_col_comment: BoolProperty(
        name="Comment",
        description="A note for every layer; click to edit it",
        default=False,
        update=_redraw_timeline,
    )
    show_col_switches: BoolProperty(
        name="Switches",
        description="Shy switch",
        default=True,
        update=_redraw_timeline,
    )
    show_col_parent: BoolProperty(
        name="Parent & Link",
        description="Pick whip and parent list",
        default=True,
        update=_redraw_timeline,
    )
    show_col_in: BoolProperty(
        name="In",
        description="First frame of the layer; changing it moves the layer",
        default=False,
        update=_redraw_timeline,
    )
    show_col_out: BoolProperty(
        name="Out",
        description="Last frame of the layer; changing it moves the layer",
        default=False,
        update=_redraw_timeline,
    )
    show_col_duration: BoolProperty(
        name="Duration",
        description="Length of the layer in frames; changing it moves its end",
        default=False,
        update=_redraw_timeline,
    )
    # Not stored here: it reads and writes the color of the property the picker was opened for
    picked_color: FloatVectorProperty(
        name="Color",
        size=3,
        min=0.0,
        soft_max=1.0,
        subtype="COLOR",
        get=_get_picked_color,
        set=_set_picked_color,
    )
    pixels_per_frame: FloatProperty(
        name="Zoom (px/frame)",
        description="Horizontal zoom level in pixels per frame",
        default=8.0,
        min=0.01,
        max=80.0,
    )
    scroll_x: FloatProperty(
        name="Horizontal Scroll",
        description="Horizontal scroll offset in pixels",
        default=0.0,
    )
    scroll_y: FloatProperty(
        name="Vertical Scroll",
        description="Vertical scroll offset in pixels",
        default=0.0,
        min=0.0,
    )
    # What was selected in the timeline as of the last undo step, see core/state.py
    layer_selection: StringProperty(options={"HIDDEN"})
    hide_shy: BoolProperty(
        name="Hide Shy Layers",
        description="Leave shy layers out of the timeline list; they stay visible in the viewport and renders",
        default=False,
    )
    graph_speed: BoolProperty(
        name="Speed Graph",
        description="The graph editor shows how fast properties change instead of their values",
        default=False,
        update=_graph_type_changed,
    )
    show_graph_editor: BoolProperty(
        name="Graph Editor Mode",
        description="Toggle curve/graph editor view inside the timeline",
        default=False,
    )


def _update_visibility(scene: bpy.types.Scene, objects, use_ranges: bool = True) -> list[str]:
    """Show and hide these objects. Returns the names of those that can come and go when only the frame changes.

    ``use_ranges`` False: show layers hidden only by their in/out range or another layer's solo.
    """
    current = int(scene.frame_current)
    soloed = soloed_kinds(layer_objects(scene))
    timed = []
    for obj in objects:
        ae = obj.ae_timeline
        if obj.library is not None:  # it can have been trimmed in its own file
            is_trimmed = ae.captured and not (ae.auto_in and ae.auto_out)
            is_there = (not is_trimmed or is_in_range(ae, current)) and not is_soloed_out(obj, soloed)
            show_linked(obj, is_there or not use_ranges)
            if is_trimmed:
                timed.append(obj.name_full)
            continue
        ensure_object_ae_range(obj, scene)
        animated = {
            fcurve.data_path: fcurve.evaluate(current) >= 0.5
            for fcurve in block_fcurves(obj) if fcurve.data_path in {"hide_viewport", "hide_render"}
        }
        adopt_outside_changes(obj, ae, animated.get("hide_viewport"), animated.get("hide_render"))
        apply_visibility(obj, ae, not use_ranges or (is_in_range(ae, current) and not is_soloed_out(obj, soloed)))
        if animated or not (ae.auto_in and ae.auto_out):
            timed.append(obj.name_full)
    return timed


def _situation(scene: bpy.types.Scene) -> tuple:
    """Changes when the layers have to be looked at again, except for the frame."""
    hidden = switches(scene, "hide_viewport").tobytes(), switches(scene, "hide_render").tobytes()
    return get_runtime_state().changes, scene.session_uid, hidden


def _drives_visibility(scene: bpy.types.Scene | None) -> bool:
    has_settings = scene is not None and hasattr(scene, "ae_timeline")
    return has_settings and scene.ae_timeline.is_active and not get_runtime_state().visibility_paused


def _lock_renders(scene: bpy.types.Scene, is_needed: bool) -> None:
    """Render > Lock Interface: the window waits for renders while there are layers that can come and go meanwhile.

    Blender's manual says to use it when a frame change handler changes something, see core/render_pause.py. It is only
    changed when the need begins and ends: whoever switches it off in between has decided that.
    """
    settings, render = scene.ae_timeline, scene.render
    if is_needed == settings.locks_renders:
        return
    settings.locks_renders = is_needed
    if is_needed:
        settings.was_locked = render.use_lock_interface
        render.use_lock_interface = True
    elif not settings.was_locked:
        render.use_lock_interface = False


def sync_scene_layer_visibility(scene: bpy.types.Scene | None) -> None:
    """Show/hide objects (viewport and render) by their eye switch and in/out range."""
    if _drives_visibility(scene):
        state = get_runtime_state()
        state.timed_layers = tuple(_update_visibility(scene, scene.objects))
        if changes_are_counted():  # there is a window, and no render is running yet
            _lock_renders(scene, bool(state.timed_layers))
        state.checked_visibility = scene.frame_current, _situation(scene)


def follow_hidden_objects(scene: bpy.types.Scene) -> None:
    """The eyes of the layers follow when objects were hidden or shown in Blender itself."""
    checked = get_runtime_state().checked_visibility
    if checked is None or checked[1][1:] != _situation(scene)[1:]:
        sync_scene_layer_visibility(scene)


def _follow_frame(scene: bpy.types.Scene) -> None:
    """Another frame: only trimmed or animated layers can come and go, unless something else has changed as well.

    The same frame again is how Blender is told to show a change of the animation.
    """
    state = get_runtime_state()
    frame, situation = state.checked_visibility or (scene.frame_current, None)
    if not changes_are_counted() or frame == scene.frame_current or situation != _situation(scene):
        sync_scene_layer_visibility(scene)
        return
    if state.timed_layers:
        _update_visibility(scene, [obj for obj in find_objects(scene, state.timed_layers) if obj is not None])
    state.checked_visibility = scene.frame_current, _situation(scene)


def restore_scene_layer_visibility(scene: bpy.types.Scene) -> None:
    """Timeline closed: layers hidden only because of their in/out range come back."""
    _update_visibility(scene, scene.objects, use_ranges=False)
    _lock_renders(scene, False)


@bpy.app.handlers.persistent
def _on_frame_change_post(scene: bpy.types.Scene, depsgraph=None) -> None:
    if not _drives_visibility(scene):
        return
    if in_window_thread():
        _follow_frame(scene)
        return
    with window_stands_still():
        _follow_frame(scene)
        for layer in (layer for each in bpy.data.scenes for layer in each.view_layers):
            _active = layer.objects.active  # its list of objects is made new now, not later by two threads at once


@bpy.app.handlers.persistent
def _prepare_overrides(*_args) -> None:
    prepare_overrides(bpy.data.objects)


def _app_handlers():
    return (
        (bpy.app.handlers.frame_change_post, _on_frame_change_post),
        (bpy.app.handlers.save_pre, _prepare_overrides),
        (bpy.app.handlers.load_post, _prepare_overrides),
    )


def register() -> None:
    bpy.utils.register_class(AETimelineMarker)
    bpy.utils.register_class(AETimelineObjectSettings)
    bpy.utils.register_class(AETimelineSceneSettings)
    bpy.types.Object.ae_timeline = bpy.props.PointerProperty(type=AETimelineObjectSettings, override=_KEPT)
    bpy.types.Scene.ae_timeline = bpy.props.PointerProperty(type=AETimelineSceneSettings)
    for handlers, callback in _app_handlers():
        if callback not in handlers:
            handlers.append(callback)
    watch_renders()


def unregister() -> None:
    stop_watching()
    for handlers, callback in _app_handlers():
        if callback in handlers:
            handlers.remove(callback)
    if hasattr(bpy.types.Scene, "ae_timeline"):
        del bpy.types.Scene.ae_timeline
    if hasattr(bpy.types.Object, "ae_timeline"):
        del bpy.types.Object.ae_timeline
    bpy.utils.unregister_class(AETimelineSceneSettings)
    bpy.utils.unregister_class(AETimelineObjectSettings)
    bpy.utils.unregister_class(AETimelineMarker)
