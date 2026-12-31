"""Modal operator, keymap, and draw handler lifecycle for the AE Timeline canvas."""

from __future__ import annotations

import math
import time
import traceback
from bisect import bisect_left

import bpy

from ..core.anchor import anchor_in_the_middle
from ..core.channels import SEPARATED_POSITION, can_animate, find_object, is_bone, is_linked, row_label, row_spec
from ..core.columns import (
    COLUMNS,
    HIDEABLE,
    TIMING_COLUMNS,
    column_order,
    column_widths,
    move_column,
    set_column_width,
    set_timing_value,
    timing_value,
)
from ..core.graph_model import (
    GraphView,
    box_anchor,
    compute_graph_view,
    constrain_handle_axis,
    handle_scales_time,
    handle_scales_value,
    hit_box_handle,
    hit_curve,
    hit_handle,
    hit_key,
    insert_key_on_curve,
    pan_manual_view,
    plot_area,
    point_in_box,
    resting_key_frames,
    screen_box,
    selected_screen_points,
    set_key_handle,
    toggle_handle_break,
    zoom_manual_view,
)
from ..core.key_clipboard import copy_keys, paste_keys, paste_pairs
from ..core.key_drag import apply_drag, frames_by_row, remap_selection, snapshot_curves
from ..core.groups import (
    MATERIAL,
    TRANSFORM,
    TRANSFORM_PROPERTIES,
    animated_properties,
    expand_property_names,
    layer_groups,
    rows_of,
    shortcut_property,
)
from ..core.keyframe_model import (
    delete_property_keyframes,
    get_property_keyframes,
    insert_property_keyframe,
    is_locked_curve,
    property_fcurves,
)
from ..core.easing import set_interpolation
from ..core.speed_graph import (
    KeyVelocity,
    hit_speed_curve,
    is_joined,
    key_velocities,
    path_curves,
    path_direction,
    set_key_speeds,
    set_key_velocities,
)
from ..core.layer_actions import (
    arranged, can_remove, copy_layers, cut_layers, delete_layers, duplicate_layers, paste_layers, split_layers,
)
from ..core.layer_model import (
    LABELS,
    LayerItem,
    apply_stack_order,
    find_objects,
    full_insert_index,
    is_listed,
    is_locked,
    layer_objects,
    layer_range_names,
    listed_layers,
    matches_search,
    move_layer_bars,
    moved_selection,
    native_selection,
    neighbour_frame,
    reorder_names,
    sort_by_stack_order,
    timeline_range,
    used_frames,
)
from ..core.markers import add_marker, remove_marker
from ..core.materials import add_material
from ..core.opacity import connect_opacity, refresh_opacity, unconnected
from ..core.parenting import is_same_or_descendant, parent_targets, set_layer_parents
from ..core.selection import (
    deselect_object, follow_blender, leave_mode, pass_on_bones, remember_selection, save_selection, select_objects,
)
from ..core.state import TIME_NUMBER, Target, get_runtime_state
from ..core.time_math import (
    MAX_ZOOM,
    clamp,
    drag_work_area,
    format_timecode,
    frame_rate,
    frame_to_x,
    parse_time,
    slider_to_zoom,
    snap_delta,
    work_area_range,
    x_to_frame,
)
from ..core.values import change_property, choose, dragged_value, get_property_values, reset_transform
from ..core.visibility import ensure_object_ae_range, mark_trimmed_ends, shown_for_a_moment, solo_kind, toggle_eye
from ..properties.timeline_props import (
    follow_hidden_objects,
    restore_scene_layer_visibility,
    sync_scene_layer_visibility,
)
from ..ui import scale
from ..ui.editor import (
    after_undo, editor_exists, hide_side_regions, is_editor, place_new_layers, redraw_editors, remember_layers, show_despite_search,
    tag_editors, visible_editors, watch_quiet_changes,
)
from ..ui.graph_view import ShownGraph
from ..ui.layout import (
    layout_for,
    bar_hit_mode,
    cursor_for_part,
    cursor_for_zone,
    hit_test_zone,
    is_on_label,
    layer_block_heights,
    layer_drop_target,
    layer_row_bottoms,
    label_chip_rect,
    list_rect,
    marker_hit,
    parent_box_rect,
    COLUMN_EDGE,
    LAYER_ICON_ROOM,
    column_at,
    column_drop,
    layer_part_at,
    right_column_at,
    search_clear_rect,
    slider_position,
)
from ..ui.renderer import open_menu
from ..ui.row_parts import name_x, part_at
from ..ui.scrollbars import (
    END_MARGIN, START_MARGIN, belongs_to_blender, horizontal_bar, scroll_range_x, scroll_range_y, vertical_bar, zoom_limit,
)
from ..ui.theme import AETheme

_ADDON_KEYMAPS: list[tuple[bpy.types.KeyMap, bpy.types.KeyMapItem]] = []
_TIMERS: list[bpy.types.Timer] = []  # of the running operator; Blender does not remove them by itself

_MOUSE_EVENT_TYPES = {
    "MOUSEMOVE", "INBETWEEN_MOUSEMOVE", "LEFTMOUSE", "RIGHTMOUSE", "MIDDLEMOUSE",
    "WHEELUPMOUSE", "WHEELDOWNMOUSE", "WHEELINMOUSE", "WHEELOUTMOUSE",
    "TRACKPADPAN", "TRACKPADZOOM", "MOUSEROTATE", "WINDOW_DEACTIVATE",
}
_CTRL_KEY_TYPES = {"LEFT_CTRL", "RIGHT_CTRL"}
_MODIFIER_KEY_TYPES = _CTRL_KEY_TYPES | {"LEFT_SHIFT", "RIGHT_SHIFT", "LEFT_ALT", "RIGHT_ALT", "OSKEY"}
_CURSOR_EVENT_TYPES = {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}
_VALUE_EDIT_CHARS = "0123456789.,-+"
_TIME_EDIT_CHARS = _VALUE_EDIT_CHARS + ":;fF"

_AE_PROP_SHORTCUTS: dict[str, str] = {
    "P": "Position",
    "S": "Scale",
    "R": "Rotation",
    "A": "Anchor Point",
    "T": "Opacity",
}

# Actions on whole layers, with the name of their undo step
_LAYER_ACTIONS: dict[str, str] = {
    "DUPLICATE": "Duplicate Layer",
    "SPLIT": "Split Layer",
    "DELETE": "Delete Layer",
    "CUT": "Cut Layer",
    "PASTE": "Paste Layer",
    "FRONT": "Bring Layer to Front",
    "FORWARD": "Bring Layer Forward",
    "BACKWARD": "Send Layer Backward",
    "BACK": "Send Layer to Back",
    "CENTER_ANCHOR": "Center Anchor Point",
    "SELECT_ALL": "Select All Layers",
    "SELECT_ABOVE": "Select Layer Above",
    "SELECT_BELOW": "Select Layer Below",
    "ADD_ABOVE": "Select Layer Above",
    "ADD_BELOW": "Select Layer Below",
    "UNLOCK_ALL": "Unlock All Layers",
    "NEW_NULL": "New Null Object",
    "NEW_LIGHT": "New Light",
    "NEW_CAMERA": "New Camera",
    "NEW_TEXT": "New Text",
}
# Blender's own operators for new layers
_NEW_LAYERS: dict[str, str] = {
    "NEW_NULL": "empty_add", "NEW_LIGHT": "light_add", "NEW_CAMERA": "camera_add", "NEW_TEXT": "text_add",
}
# Which of the selected layers has to be in sight afterwards: the first or the last one
_LAYER_TO_SHOW: dict[str, int] = {
    **dict.fromkeys(("DUPLICATE", "PASTE", "FRONT", "FORWARD", "SELECT_ABOVE", "ADD_ABOVE"), 0),
    **dict.fromkeys(("BACKWARD", "BACK", "SELECT_BELOW", "ADD_BELOW"), -1),
}

# (key, Ctrl, Shift, Alt) -> layer action
_LAYER_SHORTCUTS: dict[tuple[str, bool, bool, bool], str] = {
    ("D", True, False, False): "DUPLICATE",
    ("D", True, True, False): "SPLIT",
    ("DEL", False, False, False): "DELETE",
    ("BACK_SPACE", False, False, False): "DELETE",
    ("RIGHT_BRACKET", True, False, False): "FORWARD",
    ("LEFT_BRACKET", True, False, False): "BACKWARD",
    ("RIGHT_BRACKET", True, True, False): "FRONT",
    ("LEFT_BRACKET", True, True, False): "BACK",
    ("UP_ARROW", True, False, True): "FORWARD",
    ("DOWN_ARROW", True, False, True): "BACKWARD",
    ("UP_ARROW", True, True, True): "FRONT",
    ("DOWN_ARROW", True, True, True): "BACK",
    ("HOME", True, False, True): "CENTER_ANCHOR",
    ("A", True, False, False): "SELECT_ALL",
    ("UP_ARROW", True, False, False): "SELECT_ABOVE",
    ("DOWN_ARROW", True, False, False): "SELECT_BELOW",
    ("UP_ARROW", True, True, False): "ADD_ABOVE",
    ("DOWN_ARROW", True, True, False): "ADD_BELOW",
    ("L", True, True, False): "UNLOCK_ALL",
    ("Y", True, True, True): "NEW_NULL",
    ("L", True, True, True): "NEW_LIGHT",
    ("C", True, True, True): "NEW_CAMERA",
    ("T", True, True, True): "NEW_TEXT",
}
_SWITCH_SHORTCUTS: dict[tuple[str, bool, bool, bool], str] = {
    ("L", True, False, False): "LOCK",
    ("V", True, True, True): "EYE",
}
# (key, Ctrl, Shift, Alt) -> (action, layer end, where it goes)
_LAYER_EDGE_SHORTCUTS: dict[tuple[str, bool, bool, bool], tuple[str, str, str]] = {
    ("LEFT_BRACKET", False, False, False): ("MOVE", "IN", "PLAYHEAD"),
    ("RIGHT_BRACKET", False, False, False): ("MOVE", "OUT", "PLAYHEAD"),
    ("LEFT_BRACKET", False, False, True): ("TRIM", "IN", "PLAYHEAD"),
    ("RIGHT_BRACKET", False, False, True): ("TRIM", "OUT", "PLAYHEAD"),
    ("HOME", False, False, True): ("MOVE", "IN", "SCENE"),
    ("END", False, False, True): ("MOVE", "OUT", "SCENE"),
}
# Adds a marker -> whether its settings are opened too. Ctrl + 8 is for keyboards without a number pad
_MARKER_SHORTCUTS: dict[tuple[str, bool, bool, bool], bool] = {
    ("NUMPAD_ASTERIX", False, False, False): False,
    ("EIGHT", True, False, False): False,
    ("NUMPAD_ASTERIX", False, False, True): True,
    ("EIGHT", True, False, True): True,
}

# Keyframe interpolation: mode -> name; (key, Ctrl, Shift, Alt) -> mode
_EASINGS: dict[str, str] = {
    "EASE": "Easy Ease", "EASE_IN": "Easy Ease In", "EASE_OUT": "Easy Ease Out", "LINEAR": "Linear", "HOLD": "Hold",
}
_EASING_SHORTCUTS: dict[tuple[str, bool, bool, bool], str] = {
    ("F9", False, False, False): "EASE",
    ("F9", False, True, False): "EASE_IN",
    ("F9", True, True, False): "EASE_OUT",
    ("H", True, False, True): "HOLD",
}

# (key, Ctrl, Shift, Alt) -> frames to go forward
_STEP_SHORTCUTS: dict[tuple[str, bool, bool, bool], int] = {
    ("PAGE_DOWN", False, False, False): 1,
    ("PAGE_UP", False, False, False): -1,
    ("PAGE_DOWN", False, True, False): 10,
    ("PAGE_UP", False, True, False): -10,
    ("RIGHT_ARROW", True, False, False): 1,
    ("LEFT_ARROW", True, False, False): -1,
    ("RIGHT_ARROW", True, True, False): 10,
    ("LEFT_ARROW", True, True, False): -10,
}

ZOOM_STEP = 1.25  # of the + and - keys and the mountains
_HEADER_ZONES = {"LAYER_HEADER", "COLUMN_DIVIDER", "COL_DIVIDER_1", "COL_DIVIDER_2"}

# Blender does not auto-save while an operator like the one of the timeline is running, not even when nothing
# happens. So it takes a very short rest now and then. In seconds:
_REST_EVERY = 30.0   # at least this long after the last one
_REST_LENGTH = 0.06  # Blender looks every 0.01 seconds whether it can save now
_REST_CHECK = 5.0
_IDLE = 2.0          # without input for so long, nobody is using the timeline

# The hand over the label colors: Blender counts its middle, but people aim with its finger, so many pixels higher.
# Half way in between is right for both, the arrow that becomes a hand there and the finger
_FINGER = 15.0

# The timeline scrolls along while the playhead is held beyond its edge
_SCROLL_CHECK = 0.02  # seconds from one step to the next
_SCROLL_SPEED = 6.0   # per second, for every unit the pointer is further out


@bpy.app.handlers.persistent
def _on_playback_start(scene: bpy.types.Scene, depsgraph=None) -> None:
    get_runtime_state().play_start_frame = int(scene.frame_current)


@bpy.app.handlers.persistent
def _on_playback_stop(scene: bpy.types.Scene, depsgraph=None) -> None:
    get_runtime_state().play_start_frame = None
    tag_editors()


def _warp_pointer(window: bpy.types.Window, x: int, y: int) -> None:
    window.cursor_warp(x, y)


def _start_in(window, area) -> bool:
    region = next((r for r in area.regions if r.type == "WINDOW"), None)
    if region is None:
        return False
    with bpy.context.temp_override(window=window, area=area, region=region):
        bpy.ops.ae_timeline.canvas_modal("INVOKE_DEFAULT")
    return True


def _resume_timeline() -> None:
    """Timer: start the operator of a timeline that is on screen but not running."""
    for _window, area in visible_editors():
        hide_side_regions(area)
    if get_runtime_state().is_running:
        for window, _area in visible_editors():
            _keep_active(window.scene)
        return
    for window, area in visible_editors():
        if _start_in(window, area):
            return
    if not editor_exists():
        for scene in bpy.data.scenes:
            if scene.ae_timeline.is_active:
                _close(scene)


def operator_is_alive() -> bool:
    """Whether Blender still runs the operator of the timeline."""
    name = AE_TIMELINE_OT_canvas_modal.__name__
    return any(
        operator.bl_idname == name
        for window in bpy.context.window_manager.windows for operator in window.modal_operators
    )


def _keep_active(scene: bpy.types.Scene) -> None:
    """The editor is open, so the timeline is: undo or another scene can say otherwise."""
    settings = scene.ae_timeline
    if not settings.is_active:
        settings.is_active = True
        sync_scene_layer_visibility(scene)


def _close(scene: bpy.types.Scene) -> None:
    """Layers hidden only by their in/out range come back."""
    restore_scene_layer_visibility(scene)
    scene.ae_timeline.is_active = False


def _wake_up() -> None:
    """Timer: the rest is over."""
    get_runtime_state().is_resting = False
    _resume_timeline()


def schedule_resume() -> None:
    if get_runtime_state().is_resting:
        return  # it goes on by itself in a moment
    # Handlers run without a usable window context, a timer has one
    if not bpy.app.background and not bpy.app.timers.is_registered(_resume_timeline):
        bpy.app.timers.register(_resume_timeline, first_interval=0.0, persistent=True)


@bpy.app.handlers.persistent
def _on_load_post(*_args) -> None:
    """A new file ends the running operator: drop the old file's state and reopen when it was saved open."""
    get_runtime_state().reset_for_new_file()
    watch_quiet_changes()
    for scene in bpy.data.scenes:
        if scene.ae_timeline.layer_selection:
            scene.ae_timeline.layer_selection = ""
        sync_scene_layer_visibility(scene)  # its timeline can be in a workspace that is not shown
    schedule_resume()


@bpy.app.handlers.persistent
def _on_undo_redo(*_args) -> None:
    """Bring back the selection, and an open timeline whose operator already ended."""
    state = get_runtime_state()
    after_undo()
    scene = getattr(bpy.context, "scene", None)
    if scene is not None:
        state.restore_selection(scene.ae_timeline.layer_selection)
        state.left_unfaded = unconnected(scene)
    if not state.is_running:
        schedule_resume()


def _app_handlers():
    return (
        (bpy.app.handlers.load_post, _on_load_post),
        (bpy.app.handlers.undo_post, _on_undo_redo),
        (bpy.app.handlers.redo_post, _on_undo_redo),
        (bpy.app.handlers.animation_playback_pre, _on_playback_start),
        (bpy.app.handlers.animation_playback_post, _on_playback_stop),
    )


def _selection_snapshot(context: bpy.types.Context) -> tuple:
    """Everything that is selected, to find out whether a click changed it."""
    state = get_runtime_state()
    state.selected_bones()  # those of selected keyframes are selected too
    active = context.view_layer.objects.active
    selected, _hidden = native_selection(context.view_layer)
    fields = state.selected_layers, state.implicit_layers, state.selected_props, state.selected_keyframes
    return *map(frozenset, fields), selected, active.name_full if active else ""


# Why nothing happens. An override is the way to change something of another file in this one
_LINKED = "This layer is linked from another file. To change it here: Object > Library Override > Make, in the 3D View"
_FOREIGN_MARKER = "Markers that the layer has in its own file can only be removed there"
_LOCKED_KEYS = "Blender does not let these keyframes be changed: they are locked there, or linked from another file"


def _why_none(context: bpy.types.Context) -> str:
    """For an action on the selected layers while there are none to change."""
    return _LINKED if any(map(is_linked, context.view_layer.objects.selected)) else "Select a layer first"


def _why_same(scene: bpy.types.Scene, keyframes) -> str:
    """For an action that changed none of these. They can have been moved or deleted in one of Blender's own editors."""
    is_there = any(
        key.frame in frames for (layer_name, prop_name), frames in frames_by_row(keyframes).items()
        if (obj := find_object(scene, layer_name)) is not None
        for key in get_property_keyframes(obj, prop_name)
    )
    return _LOCKED_KEYS if is_there else "These keyframes are gone"


def _amount(number: int, thing: str) -> str:
    """For messages: "1 keyframe", "3 keyframes"."""
    return f"{number} {thing}{'' if number == 1 else 's'}"


def _layer_is_explicit(obj: bpy.types.Object) -> bool:
    """True when the layer was selected on its own (not only through a property)."""
    state = get_runtime_state()
    return obj.name_full in state.selected_layers or (obj.select_get() and obj.name_full not in state.implicit_layers)


def _editable_layers(scene: bpy.types.Scene) -> list[bpy.types.Object]:
    """Listed layers that are not locked, top first. Edits never touch any other layer.

    Lock is Blender's own "disable selection", so a locked layer cannot be clicked in the viewport either.
    """
    search, hide_shy = get_runtime_state().search_text, scene.ae_timeline.hide_shy
    listed = (
        obj for obj in layer_objects(scene)
        if not is_locked(obj) and (not (search or hide_shy) or is_listed(obj, search, hide_shy))
    )
    return sort_by_stack_order(listed)


def _editable_layer_names(scene: bpy.types.Scene) -> list[str]:
    return [obj.name_full for obj in _editable_layers(scene)]


def _parent_change_targets(scene: bpy.types.Scene, source: str) -> list[str]:
    """Layers a parent change on ``source``'s row applies to (the whole selection if it is in it)."""
    editable = _editable_layers(scene)
    selected = {obj.name_full for obj in editable if _layer_is_explicit(obj)}
    return parent_targets(source, selected, [obj.name_full for obj in editable])


def _change_parent(context: bpy.types.Context, source: str, parent_name: str | None) -> bool:
    scene = context.scene
    changed = set_layer_parents(scene, _parent_change_targets(scene, source), parent_name)
    if changed:
        sync_scene_layer_visibility(scene)
        tag_editors()
    return bool(changed)


def _find_marker(scene: bpy.types.Scene, layer_name: str, index: int):
    obj = find_object(scene, layer_name)
    if obj is None or not 0 <= index < len(obj.ae_timeline.markers):
        return None
    return obj.ae_timeline.markers[index]


def _neighbour_sides(context: bpy.types.Context) -> frozenset[str]:
    """Sides of the editor where it borders on another area, which can be resized there."""
    area = context.area
    sides = set()
    for other in context.screen.areas if context.screen is not None else ():
        beside = other.y < area.y + area.height and area.y < other.y + other.height
        below = other.x < area.x + area.width and area.x < other.x + other.width
        if beside and other.x + other.width <= area.x:
            sides.add("LEFT")
        elif beside and other.x >= area.x + area.width:
            sides.add("RIGHT")
        elif below and other.y + other.height <= area.y:
            sides.add("BOTTOM")
    return frozenset(sides)


def _over_area(area: bpy.types.Area, event: bpy.types.Event) -> bool:
    return area.x <= event.mouse_x < area.x + area.width and area.y <= event.mouse_y < area.y + area.height


def _over_side_arrow(mx: float, my: float, layout) -> bool:
    """On Blender's small arrows for the hidden side panels, at the left and right edge of the header rows."""
    from_top = layout.panel.h - my
    return 16.0 <= from_top <= 44.0 and not 14.0 <= mx <= layout.panel.w - 14.0


class AE_TIMELINE_OT_activate_editor(bpy.types.Operator):
    """The pointer entered an AE Timeline editor that is not the running one."""

    bl_idname = "ae_timeline.activate_editor"
    bl_label = "Activate AE Timeline Editor"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        state = get_runtime_state()
        return is_editor(context.area) and not (state.is_running and state.host_area == context.area.as_pointer())

    def execute(self, context: bpy.types.Context):
        _start_in(context.window, context.area)
        return {"FINISHED", "PASS_THROUGH"}


class LayerActions:
    """What can be done with whole layers, by keyboard or from the layer menu."""

    def _click_switch(self, context: bpy.types.Context, obj: bpy.types.Object, switch: str, alt: bool) -> None:
        """Eye, solo, lock or shy. On a selected layer it changes every selected layer, like in AE."""
        names = _parent_change_targets(context.scene, obj.name_full) or [obj.name_full]  # a locked layer is not in the list
        self._switch_layers(context, obj, find_objects(context.scene, names), switch, alt)

    def _switch_layers(self, context: bpy.types.Context, obj, targets: list, switch: str, alt: bool = False) -> None:
        """Turn the switch of these layers on, or off when it is on for ``obj``."""
        scene = context.scene
        for target in targets:
            ensure_object_ae_range(target, scene)
        if switch == "EYE":
            turn_on = not obj.ae_timeline.enabled
            for target in targets:
                if target.ae_timeline.enabled != turn_on:
                    toggle_eye(target.ae_timeline)
        elif switch == "SOLO" and alt:
            # Alt + click: solo only this layer
            for other in scene.objects:
                if solo_kind(other) == solo_kind(obj) and other.library is None:
                    other.ae_timeline.solo = other == obj
        elif switch == "SOLO":
            turn_on = not obj.ae_timeline.solo
            for target in targets:
                target.ae_timeline.solo = turn_on
        elif switch == "SHY":
            turn_on = not obj.ae_timeline.shy
            for target in targets:
                target.ae_timeline.shy = turn_on
        elif switch == "LOCK":
            lock = not obj.hide_select
            for target in targets:
                if lock and context.view_layer.objects.active == target:
                    leave_mode(context)
                if lock:  # a locked layer cannot be selected
                    target.select_set(False)
                    if context.view_layer.objects.active == target:
                        context.view_layer.objects.active = None
                target.hide_select = lock
        self._drop_unavailable_selection(scene)
        sync_scene_layer_visibility(scene)
        self._undo_push(f"AE Timeline: Toggle {switch.title()}")

    def _drop_unavailable_selection(self, scene: bpy.types.Scene) -> None:
        """Forget selected things that are gone, locked or switched off, and selected keys of layers that are not listed."""
        state = get_runtime_state()
        if not (state.selected_keyframes or state.selected_props or state.selected_layers or state.implicit_layers):
            return
        unlocked = {obj.name_full: obj for obj in layer_objects(scene) if not is_locked(obj)}
        rows = state.selected_props | {key[:2] for key in state.selected_keyframes}
        there = {(layer, prop) for layer, prop in rows if layer in unlocked and row_spec(unlocked[layer], prop) is not None}
        search, hide_shy = state.search_text, scene.ae_timeline.hide_shy
        with_keys = {key[0] for key in state.selected_keyframes} & unlocked.keys()
        listed = {layer for layer in with_keys if is_listed(unlocked[layer], search, hide_shy)}
        state.selected_keyframes = {key for key in state.selected_keyframes if key[0] in listed and key[:2] in there}
        state.selected_props &= there
        state.selected_layers &= unlocked.keys()
        state.implicit_layers &= unlocked.keys()

    @staticmethod
    def _selected_layer_objects(scene: bpy.types.Scene) -> list[bpy.types.Object]:
        selected = get_runtime_state().selected_layers
        return [obj for obj in _editable_layers(scene) if obj.name_full in selected or obj.select_get()]

    def _set_label(self, scene: bpy.types.Scene, source: str, label: int) -> None:
        """Label color of a layer, or of the whole selection when the layer is in it."""
        targets = [obj.ae_timeline for obj in find_objects(scene, _parent_change_targets(scene, source))]
        if any(ae.label != label for ae in targets):
            for ae in targets:
                ae.label = label
            self._undo_push("AE Timeline: Set Label Color")

    def _add_markers(self, context: bpy.types.Context) -> list[bpy.types.Object]:
        """Add a marker at the playhead to every selected layer. Returns these layers."""
        scene = context.scene
        targets = self._selected_layer_objects(scene)
        if not targets:
            self.report({"INFO"}, _why_none(context))
        elif any([add_marker(obj.ae_timeline, int(scene.frame_current)) for obj in targets]):
            self._undo_push("AE Timeline: Add Marker")
            tag_editors()
        return targets

    def _undo_push(self, message: str) -> None:
        self._pushed_undo = True
        get_runtime_state().left_unfaded = frozenset()
        pass_on_bones(bpy.context)
        save_selection(bpy.context)
        try:
            bpy.ops.ed.undo_push(message=message)
        except RuntimeError:
            pass

    def _select_layers(self, context: bpy.types.Context, objects) -> None:
        """Select exactly these layers, the first one active."""
        state = get_runtime_state()
        state.selected_layers = {obj.name_full for obj in objects}
        state.selected_keyframes.clear()
        state.clear_prop_selection()
        state.paste_to_selection = True
        state.selection_anchor = objects[0].name_full if objects else None
        context.view_layer.update()  # it does not know new copies yet
        select_objects(context, objects, active=next((obj for obj in objects if not obj.hide_viewport), None))

    @staticmethod
    def _chosen_keyframes(scene: bpy.types.Scene) -> set[tuple[str, str, int]]:
        """The selected keyframes, or else all keyframes of the selected properties."""
        state = get_runtime_state()
        rows = list(state.selected_props)
        return state.selected_keyframes or {
            (layer, prop, key.frame)
            for (layer, prop), obj in zip(rows, find_objects(scene, [layer for layer, _prop in rows]))
            if obj is not None and not is_locked(obj)
            for key in get_property_keyframes(obj, prop)
        }

    def _can_change_keys(self, scene: bpy.types.Scene, layer_name: str, prop_name: str) -> bool:
        """Whether Blender lets the keyframes of this property be changed. Says so when it does not."""
        obj = find_object(scene, layer_name)
        curves = property_fcurves(obj, prop_name) if obj is not None and can_animate(obj, prop_name) else []
        if all(map(is_locked_curve, curves)):
            self.report({"INFO"}, _LOCKED_KEYS)
            return False
        return True

    def _say_if_not_kept(self, scene: bpy.types.Scene, target: Target) -> None:
        """A new value of an animated property is gone with the next frame when it could not get a keyframe."""
        layer_name, prop_name, _part = target
        obj = find_object(scene, layer_name)
        if obj is not None and prop_name not in TIMING_COLUMNS and get_property_keyframes(obj, prop_name):
            self._can_change_keys(scene, layer_name, prop_name)

    def _set_interpolation(self, context: bpy.types.Context, mode: str) -> bool:
        """Ease the selected keyframes, or all keyframes of the selected properties."""
        scene = context.scene
        chosen = self._chosen_keyframes(scene)
        rows = frames_by_row(chosen)
        objects = {obj.name_full: obj for obj in scene.objects if not is_locked(obj)}
        if mode == "HOLD" and rows and all(
            key.interpolation == "CONSTANT"
            for (layer, prop), frames in rows.items() if layer in objects
            for key in get_property_keyframes(objects[layer], prop) if key.frame in frames
        ):
            mode = "LINEAR"  # pressed again: no hold anymore
        count = sum(
            set_interpolation(objects[layer], prop, frames, mode)
            for (layer, prop), frames in rows.items() if layer in objects
        )
        if not count:
            self.report({"INFO"}, _why_same(scene, chosen) if chosen else "Select keyframes first")
            return False
        scene.frame_set(scene.frame_current)
        self.report({"INFO"}, f"{_EASINGS[mode]}: {_amount(count, 'keyframe')}")
        self._undo_push(f"AE Timeline: {_EASINGS[mode]}")
        tag_editors()
        return True

    def _layer_action(self, context: bpy.types.Context, action: str) -> bool:
        """Run one of ``_LAYER_ACTIONS`` on the selected layers. False when there was nothing to do."""
        scene = context.scene
        objects = self._selected_layer_objects(scene)
        if action in _NEW_LAYERS:
            self._new_layer(context, _NEW_LAYERS[action])
        elif action == "UNLOCK_ALL":
            locked = [obj for obj in layer_objects(scene) if obj.hide_select and not is_linked(obj)]
            if not locked:
                return False
            for obj in locked:
                obj.hide_select = False
        elif action.startswith(("SELECT_", "ADD_")):
            if not self._select_in_list(context, action, objects):
                return False
        elif action == "PASTE":
            leave_mode(context)
            pasted = paste_layers(scene, get_runtime_state().layer_clipboard, objects)
            remember_layers()  # they are in their place already
            if not pasted:
                self.report({"INFO"}, "The copied layers are gone")
                return False
            show_despite_search(obj.name_full for obj in pasted)
            self._select_layers(context, pasted)
            self.report({"INFO"}, f"Pasted {_amount(len(pasted), 'layer')}")
        elif not objects:
            self.report({"INFO"}, _why_none(context))
            return False
        elif not self._change_layers(context, action, objects):
            return False
        sync_scene_layer_visibility(scene)
        self._undo_push(f"AE Timeline: {_LAYER_ACTIONS[action]}")
        tag_editors()
        return True

    def _new_layer(self, context: bpy.types.Context, operator: str) -> None:
        """A new object, as from Blender's own Add menu: at the 3D cursor, and a camera looks the way the viewport does."""
        leave_mode(context)
        context.view_layer.objects.active = None  # a hidden one can still be posed, and Blender would refuse
        views = [area for area in context.screen.areas if area.type == "VIEW_3D"]
        view = max(views, key=lambda area: area.width * area.height, default=None)
        region = next((r for r in view.regions if r.type == "WINDOW"), None) if view is not None else None
        with bpy.context.temp_override(**({"area": view, "region": region} if region is not None else {})):
            getattr(bpy.ops.object, operator)()
        new = context.view_layer.objects.active
        if new.type == "CAMERA" and context.scene.camera is None:
            context.scene.camera = new
        place_new_layers(context.scene)
        self._select_layers(context, [new])

    def _select_in_list(self, context: bpy.types.Context, action: str, objects: list) -> bool:
        """Select all layers, or the one above or below the selected ``objects``; ``ADD_`` keeps these selected too."""
        listed = _editable_layers(context.scene)
        if not listed:
            return False
        if action == "SELECT_ALL":
            self._select_layers(context, listed)
            return True
        goes_up = action.endswith("ABOVE")
        if objects:  # top first, as in the list
            index = listed.index(objects[0]) - 1 if goes_up else listed.index(objects[-1]) + 1
        else:
            index = len(listed) - 1 if goes_up else 0
        picked = listed[max(0, min(index, len(listed) - 1))]
        others = [obj for obj in objects if obj != picked] if action.startswith("ADD_") else []
        if picked in objects and len(objects) == len(others) + 1:  # it is the first or the last one
            return False
        self._select_layers(context, [picked, *others])
        return True

    def _center_anchor(self, context: bpy.types.Context, objects: list) -> bool:
        """The anchor points go to the middle of what the layers show, which stays where it is."""
        leave_mode(context)
        with shown_for_a_moment(objects):
            context.view_layer.update()
            middles = {obj: middle for obj in objects if (middle := anchor_in_the_middle(obj))}
        going = [
            obj for obj, middle in middles.items()
            if any(abs(obj.ae_timeline.anchor_point[axis] - value) > 1e-5 for axis, value in middle.items())
        ]
        if any([change_property(context, obj, "Anchor Point", middles[obj]) for obj in going]):
            return True
        if going:
            hint = "The anchor point cannot be moved: the object is linked from another file"
        else:
            hint = "The anchor point is in the middle already" if middles else "This layer has no anchor point"
        self.report({"INFO"}, hint)
        return False

    def _change_layers(self, context: bpy.types.Context, action: str, objects: list) -> bool:
        """Do something with these layers. False when nothing changed."""
        scene = context.scene
        state = get_runtime_state()
        names = [obj.name_full for obj in objects]
        if action == "DUPLICATE":
            leave_mode(context)
            copies = duplicate_layers(scene, objects)
            remember_layers()  # they are in their place already
            self._select_layers(context, copies)
        elif action == "SPLIT":
            leave_mode(context)
            for obj in objects:
                ensure_object_ae_range(obj, scene)
            parts = split_layers(scene, objects, int(scene.frame_current))
            remember_layers()
            if not parts:
                self.report({"INFO"}, "Move the playhead inside the selected layer to split it")
                return False
            sync_scene_layer_visibility(scene)
            self._select_layers(context, parts)
        elif action in {"DELETE", "CUT"} and not all(map(can_remove, objects)):
            self.report({"INFO"}, "A selected layer belongs to a collection of another file: only the whole collection can be removed")
            return False
        elif action == "DELETE":
            leave_mode(context)
            self._select_layers(context, [])
            delete_layers(scene, objects)
            context.view_layer.update()  # until then its object list has holes
            for name in names:
                state.forget_rows(name)
        elif action == "CUT":
            leave_mode(context)
            self._select_layers(context, [])
            state.layer_clipboard, state.key_clipboard = cut_layers(scene, objects), None
            context.view_layer.update()
            self.report({"INFO"}, f"Cut {_amount(len(objects), 'layer')}")
        elif action == "CENTER_ANCHOR":
            return self._center_anchor(context, objects)
        elif action in {"FRONT", "FORWARD", "BACKWARD", "BACK"}:
            before = [obj.name_full for obj in sort_by_stack_order(layer_objects(scene))]
            after = arranged(before, set(names), action)
            if after == before:
                return False
            apply_stack_order(scene, after)
        else:
            raise ValueError(action)
        return True


class AE_TIMELINE_OT_canvas_modal(LayerActions, bpy.types.Operator):
    """Handles all input of the AE Timeline editor."""

    bl_idname = "ae_timeline.canvas_modal"
    bl_label = "AE Timeline Canvas"
    bl_options = {"INTERNAL"}

    _timer = None
    _timer_seconds = _REST_CHECK
    _scrolled_at = 0.0
    _pointer_x = 0  # while a number is dragged
    _selected_before = None  # what was selected when the left button went down, see _selection_snapshot
    _last_press = None  # (time, place) of the last left click, to recognize a double click
    _last_error = ""

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event):
        if not is_editor(context.area):
            return {"CANCELLED"}

        state = get_runtime_state()
        if state.is_running and state.host_area == context.area.as_pointer():
            return {"CANCELLED"}

        # A run in another area stops by itself when it sees the new run_id
        state.host_area = context.area.as_pointer()
        state.is_running = True
        state.run_id += 1
        self._run_id = state.run_id
        state.reset_interactions()
        context.scene.ae_timeline.is_active = True
        state.window_id = context.window.as_pointer()
        follow_blender(context)  # selected while it was closed
        place_new_layers(context.scene)  # added while it was closed
        save_selection(context)
        sync_scene_layer_visibility(context.scene)
        context.window_manager.modal_handler_add(self)
        self._set_timer(context, _REST_CHECK)
        self._started = self._last_input = time.monotonic()
        state.is_resting = False
        state.frame_span = None
        scale.refresh()
        settings = context.scene.ae_timeline
        self._keep_in_view(context, layout_for(context.region, settings), settings)
        tag_editors()
        return {"RUNNING_MODAL"}

    def modal(self, context: bpy.types.Context, event: bpy.types.Event):
        try:
            result = self._rest(context) if self._can_rest(context, event) else self._next_event(context, event)
        except Exception as error:  # left alone, it would end this operator and the timeline would be stuck
            self._show_error(error)
            result = {"RUNNING_MODAL"}
        if not result.isdisjoint({"FINISHED", "CANCELLED"}):
            self._stop_timer(context)
        return result

    def _show_error(self, error: Exception) -> None:
        get_runtime_state().reset_interactions()
        text = f"{type(error).__name__}: {error}"
        if text != self._last_error:  # not again with every mouse move
            self._last_error = text
            traceback.print_exc()
            self.report({"ERROR"}, f"AE Timeline: {text}")
            try:
                bpy.ops.ed.undo_push(message="AE Timeline: Error")  # it can have stopped half way, see refresh_opacity
            except RuntimeError:
                pass

    def _set_timer(self, context: bpy.types.Context, seconds: float) -> None:
        self._stop_timer(context)
        self._timer = context.window_manager.event_timer_add(seconds, window=context.window)
        self._timer_seconds = seconds
        _TIMERS.append(self._timer)

    def _stop_timer(self, context: bpy.types.Context) -> None:
        if self._timer in _TIMERS:
            _TIMERS.remove(self._timer)
            context.window_manager.event_timer_remove(self._timer)
        self._timer = None

    def _can_rest(self, context: bpy.types.Context, event: bpy.types.Event) -> bool:
        """A good moment to let Blender auto-save: there is something to save, and nobody is using the timeline."""
        now = time.monotonic()
        if not event.type.startswith("TIMER"):
            self._last_input = now
            return False
        state = get_runtime_state()
        if now - self._started < _REST_EVERY or self._run_id != state.run_id or context.region is None:
            return False
        if not (context.preferences.filepaths.use_auto_save_temporary_files and bpy.data.is_dirty):
            return False
        is_busy = (
            self._active_drag_cursor(state) is not None or state.editing_value is not None or state.is_editing_search
            or state.menu_layer is not None or bpy.app.is_job_running("RENDER")
        )
        x, y, region = event.mouse_region_x, event.mouse_region_y, context.region
        is_inside = 0 <= x < region.width and 0 <= y < region.height
        return not is_busy and (not is_inside or now - self._last_input > _IDLE)

    def _rest(self, context: bpy.types.Context) -> set[str]:
        self._set_cursor(context, "")
        state = get_runtime_state()
        state.is_running = False
        state.is_resting = True
        bpy.app.timers.register(_wake_up, first_interval=_REST_LENGTH)
        return {"FINISHED", "PASS_THROUGH"}

    def _second_press(self, context: bpy.types.Context, event: bpy.types.Event) -> bool:
        """True for the second press of a double click, which Blender passes on as an ordinary one."""
        if event.type != "LEFTMOUSE" or event.value != "PRESS":
            return False
        now, place, before = time.monotonic(), (event.mouse_x, event.mouse_y), self._last_press
        quick = context.preferences.inputs.mouse_double_click_time / 1000.0
        is_double = before is not None and now - before[0] <= quick and math.dist(place, before[1]) <= 4.0 * scale.factor
        self._last_press = None if is_double else (now, place)
        return is_double

    def _next_event(self, context: bpy.types.Context, event: bpy.types.Event) -> set[str]:
        """Handle the event; a click that changed the selection gets its own undo step, like in Blender.

        Without it, undoing the next edit would also bring back the selection from before the click.
        """
        state = get_runtime_state()
        if getattr(context, "view_layer", None) is None or self._run_id != state.run_id:
            return self._handle_event(context, event)
        if event.value == "PRESS" and context.scene.ae_timeline.is_active:
            # Before F12 renders, everything has to follow
            if refresh_opacity(context.scene, frozenset() if event.type == "F12" else state.left_unfaded):
                self._undo_push("AE Timeline: Opacity of New Materials")
        if follow_blender(context):
            tag_editors()
        is_click = event.type == "LEFTMOUSE"
        if is_click and event.value == "PRESS":
            self._selected_before = _selection_snapshot(context)
        self._pushed_undo = self._opened_popup = False
        result = self._handle_event(context, event)
        if result == {"PASS_THROUGH"} and event.value == "PRESS" and event.type not in _MODIFIER_KEY_TYPES:
            self._opened_popup = True  # a key for Blender: it can open something, e.g. the search, or undo a step
        if self._opened_popup or ("RUNNING_MODAL" in result and event.type not in _CURSOR_EVENT_TYPES):
            self._hover_again(context, event)
        pass_on_bones(context)
        if is_click and self._selected_before is not None:
            selected = _selection_snapshot(context)
            if not self._pushed_undo and "RUNNING_MODAL" in result and selected != self._selected_before:
                self._undo_push("AE Timeline: Select")
            self._selected_before = selected  # letting go of the button can change it once more, e.g. after drawing a box
        remember_selection(context)
        return result

    def _handle_event(self, context: bpy.types.Context, event: bpy.types.Event):
        scene = getattr(context, "scene", None)
        state = get_runtime_state()
        is_double_click = self._second_press(context, event)

        if self._run_id != state.run_id:  # replaced by a newer run
            return {"FINISHED", "PASS_THROUGH"}

        if not is_editor(context.area):
            # Another workspace is shown, or the area became a different editor
            if editor_exists():
                return self._restart(context)
            self._set_cursor(context, "")
            for other in bpy.data.scenes:
                if other.ae_timeline.is_active:
                    _close(other)
            self._cleanup(context)
            return {"FINISHED", "PASS_THROUGH"}
        if scene is not None:
            _keep_active(scene)

        if scene is None or not hasattr(scene, "ae_timeline") or not scene.ae_timeline.is_active:
            self._cleanup(context)
            return {"FINISHED"}

        region = context.region
        if region is None or context.area is None:
            return self._restart(context)

        if self._timer_seconds < _REST_CHECK and not state.is_scrubbing:
            self._set_timer(context, _REST_CHECK)

        settings = scene.ae_timeline
        factor = scale.refresh()
        layout = layout_for(region, settings)
        mx = event.mouse_region_x / factor
        my = event.mouse_region_y / factor

        # Typing a property value (click on a blue number): swallow the keyboard
        if state.editing_value is not None:
            if event.type == "LEFTMOUSE" and event.value == "PRESS":
                self._commit_value_edit(context)  # then handle the click normally
            elif event.type not in _MOUSE_EVENT_TYPES and not event.type.startswith("TIMER"):
                if event.value == "PRESS":
                    if event.type == "ESC":
                        state.editing_value = None
                        state.edit_text = ""
                    elif event.type in {"RET", "NUMPAD_ENTER", "TAB"}:
                        self._commit_value_edit(context)
                    else:
                        self._number_key(event)
                    tag_editors()
                return {"RUNNING_MODAL"}

        # Typing in the search box: the list is filtered with every key
        if state.is_editing_search:
            if event.type == "LEFTMOUSE" and event.value == "PRESS":
                state.is_editing_search = False  # then handle the click normally
                tag_editors()
            elif event.type not in _MOUSE_EVENT_TYPES and not event.type.startswith("TIMER"):
                if event.value == "PRESS":
                    self._search_key(event, settings)
                    tag_editors()
                return {"RUNNING_MODAL"}

        # The open parent dropdown takes all input until it is closed
        if state.menu_layer is not None and not event.type.startswith("TIMER"):
            return self._menu_event(context, event, mx, my)

        # The cursor follows the active drag (and returns to normal when it ends) instead of
        # keeping whatever hover cursor was set before the drag started.
        if event.type in _CURSOR_EVENT_TYPES:
            active = self._active_drag_cursor(state)
            if active is not None:
                self._set_cursor(context, active)

        if event.type == "MOUSEMOVE" and self._active_drag_cursor(state) is None:
            self._show_picked_bones(context, layout, settings)
            self._keep_in_view(context, layout, settings)  # e.g. after another start frame was set

        # Handle active drag states first. A drag ends when its button is released. Blender does not get to know that
        # while another program is in front: a drag also ends when one comes to the front, and with the next click
        dropped = event.type in {"LEFTMOUSE", "WINDOW_DEACTIVATE"}
        cancelled = event.type == "WINDOW_DEACTIVATE" or (event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS")
        if state.is_scrubbing:
            if event.type == "MOUSEMOVE":
                self._scrub(context, layout, settings, mx, event.shift)
                return {"RUNNING_MODAL"}
            if event.type == "TIMER":
                if not layout.ruler.x <= mx <= layout.ruler.right:
                    self._scrub(context, layout, settings, mx, event.shift)
                return {"PASS_THROUGH"}
            if dropped:
                state.is_scrubbing = False
                return {"RUNNING_MODAL"}

        if state.is_dragging_keyframes:
            if event.type == "MOUSEMOVE":
                delta_frames = self._drag_frames(
                    (mx - state.drag_start_x) / max(0.001, settings.pixels_per_frame), settings, event.shift
                )
                if delta_frames != state.drag_kf_last_delta and state.drag_curves:
                    mapping = apply_drag(scene, state.drag_curves, delta_frames)
                    state.selected_keyframes = remap_selection(state.drag_selection, mapping)
                    state.drag_kf_last_delta = delta_frames
                    scene.frame_set(scene.frame_current)
                    tag_editors()
                return {"RUNNING_MODAL"}
            if dropped:
                state.is_dragging_keyframes = False
                if state.drag_kf_last_delta != 0:
                    self._undo_push("AE Timeline: Move Keyframes")
                elif state.shift_clicked_key is not None and abs(mx - state.drag_start_x) < 4.0:
                    state.selected_keyframes.discard(state.shift_clicked_key)
                    tag_editors()
                state.clear_key_drag()
                return {"RUNNING_MODAL"}

        if state.is_dragging_value:
            if event.type == "MOUSEMOVE":
                step = self._pointer_step(context, event)
                state.value_travel += step
                state.value_change += step * (10.0 if event.shift else 0.1 if event.ctrl else 1.0)
                if abs(state.value_travel) >= 3.0:
                    state.value_moved = True
                if state.value_moved:
                    self._drag_number(context, layout, settings)
                    tag_editors()
                return {"RUNNING_MODAL"}
            if dropped:
                target, state.value_target = state.value_target, None
                state.is_dragging_value = False
                if state.value_moved and target != TIME_NUMBER:
                    self._undo_push("AE Timeline: Edit Value")
                    self._say_if_not_kept(scene, target)
                elif not state.value_moved and not cancelled:
                    self._open_number(scene, target)
                tag_editors()
                return {"RUNNING_MODAL"}

        if state.graph_drag:
            if event.type == "MOUSEMOVE":
                self._graph_drag_move(context, layout, settings, mx, my, shift=event.shift)
                tag_editors()
                return {"RUNNING_MODAL"}
            if dropped:
                self._graph_drag_finish(context)
                tag_editors()
                return {"RUNNING_MODAL"}

        if state.is_box_selecting:
            if event.type == "MOUSEMOVE":
                state.box_end_x = mx
                state.box_end_y = my
                if abs(mx - state.box_start_x) >= 4.0 or abs(my - state.box_start_y) >= 4.0:
                    self._apply_box_selection(context, layout, settings, additive=event.shift)
                redraw_editors()
                return {"RUNNING_MODAL"}
            if dropped:
                state.box_end_x = mx
                state.box_end_y = my
                if abs(mx - state.box_start_x) < 4.0 and abs(my - state.box_start_y) < 4.0:
                    if not event.shift:
                        if settings.show_graph_editor and state.box_zone == "TRACK_BODY":
                            # Graph editor: only drop the keyframe selection, keep the shown properties
                            self._clear_graph_keyframe_selection()
                        else:
                            self._deselect_all(context)
                else:
                    self._apply_box_selection(context, layout, settings, additive=event.shift)
                state.is_box_selecting = False
                state.box_zone = ""
                tag_editors()
                return {"RUNNING_MODAL"}

        if state.layer_drag_anchor is not None:
            if event.type == "MOUSEMOVE":
                if abs(my - state.drag_start_y) >= 4.0:
                    state.layer_drag_moved = True
                    self._set_cursor(context, "HAND")
                state.layer_drag_y = my
                tag_editors()
                return {"RUNNING_MODAL"}
            if cancelled:
                state.clear_layer_drag()
                self._set_cursor(context, "")
                tag_editors()
                return {"RUNNING_MODAL"}
            if dropped:
                self._finish_layer_drag(context, layout, settings, my)
                tag_editors()
                return {"RUNNING_MODAL"}

        if state.whip_source is not None:
            if event.type == "MOUSEMOVE":
                self._move_pick_whip(context, layout, settings, mx, my)
                tag_editors()
                return {"RUNNING_MODAL"}
            if dropped or cancelled:
                self._move_pick_whip(context, layout, settings, mx, my)
                if not cancelled and state.whip_target and _change_parent(context, state.whip_source, state.whip_target):
                    self._undo_push("AE Timeline: Parent Layers")
                state.clear_pick_whip()
                tag_editors()
                return {"RUNNING_MODAL"}

        if state.drag_bar_layer is not None:
            if event.type == "MOUSEMOVE":
                delta_frames = self._drag_frames(
                    (mx - state.drag_start_x) / max(0.001, settings.pixels_per_frame), settings, event.shift
                )
                if state.drag_bar_mode == "MOVE":
                    # Every selected layer travels together, keyframes included
                    step = delta_frames - state.drag_bar_last_delta
                    moved = move_layer_bars(scene, state.drag_bar_targets, delta_frames, step)
                    for target in find_objects(scene, state.drag_bar_targets):
                        if target is not None:
                            mark_trimmed_ends(target.ae_timeline, scene)
                    if step != 0:
                        state.selected_keyframes = moved_selection(scene, state.selected_keyframes, moved, step)
                        state.drag_bar_last_delta = delta_frames
                        scene.frame_set(scene.frame_current)  # its handler also updates the visibility
                else:
                    obj = find_object(scene, state.drag_bar_layer)
                    if obj is not None:
                        ae = obj.ae_timeline
                        if state.drag_bar_mode == "TRIM_IN":
                            ae.frame_in = min(state.drag_initial_frame_out, state.drag_initial_frame_in + delta_frames)
                        elif state.drag_bar_mode == "TRIM_OUT":
                            ae.frame_out = max(state.drag_initial_frame_in, state.drag_initial_frame_out + delta_frames)
                        mark_trimmed_ends(ae, scene)
                    sync_scene_layer_visibility(scene)
                tag_editors()
                return {"RUNNING_MODAL"}
            if dropped:
                obj = find_object(scene, state.drag_bar_layer)
                if state.drag_bar_last_delta != 0:
                    self._undo_push("AE Timeline: Move Layer")
                elif obj is not None and (obj.ae_timeline.frame_in, obj.ae_timeline.frame_out) != (
                    state.drag_initial_frame_in, state.drag_initial_frame_out
                ):
                    self._undo_push("AE Timeline: Trim Layer")
                elif state.drag_bar_select_on_click and obj is not None and abs(mx - state.drag_start_x) < 4.0:
                    self._select_layer_object(context, obj)
                    tag_editors()
                state.drag_bar_layer = None
                state.drag_bar_mode = None
                state.drag_bar_last_delta = 0
                state.drag_bar_targets = {}
                return {"RUNNING_MODAL"}

        if state.drag_marker is not None:
            layer_name, index, start = state.drag_marker
            obj = find_object(scene, layer_name)
            if obj is None or index >= len(obj.ae_timeline.markers):
                state.drag_marker = None
            elif event.type == "MOUSEMOVE":
                delta = self._drag_frames(
                    (mx - state.drag_start_x) / max(0.001, settings.pixels_per_frame), settings, event.shift
                )
                obj.ae_timeline.markers[index].frame = max(0, start + delta)
                tag_editors()
                return {"RUNNING_MODAL"}
            elif dropped:
                state.drag_marker = None
                if obj.ae_timeline.markers[index].frame != start:
                    self._undo_push("AE Timeline: Move Marker")
                return {"RUNNING_MODAL"}

        if state.is_panning:
            if event.type == "MOUSEMOVE":
                dx = mx - state.drag_start_x
                dy = my - state.drag_start_y
                settings.scroll_x = state.drag_initial_scroll_x - dx
                settings.scroll_y = max(0.0, state.drag_initial_scroll_y + dy)
                self._keep_in_view(context, layout, settings)
                redraw_editors()
                return {"RUNNING_MODAL"}
            if event.type in {"MIDDLEMOUSE", "WINDOW_DEACTIVATE"}:
                state.is_panning = False
                return {"RUNNING_MODAL"}

        if state.resize_column is not None:
            if event.type == "MOUSEMOVE":
                set_column_width(settings, state.resize_column, state.drag_initial_col_w + mx - state.drag_start_x)
                tag_editors()
                return {"RUNNING_MODAL"}
            if dropped:
                state.resize_column = None
                tag_editors()
                return {"RUNNING_MODAL"}

        if state.move_column is not None:
            if event.type == "MOUSEMOVE":
                if state.move_column_x is not None or abs(mx - state.drag_start_x) >= 4.0:
                    state.move_column_x = mx
                    self._set_cursor(context, "HAND")
                    tag_editors()
                return {"RUNNING_MODAL"}
            if dropped or cancelled:
                if not cancelled and state.move_column_x is not None:
                    self._drop_column(settings, layout, state.move_column, mx)
                state.move_column = state.move_column_x = None
                self._set_cursor(context, "")
                tag_editors()
                return {"RUNNING_MODAL"}

        if state.drag_col:
            if event.type == "MOUSEMOVE":
                width = clamp(
                    state.drag_initial_col_w + (mx - state.drag_start_x),
                    AETheme.COL_SWITCH_WIDTH if state.drag_col == 1 else AETheme.COL_NUM_WIDTH,
                    AETheme.COL_MAX_WIDTH,
                )
                if state.drag_col == 1:
                    settings.col_switch_w = width
                else:
                    settings.col_num_w = width
                tag_editors()
                return {"RUNNING_MODAL"}
            if dropped:
                state.drag_col = 0
                return {"RUNNING_MODAL"}

        if state.work_area_drag:
            if event.type == "MOUSEMOVE":
                delta = int(round((mx - state.drag_start_x) / max(0.001, settings.pixels_per_frame)))
                self._set_work_area(scene, *drag_work_area(
                    state.work_area_drag, state.work_area_initial, delta, scene.frame_start, scene.frame_end
                ))
                tag_editors()
                return {"RUNNING_MODAL"}
            if dropped:
                state.work_area_drag = ""
                if work_area_range(scene) != state.work_area_initial:
                    self._undo_push("AE Timeline: Set Work Area")
                return {"RUNNING_MODAL"}

        if state.is_dragging_zoom:
            if event.type == "MOUSEMOVE":
                self._zoom_from_slider(context, layout, settings, mx)
                return {"RUNNING_MODAL"}
            if dropped:
                state.is_dragging_zoom = False
                return {"RUNNING_MODAL"}

        if state.scroll_drag:
            if event.type == "MOUSEMOVE":
                self._drag_scroll_bar(layout, settings, mx, my)
                return {"RUNNING_MODAL"}
            if dropped:
                state.scroll_drag = ""
                tag_editors()
                return {"RUNNING_MODAL"}

        if state.is_dragging_splitter:
            if event.type == "MOUSEMOVE":
                ratio = state.drag_initial_split_ratio + (mx - state.drag_start_x) / max(1.0, layout.panel.w)
                settings.split_ratio = clamp(ratio, 0.22, 0.65)
                redraw_editors()
                return {"RUNNING_MODAL"}
            if dropped:
                state.is_dragging_splitter = False
                state.splitter_grip = ""
                return {"RUNNING_MODAL"}

        if (
            self._active_drag_cursor(state) is not None
            and event.type not in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"} and not event.type.startswith("TIMER")
        ):
            return {"RUNNING_MODAL"}  # no menus, clicks and shortcuts in the middle of a drag; the wheel still scrolls

        zone = self._zone_at(context, layout, settings, mx, my, event.type in _MOUSE_EVENT_TYPES)
        if zone == "OUTSIDE" and event.type in {"F3", "F9"} and _over_area(context.area, event):
            zone = "PANEL"  # on the header, where with Shift Blender would change the timeline into another editor
        if zone == "OUTSIDE" or event.type == "WINDOW_DEACTIVATE":  # or another program came to the front
            self._hover(context, layout, settings, "OUTSIDE", mx, my, event.ctrl)
            return {"PASS_THROUGH"}

        if event.type == "MOUSEMOVE" or event.type in _CTRL_KEY_TYPES:
            self._hover(context, layout, settings, zone, mx, my, event.ctrl)
            if _over_side_arrow(mx, my, layout):
                context.window.cursor_set("DEFAULT")  # Blender would show its resize arrows here
                return {"RUNNING_MODAL"}
            # Blender has to see the pointer enter, else the arrows of the border it crossed stay
            return {"PASS_THROUGH"}

        if event.value == "PRESS":
            self._drop_unavailable_selection(scene)

        if event.value == "PRESS" and self._shortcut(context, layout, settings, event):
            return {"RUNNING_MODAL"}

        # AE Keyboard Shortcuts while cursor is inside the AE Timeline panel
        if event.value == "PRESS" and not event.ctrl and not event.alt:
            if event.type in _AE_PROP_SHORTCUTS:
                self._apply_property_shortcut(_AE_PROP_SHORTCUTS[event.type], additive=event.shift)
                tag_editors()
                return {"RUNNING_MODAL"}

            if event.type in {"I", "O"} and not event.shift:
                self._go_to_layer_end(context, layout, settings, "IN" if event.type == "I" else "OUT")
                return {"RUNNING_MODAL"}

            if event.type in {"J", "K"} and not event.shift:
                self._go_to_neighbour_key(context, layout, settings, -1 if event.type == "J" else 1)
                return {"RUNNING_MODAL"}

            if event.type == "U":
                self._reveal_animated_properties(context)
                tag_editors()
                return {"RUNNING_MODAL"}

            if event.type in {"DEL", "BACK_SPACE"} and (state.selected_keyframes or state.selected_props):
                self._delete_keyframes(context)
                tag_editors()
                return {"RUNNING_MODAL"}

        # Work area: drag its ends or, when it is shorter than the scene, the whole bar
        if event.type == "LEFTMOUSE" and zone == "WORK_AREA":
            mode = self._work_area_hit(scene, layout, settings, mx)
            if mode is not None and is_double_click:
                if scene.use_preview_range:
                    scene.use_preview_range = False
                    self._undo_push("AE Timeline: Reset Work Area")
                    tag_editors()
                return {"RUNNING_MODAL"}
            if mode is not None and event.value == "PRESS" and (mode != "MOVE" or scene.use_preview_range):
                state.work_area_drag = mode
                state.work_area_initial = work_area_range(scene)
                state.drag_start_x = mx
                return {"RUNNING_MODAL"}

        # During playback a click anywhere on the time side pauses and moves the CTI there
        if (
            event.type == "LEFTMOUSE"
            and event.value == "PRESS"
            and zone in {"RULER", "WORK_AREA", "TRACK_BODY"}
            and context.screen.is_animation_playing
        ):
            bpy.ops.screen.animation_cancel(restore_frame=False)
            self._begin_scrub(context, layout, settings, mx)
            return {"RUNNING_MODAL"}

        # Graph editor: Ctrl + Left Click on a graph line adds a keyframe there
        if (
            event.type == "LEFTMOUSE"
            and event.value == "PRESS"
            and event.ctrl
            and zone == "TRACK_BODY"
            and settings.show_graph_editor
        ):
            g = self._graph_context(context, layout, settings)
            hit = self._curve_under_pointer(context, g, layout, settings, mx, my)
            if hit is not None:
                channel, frame = hit
                frame = max(0, frame)
                if not self._can_change_keys(scene, channel.layer, channel.prop):
                    return {"RUNNING_MODAL"}
                insert_key_on_curve(scene, channel.layer, channel.prop, frame)
                state.selected_props.add((channel.layer, channel.prop))
                state.selected_keyframes = {(channel.layer, channel.prop, frame)}
                self._undo_push("AE Timeline: Add Keyframe")
                tag_editors()
            return {"RUNNING_MODAL"}

        # Layer markers: double click or right click
        if zone == "TRACK_BODY" and (is_double_click or (event.type == "RIGHTMOUSE" and event.value == "PRESS")):
            marker = self._marker_at(context, layout, settings, mx, my)
            if marker is not None:
                if event.type == "RIGHTMOUSE":
                    self._open_marker_menu(context, *marker)
                else:
                    layer_name, index = marker
                    self._popup(bpy.ops.ae_timeline.edit_marker, "INVOKE_DEFAULT", layer_name=layer_name, index=index)
                return {"RUNNING_MODAL"}

        # Right click on the column headers: show or hide columns
        if event.type == "RIGHTMOUSE" and event.value == "PRESS" and (zone in _HEADER_ZONES or zone.startswith(COLUMN_EDGE)):
            state.header_column = column_at(mx, layout)
            self._popup(bpy.ops.wm.call_menu, name=AE_TIMELINE_MT_header.bl_idname)
            return {"RUNNING_MODAL"}

        # Right click on a layer or its bar: layer menu; on a Position row: "Separate Dimensions"
        if event.type == "RIGHTMOUSE" and event.value == "PRESS":
            if zone == "GRAPH_TYPE" or (zone == "TRACK_BODY" and settings.show_graph_editor):
                self._popup(bpy.ops.wm.call_menu, name=AE_TIMELINE_MT_graph.bl_idname)
                return {"RUNNING_MODAL"}
            menu_layer, menu_prop = self._row_at(context, layout, settings, zone, mx, my)
            menu_obj = menu_layer.obj if menu_layer is not None else None
            clicked_key = None
            if menu_prop is not None and zone == "TRACK_BODY" and not menu_layer.locked:
                clicked_key = self._key_at(menu_obj, menu_prop, layout, settings, mx)
            if clicked_key is not None:
                if clicked_key not in state.selected_keyframes:
                    state.selected_keyframes = {clicked_key}
                    state.clear_prop_selection()
                    self._undo_push("AE Timeline: Select")
                    tag_editors()
                self._popup(bpy.ops.wm.call_menu, name=AE_TIMELINE_MT_keyframe.bl_idname)
            elif menu_obj is not None and menu_prop is None:
                self._open_layer_menu(context, menu_obj)
            elif menu_obj is not None and not menu_layer.locked and menu_prop in {"Position", *SEPARATED_POSITION}:
                self._open_position_menu(context, menu_obj.name_full)
            return {"RUNNING_MODAL"}  # never the menu of the node editor behind the timeline

        # AE Navigation: Alt + Scroll -> Zoom In/Out; Shift + Scroll -> Horizontal Scroll; Plain Scroll -> Vertical Scroll;
        # Ctrl + Scroll (graph editor, auto-height off) -> vertical value zoom
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            direction = 1.0 if event.type == "WHEELUPMOUSE" else -1.0

            if event.alt:
                factor = 1.15 if direction > 0 else (1.0 / 1.15)
                old_ppf = settings.pixels_per_frame
                self._set_zoom(context, layout, settings, old_ppf * factor, max(layout.track_body.x, mx))
                redraw_editors()
                return {"RUNNING_MODAL"}

            if event.ctrl and settings.show_graph_editor and zone == "TRACK_BODY":
                # Graph editor: Ctrl + Scroll zooms the value axis, only with auto-height off
                if not state.graph_auto_height:
                    g = self._graph_context(context, layout, settings)
                    if g.channels:
                        factor = 1.15 if direction > 0 else (1.0 / 1.15)
                        anchor_t = clamp((my - g.plot_y) / max(1.0, g.plot_h), 0.0, 1.0)
                        state.graph_manual_view = zoom_manual_view(
                            g.view, factor, anchor_t, compute_graph_view(g.channels)
                        )
                        tag_editors()
                return {"RUNNING_MODAL"}

            if event.shift or zone == "SCROLL_X":
                settings.scroll_x -= direction * 48.0
                self._keep_in_view(context, layout, settings)
                redraw_editors()
                return {"RUNNING_MODAL"}

            # The graph editor has its own vertical navigation; never scroll the sidebar from it
            if settings.show_graph_editor and zone == "TRACK_BODY":
                if not state.graph_auto_height:
                    g = self._graph_context(context, layout, settings)
                    if g.channels:
                        delta = direction * 22.0 / max(1.0, g.plot_h)
                        state.graph_manual_view = pan_manual_view(g.view, delta)
                        tag_editors()
                return {"RUNNING_MODAL"}

            settings.scroll_y = max(0.0, settings.scroll_y - direction * 22.0)
            self._keep_in_view(context, layout, settings)
            redraw_editors()
            return {"RUNNING_MODAL"}

        # Middle mouse pan
        if event.type == "MIDDLEMOUSE" and event.value == "PRESS":
            state.is_panning = True
            state.drag_start_x = mx
            state.drag_start_y = my
            state.drag_initial_scroll_x = settings.scroll_x
            state.drag_initial_scroll_y = settings.scroll_y
            return {"RUNNING_MODAL"}

        # Left mouse interactions
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            if zone in {"SPLITTER", "COLUMN_DIVIDER"}:
                state.is_dragging_splitter = True
                state.splitter_grip = zone
                state.drag_start_x = mx
                state.drag_initial_split_ratio = settings.split_ratio
                return {"RUNNING_MODAL"}

            if zone in {"COL_DIVIDER_1", "COL_DIVIDER_2"}:
                state.drag_col = 1 if zone == "COL_DIVIDER_1" else 2
                state.drag_start_x = mx
                state.drag_initial_col_w = settings.col_switch_w if state.drag_col == 1 else settings.col_num_w
                return {"RUNNING_MODAL"}

            if zone.startswith(COLUMN_EDGE):
                state.resize_column = zone.removeprefix(COLUMN_EDGE)
                state.drag_start_x = mx
                state.drag_initial_col_w = column_widths(settings)[state.resize_column]
                return {"RUNNING_MODAL"}

            if zone == "LAYER_HEADER":
                state.move_column = column_at(mx, layout)
                state.move_column_x = None
                state.drag_start_x = mx
                return {"RUNNING_MODAL"}

            if zone == "GRAPH_TOGGLE":
                settings.show_graph_editor = not settings.show_graph_editor
                tag_editors()
                return {"RUNNING_MODAL"}

            if zone == "HIDE_SHY":
                settings.hide_shy = not settings.hide_shy
                settings.scroll_y = 0.0
                self._drop_unavailable_selection(scene)
                tag_editors()
                return {"RUNNING_MODAL"}

            if zone in {"SEARCH", "SEARCH_CLEAR"}:
                if zone == "SEARCH_CLEAR":
                    self._set_search("", settings)
                else:
                    state.is_editing_search = True
                tag_editors()
                return {"RUNNING_MODAL"}

            if zone == "TIMECODE":
                if context.screen.is_animation_playing:
                    bpy.ops.screen.animation_cancel(restore_frame=False)
                state.playhead_range = self._playhead_range(scene)
                self._press_number(event, TIME_NUMBER, scene.frame_current)
                return {"RUNNING_MODAL"}

            if zone == "ZOOM_SLIDER":
                state.is_dragging_zoom = True
                self._zoom_from_slider(context, layout, settings, mx)
                return {"RUNNING_MODAL"}

            if zone in {"ZOOM_OUT", "ZOOM_IN"}:
                factor = ZOOM_STEP if zone == "ZOOM_IN" else 1.0 / ZOOM_STEP
                self._zoom_at_playhead(context, layout, settings, settings.pixels_per_frame * factor)
                return {"RUNNING_MODAL"}

            if zone in {"SCROLL_X", "SCROLL_Y"}:
                self._press_scroll_bar(layout, settings, zone, mx, my)
                return {"RUNNING_MODAL"}

            if zone == "GRAPH_AUTO" and settings.show_graph_editor:
                self._toggle_graph_auto_height(context, layout, settings)
                tag_editors()
                return {"RUNNING_MODAL"}

            if zone == "GRAPH_TYPE" and settings.show_graph_editor:
                settings.graph_speed = not settings.graph_speed
                return {"RUNNING_MODAL"}

            if zone in {"RULER", "WORK_AREA"}:
                self._begin_scrub(context, layout, settings, mx)
                return {"RUNNING_MODAL"}

            if zone == "LAYER_BODY":
                self._handle_layer_click(context, layout, settings, mx, my, event)
                follow_hidden_objects(scene)
                tag_editors()
                return {"RUNNING_MODAL"}

            if zone == "TRACK_BODY":
                if settings.show_graph_editor:
                    self._handle_graph_click(context, layout, mx, my, settings, event)
                else:
                    self._handle_track_click(context, layout, mx, my, settings, event)
                tag_editors()
                return {"RUNNING_MODAL"}

            return {"RUNNING_MODAL"}

        return {"PASS_THROUGH"}

    # ------------------------------------------------- layer shortcuts

    def _shortcut(self, context: bpy.types.Context, layout, settings, event) -> bool:
        """After Effects shortcuts with their exact modifier keys. True when the key did something here."""
        state = get_runtime_state()
        scene = context.scene
        ctrl, shift, alt = bool(event.ctrl or event.oskey), bool(event.shift), bool(event.alt)
        key = (event.type, ctrl, shift, alt)

        action = _LAYER_SHORTCUTS.get(key)
        if action == "DELETE" and (state.selected_keyframes or state.selected_props):
            action = None  # keyframes first, see below: a click on a property selects its layer too
        if action is not None:
            if self._layer_action(context, action):
                self._show_selected(context, layout, settings, action)
        elif key in {("C", True, False, False), ("X", True, False, False)}:
            return self._copy(context, cut=event.type == "X")
        elif key == ("V", True, False, False):
            return self._paste(context, layout, settings)
        elif key in _LAYER_EDGE_SHORTCUTS:
            self._move_layer_ends(context, *_LAYER_EDGE_SHORTCUTS[key])
        elif key in _SWITCH_SHORTCUTS:
            objects = self._selected_layer_objects(scene)
            if objects:
                self._switch_layers(context, objects[0], objects, _SWITCH_SHORTCUTS[key])
                tag_editors()
        elif key in _MARKER_SHORTCUTS:
            targets = self._add_markers(context)
            if targets and _MARKER_SHORTCUTS[key]:
                index = [marker.frame for marker in targets[0].ae_timeline.markers].index(int(scene.frame_current))
                self._popup(bpy.ops.ae_timeline.edit_marker, "INVOKE_DEFAULT", layer_name=targets[0].name_full, index=index)
        elif key == ("ACCENT_GRAVE", True, False, False):
            headings = {obj.name_full: {group.title for group in layer_groups(obj)} for obj in self._selected_layer_objects(scene)}
            state.toggle_layers(headings)
            tag_editors()
        elif key == ("K", True, True, False):
            self._popup(bpy.ops.ae_timeline.keyframe_velocity, "INVOKE_DEFAULT")
        elif key in _EASING_SHORTCUTS:
            self._set_interpolation(context, _EASING_SHORTCUTS[key])
        elif key in _STEP_SHORTCUTS:
            self._go_to_frame(context, layout, settings, int(scene.frame_current) + _STEP_SHORTCUTS[key])
        elif event.type in {"HOME", "END"} and not (ctrl or alt):
            # Start / end of the scene, with Shift of the work area
            first, last = work_area_range(scene) if shift else (scene.frame_start, scene.frame_end)
            self._go_to_frame(context, layout, settings, first if event.type == "HOME" else last)
        elif event.type in {"LEFT_ARROW", "RIGHT_ARROW"} and ctrl and shift and alt:
            self._go_to_neighbour_end(context, layout, settings, 1 if event.type == "RIGHT_ARROW" else -1)
        elif key in {("RET", False, False, False), ("NUMPAD_ENTER", False, False, False)}:
            objects = self._selected_layer_objects(scene)
            if objects:
                self._popup(bpy.ops.ae_timeline.rename_layer, "INVOKE_DEFAULT", layer_name=objects[0].name_full)
        elif key in {("A", True, True, False), ("F2", False, False, False)}:
            self._deselect_all(context)
            self._undo_push("AE Timeline: Deselect All")
            tag_editors()
        elif key == ("F", True, False, False) and layout.search_box.w > 0.0:
            state.is_editing_search = True
            tag_editors()
        elif key in {("B", False, False, False), ("N", False, False, False), ("B", True, False, True)}:
            self._work_area_shortcut(context, "LAYERS" if ctrl else ("START" if event.type == "B" else "END"))
        elif event.type in {"EQUAL", "MINUS", "NUMPAD_PLUS", "NUMPAD_MINUS"} and not (ctrl or shift or alt):
            factor = ZOOM_STEP if event.type in {"EQUAL", "NUMPAD_PLUS"} else 1.0 / ZOOM_STEP
            self._zoom_at_playhead(context, layout, settings, settings.pixels_per_frame * factor)
        elif key == ("SEMI_COLON", False, False, False):
            self._toggle_full_zoom(context, layout, settings)
        elif key == ("F3", False, True, False):
            settings.show_graph_editor = not settings.show_graph_editor
            tag_editors()
        elif event.type in {"LEFT_ARROW", "RIGHT_ARROW"} and alt and not ctrl and self._chosen_keyframes(scene):
            self._nudge_keyframes(context, (10 if shift else 1) * (1 if event.type == "RIGHT_ARROW" else -1))
        elif event.type in {"PAGE_UP", "PAGE_DOWN"} and alt and not ctrl:
            self._nudge_layers(context, (10 if shift else 1) * (1 if event.type == "PAGE_DOWN" else -1))
        elif alt and shift and not ctrl and event.type in {"P", "S", "R", "T"}:
            self._toggle_keyframe_shortcut(context, _AE_PROP_SHORTCUTS[event.type])
        else:
            return False
        return True

    def _work_area_shortcut(self, context: bpy.types.Context, what: str) -> None:
        """B / N: work area starts / ends at the playhead. Ctrl + Alt + B: it covers the selected layers, or else everything."""
        scene = context.scene
        start, end = work_area_range(scene)
        frame = int(clamp(scene.frame_current, scene.frame_start, scene.frame_end))
        if what == "START":
            start, end = frame, max(frame, end)
        elif what == "END":
            start, end = min(frame, start), frame
        else:
            ranges = [ensure_object_ae_range(obj, scene) for obj in self._selected_layer_objects(scene)]
            start = max(scene.frame_start, min((r[0] for r in ranges), default=scene.frame_start))
            end = min(scene.frame_end, max((r[1] for r in ranges), default=scene.frame_end))
            if start > end:
                return
        self._set_work_area(scene, start, end)
        self._undo_push("AE Timeline: Set Work Area")
        tag_editors()

    def _toggle_full_zoom(self, context: bpy.types.Context, layout, settings) -> None:
        """Semicolon: show the whole scene, or zoom in on the playhead when it is shown already."""
        scene = context.scene
        whole = zoom_limit(layout, (scene.frame_start, scene.frame_end))
        if abs(settings.pixels_per_frame / whole - 1.0) > 0.01:
            settings.pixels_per_frame = whole
            settings.scroll_x = scene.frame_start * whole - START_MARGIN
        else:
            settings.pixels_per_frame = max(24.0, whole)
            settings.scroll_x = scene.frame_current * settings.pixels_per_frame - layout.track_body.w * 0.5
            self._keep_in_view(context, layout, settings)
        redraw_editors()

    def _nudge_keyframes(self, context: bpy.types.Context, frames: int) -> None:
        """Alt + Left / Right: move the selected keyframes by single frames."""
        state = get_runtime_state()
        scene = context.scene
        chosen = self._chosen_keyframes(scene)
        curves = snapshot_curves(scene, chosen, to_change=True)
        if not curves:
            self.report({"INFO"}, _why_same(scene, chosen))
        mapping = apply_drag(scene, curves, frames)
        if any(old != new for old, new in mapping.items()):
            state.selected_keyframes = remap_selection(state.selected_keyframes, mapping)
            scene.frame_set(scene.frame_current)
            self._undo_push("AE Timeline: Move Keyframes")
            tag_editors()

    def _nudge_layers(self, context: bpy.types.Context, frames: int) -> None:
        """Alt + Page Up / Down: move the selected layers by single frames."""
        state = get_runtime_state()
        scene = context.scene
        objects = self._selected_layer_objects(scene)
        if not objects:
            return
        moved = move_layer_bars(scene, {obj.name_full: ensure_object_ae_range(obj, scene) for obj in objects}, frames, frames)
        for obj in objects:
            mark_trimmed_ends(obj.ae_timeline, scene)
        state.selected_keyframes = moved_selection(scene, state.selected_keyframes, moved, frames)
        scene.frame_set(scene.frame_current)
        self._undo_push("AE Timeline: Move Layer")
        tag_editors()

    def _toggle_keyframe_shortcut(self, context: bpy.types.Context, prop_name: str) -> None:
        """Alt + Shift + P / S / R / T: add a keyframe at the playhead, or remove it when all layers have one."""
        scene = context.scene
        frame = int(scene.frame_current)
        rows = [
            (obj, row)
            for obj in self._selected_layer_objects(scene) if (name := shortcut_property(obj, prop_name)) is not None
            for row in expand_property_names((name,), bool(obj.ae_timeline.separate_position))
        ]
        if not rows:
            return
        has_key = {
            (obj.name_full, row): any(key.frame == frame for key in get_property_keyframes(obj, row)) for obj, row in rows
        }
        if all(has_key.values()):
            changed = [delete_property_keyframes(obj, row, {frame}) for obj, row in rows]
        else:
            changed = [insert_property_keyframe(obj, row, frame) for obj, row in rows if not has_key[obj.name_full, row]]
        if not any(changed):
            self.report({"INFO"}, _LOCKED_KEYS)
            return
        scene.frame_set(frame)
        self._undo_push("AE Timeline: Toggle Keyframe")
        tag_editors()

    def _move_layer_ends(self, context: bpy.types.Context, action: str, end: str, where: str) -> None:
        """Move (with keyframes) or trim every selected layer so its in or out point is at the playhead.

        ``where`` can also be "SCENE": the in point goes to the first frame, the out point to the last one.
        """
        state = get_runtime_state()
        scene = context.scene
        if where == "SCENE":
            frame = int(scene.frame_start if end == "IN" else scene.frame_end)
        else:
            frame = int(scene.frame_current)
        changed = False
        for obj in self._selected_layer_objects(scene):
            frame_in, frame_out = ensure_object_ae_range(obj, scene)
            ae = obj.ae_timeline
            delta = frame - (frame_in if end == "IN" else frame_out)
            if delta == 0:
                continue
            if action == "MOVE":
                moved = move_layer_bars(scene, {obj.name_full: (frame_in, frame_out)}, delta, delta)
                state.selected_keyframes = moved_selection(scene, state.selected_keyframes, moved, delta)
            elif end == "IN" and frame <= frame_out:
                ae.frame_in = frame
            elif end == "OUT" and frame >= frame_in:
                ae.frame_out = frame
            else:
                continue  # the playhead is past the other end
            mark_trimmed_ends(ae, scene)
            changed = True
        if changed:
            scene.frame_set(scene.frame_current)
            sync_scene_layer_visibility(scene)
            self._undo_push("AE Timeline: Move Layer" if action == "MOVE" else "AE Timeline: Trim Layer")
            tag_editors()

    def _show_selected(self, context: bpy.types.Context, layout, settings, action: str) -> None:
        """Scroll just as far as it takes to bring the layer into sight that was selected or moved."""
        selected = self._selected_layer_objects(context.scene)
        if action not in _LAYER_TO_SHOW or not selected:  # a pasted one can be shy
            return
        top, room = 0.0, layout.layer_body.h
        layers = listed_layers(context)
        for layer, height in zip(layers, layer_block_heights(layers)):
            if layer.obj == selected[_LAYER_TO_SHOW[action]]:
                scroll = max(0.0, clamp(settings.scroll_y, top + AETheme.ROW_HEIGHT - room, top))
                if scroll != settings.scroll_y:
                    settings.scroll_y = scroll
                    redraw_editors()
                return
            top += height

    def _copy(self, context: bpy.types.Context, cut: bool) -> bool:
        """Ctrl + C / X: the selected keyframes, all of the selected properties, or else the selected layers."""
        state = get_runtime_state()
        scene = context.scene
        if state.selected_keyframes or state.selected_props:
            clip = copy_keys(scene, self._chosen_keyframes(scene), _editable_layer_names(scene))
            if clip is None:
                self.report({"INFO"}, "The selected properties have no keyframes")
                return True
            state.key_clipboard, state.layer_clipboard, state.paste_to_selection = clip, None, False
            if cut:
                self._delete_keyframes(context)
                tag_editors()
            else:
                self.report({"INFO"}, f"Copied {_amount(len(clip.markers), 'keyframe')}")
            return True
        objects = self._selected_layer_objects(scene)
        if not objects:
            return False
        if cut:
            return self._layer_action(context, "CUT")
        state.layer_clipboard, state.key_clipboard = copy_layers(scene, objects), None
        self.report({"INFO"}, f"Copied {_amount(len(objects), 'layer')}")
        return True

    def _paste(self, context: bpy.types.Context, layout, settings) -> bool:
        """Ctrl + V: what was copied last."""
        state = get_runtime_state()
        if state.key_clipboard is not None:
            self._paste_keyframes(context)
        elif state.layer_clipboard is not None:
            if self._layer_action(context, "PASTE"):
                self._show_selected(context, layout, settings, "PASTE")
        else:
            return False
        return True

    def _paste_keyframes(self, context: bpy.types.Context) -> None:
        """The first key goes to the playhead, on the layers selected since copying.

        When no layer was, the keys go back to the layers they were copied from.
        """
        state = get_runtime_state()
        scene = context.scene
        clip = state.key_clipboard
        selected = [obj.name_full for obj in self._selected_layer_objects(scene)] if state.paste_to_selection else []
        editable = set(_editable_layer_names(scene))
        pairs = paste_pairs(clip.layers, selected) or [(name, name) for name in clip.layers if name in editable]
        bones = state.selected_bones() if state.paste_to_selection else ()
        pasted, skipped = paste_keys(scene, clip, pairs, int(scene.frame_current), bones)
        if pasted:
            state.clear_prop_selection()
            state.selected_keyframes = pasted
            scene.frame_set(scene.frame_current)
            sync_scene_layer_visibility(scene)
            self._undo_push("AE Timeline: Paste Keyframes")
            tag_editors()
        if skipped:
            self.report({"WARNING"}, "Some keyframes do not fit: the layer has no such property, another rotation mode, or is locked")
        elif pasted:
            self.report({"INFO"}, f"Pasted {_amount(len(pasted), 'keyframe')} onto {', '.join(sorted({k[0] for k in pasted}))}")
        else:
            self.report({"WARNING"}, "Select a layer to paste the keyframes onto")

    # ------------------------------------------------- snapping

    def _begin_snap(self, context: bpy.types.Context, edges, moving_layers=(), playhead: bool = True) -> None:
        """Remember what is dragged and everything that stays in place, for snapping with Shift.

        Like in After Effects these are the playhead, the work area, and the in / out points, markers and
        visible keyframes of the listed layers. ``moving_layers`` are left out completely, selected keys always.
        """
        state = get_runtime_state()
        scene = context.scene
        targets = set(work_area_range(scene))
        if playhead:
            targets.add(int(scene.frame_current))
        moving_keys = state.selected_keyframes if state.is_dragging_keyframes else ()
        for layer in listed_layers(context):
            if layer.name in moving_layers:
                continue
            targets.update((layer.frame_in, layer.frame_out))
            targets.update(
                frame for index, (frame, _comment) in enumerate(layer.markers)
                if state.drag_marker is None or state.drag_marker[:2] != (layer.name, index)
            )
            if layer.expanded:
                targets.update(
                    key.frame for prop in layer.properties for key in layer.keyframes.get(prop, ())
                    if (layer.name, prop, key.frame) not in moving_keys
                )
        state.snap_edges = tuple(edges)
        state.snap_targets = frozenset(targets)

    @staticmethod
    def _begin_graph_snap(context: bpy.types.Context, g, edges) -> None:
        """Like ``_begin_snap``, with what the graph editor shows: no layer bars, only its own keyframes."""
        state = get_runtime_state()
        scene = context.scene
        resting = resting_key_frames(g.channels, state.selected_keyframes)
        state.snap_edges = tuple(edges)
        state.snap_targets = frozenset({*work_area_range(scene), int(scene.frame_current), *resting})

    @staticmethod
    def _drag_frames(delta: float, settings, snap: bool) -> int:
        """Whole frames for a dragged distance, snapped to the nearest target while Shift is held."""
        state = get_runtime_state()
        if not snap:
            return int(round(delta))
        return snap_delta(state.snap_edges, delta, state.snap_targets, settings.pixels_per_frame)

    def _go_to_layer_end(self, context: bpy.types.Context, layout, settings, end: str) -> None:
        """I / O: playhead to the first in point / last out point of the selected layers."""
        ranges = [ensure_object_ae_range(obj, context.scene) for obj in self._selected_layer_objects(context.scene)]
        if ranges:
            self._go_to_frame(
                context, layout, settings, min(r[0] for r in ranges) if end == "IN" else max(r[1] for r in ranges)
            )

    def _go_to_neighbour_end(self, context: bpy.types.Context, layout, settings, direction: int) -> None:
        """Ctrl + Alt + Shift + Left / Right: playhead to the previous / next in or out point of a layer."""
        ends = {frame for layer in listed_layers(context) for frame in (layer.frame_in, layer.frame_out)}
        target = neighbour_frame(ends, int(context.scene.frame_current), direction)
        if target is not None:
            self._go_to_frame(context, layout, settings, target)

    def _go_to_neighbour_key(self, context: bpy.types.Context, layout, settings, direction: int) -> None:
        """J / K: playhead to the previous / next marker, visible keyframe or work area end."""
        scene = context.scene
        frames = set(work_area_range(scene))
        for layer in listed_layers(context):
            frames.update(frame for frame, _comment in layer.markers)
            if layer.expanded:
                frames.update(key.frame for prop in layer.properties for key in layer.keyframes.get(prop, ()))
        target = neighbour_frame(frames, int(scene.frame_current), direction)
        if target is not None:
            self._go_to_frame(context, layout, settings, target)

    def _go_to_frame(self, context: bpy.types.Context, layout, settings, frame: int) -> None:
        frame = int(clamp(frame, *self._playhead_range(context.scene)))
        context.scene.frame_set(frame)
        tb = layout.track_body
        x = frame_to_x(frame, tb.x, settings.scroll_x, settings.pixels_per_frame)
        if not tb.x <= x <= tb.right:
            settings.scroll_x = frame * settings.pixels_per_frame - tb.w * 0.5
            self._keep_in_view(context, layout, settings)
        redraw_editors()

    # ------------------------------------------------- search, work area, zoom

    def _search_key(self, event: bpy.types.Event, settings) -> None:
        """One key press in the search box: Enter keeps the filter, Esc removes it."""
        state = get_runtime_state()
        if event.type in {"RET", "NUMPAD_ENTER", "TAB"}:
            state.is_editing_search = False
        elif event.type == "ESC":
            state.is_editing_search = False
            self._set_search("", settings)
        elif event.type == "BACK_SPACE":
            self._set_search("" if event.ctrl else state.search_text[:-1], settings)
        elif event.unicode and event.unicode.isprintable() and not (event.ctrl or event.oskey):
            self._set_search(state.search_text + event.unicode, settings)

    def _set_search(self, text: str, settings) -> None:
        state = get_runtime_state()
        state.search_text = text
        settings.scroll_y = 0.0
        # Keys of layers that are no longer listed must not be deleted or moved by accident
        state.selected_keyframes = {key for key in state.selected_keyframes if matches_search(key[0], text)}

    def _work_area_hit(self, scene, layout, settings, mx: float) -> str | None:
        x1, x2 = (
            frame_to_x(frame, layout.work_area.x, settings.scroll_x, settings.pixels_per_frame)
            for frame in work_area_range(scene)
        )
        return bar_hit_mode(mx, x1, x2)

    @staticmethod
    def _set_work_area(scene: bpy.types.Scene, start: int, end: int) -> None:
        if (start, end) == (scene.frame_start, scene.frame_end):
            scene.use_preview_range = False
            return
        scene.use_preview_range = True
        scene.frame_preview_start = start
        scene.frame_preview_end = end

    @staticmethod
    def _keep_in_view(context: bpy.types.Context, layout, settings) -> None:
        """Never scroll past the first or last frame, nor past the layers."""
        state, scene = get_runtime_state(), context.scene
        if settings.pixels_per_frame < zoom_limit(layout, (scene.frame_start, scene.frame_end)):
            settings.pixels_per_frame = max(settings.pixels_per_frame, zoom_limit(layout, used_frames(scene)))
        ppf, view_w = settings.pixels_per_frame, layout.track_body.w
        x, y = settings.scroll_x, settings.scroll_y
        first, last = scroll_range_x((scene.frame_start, scene.frame_end), ppf, view_w)
        if not first <= x <= last:  # something can lie outside the scene range
            first, last = scroll_range_x(used_frames(scene), ppf, view_w)
            x = clamp(x, first, last)
        if state.frame_span is not None:  # the layers are measured when they are drawn
            y = min(y, scroll_range_y(state.layers_height, layout.layer_body.h)[1])
        if abs(x - settings.scroll_x) > 0.01 or y != settings.scroll_y:
            settings.scroll_x, settings.scroll_y = x, y
            redraw_editors()

    @staticmethod
    def _show_picked_bones(context: bpy.types.Context, layout, settings) -> None:
        """Scroll to a bone that was just selected in the viewport: a character has more rows than fit on the screen.

        Nothing happens when one of them is in sight already.
        """
        state = get_runtime_state()
        picked, state.picked_bones = state.picked_bones, frozenset()
        if not picked:
            return
        room, places, below = layout.layer_body.h, [], 0.0
        for layer in listed_layers(context):
            below += AETheme.ROW_HEIGHT
            for row in layer.properties:
                if (layer.name, row) in picked:
                    places.append(below - settings.scroll_y)
                below += AETheme.SUB_ROW_HEIGHT
        if places and not any(0.0 <= place <= room - AETheme.SUB_ROW_HEIGHT for place in places):
            settings.scroll_y = max(0.0, settings.scroll_y + places[0] - (room - AETheme.SUB_ROW_HEIGHT) * 0.5)
            redraw_editors()

    @staticmethod
    def _scroll_bars(layout, settings) -> dict:
        """The scroll bars on screen by their zone."""
        state = get_runtime_state()
        if state.frame_span is None:  # not drawn yet
            return {}
        bars = {
            "SCROLL_X": horizontal_bar(layout, settings, state.frame_span),
            "SCROLL_Y": vertical_bar(layout, settings, state.layers_height),
        }
        return {zone: bar for zone, bar in bars.items() if bar is not None}

    def _press_scroll_bar(self, layout, settings, zone: str, mx: float, my: float) -> None:
        """Start dragging the thumb; a click beside it scrolls one page that way."""
        state = get_runtime_state()
        bar = self._scroll_bars(layout, settings)[zone]
        if bar.thumb.contains(mx, my):
            state.scroll_drag = zone
            state.drag_start_x, state.drag_start_y = mx, my
            state.drag_initial_scroll_x, state.drag_initial_scroll_y = settings.scroll_x, settings.scroll_y
        elif zone == "SCROLL_X":
            page = layout.track_body.w * 0.9
            settings.scroll_x = bar.limit(settings.scroll_x + (page if mx > bar.thumb.x else -page))
        else:
            page = layout.track_body.h * 0.9
            settings.scroll_y = bar.limit(settings.scroll_y + (page if my < bar.thumb.y else -page))
        redraw_editors()

    def _drag_scroll_bar(self, layout, settings, mx: float, my: float) -> None:
        state = get_runtime_state()
        bar = self._scroll_bars(layout, settings).get(state.scroll_drag)
        if bar is None:
            return
        if state.scroll_drag == "SCROLL_X":
            settings.scroll_x = bar.limit(state.drag_initial_scroll_x + (mx - state.drag_start_x) * bar.per_unit)
        else:
            settings.scroll_y = bar.limit(state.drag_initial_scroll_y - (my - state.drag_start_y) * bar.per_unit)
        redraw_editors()

    def _set_zoom(self, context: bpy.types.Context, layout, settings, pixels_per_frame: float, anchor_x: float) -> None:
        """Change the zoom and keep the frame at ``anchor_x`` where it is on screen."""
        left = layout.track_body.x
        frame = x_to_frame(anchor_x, left, settings.scroll_x, settings.pixels_per_frame)
        smallest = zoom_limit(layout, used_frames(context.scene))
        settings.pixels_per_frame = clamp(pixels_per_frame, smallest, MAX_ZOOM)
        settings.scroll_x = frame * settings.pixels_per_frame - (anchor_x - left)
        self._keep_in_view(context, layout, settings)

    def _zoom_from_slider(self, context: bpy.types.Context, layout, settings, mx: float) -> None:
        smallest = zoom_limit(layout, used_frames(context.scene))
        self._zoom_at_playhead(context, layout, settings, slider_to_zoom(slider_position(mx, layout.zoom_slider), smallest))

    def _zoom_at_playhead(self, context: bpy.types.Context, layout, settings, pixels_per_frame: float) -> None:
        """Zoom around the playhead (as in After Effects), or the middle when it is out of view."""
        tb = layout.track_body
        anchor_x = frame_to_x(context.scene.frame_current, tb.x, settings.scroll_x, settings.pixels_per_frame)
        if not tb.x <= anchor_x <= tb.right:
            anchor_x = tb.x + tb.w * 0.5
        self._set_zoom(context, layout, settings, pixels_per_frame, anchor_x)
        redraw_editors()

    @staticmethod
    def _playhead_range(scene: bpy.types.Scene) -> tuple[int, int]:
        """First and last frame the playhead can be put on: it never leaves the timeline."""
        first, last = timeline_range(scene)
        return max(0, first), max(0, last)

    def _begin_scrub(self, context: bpy.types.Context, layout, settings, mx: float) -> None:
        """Move the CTI under the pointer and keep following it until the button is released."""
        state = get_runtime_state()
        state.is_scrubbing = True
        state.playhead_range = self._playhead_range(context.scene)
        self._begin_snap(context, (0,), playhead=False)
        self._set_timer(context, _SCROLL_CHECK)
        self._scrub(context, layout, settings, mx, False)

    def _scrub(self, context: bpy.types.Context, layout, settings, mx: float, snap: bool) -> None:
        """Playhead under the pointer. Beyond the edge the timeline scrolls along, faster the further out."""
        limits, ruler, now = get_runtime_state().playhead_range, layout.ruler, time.monotonic()
        x = clamp(mx, ruler.x, ruler.right)
        if x != mx:
            distance = (mx - x) * _SCROLL_SPEED * min(0.1, now - self._scrolled_at)
            scroll = clamp(settings.scroll_x + distance, *scroll_range_x(limits, settings.pixels_per_frame, ruler.w))
            self._scroll_to(settings, scroll)
        self._scrolled_at = now
        frame = self._drag_frames(x_to_frame(x, ruler.x, settings.scroll_x, settings.pixels_per_frame), settings, snap)
        self._move_playhead(context, layout, settings, int(clamp(frame, *limits)))

    def _move_playhead(self, context: bpy.types.Context, layout, settings, frame: int, before=0.0, after=0.0) -> None:
        """Put the dragged playhead on a frame; the timeline scrolls to keep it in sight, with room on both sides."""
        if frame != context.scene.frame_current:
            context.scene.frame_set(frame)  # its handler also updates the visibility
            redraw_editors()
        x = frame * settings.pixels_per_frame
        self._scroll_to(settings, clamp(settings.scroll_x, x - layout.track_body.w + after, x - before))

    @staticmethod
    def _scroll_to(settings, scroll_x: float) -> None:
        if abs(scroll_x - settings.scroll_x) > 0.01:
            settings.scroll_x = scroll_x
            redraw_editors()

    # ------------------------------------------------------------ graph editor

    @staticmethod
    def _graph_context(context: bpy.types.Context, layout, settings) -> ShownGraph:
        """Channels + value<->screen mapping shared by graph hit-testing and dragging."""
        return ShownGraph(context.scene, layout, settings)

    def _begin_graph_drag(self, context, mode: str, g, mx: float, my: float) -> None:
        state = get_runtime_state()
        state.graph_drag = mode
        state.graph_moved = False
        state.graph_start = (mx, my)
        state.graph_view_lock = (g.view.vmin, g.view.vmax)
        if mode in {"MOVE", "SCALE"}:
            self._begin_key_drag(context)

    @staticmethod
    def _begin_speed_drag(context, g, keys, side: str, split: bool) -> None:
        """Remember the speeds of the dragged keys: (channel, frame, side, speed, influence, direction).

        ``side`` is that of a dragged handle, "" for whole keys. Both sides of a key with one speed change
        together, unless ``split`` (Alt).
        """
        parts, known = [], {}
        for channel, key in keys:
            if id(channel) not in known:
                known[id(channel)] = path_curves(context.scene, channel), sorted({k.frame for k in channel.keys})
            curves, frames = known[id(channel)]
            place = bisect_left(frames, key.frame)
            joined = key.has_left and key.has_right and not split
            for this, shown, handle, near in (
                ("L", key.has_left, key.hl, place - 1), ("R", key.has_right, key.hr, place + 1),
            ):
                if not shown or (side and side != this and not joined):
                    continue
                influence = abs(handle[0] - key.frame) / max(1, abs(frames[near] - key.frame))
                direction = path_direction(channel, curves, key.frame, this)
                parts.append((channel, key.frame, this, key.value, influence, direction))
        get_runtime_state().graph_speed_drag = (side, g.fps, tuple(parts))

    @staticmethod
    def _change_speeds(scene, rise: float, influence: float | None) -> None:
        """Change the remembered speeds by ``rise``; ``influence`` is for the dragged handle only."""
        side, fps, parts = get_runtime_state().graph_speed_drag
        set_key_speeds(scene, [
            (channel, frame, this, speed + rise, influence if influence is not None and this == side else old, direction)
            for channel, frame, this, speed, old, direction in parts
        ], fps)

    def _begin_key_drag(self, context) -> None:
        state = get_runtime_state()
        state.drag_kf_last_delta = 0
        state.drag_curves = snapshot_curves(context.scene, state.selected_keyframes, to_change=True)
        state.drag_selection = set(state.selected_keyframes)
        if not state.drag_curves:
            self.report({"INFO"}, _LOCKED_KEYS)

    def _handle_graph_click(self, context, layout, mx: float, my: float, settings, event) -> None:
        state = get_runtime_state()
        g = self._graph_context(context, layout, settings)

        hit = hit_handle(g.channels, mx, my, g.to_x, g.to_y)
        if hit is not None:
            ch, key, side = hit
            if not self._can_change_keys(context.scene, ch.layer, ch.prop):
                return
            if g.is_speed:
                self._begin_speed_drag(context, g, [(ch, key)], side, split=event.alt)
                self._begin_graph_drag(context, "SPEED_HANDLE", g, mx, my)
                return
            if event.alt:
                # Alt: break / straighten the handles, then keep dragging with the new mode
                toggle_handle_break(context.scene, ch, key.point_index)
                state.graph_edited = True
                context.scene.frame_set(context.scene.frame_current)
            state.graph_handle_info = (ch, key.point_index, side)
            self._begin_graph_drag(context, "HANDLE", g, mx, my)
            return

        hit = hit_key(g.channels, mx, my, g.to_x, g.to_y)
        if hit is not None:
            ch, key = hit
            ident = (ch.layer, ch.prop, key.frame)
            if event.shift:
                if ident in state.selected_keyframes:
                    state.shift_clicked_key = ident
                state.selected_keyframes.add(ident)
            elif ident not in state.selected_keyframes:
                state.selected_keyframes = {ident}
            self._begin_graph_drag(context, "MOVE", g, mx, my)
            self._begin_graph_snap(context, g, (key.frame,))
            if g.is_speed:
                chosen = [
                    (other, k) for other in g.channels for k in other.keys
                    if (other.layer, other.prop, k.frame) in state.selected_keyframes and state.drag_curves
                ]
                self._begin_speed_drag(context, g, chosen, "", split=event.alt)
            return

        box = None if g.is_speed else screen_box(selected_screen_points(g.channels, g.to_x, g.to_y))
        if box is not None:
            handle = hit_box_handle(box, mx, my)
            if handle:
                state.graph_box_handle = handle
                state.graph_anchor = box_anchor(box, handle)
                self._begin_graph_drag(context, "SCALE", g, mx, my)
                return
            if point_in_box(box, mx, my):
                self._begin_graph_drag(context, "MOVE", g, mx, my)
                frames = [frame for _layer, _prop, frame in state.selected_keyframes]
                self._begin_graph_snap(context, g, (min(frames), max(frames)))
                return

        self._start_box_select("TRACK_BODY", mx, my)

    def _graph_drag_move(self, context, layout, settings, mx: float, my: float, shift: bool = False) -> None:
        state = get_runtime_state()
        scene = context.scene
        tb = layout.track_body
        ppf = max(0.001, settings.pixels_per_frame)
        view = GraphView(*state.graph_view_lock)
        plot_y, plot_h = plot_area(tb.y, tb.h)
        sx0, sy0 = state.graph_start
        if abs(mx - sx0) >= 2.0 or abs(my - sy0) >= 2.0:
            state.graph_moved = bool(state.drag_curves) or state.graph_drag not in {"MOVE", "SCALE"}  # all of them can be locked
        if not state.graph_moved:
            return

        if state.graph_drag == "HANDLE":
            ch, point_index, side = state.graph_handle_info
            hx, hy = mx, my
            key = next((k for k in ch.keys if k.point_index == point_index), None)
            if shift and key is not None:
                key_xy = (
                    frame_to_x(key.frame, tb.x, settings.scroll_x, ppf),
                    view.to_y(key.value, plot_y, plot_h),
                )
                hx, hy = constrain_handle_axis(key_xy, (mx, my))
            frame_x = x_to_frame(hx, tb.x, settings.scroll_x, ppf)
            set_key_handle(scene, ch, point_index, side, frame_x, view.from_y(hy, plot_y, plot_h))
        elif state.graph_drag == "SPEED_HANDLE":
            # Up and down: speed; left and right: influence. Shift keeps the one that changed less
            across, up = mx - sx0, my - sy0
            if shift:
                across, up = (across, 0.0) if abs(across) >= abs(up) else (0.0, up)
            side, _fps, parts = state.graph_speed_drag
            channel, frame, _side, _speed, old, _direction = next(part for part in parts if part[2] == side)
            frames = sorted({key.frame for key in channel.keys})
            length = abs(frames[frames.index(frame) + (1 if side == "R" else -1)] - frame)
            influence = clamp(old + across / ppf / length * (1.0 if side == "R" else -1.0), 0.001, 1.0)
            self._change_speeds(scene, up * view.span / max(1.0, plot_h), influence)
        elif state.graph_drag == "MOVE" and settings.graph_speed and self._speed_axis(mx, my) == "Y":
            self._change_speeds(scene, (my - sy0) * view.span / max(1.0, plot_h), None)
        elif state.graph_drag == "MOVE":
            dx = self._drag_frames((mx - sx0) / ppf, settings, shift)  # only the time snaps, not the value
            dy = 0.0 if settings.graph_speed else (my - sy0) * view.span / max(1.0, plot_h)
            mapping = apply_drag(scene, state.drag_curves, dx, dy)
            state.selected_keyframes = remap_selection(state.drag_selection, mapping)
        elif state.graph_drag == "SCALE":
            ax_s, ay_s = state.graph_anchor
            handle = state.graph_box_handle
            sx = sy = 1.0
            if handle_scales_time(handle) and abs(sx0 - ax_s) >= 4.0:
                sx = (mx - ax_s) / (sx0 - ax_s)
            if handle_scales_value(handle) and abs(sy0 - ay_s) >= 4.0:
                sy = (my - ay_s) / (sy0 - ay_s)
            mapping = apply_drag(
                scene,
                state.drag_curves,
                0,
                0.0,
                sx,
                sy,
                x_to_frame(ax_s, tb.x, settings.scroll_x, ppf),
                view.from_y(ay_s, plot_y, plot_h),
            )
            state.selected_keyframes = remap_selection(state.drag_selection, mapping)
        scene.frame_set(scene.frame_current)

    @staticmethod
    def _speed_axis(mx: float, my: float) -> str:
        """A key in the speed graph moves in time or changes its speed: the first movement decides."""
        state = get_runtime_state()
        if not state.graph_axis:
            sx0, sy0 = state.graph_start
            state.graph_axis = "Y" if abs(my - sy0) > abs(mx - sx0) else "X"
        return state.graph_axis

    def _graph_drag_finish(self, context) -> None:
        state = get_runtime_state()
        if state.graph_moved or state.graph_edited:
            context.scene.frame_set(context.scene.frame_current)
            self._undo_push("AE Timeline: Edit Graph")
        elif state.shift_clicked_key is not None:
            state.selected_keyframes.discard(state.shift_clicked_key)
        state.graph_drag = ""
        state.clear_key_drag()
        state.graph_view_lock = None
        state.graph_handle_info = None
        state.graph_box_handle = ""
        state.graph_speed_drag = ()
        state.graph_axis = ""
        state.graph_moved = False
        state.graph_edited = False

    def _curve_under_pointer(self, context, g, layout, settings, mx: float, my: float):
        """(channel, frame) of a graph line under the pointer, ignoring spots on a keyframe."""
        if not g.channels or hit_key(g.channels, mx, my, g.to_x, g.to_y) is not None:
            return None
        tb = layout.track_body

        def to_frame(px: float) -> float:
            return x_to_frame(px, tb.x, settings.scroll_x, settings.pixels_per_frame)

        if g.is_speed:
            return hit_speed_curve(g.channels, mx, my, g.to_x, g.to_y, to_frame)
        return hit_curve(context.scene, g.channels, mx, my, g.to_y, to_frame)

    def _auto_fit_range(self, context, layout, settings) -> tuple[float, float] | None:
        """The auto-height value range of the graph as (vmin, vmax), or None without curves."""
        g = self._graph_context(context, layout, settings)
        if not g.channels:
            return None
        fit = compute_graph_view(g.channels)
        return fit.vmin, fit.vmax

    def _toggle_graph_auto_height(self, context, layout, settings) -> None:
        """Switch auto-height; turning it off freezes the current range for manual zooming."""
        state = get_runtime_state()
        if state.graph_auto_height:
            state.graph_manual_view = self._auto_fit_range(context, layout, settings)
        state.graph_auto_height = not state.graph_auto_height

    def _graph_hover_cursor(self, context, layout, settings, mx: float, my: float, ctrl: bool = False) -> str:
        g = self._graph_context(context, layout, settings)
        if ctrl and self._curve_under_pointer(context, g, layout, settings, mx, my) is not None:
            return "PAINT_BRUSH"  # a pencil, like the pen of After Effects: Ctrl + click adds a keyframe here
        box = None if g.is_speed else screen_box(selected_screen_points(g.channels, g.to_x, g.to_y))
        if box is None:
            return ""
        handle = hit_box_handle(box, mx, my)
        if handle is None:
            return ""
        if handle in {"L", "R"}:
            return "MOVE_X"
        if handle in {"T", "B"}:
            return "MOVE_Y"
        return "SCROLL_XY"

    def _open_layer_menu(self, context: bpy.types.Context, obj: bpy.types.Object) -> None:
        """A layer outside the selection gets selected first, so the menu always acts on what is highlighted."""
        if not is_locked(obj) and not _layer_is_explicit(obj):
            self._select_layers(context, [obj])
            self._undo_push("AE Timeline: Select")
            tag_editors()
        get_runtime_state().context_layer = obj.name_full
        self._popup(bpy.ops.wm.call_menu, name=AE_TIMELINE_MT_layer.bl_idname)

    def _open_position_menu(self, context: bpy.types.Context, layer_name: str) -> None:
        obj = find_object(context.scene, layer_name)
        if obj is None:
            return
        separated = bool(obj.ae_timeline.separate_position)

        def draw(menu, _context) -> None:
            op = menu.layout.operator(
                "ae_timeline.toggle_separate_dimensions",
                text="Separate Dimensions",
                icon="CHECKBOX_HLT" if separated else "CHECKBOX_DEHLT",
            )
            op.layer_name = layer_name

        self._popup(context.window_manager.popup_menu, draw, title="Position")

    def _move_pick_whip(self, context, layout, settings, mx: float, my: float) -> None:
        """Follow the pointer and find the layer row that can become the parent."""
        state = get_runtime_state()
        state.whip_x, state.whip_y = mx, my
        state.whip_target = None
        lb = layout.layer_body
        if not lb.contains(mx, my):
            return
        layers = listed_layers(context)
        first_top = lb.top + settings.scroll_y
        blocks = zip(layers, layer_row_bottoms(layers, first_top), layer_block_heights(layers))
        for layer, row_y, height in blocks:
            block_top = row_y + AETheme.ROW_HEIGHT
            if block_top - height <= my <= block_top:  # the layer row or one of its properties
                candidate = find_object(context.scene, layer.name)
                targets = _parent_change_targets(context.scene, state.whip_source)
                if candidate is not None and any(
                    not is_same_or_descendant(candidate, find_object(context.scene, name)) for name in targets
                ):
                    state.whip_target = layer.name
                return

    def _open_menu(self, context, layout, scroll_y: float, layer_name: str, kind: str, my: float, row: str = "") -> None:
        """Open the "PARENT" or "LABEL" dropdown of ``layer_name`` under its parent box or color chip, or a row's "LIST".

        It starts below the pointer, or the button that opened it would pick an entry when it is released.
        """
        state = get_runtime_state()
        layers = listed_layers(context)
        lb = layout.layer_body
        for layer, row_y in zip(layers, layer_row_bottoms(layers, lb.top + scroll_y)):
            if layer.name == layer_name:
                if kind == "PARENT":
                    left, right = layout.right_columns["PARENT"]
                    box = parent_box_rect(right, row_y, left)
                elif kind == "LIST":
                    box = list_rect(layout, row_y - AETheme.SUB_ROW_HEIGHT * (layer.properties.index(row) + 1))
                else:
                    box = label_chip_rect(layout.label_x, row_y)
                state.close_menu()
                state.menu_kind, state.menu_row = kind, row
                state.menu_layer = layer_name
                bottom = min(box.y, my - 2.0)
                state.menu_anchor = (box.x, bottom, box.w, box.top - bottom)
                state.hovered = None
                self._set_cursor(context, "")
                return

    def _menu_event(self, context, event, mx: float, my: float) -> set[str]:
        """Input while the dropdown is open.

        An entry is picked by clicking it, or by pressing on the box and releasing on the entry.
        Clicking anywhere else, Esc or a right click closes the dropdown.
        """
        state = get_runtime_state()
        region = context.region
        width, height = region.width / scale.factor, region.height / scale.factor
        menu = open_menu(context, width, height)
        if menu is None:  # the layer no longer exists
            state.close_menu()
            return {"PASS_THROUGH"}
        entries, geo = menu
        index = geo.item_at(mx, my)

        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            if index != state.menu_hover:
                state.menu_hover = index
                redraw_editors()
        elif event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            step = -40.0 if event.type == "WHEELUPMOUSE" else 40.0
            state.menu_scroll = clamp(state.menu_scroll + step, 0.0, geo.max_scroll)
            redraw_editors()
        elif event.type == "LEFTMOUSE" and event.value in {"PRESS", "RELEASE"}:
            if index is not None:
                _text, value, enabled = entries[index]
                if enabled:
                    source = state.menu_layer
                    state.close_menu()
                    if state.menu_kind == "LABEL":
                        self._set_label(context.scene, source, value)
                    elif state.menu_kind == "LIST":
                        if choose(context, find_object(context.scene, source), state.menu_row, value):
                            self._undo_push("AE Timeline: Choose from List")
                    elif _change_parent(context, source, value or None):
                        self._undo_push("AE Timeline: Parent Layers")
                    tag_editors()
            elif event.value == "PRESS" and not geo.panel.contains(mx, my):
                state.close_menu()
                tag_editors()
                if not (0.0 <= mx <= width and 0.0 <= my <= height):
                    return {"PASS_THROUGH"}  # a click in another editor still works
        elif event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            state.close_menu()
            tag_editors()
        return {"RUNNING_MODAL"}

    # ------------------------------------------------- markers

    def _marker_at(
        self, context: bpy.types.Context, layout, settings, mx: float, my: float, layers: list[LayerItem] | None = None
    ) -> tuple[str, int] | None:
        """(layer, marker index) under the pointer; markers of locked layers cannot be used."""
        if settings.show_graph_editor or not layout.track_body.contains(mx, my):
            return None
        layers = listed_layers(context) if layers is None else layers
        for layer, row_y in zip(layers, layer_row_bottoms(layers, layout.layer_body.top + settings.scroll_y)):
            if row_y <= my <= row_y + AETheme.ROW_HEIGHT and layer.markers and not layer.locked:
                xs = [
                    frame_to_x(frame, layout.track_body.x, settings.scroll_x, settings.pixels_per_frame)
                    for frame, _comment in layer.markers
                ]
                index = marker_hit(xs, mx, my, row_y)
                if index is not None:
                    return layer.name, index
        return None

    def _click_marker(self, context: bpy.types.Context, layer_name: str, index: int, event, mx: float) -> None:
        """Start dragging a marker; Ctrl + click deletes it."""
        state = get_runtime_state()
        ae = find_object(context.scene, layer_name).ae_timeline
        if event.ctrl:
            if remove_marker(ae, index):
                self._undo_push("AE Timeline: Delete Marker")
            else:
                self.report({"INFO"}, _FOREIGN_MARKER)
        else:
            frame = ae.markers[index].frame
            state.drag_marker = (layer_name, index, frame)
            state.drag_start_x = mx
            self._begin_snap(context, (frame,))
        tag_editors()

    def _open_marker_menu(self, context: bpy.types.Context, layer_name: str, index: int) -> None:
        def draw(menu, _context) -> None:
            col = menu.layout.column()
            col.operator_context = "INVOKE_DEFAULT"
            for operator, text, number in (
                ("ae_timeline.edit_marker", "Marker Settings...", index),
                ("ae_timeline.delete_marker", "Delete This Marker", index),
                ("ae_timeline.delete_marker", "Delete All Markers of This Layer", -1),
            ):
                op = col.operator(operator, text=text)
                op.layer_name, op.index = layer_name, number

        self._popup(context.window_manager.popup_menu, draw, title="Marker")

    @staticmethod
    def _target_at(layout, layer: LayerItem, row: str | None, mx: float) -> Target | None:
        """The button or number that a click at ``mx`` in this row of the layer list would use.

        A locked layer can be looked at but not changed, except for its switches. Those of a linked one would not be saved.
        """
        if row is not None:
            part = part_at(layout, layer, row, mx)
            return (layer.name, row, part) if part is not None else None
        part = layer_part_at(mx, layout)
        if part is None or (layer.locked and part != "ARROW" and (layer.is_linked or part not in layout.switch_x)):
            return None
        return (layer.name, part, 0) if part in TIMING_COLUMNS else (layer.name, "", part)

    def _press_number(self, event: bpy.types.Event, target: Target, value: float, values=()) -> None:
        """A blue number: dragging changes it, a click without dragging opens it for typing."""
        state = get_runtime_state()
        state.is_dragging_value = True
        state.value_target, state.value_start, state.value_start_all = target, value, values
        state.value_travel = state.value_change = 0.0
        state.value_moved = False
        self._pointer_x = event.mouse_x

    def _pointer_step(self, context: bpy.types.Context, event: bpy.types.Event) -> float:
        """How far the pointer went sideways. At the edge of the window it goes on at the other side, as in Blender."""
        x, before, self._pointer_x = event.mouse_x, self._pointer_x, event.mouse_x
        areas = context.screen.areas
        left, right = min(area.x for area in areas), max(area.x + area.width for area in areas)
        if x <= left:
            _warp_pointer(context.window, right - 3, event.mouse_y)
        elif x >= right - 1:
            _warp_pointer(context.window, left + 2, event.mouse_y)
        if abs(x - before) > (right - left) * 0.5:  # it was just put on the other side
            return 0.0
        return (x - before) / scale.factor

    def _drag_number(self, context: bpy.types.Context, layout, settings) -> None:
        """Give the dragged number the value it has where the pointer is now."""
        state = get_runtime_state()
        if state.value_target == TIME_NUMBER:  # one frame for every pixel, as in After Effects
            first, last = state.playhead_range
            state.value_change = clamp(state.value_change, first - state.value_start, last - state.value_start)
            frame = int(round(state.value_start + state.value_change))
            self._move_playhead(context, layout, settings, frame, START_MARGIN, END_MARGIN)
            return
        layer_name, prop_name, comp = state.value_target
        obj = find_object(context.scene, layer_name)
        if obj is not None and prop_name in TIMING_COLUMNS:
            self._set_timing(context, obj, prop_name, state.value_start + state.value_change * 0.25)
        elif obj is not None and (spec := row_spec(obj, prop_name)) is not None:
            value = dragged_value(spec, state.value_start, state.value_change)
            change_property(context, obj, prop_name, {comp: value}, state.value_start_all)

    @staticmethod
    def _open_number(scene: bpy.types.Scene, target: Target) -> None:
        """Type a number. All of it is selected, so the first key replaces it."""
        state = get_runtime_state()
        layer_name, prop_name, comp = target
        obj = find_object(scene, layer_name)
        if target == TIME_NUMBER:
            text = format_timecode(scene.frame_current, frame_rate(scene))
        elif obj is None:
            return
        elif prop_name in TIMING_COLUMNS:
            text = str(int(state.value_start))
        elif (values := get_property_values(obj, prop_name)) is None:
            return  # it is gone by now
        else:
            text = f"{values[comp]:.{row_spec(obj, prop_name).decimals}f}"
        state.editing_value = target
        state.edit_text = state.edit_start = text
        state.edit_is_selected = True

    @staticmethod
    def _number_key(event: bpy.types.Event) -> None:
        """One key press while a number is typed."""
        state = get_runtime_state()
        allowed = _TIME_EDIT_CHARS if state.editing_value == TIME_NUMBER else _VALUE_EDIT_CHARS
        if event.type == "BACK_SPACE" or (event.type == "DEL" and state.edit_is_selected):
            state.edit_text = "" if state.edit_is_selected else state.edit_text[:-1]
        elif event.unicode and event.unicode in allowed:
            typed = "." if event.unicode == "," else event.unicode
            state.edit_text = typed if state.edit_is_selected else state.edit_text + typed
        elif event.type not in {"END", "RIGHT_ARROW"}:  # these go to the end of the text
            return
        state.edit_is_selected = False

    def _drop_column(self, settings, layout, column: str, mx: float) -> None:
        """A dragged column header is released at ``mx``."""
        shown = list(layout.spans)
        if column not in shown:
            return
        before = column_drop(mx, layout)[0]
        follower = (shown[shown.index(column) + 1:] + [None])[0]
        if before not in {column, follower}:  # there it would stay where it is
            settings.column_order = ",".join(move_column(column_order(settings), column, before))
            self._undo_push("AE Timeline: Move Column")

    @staticmethod
    def _set_timing(context: bpy.types.Context, obj: bpy.types.Object, column: str, value: float) -> bool:
        """Change the In, Out or Duration of a layer."""
        if not set_timing_value(context.scene, obj, column, value):
            return False
        get_runtime_state().selected_keyframes = {
            key for key in get_runtime_state().selected_keyframes if key[0] != obj.name_full
        }  # they are found by frame, and the layer's keyframes moved
        context.scene.frame_set(context.scene.frame_current)
        return True

    def _commit_value_edit(self, context: bpy.types.Context) -> None:
        state = get_runtime_state()
        target, text = state.editing_value, state.edit_text
        state.editing_value = None
        state.edit_text = ""
        if target is None or text == state.edit_start:
            return  # the text is rounded: writing it back would change the value, and add a keyframe
        if target == TIME_NUMBER:
            scene, settings = context.scene, context.scene.ae_timeline
            frame = parse_time(text, int(scene.frame_current), frame_rate(scene))
            if frame is not None:
                self._go_to_frame(context, layout_for(context.region, settings), settings, frame)
            return
        try:
            value = float(text)
        except ValueError:
            return
        layer_name, prop_name, comp = target
        obj = find_object(context.scene, layer_name)
        if obj is not None and prop_name in TIMING_COLUMNS:
            if self._set_timing(context, obj, prop_name, value):
                self._undo_push("AE Timeline: Edit Layer Time")
        elif obj is not None and change_property(context, obj, prop_name, {comp: value}):
            if prop_name == "Opacity" and not connect_opacity(obj):
                self.report({"WARNING"}, f"The material of {obj.name_full} is linked from another file, so it cannot fade")
            self._undo_push("AE Timeline: Edit Value")
            self._say_if_not_kept(context.scene, target)

    @staticmethod
    def _active_drag_cursor(state) -> str | None:
        """Cursor to show while a drag is running, or None when no drag is active."""
        if state.is_dragging_splitter or state.resize_column or state.drag_col or state.work_area_drag in {"TRIM_IN", "TRIM_OUT"}:
            return "MOVE_X"
        if state.is_dragging_value:
            return "SCROLL_X"
        if state.whip_source is not None:
            return ""
        if state.layer_drag_anchor is not None or state.move_column is not None:
            return "HAND" if state.layer_drag_moved or state.move_column_x is not None else ""
        if state.drag_bar_layer is not None:
            return "MOVE_X" if state.drag_bar_mode in {"TRIM_IN", "TRIM_OUT"} else ""
        if (
            state.is_scrubbing
            or state.is_dragging_keyframes
            or state.drag_marker is not None
            or state.is_box_selecting
            or state.work_area_drag
            or state.is_dragging_zoom
            or state.scroll_drag
            or state.is_panning
            or state.graph_drag
        ):
            return ""
        return None

    def _set_cursor(self, context: bpy.types.Context, kind: str) -> None:
        """Apply a window modal cursor ("MOVE_X", "MOVE_Y") or restore the default with ""."""
        state = get_runtime_state()
        window = getattr(context, "window", None)
        if window is None or kind == state.cursor_kind:
            return
        if state.cursor_kind:
            window.cursor_modal_restore()
            window.cursor_set("DEFAULT")  # it can restore the arrows of a border crossed before
        if kind:
            window.cursor_modal_set(kind)
        state.cursor_kind = kind

    def _zone_at(self, context, layout, settings, mx: float, my: float, for_mouse: bool = True) -> str:
        """The part of the timeline under the pointer."""
        if for_mouse and belongs_to_blender(mx, my, layout.panel.w, _neighbour_sides(context)):
            return "OUTSIDE"  # resize or split the area as usual; keys still are for the timeline
        for zone, bar in self._scroll_bars(layout, settings).items():
            if bar.track.contains(mx, my):
                return zone
        zone = hit_test_zone(mx, my, layout)
        if zone == "SEARCH" and get_runtime_state().search_text and search_clear_rect(layout.search_box).contains(mx, my):
            return "SEARCH_CLEAR"
        return zone

    def _hover(self, context, layout, settings, zone: str, mx: float, my: float, ctrl: bool) -> None:
        """Remember what is under the pointer so that it is highlighted, and give the pointer its shape."""
        state = get_runtime_state()
        layers = listed_layers(context, only_looking=True) if zone in {"LAYER_BODY", "TRACK_BODY"} else []
        layer, prop_name = self._row_at(context, layout, settings, zone, mx, my, layers)
        layer_name = layer.name if layer is not None else None
        target = TIME_NUMBER if zone == "TIMECODE" else None
        if zone == "LAYER_BODY" and layer is not None:
            target = self._target_at(layout, layer, prop_name, mx)
        if (zone, layer_name, target) != (state.hovered_zone, state.hovered_layer_name, state.hovered):
            state.hovered_zone, state.hovered_layer_name, state.hovered = zone, layer_name, target
            redraw_editors()
        if target is not None:
            self._set_cursor(context, cursor_for_part(target[2]))
        elif zone == "TRACK_BODY" and layer is not None and prop_name is None:
            self._set_cursor(context, self._bar_cursor(context, layer, layout, settings, mx, my, layers))
        else:
            self._set_cursor(context, self._zone_cursor(context, zone, layout, settings, mx, my, ctrl))

    def _hover_again(self, context: bpy.types.Context, event: bpy.types.Event) -> None:
        """Keys, clicks and the wheel can bring something else below a pointer that does not move."""
        state = get_runtime_state()
        if self._active_drag_cursor(state) is not None or state.menu_layer is not None or context.region is None:
            return
        settings = context.scene.ae_timeline
        layout = layout_for(context.region, settings)
        mx, my = event.mouse_region_x / scale.factor, event.mouse_region_y / scale.factor
        is_away = self._opened_popup or event.type == "WINDOW_DEACTIVATE"
        zone = "OUTSIDE" if is_away else self._zone_at(context, layout, settings, mx, my)
        self._hover(context, layout, settings, zone, mx, my, event.ctrl)

    def _popup(self, opener, *args, **options) -> None:
        """Open a menu or dialog of Blender. The timeline gets no events until it is closed."""
        self._opened_popup = True
        opener(*args, **options)

    def _zone_cursor(self, context: bpy.types.Context, zone: str, layout, settings, mx: float, my: float, ctrl: bool) -> str:
        """Cursor for a part of the timeline: resize arrows on grips."""
        if zone == "WORK_AREA":
            mode = self._work_area_hit(context.scene, layout, settings, mx)
            return "MOVE_X" if mode in {"TRIM_IN", "TRIM_OUT"} else ""
        if zone == "TRACK_BODY" and settings.show_graph_editor:
            return self._graph_hover_cursor(context, layout, settings, mx, my, ctrl)
        return cursor_for_zone(zone)

    def _bar_cursor(
        self, context: bpy.types.Context, layer: LayerItem, layout, settings, mx: float, my: float, layers: list[LayerItem]
    ) -> str:
        """Cursor in the track of a layer: resize arrows on the ends of its bar."""
        if layer.locked or self._marker_at(context, layout, settings, mx, my, layers) is not None:
            return ""
        x1, x2 = (
            frame_to_x(frame, layout.track_body.x, settings.scroll_x, settings.pixels_per_frame)
            for frame in (layer.frame_in, layer.frame_out)
        )
        return "MOVE_X" if bar_hit_mode(mx, x1, x2) in {"TRIM_IN", "TRIM_OUT"} else ""

    def _row_at(
        self, context, layout, settings, zone: str, mx: float, my: float, layers: list[LayerItem] | None = None
    ) -> tuple[LayerItem | None, str | None]:
        """(layer, heading or property) of the row under the pointer, (None, None) outside of the layers and their tracks."""
        if zone != "LAYER_BODY" and (zone != "TRACK_BODY" or settings.show_graph_editor):
            return None, None
        layers = listed_layers(context) if layers is None else layers

        def row_at(height: float):
            y = layout.layer_body.top + settings.scroll_y
            for layer in layers:
                y -= AETheme.ROW_HEIGHT
                if y <= height <= y + AETheme.ROW_HEIGHT:
                    return layer, None
                for prop_name in layer.properties:
                    y -= AETheme.SUB_ROW_HEIGHT
                    if y <= height <= y + AETheme.SUB_ROW_HEIGHT:
                        return layer, prop_name
            return None, None

        layer, prop_name = row_at(my)
        if zone == "LAYER_BODY" and is_on_label(mx, layout):
            pointed_at, prop = row_at(my + _FINGER / 2.0 / scale.factor)
            if pointed_at is not None and prop is None and not pointed_at.locked:  # its color can be changed: a hand
                layer, prop_name = pointed_at, None
        return layer, prop_name

    def _apply_property_shortcut(self, prop_name: str, additive: bool = False) -> None:
        """AE-style P/S/R/A/T shortcut: show only this property of the selected layers, or add it to the shown ones."""
        state = get_runtime_state()
        names = list(state.selected_layers)
        for lname, obj in zip(names, find_objects(bpy.context.scene, names)):
            name = shortcut_property(obj, prop_name) if obj is not None else None
            if name is None:
                continue
            is_open, shown = lname in state.expanded_layers, state.visible_props.get(lname)
            if additive and is_open:
                if shown is None:  # with its headings so far: go on from the open transform properties
                    is_visible = TRANSFORM in state.open_groups.get(lname, ())
                    shown = rows_of(obj, TRANSFORM_PROPERTIES) if is_visible else ()
                shown = tuple(other for other in shown if other != name) if name in shown else (*shown, name)
            else:
                shown = () if is_open and shown == (name,) else (name,)
            if shown:
                state.expanded_layers.add(lname)
                state.visible_props[lname] = shown
            else:
                state.expanded_layers.discard(lname)

    def _reveal_animated_properties(self, context: bpy.types.Context) -> None:
        """AE-style 'U' shortcut to reveal only properties that have keyframes."""
        state = get_runtime_state()
        targets = find_objects(context.scene, state.selected_layers) if state.selected_layers else layer_objects(context.scene)
        for obj in targets:
            if obj is None:
                continue
            lname = obj.name_full
            animated = animated_properties(obj)
            if animated:
                state.expanded_layers.add(lname)
                state.visible_props[lname] = animated
            else:
                state.expanded_layers.discard(lname)

    def _delete_keyframes(self, context: bpy.types.Context) -> None:
        scene = context.scene
        chosen = self._chosen_keyframes(scene)
        rows = frames_by_row(chosen)
        if not rows:
            self.report({"INFO"}, "The selected properties have no keyframes")
            return
        count, names = 0, {}
        for (lname, pname), frames in rows.items():
            obj = find_object(scene, lname)
            if obj is not None and delete_property_keyframes(obj, pname, frames):
                count += len(frames)
                names[row_label(obj, pname)] = None
        if not count:
            reason = _why_same(scene, chosen)
            self.report({"INFO"}, reason)
            if reason != _LOCKED_KEYS:
                get_runtime_state().selected_keyframes.clear()
            return
        whose = f" of {', '.join(names)}" if len(names) <= 3 else ""  # they can be out of sight, those of a bone for example
        self.report({"INFO"}, f"Deleted {_amount(count, 'keyframe')}{whose}")
        get_runtime_state().selected_keyframes.clear()
        scene.frame_set(scene.frame_current)
        self._undo_push("AE Timeline: Delete Keyframes")

    def _clear_graph_keyframe_selection(self) -> None:
        """Drop the keyframe selection but keep their properties shown in the graph.

        The graph displays properties that are selected or that own selected keyframes. Keyframes
        selected in the normal view are not backed by a property selection, so clearing them
        directly would make the whole graph vanish; promote their properties first.
        """
        state = get_runtime_state()
        state.selected_props |= {(layer, prop) for layer, prop, _frame in state.selected_keyframes}
        state.selected_keyframes.clear()

    def _deselect_all(self, context: bpy.types.Context) -> None:
        state = get_runtime_state()
        state.selected_layers.clear()
        state.selection_anchor = None
        state.selected_keyframes.clear()
        state.clear_prop_selection()
        select_objects(context, [])

    def _click_layer(self, context: bpy.types.Context, obj: bpy.types.Object, event: bpy.types.Event) -> bool:
        """Press on the name or the bar of a layer. Shift selects all from the last one to this, Ctrl adds or takes away one.

        A layer that is selected already keeps the others selected, so that they can be dragged together. Returns whether
        it is selected now.
        """
        is_selected, one_more = _layer_is_explicit(obj), bool(event.ctrl or event.oskey)
        if one_more and is_selected:
            self._deselect_layer(context, obj)
            return False
        if event.shift and not one_more:
            self._select_layer_range(context, obj)
            return True
        if not is_selected:
            self._select_layer_object(context, obj, additive=one_more)
        get_runtime_state().selection_anchor = obj.name_full
        return True

    def _select_layer_object(self, context: bpy.types.Context, obj: bpy.types.Object, additive: bool = False) -> None:
        """Select only this layer, or this one too. Only the last thing selected counts: its keyframes are not any more."""
        state = get_runtime_state()
        state.paste_to_selection = True
        if not additive:
            state.selected_layers.clear()
            state.clear_prop_selection()
            state.selection_anchor = obj.name_full
        state.selected_keyframes.clear()
        state.selected_layers.add(obj.name_full)
        state.implicit_layers.discard(obj.name_full)
        select_objects(context, [obj], active=obj, extend=additive)

    @staticmethod
    def _deselect_layer(context: bpy.types.Context, obj: bpy.types.Object) -> None:
        state = get_runtime_state()
        state.selected_layers.discard(obj.name_full)
        state.implicit_layers.discard(obj.name_full)
        state.selected_props = {row for row in state.selected_props if row[0] != obj.name_full}
        state.selected_keyframes = {key for key in state.selected_keyframes if key[0] != obj.name_full}
        deselect_object(context, obj)

    def _select_layer_range(self, context: bpy.types.Context, obj: bpy.types.Object) -> None:
        """Select every layer between the last clicked layer (anchor) and ``obj``, inclusive."""
        state = get_runtime_state()
        layers = {layer.name: layer.obj for layer in listed_layers(context)}
        range_names = layer_range_names(list(layers), state.selection_anchor or "", obj.name_full)
        if not range_names:
            # No usable anchor (e.g. after deselecting or deleting the anchor): fall back to plain add
            self._select_layer_object(context, obj, additive=True)
            state.selection_anchor = obj.name_full
            return

        state.paste_to_selection = True
        state.selected_layers.clear()
        state.selected_keyframes.clear()
        state.clear_prop_selection()
        targets = [layers[name] for name in range_names if not is_locked(layers[name])]
        state.selected_layers.update(target.name_full for target in targets)
        select_objects(context, targets, active=obj)

    def _implicit_select_layer(self, context: bpy.types.Context, obj: bpy.types.Object) -> None:
        """Select a layer because one of its properties was selected first (border-only visual)."""
        state = get_runtime_state()
        if _layer_is_explicit(obj):
            return
        state.implicit_layers.add(obj.name_full)
        select_objects(context, [obj], active=obj, extend=True)

    def _select_properties(
        self, context: bpy.types.Context, obj: bpy.types.Object, prop_names: tuple[str, ...], additive: bool
    ) -> None:
        """A click on a property, or on the heading of several."""
        state = get_runtime_state()
        state.paste_to_selection = True
        keys = {(obj.name_full, prop_name) for prop_name in prop_names}
        if additive:
            has_keys = bool(state.selected_keyframes)  # single ones are selected: those of this property go with them
            state.selected_keyframes = {key for key in state.selected_keyframes if key[:2] not in keys}
            if keys <= state.selected_props:
                state.selected_props -= keys
                if not any(k[0] == obj.name_full for k in state.selected_props):
                    state.implicit_layers.discard(obj.name_full)
                return
            if has_keys:
                state.selected_keyframes |= {(*row, key.frame) for row in keys for key in get_property_keyframes(obj, row[1])}
            state.selected_props |= keys
            self._implicit_select_layer(context, obj)
            return

        explicit = _layer_is_explicit(obj)
        state.selected_keyframes.clear()
        state.clear_prop_selection()
        state.selected_props = keys
        if not explicit:
            state.selected_layers.clear()
            state.implicit_layers.add(obj.name_full)
            select_objects(context, [obj], active=obj)

    def _select_single_keyframes(self, scene: bpy.types.Scene) -> None:
        """A selected property stands for its keyframes. Now that others are added, each one is selected on its own."""
        state = get_runtime_state()
        if state.selected_props and not state.selected_keyframes:
            state.selected_keyframes = self._chosen_keyframes(scene)

    def _start_box_select(self, zone: str, mx: float, my: float) -> None:
        state = get_runtime_state()
        state.is_box_selecting = True
        state.box_zone = zone
        state.box_start_x = mx
        state.box_start_y = my
        state.box_end_x = mx
        state.box_end_y = my

    def _apply_box_selection(self, context: bpy.types.Context, layout, settings, additive: bool = False) -> None:
        state = get_runtime_state()
        bx1 = min(state.box_start_x, state.box_end_x)
        bx2 = max(state.box_start_x, state.box_end_x)
        by1 = min(state.box_start_y, state.box_end_y)
        by2 = max(state.box_start_y, state.box_end_y)

        layers = listed_layers(context)
        cursor_y = layout.layer_body.top + settings.scroll_y

        if state.box_zone == "TRACK_BODY" and settings.show_graph_editor:
            g = self._graph_context(context, layout, settings)
            if not additive:
                self._clear_graph_keyframe_selection()
            for ch in g.channels:
                for key in ch.keys:
                    kx, ky = g.to_x(key.frame), g.to_y(key.value)
                    if bx1 <= kx <= bx2 and by1 <= ky <= by2:
                        state.selected_keyframes.add((ch.layer, ch.prop, key.frame))
            return

        if state.box_zone == "TRACK_BODY":
            if additive:
                self._select_single_keyframes(context.scene)
            else:
                state.selected_keyframes.clear()
                state.clear_prop_selection()
            for layer in layers:
                cursor_y -= AETheme.ROW_HEIGHT
                if not layer.expanded:
                    continue
                for prop_name in layer.properties:
                    sub_y = cursor_y - AETheme.SUB_ROW_HEIGHT
                    cursor_y = sub_y
                    sub_cy = sub_y + AETheme.SUB_ROW_HEIGHT * 0.5
                    if by1 <= sub_cy <= by2 and not layer.locked:
                        for kf in layer.keyframes.get(prop_name, []):
                            kx = frame_to_x(kf.frame, layout.track_body.x, settings.scroll_x, settings.pixels_per_frame)
                            if bx1 <= kx <= bx2:
                                state.selected_keyframes.add((layer.name, prop_name, kf.frame))
            return

        if state.box_zone == "LAYER_BODY":
            if not additive:
                state.selected_layers.clear()
                state.selected_keyframes.clear()
                state.clear_prop_selection()
            chosen = []
            for layer in layers:
                row_y = cursor_y - AETheme.ROW_HEIGHT
                cursor_y = row_y
                if row_y + AETheme.ROW_HEIGHT >= by1 and row_y <= by2 and not layer.locked:
                    state.selected_layers.add(layer.name)
                    state.paste_to_selection = True
                    chosen.append(layer.obj)
                if layer.expanded:
                    for prop_name in layer.properties:
                        sub_y = cursor_y - AETheme.SUB_ROW_HEIGHT
                        cursor_y = sub_y
                        if prop_name in layer.groups:
                            continue
                        if sub_y + AETheme.SUB_ROW_HEIGHT >= by1 and sub_y <= by2 and not layer.locked:
                            state.selected_props.add((layer.name, prop_name))
                            if layer.name not in state.selected_layers:
                                state.implicit_layers.add(layer.name)
                                chosen.append(layer.obj)
            select_objects(context, chosen, active=chosen[-1] if chosen else None, extend=additive)

    def _handle_layer_click(
        self, context: bpy.types.Context, layout, settings, mx: float, my: float, event: bpy.types.Event
    ) -> None:
        state = get_runtime_state()
        layer, prop_name = self._row_at(context, layout, settings, "LAYER_BODY", mx, my)
        if layer is None:
            self._start_box_select("LAYER_BODY", mx, my)
            return

        obj, layer_name = layer.obj, layer.name
        target = self._target_at(layout, layer, prop_name, mx)
        part = target[2] if target is not None else None
        frame = int(context.scene.frame_current)
        additive = bool(event.shift or event.ctrl or event.oskey)
        if prop_name in layer.groups:
            self._click_heading(context, layout, settings, layer, prop_name, part, mx, my, additive)
            return

        if isinstance(part, int):  # a blue number: drag to change it, click to type
            if prop_name is None:
                bar = ensure_object_ae_range(obj, context.scene)
                self._press_number(event, target, timing_value(*bar, target[1]))
            else:
                values = layer.values.get(prop_name)
                self._press_number(event, target, values[part], values)
        elif part == "SWITCH":
            change_property(context, obj, prop_name, {0: 0.0 if layer.values.get(prop_name)[0] else 1.0})
            self._undo_push("AE Timeline: Edit Value")
        elif part == "SWATCH":
            state.color_target = (layer_name, prop_name)
            self._popup(bpy.ops.wm.call_panel, name=AE_TIMELINE_PT_color.bl_idname, keep_open=True)
        elif part in {"PREVIOUS", "NEXT"}:
            keys = {key.frame for key in get_property_keyframes(obj, prop_name)}
            neighbour = neighbour_frame(keys, frame, -1 if part == "PREVIOUS" else 1)
            if neighbour is not None:
                self._go_to_frame(context, layout, context.scene.ae_timeline, neighbour)
        elif part in {"KEY", "STOPWATCH"}:
            keys = {key.frame for key in get_property_keyframes(obj, prop_name)}
            if part == "KEY" and frame in keys:  # the one at the playhead
                is_done = delete_property_keyframes(obj, prop_name, {frame})
            elif part == "STOPWATCH" and keys:
                is_done = delete_property_keyframes(obj, prop_name)
                state.selected_keyframes = {key for key in state.selected_keyframes if key[:2] != (layer_name, prop_name)}
            else:
                is_done = insert_property_keyframe(obj, prop_name, frame)
            if is_done:
                self._undo_push(f"AE Timeline: Toggle {'Keyframe' if part == 'KEY' else 'Stopwatch'}")
            else:
                self.report({"INFO"}, _LOCKED_KEYS)
        elif part == "CHAIN":
            obj.ae_timeline.link_scale = not obj.ae_timeline.link_scale
            self._undo_push("AE Timeline: Toggle Scale Link")
        elif part == "ARROW":  # with Ctrl including its headings, as in After Effects
            state.toggle_layer(layer_name, tuple(group.title for group in layer_groups(obj)) if event.ctrl else ())
        elif part in layout.switch_x:
            self._click_switch(context, obj, part, event.alt)
        elif part in {"LABEL", "PARENT", "LIST"}:
            self._open_menu(context, layout, settings.scroll_y, layer_name, part, my, prop_name or "")
        elif part == "WHIP":
            state.whip_source = layer_name
            state.whip_target = None
            state.whip_x, state.whip_y = mx, my
        elif part == "COMMENT":
            self._popup(bpy.ops.ae_timeline.edit_comment, "INVOKE_DEFAULT", layer_name=layer_name)
        elif part == "NAME":  # selects the layer, as in After Effects
            self._begin_layer_drag(context, obj, my, event)
        elif layer.locked:
            if layer.is_linked:
                self.report({"INFO"}, _LINKED)
        elif prop_name is not None and mx > name_x(layout, layer, prop_name) + LAYER_ICON_ROOM:
            self._select_properties(context, obj, (prop_name,), additive)
        elif prop_name is not None or right_column_at(mx, layout) is None:  # those columns do not change the selection
            self._start_box_select("LAYER_BODY", mx, my)

    def _click_heading(
        self, context: bpy.types.Context, layout, settings, layer: LayerItem, title: str, part, mx: float, my: float, additive: bool
    ) -> None:
        """A click on the heading of a group: its arrow, its list, Reset or New, or the name to select what is in it."""
        state = get_runtime_state()
        if part == "ARROW":
            state.toggle_group(layer.name, title, layer.groups[title].rows, layer.is_open(title))
        elif part == "LIST":
            self._open_menu(context, layout, settings.scroll_y, layer.name, part, my, title)
        elif part == "BUTTON" and title == MATERIAL:
            if add_material(layer.obj):
                state.open_groups.setdefault(layer.name, set()).add(title)
                self._undo_push("AE Timeline: New Material")
        elif part == "BUTTON":
            reset_transform(context, layer.obj)
            self._undo_push("AE Timeline: Reset Transform")
        elif layer.locked or mx <= layout.col2_x + LAYER_ICON_ROOM or not layer.rows_in(title):
            self._start_box_select("LAYER_BODY", mx, my)
        else:
            self._select_properties(context, layer.obj, layer.rows_in(title), additive)

    def _begin_layer_drag(self, context, obj: bpy.types.Object, my: float, event: bpy.types.Event) -> None:
        """Press on a layer name: select it and get ready to drag the selection up or down."""
        state = get_runtime_state()
        # If the mouse is released without moving, only this layer stays selected
        keep_selection = _layer_is_explicit(obj) and not (event.shift or event.ctrl or event.oskey)
        if not self._click_layer(context, obj, event):
            return
        state.layer_drag_anchor = obj.name_full
        state.layer_drag_names = {o.name_full for o in self._selected_layer_objects(context.scene) if _layer_is_explicit(o)} | {obj.name_full}
        state.layer_drag_select_on_click = keep_selection
        state.layer_drag_moved = False
        state.layer_drag_y = my
        state.drag_start_y = my

    def _finish_layer_drag(self, context, layout, settings, my: float) -> None:
        state = get_runtime_state()
        if state.layer_drag_moved:
            layers = listed_layers(context)
            insert_at, _gap_y = layer_drop_target(
                my, layer_block_heights(layers), layout.layer_body.top + settings.scroll_y
            )
            names = [obj.name_full for obj in sort_by_stack_order(context.scene.objects)]
            insert_at = full_insert_index(names, [layer.name for layer in layers], insert_at)
            new_names = reorder_names(names, state.layer_drag_names, insert_at)
            if new_names != names:
                apply_stack_order(context.scene, new_names)
                self._undo_push("AE Timeline: Reorder Layers")
        elif state.layer_drag_select_on_click:
            obj = find_object(context.scene, state.layer_drag_anchor)
            if obj is not None:
                self._select_layer_object(context, obj)
        state.clear_layer_drag()
        self._set_cursor(context, "")

    @staticmethod
    def _key_at(obj: bpy.types.Object, prop_name: str, layout, settings, mx: float) -> tuple[str, str, int] | None:
        """The keyframe icon under the pointer in a property row."""
        for key in get_property_keyframes(obj, prop_name):
            if abs(mx - frame_to_x(key.frame, layout.track_body.x, settings.scroll_x, settings.pixels_per_frame)) <= 9.0:
                return obj.name_full, prop_name, key.frame
        return None

    def _handle_track_click(
        self,
        context: bpy.types.Context,
        layout,
        mx: float,
        my: float,
        settings,
        event: bpy.types.Event,
    ) -> None:
        state = get_runtime_state()
        layer, prop_name = self._row_at(context, layout, settings, "TRACK_BODY", mx, my)
        if layer is None:
            self._start_box_select("TRACK_BODY", mx, my)
            return

        obj, layer_name = layer.obj, layer.name
        if layer.locked:  # neither its bar nor its keyframes can be grabbed
            if layer.is_linked:
                self.report({"INFO"}, _LINKED)
            self._start_box_select("TRACK_BODY", mx, my)
            return

        # Sub-row keyframe click & drag (or box-select when clicking empty space)
        if prop_name is not None:
            hit_kf = self._key_at(obj, prop_name, layout, settings, mx)
            if hit_kf is not None:
                if event.shift:
                    self._select_single_keyframes(context.scene)
                    if hit_kf in state.selected_keyframes:
                        state.shift_clicked_key = hit_kf
                    else:
                        state.selected_keyframes.add(hit_kf)
                elif hit_kf not in state.selected_keyframes:
                    state.selected_keyframes = {hit_kf}
                    state.clear_prop_selection()
                state.is_dragging_keyframes = True
                state.drag_start_x = mx
                self._begin_key_drag(context)
                self._begin_snap(context, (hit_kf[2],))
            else:
                self._start_box_select("TRACK_BODY", mx, my)
            return

        marker = self._marker_at(context, layout, settings, mx, my)
        if marker is not None:
            self._click_marker(context, *marker, event, mx)
            return

        # Parent layer duration bar click & drag (or box-select outside bar)
        frame_in, frame_out = ensure_object_ae_range(obj, context.scene)
        bar_x1 = frame_to_x(frame_in, layout.track_body.x, settings.scroll_x, settings.pixels_per_frame)
        bar_x2 = frame_to_x(frame_out, layout.track_body.x, settings.scroll_x, settings.pixels_per_frame)

        bar_mode = bar_hit_mode(mx, bar_x1, bar_x2)
        if bar_mode is not None:
            state.drag_bar_select_on_click = _layer_is_explicit(obj) and not (event.shift or event.ctrl or event.oskey)
            if not self._click_layer(context, obj, event):
                return
            state.drag_bar_targets = {}
            if bar_mode == "MOVE":
                group = [target for target in self._selected_layer_objects(context.scene) if _layer_is_explicit(target)]
                for target in dict.fromkeys((obj, *group)):
                    state.drag_bar_targets[target.name_full] = ensure_object_ae_range(target, context.scene)
            state.drag_bar_layer = layer_name
            state.drag_start_x = mx
            state.drag_initial_frame_in = frame_in
            state.drag_initial_frame_out = frame_out
            state.drag_bar_mode = bar_mode
            state.drag_bar_last_delta = 0
            edges = {"TRIM_IN": (frame_in,), "TRIM_OUT": (frame_out,)}.get(bar_mode, (frame_in, frame_out))
            self._begin_snap(context, edges, moving_layers=state.drag_bar_targets or {layer_name})
        else:
            self._start_box_select("TRACK_BODY", mx, my)

    def cancel(self, context: bpy.types.Context) -> None:
        """Called by Blender when it ends the operator itself (file load, closed window)."""
        self._stop_timer(context)
        state = get_runtime_state()
        if self._run_id == state.run_id:
            state.is_running = False
            state.reset_interactions()
            state.cursor_kind = ""
            schedule_resume()  # its window was closed: go on in another one, or close properly

    def _restart(self, context: bpy.types.Context) -> set[str]:
        """Blender detaches a modal operator from its area when another workspace is shown, for good.

        So this run ends, and a new one starts where the timeline is visible (again).
        """
        state = get_runtime_state()
        self._set_cursor(context, "")
        state.is_running = False
        state.reset_interactions()
        schedule_resume()
        return {"FINISHED", "PASS_THROUGH"}

    def _cleanup(self, context: bpy.types.Context) -> None:
        state = get_runtime_state()
        self._set_cursor(context, "")
        state.is_running = False
        state.reset_interactions()
        tag_editors()


class AE_TIMELINE_OT_toggle_separate_dimensions(bpy.types.Operator):
    """Split Position into independent X / Y / Z Position properties (After Effects)."""

    bl_idname = "ae_timeline.toggle_separate_dimensions"
    bl_label = "Separate Dimensions"
    bl_options = {"UNDO", "INTERNAL"}

    layer_name: bpy.props.StringProperty(name="Layer", default="")

    def execute(self, context: bpy.types.Context):
        obj = find_object(context.scene, self.layer_name)
        if obj is None:
            return {"CANCELLED"}

        obj.ae_timeline.separate_position = not obj.ae_timeline.separate_position

        # Selections that point at the old Position rows no longer exist
        state = get_runtime_state()
        position_rows = {"Position", *SEPARATED_POSITION}
        state.selected_props = {
            k for k in state.selected_props if not (k[0] == obj.name_full and k[1] in position_rows)
        }
        state.selected_keyframes = {
            k for k in state.selected_keyframes if not (k[0] == obj.name_full and k[1] in position_rows)
        }
        save_selection(context)
        tag_editors()
        return {"FINISHED"}


class AE_TIMELINE_PT_color(bpy.types.Panel):
    """Color of a property, like the color picker of After Effects"""

    bl_idname = "AE_TIMELINE_PT_color"
    bl_label = "Color"
    bl_space_type = "NODE_EDITOR"
    bl_region_type = "WINDOW"
    bl_options = {"INSTANCED"}

    def draw(self, context: bpy.types.Context) -> None:
        settings = context.scene.ae_timeline
        self.layout.template_color_picker(settings, "picked_color", value_slider=True)
        self.layout.prop(settings, "picked_color", text="")


class AE_TIMELINE_MT_columns(bpy.types.Menu):
    """Choose the columns of the layer panel."""

    bl_idname = "AE_TIMELINE_MT_columns"
    bl_label = "Columns"

    def draw(self, context: bpy.types.Context) -> None:
        settings = context.scene.ae_timeline
        for column in COLUMNS:
            if column.key == "NAME":
                row = self.layout.row()
                row.enabled = False
                row.label(text=column.title, icon="CHECKBOX_HLT")
            else:
                self.layout.prop(settings, column.setting)


class AE_TIMELINE_MT_header(bpy.types.Menu):
    """Right click menu of the column headers."""

    bl_idname = "AE_TIMELINE_MT_header"
    bl_label = "Timeline Columns"

    def draw(self, _context) -> None:
        column = next((c for c in HIDEABLE if c.key == get_runtime_state().header_column), None)
        row = self.layout.row()
        row.enabled = column is not None
        op = row.operator("ae_timeline.hide_column", text="Hide This")
        op.column = column.key if column is not None else ""
        self.layout.separator()
        self.layout.menu(AE_TIMELINE_MT_columns.bl_idname)
        self.layout.operator("ae_timeline.reset_columns")


class AE_TIMELINE_OT_hide_column(bpy.types.Operator):
    """Hide this column. Bring it back with a right click on the headers, under Columns."""

    bl_idname = "ae_timeline.hide_column"
    bl_label = "Hide Column"
    bl_options = {"UNDO", "INTERNAL"}

    column: bpy.props.StringProperty(name="Column", default="")

    def execute(self, context: bpy.types.Context):
        column = next((c for c in HIDEABLE if c.key == self.column), None)
        if column is None:
            return {"CANCELLED"}
        setattr(context.scene.ae_timeline, column.setting, False)
        return {"FINISHED"}


class AE_TIMELINE_OT_reset_columns(bpy.types.Operator):
    """Show the columns the timeline starts with, at their normal place and width."""

    bl_idname = "ae_timeline.reset_columns"
    bl_label = "Reset Columns"
    bl_options = {"UNDO", "INTERNAL"}

    def execute(self, context: bpy.types.Context):
        settings = context.scene.ae_timeline
        for name in (
            *(column.setting for column in HIDEABLE), "col_switch_w", "col_num_w", "column_order", "column_widths",
        ):
            settings.property_unset(name)
        tag_editors()
        return {"FINISHED"}


class AE_TIMELINE_OT_layer(LayerActions, bpy.types.Operator):
    """Do this with the selected layers"""

    bl_idname = "ae_timeline.layer"
    bl_label = "Layer"
    bl_options = {"INTERNAL"}  # every action makes its own undo step

    action: bpy.props.StringProperty(name="Action", default="")
    label: bpy.props.IntProperty(name="Label", default=0)

    def execute(self, context: bpy.types.Context):
        obj = find_object(context.scene, get_runtime_state().context_layer or "")
        if self.action in {"VALUE_GRAPH", "SPEED_GRAPH"}:
            context.scene.ae_timeline.graph_speed = self.action == "SPEED_GRAPH"
            return {"FINISHED"}
        if self.action in _EASINGS:
            return {"FINISHED"} if self._set_interpolation(context, self.action) else {"CANCELLED"}
        if self.action in _LAYER_ACTIONS:
            return {"FINISHED"} if self._layer_action(context, self.action) else {"CANCELLED"}
        if obj is None:
            return {"CANCELLED"}
        if self.action in {"EYE", "SOLO", "LOCK", "SHY"}:
            self._click_switch(context, obj, self.action, False)
        elif self.action == "LABEL":
            self._set_label(context.scene, obj.name_full, self.label)
        elif self.action == "MARKER":
            self._add_markers(context)
        elif self.action == "UNPARENT":
            if _change_parent(context, obj.name_full, None):
                self._undo_push("AE Timeline: Parent Layers")
        else:
            return {"CANCELLED"}
        tag_editors()
        return {"FINISHED"}


def _layer_item(layout, text: str, action: str, icon: str = "NONE", **props) -> None:
    op = layout.operator("ae_timeline.layer", text=text, icon=icon)
    op.action = action
    for name, value in props.items():
        setattr(op, name, value)


class AE_TIMELINE_MT_layer_label(bpy.types.Menu):
    bl_idname = "AE_TIMELINE_MT_layer_label"
    bl_label = "Label"

    def draw(self, context: bpy.types.Context) -> None:
        obj = find_object(context.scene, get_runtime_state().context_layer or "")
        current = obj.ae_timeline.label if obj is not None else -1
        for number, name in enumerate(("Automatic", *(name for name, _color in LABELS))):
            _layer_item(self.layout, name, "LABEL", "RADIOBUT_ON" if number == current else "RADIOBUT_OFF", label=number)
            if number == 0:
                self.layout.separator()


class AE_TIMELINE_MT_layer_arrange(bpy.types.Menu):
    bl_idname = "AE_TIMELINE_MT_layer_arrange"
    bl_label = "Arrange"

    def draw(self, _context) -> None:
        _layer_item(self.layout, "Bring to Front  (Ctrl+Shift+])", "FRONT")
        _layer_item(self.layout, "Bring Forward  (Ctrl+])", "FORWARD")
        _layer_item(self.layout, "Send Backward  (Ctrl+[)", "BACKWARD")
        _layer_item(self.layout, "Send to Back  (Ctrl+Shift+[)", "BACK")


class AE_TIMELINE_OT_keyframe_velocity(LayerActions, bpy.types.Operator):
    """Type the exact speed and influence of the selected keyframes"""

    bl_idname = "ae_timeline.keyframe_velocity"
    bl_label = "Keyframe Velocity"
    bl_options = {"INTERNAL"}  # makes its own undo step

    in_speed: bpy.props.FloatVectorProperty(name="Speed", size=3, precision=3, step=100)
    out_speed: bpy.props.FloatVectorProperty(name="Speed", size=3, precision=3, step=100)
    in_influence: bpy.props.FloatProperty(
        name="Influence", description="Part of the way from the previous keyframe over which this speed is felt",
        default=33.333, min=0.1, max=100.0, precision=2, subtype="PERCENTAGE",
    )
    out_influence: bpy.props.FloatProperty(
        name="Influence", description="Part of the way to the next keyframe over which this speed is felt",
        default=33.333, min=0.1, max=100.0, precision=2, subtype="PERCENTAGE",
    )
    continuous: bpy.props.BoolProperty(
        name="Continuous", description="Leave with the same speed as the keyframe is reached", default=False,
    )

    @staticmethod
    def _keys(scene: bpy.types.Scene) -> list[tuple[str, str, int]]:
        """The selected keyframes this can change: those of one kind of property, earliest first. No bones, they have many."""
        selected = get_runtime_state().selected_keyframes
        rows = {
            row for row in {key[:2] for key in selected}
            if (obj := find_object(scene, row[0])) is not None and not is_locked(obj) and not is_bone(row[1])
        }
        keys = sorted((key for key in selected if key[:2] in rows), key=lambda key: (key[2], key[0], key[1]))
        return [key for key in keys if key[1] == keys[0][1]]

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event):
        scene = context.scene
        keys = self._keys(scene)
        found = {row: key_velocities(scene, *row, frames, frame_rate(scene)) for row, frames in frames_by_row(keys).items()}
        velocities = [(key, sides) for key in keys if (sides := found[key[:2]][key[2]])]
        if not velocities:
            is_bone_key = not keys and get_runtime_state().selected_bones()
            hint = "This is for single properties, not for bones" if is_bone_key else "Select a keyframe with movement before or after it"
            self.report({"INFO"}, hint)
            return {"CANCELLED"}
        # Prefer a key with both sides; else each side comes from a key that has it, so nothing unseen is applied
        self._shown, sides = max(velocities, key=lambda item: len(item[1]))
        for _key, other in velocities:
            sides = {**other, **sides}
        self._sides = sides
        self._count = len(keys)
        for side, speed, influence in (("L", "in_speed", "in_influence"), ("R", "out_speed", "out_influence")):
            if side in sides:
                values = sides[side].speeds
                setattr(self, speed, (*values, 0.0, 0.0, 0.0)[:3])
                setattr(self, influence, sides[side].influence * 100.0)
        self.continuous = len(sides) == 2 and all(map(is_joined, sides["L"].speeds, sides["R"].speeds))
        return context.window_manager.invoke_props_dialog(self, width=320)

    def check(self, _context) -> bool:
        if self.continuous and tuple(self.out_speed) != tuple(self.in_speed):
            self.out_speed = self.in_speed
        return True

    def draw(self, context: bpy.types.Context) -> None:
        layer, prop, frame = self._shown
        obj = find_object(context.scene, layer)
        spec = row_spec(obj, prop)
        layout = self.layout
        more = f"  (+{self._count - 1} more)" if self._count > 1 else ""
        layout.label(text=f"{layer}: {row_label(obj, prop)}, frame {frame}{more}")
        unit = (spec.suffix.strip() or "units") + " per second"
        both = len(self._sides) == 2
        for side, title, speed, influence in (
            ("L", "Incoming Velocity", "in_speed", "in_influence"), ("R", "Outgoing Velocity", "out_speed", "out_influence"),
        ):
            box = layout.box()
            box.label(text=title)
            if side not in self._sides:
                box.label(text="No movement on this side")
                continue
            column = box.column(align=True)
            speeds = column.column(align=True)
            speeds.enabled = not (side == "R" and both and self.continuous)
            count = len(self._sides[side].speeds)
            for index in range(count):
                axis = f" {('RGB' if spec.kind == 'COLOR' else 'XYZ')[index]}" if count > 1 else ""
                speeds.prop(self, speed, index=index, text=f"Speed{axis} ({unit})")
            column.prop(self, influence)
        if both:
            layout.prop(self, "continuous")

    def execute(self, context: bpy.types.Context):
        scene = context.scene
        fps = frame_rate(scene)
        changed = 0
        for (layer, prop), frames in frames_by_row(self._keys(scene)).items():
            wanted: dict[int, dict[str, KeyVelocity]] = {frame: {} for frame in frames}
            for frame, present in key_velocities(scene, layer, prop, frames, fps).items():
                for side, velocity in present.items():
                    count = len(velocity.speeds)
                    speeds = self.in_speed if side == "L" or (self.continuous and len(present) == 2) else self.out_speed
                    influence = self.in_influence if side == "L" else self.out_influence
                    wanted[frame][side] = KeyVelocity(tuple(speeds)[:count], influence / 100.0)
            changed += set_key_velocities(scene, layer, prop, wanted, fps)
        if not changed:
            return {"CANCELLED"}
        scene.frame_set(scene.frame_current)
        self._undo_push("AE Timeline: Keyframe Velocity")
        tag_editors()
        return {"FINISHED"}


class AE_TIMELINE_MT_keyframe(bpy.types.Menu):
    """Right click menu of a keyframe"""

    bl_idname = "AE_TIMELINE_MT_keyframe"
    bl_label = "Keyframe"

    def draw(self, context: bpy.types.Context) -> None:
        for mode, text in (
            ("EASE", "Easy Ease  (F9)"), ("EASE_IN", "Easy Ease In  (Shift+F9)"),
            ("EASE_OUT", "Easy Ease Out  (Ctrl+Shift+F9)"), ("LINEAR", "Linear"), ("HOLD", "Hold  (Ctrl+Alt+H)"),
        ):
            _layer_item(self.layout, text, mode)
        if AE_TIMELINE_OT_keyframe_velocity._keys(context.scene) or not get_runtime_state().selected_keyframes:
            self.layout.separator()
            self.layout.operator("ae_timeline.keyframe_velocity", text="Keyframe Velocity...  (Ctrl+Shift+K)")


class AE_TIMELINE_MT_graph(bpy.types.Menu):
    """Right click menu of the graph editor"""

    bl_idname = "AE_TIMELINE_MT_graph"
    bl_label = "Graph Editor"

    def draw(self, context: bpy.types.Context) -> None:
        is_speed = context.scene.ae_timeline.graph_speed
        for text, action, is_on in (
            ("Edit Value Graph", "VALUE_GRAPH", not is_speed), ("Edit Speed Graph", "SPEED_GRAPH", is_speed),
        ):
            _layer_item(self.layout, text, action, "RADIOBUT_ON" if is_on else "RADIOBUT_OFF")
        self.layout.separator()
        AE_TIMELINE_MT_keyframe.draw(self, context)


class AE_TIMELINE_MT_layer(bpy.types.Menu):
    """Right click menu of a layer"""

    bl_idname = "AE_TIMELINE_MT_layer"
    bl_label = "Layer"

    def draw(self, context: bpy.types.Context) -> None:
        layout = self.layout
        obj = find_object(context.scene, get_runtime_state().context_layer or "")
        if obj is None:
            return
        ae = obj.ae_timeline
        if is_linked(obj):
            layout.label(text="Linked from another file", icon="LINKED")
            return
        if obj.hide_select:
            _layer_item(layout, "Unlock", "LOCK", "LOCKED")
            _layer_item(layout, "Unlock All Layers  (Ctrl+Shift+L)", "UNLOCK_ALL")
            return
        layout.operator("ae_timeline.rename_layer", text="Rename...  (Enter)").layer_name = obj.name_full
        _layer_item(layout, "Duplicate  (Ctrl+D)", "DUPLICATE")
        _layer_item(layout, "Split at Playhead  (Ctrl+Shift+D)", "SPLIT")
        _layer_item(layout, "Delete  (Del)", "DELETE")
        layout.separator()
        for text, action, is_on in (
            ("Visible  (Ctrl+Alt+Shift+V)", "EYE", ae.enabled), ("Solo", "SOLO", ae.solo),
            ("Lock  (Ctrl+L)", "LOCK", False), ("Shy", "SHY", ae.shy),
        ):
            _layer_item(layout, text, action, "CHECKBOX_HLT" if is_on else "CHECKBOX_DEHLT")
        layout.separator()
        layout.menu(AE_TIMELINE_MT_layer_label.bl_idname)
        layout.menu(AE_TIMELINE_MT_layer_arrange.bl_idname)
        layout.separator()
        _layer_item(layout, "Add Marker  (Ctrl+8)", "MARKER")
        layout.operator("ae_timeline.edit_comment", text="Comment...").layer_name = obj.name_full
        if obj.parent is not None:
            _layer_item(layout, "Remove Parent", "UNPARENT")


class AE_TIMELINE_OT_rename_layer(bpy.types.Operator):
    """Change the name of a layer (and its object)"""

    bl_idname = "ae_timeline.rename_layer"
    bl_label = "Rename Layer"
    bl_options = {"UNDO", "INTERNAL"}

    layer_name: bpy.props.StringProperty(name="Layer", default="", options={"HIDDEN"})
    new_name: bpy.props.StringProperty(name="Name", default="")

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event):
        if find_object(context.scene, self.layer_name) is None:
            return {"CANCELLED"}
        self.new_name = self.layer_name
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, _context) -> None:
        self.layout.activate_init = True  # type the name right away
        self.layout.prop(self, "new_name")

    def execute(self, context: bpy.types.Context):
        obj = find_object(context.scene, self.layer_name)
        if obj is None or is_linked(obj) or not self.new_name.strip():
            return {"CANCELLED"}
        obj.name = self.new_name.strip()
        place_new_layers(context.scene)  # what is remembered about the layer follows its name
        save_selection(context)
        tag_editors()
        return {"FINISHED"}


class AE_TIMELINE_OT_edit_comment(bpy.types.Operator):
    """Change the comment of a layer."""

    bl_idname = "ae_timeline.edit_comment"
    bl_label = "Layer Comment"
    bl_options = {"UNDO", "INTERNAL"}

    layer_name: bpy.props.StringProperty(name="Layer", default="", options={"HIDDEN"})
    comment: bpy.props.StringProperty(name="Comment", default="")

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event):
        obj = find_object(context.scene, self.layer_name)
        if obj is None:
            return {"CANCELLED"}
        self.comment = obj.ae_timeline.comment
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, _context) -> None:
        self.layout.activate_init = True  # type the comment right away
        self.layout.prop(self, "comment")

    def execute(self, context: bpy.types.Context):
        obj = find_object(context.scene, self.layer_name)
        if obj is None:
            return {"CANCELLED"}
        obj.ae_timeline.comment = self.comment
        tag_editors()
        return {"FINISHED"}


class AE_TIMELINE_OT_edit_marker(bpy.types.Operator):
    """Change the comment and the frame of a layer marker."""

    bl_idname = "ae_timeline.edit_marker"
    bl_label = "Layer Marker"
    bl_options = {"UNDO", "INTERNAL"}

    layer_name: bpy.props.StringProperty(name="Layer", default="", options={"HIDDEN"})
    index: bpy.props.IntProperty(name="Marker", default=0, options={"HIDDEN"})
    comment: bpy.props.StringProperty(name="Comment", default="")
    frame: bpy.props.IntProperty(name="Frame", default=0, min=0)

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event):
        marker = _find_marker(context.scene, self.layer_name, self.index)
        if marker is None:
            return {"CANCELLED"}
        self.comment, self.frame = marker.comment, marker.frame
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, _context) -> None:
        self.layout.activate_init = True  # type the comment right away
        self.layout.prop(self, "comment")
        self.layout.prop(self, "frame")

    def execute(self, context: bpy.types.Context):
        marker = _find_marker(context.scene, self.layer_name, self.index)
        if marker is None:
            return {"CANCELLED"}
        marker.comment, marker.frame = self.comment, self.frame
        tag_editors()
        return {"FINISHED"}


class AE_TIMELINE_OT_delete_marker(bpy.types.Operator):
    """Delete one marker of a layer, or all of them."""

    bl_idname = "ae_timeline.delete_marker"
    bl_label = "Delete Layer Marker"
    bl_options = {"UNDO", "INTERNAL"}

    layer_name: bpy.props.StringProperty(name="Layer", default="")
    index: bpy.props.IntProperty(name="Marker", default=-1)  # -1 = all

    def execute(self, context: bpy.types.Context):
        obj = find_object(context.scene, self.layer_name)
        if obj is None:
            return {"CANCELLED"}
        markers = obj.ae_timeline.markers
        going = range(len(markers)) if self.index < 0 else (self.index,)
        if not all([remove_marker(obj.ae_timeline, index) for index in reversed(going)]):
            self.report({"INFO"}, _FOREIGN_MARKER)
        tag_editors()
        return {"FINISHED"}


CLASSES = (
    AE_TIMELINE_OT_canvas_modal,
    AE_TIMELINE_OT_activate_editor,
    AE_TIMELINE_OT_toggle_separate_dimensions,
    AE_TIMELINE_PT_color,
    AE_TIMELINE_MT_columns,
    AE_TIMELINE_MT_header,
    AE_TIMELINE_OT_hide_column,
    AE_TIMELINE_OT_reset_columns,
    AE_TIMELINE_OT_edit_comment,
    AE_TIMELINE_OT_layer,
    AE_TIMELINE_OT_rename_layer,
    AE_TIMELINE_MT_layer_label,
    AE_TIMELINE_MT_layer_arrange,
    AE_TIMELINE_MT_layer,
    AE_TIMELINE_OT_keyframe_velocity,
    AE_TIMELINE_MT_keyframe,
    AE_TIMELINE_MT_graph,
    AE_TIMELINE_OT_edit_marker,
    AE_TIMELINE_OT_delete_marker,
)


def _register_keymap() -> None:
    wm = bpy.context.window_manager
    kc = wm.keyconfigs.addon
    if kc is None:
        return
    km = kc.keymaps.new(name="Node Editor", space_type="NODE_EDITOR")
    kmi = km.keymap_items.new("ae_timeline.activate_editor", type="MOUSEMOVE", value="ANY")
    _ADDON_KEYMAPS.append((km, kmi))


def _unregister_keymap() -> None:
    for km, kmi in _ADDON_KEYMAPS:
        km.keymap_items.remove(kmi)
    _ADDON_KEYMAPS.clear()


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    _register_keymap()
    for handlers, callback in _app_handlers():
        if callback not in handlers:
            handlers.append(callback)


def unregister() -> None:
    _unregister_keymap()
    for handlers, callback in _app_handlers():
        if callback in handlers:
            handlers.remove(callback)
    for timer in (_resume_timeline, _wake_up):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
    for scene in getattr(bpy.data, "scenes", ()):
        if scene.ae_timeline.is_active:
            restore_scene_layer_visibility(scene)
            scene.ae_timeline.is_active = False
    while _TIMERS:
        bpy.context.window_manager.event_timer_remove(_TIMERS.pop())
    state = get_runtime_state()
    state.play_start_frame = None
    if state.cursor_kind and bpy.context.window is not None:
        bpy.context.window.cursor_modal_restore()
    state.cursor_kind = ""
    state.is_running = state.is_resting = False
    state.reset_interactions()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
