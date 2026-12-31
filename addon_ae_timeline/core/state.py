"""Transient runtime state for the AE Timeline canvas and modal interactions."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from .channels import is_bone
from .key_drag import frames_by_row

# Something in the timeline to press: (layer, property or column, name of the button or index of the number)
Target = tuple[str, str, str | int]
TIME_NUMBER: Target = ("", "TIME", 0)  # the timecode, as a number to drag or type like the values of a layer


@dataclass
class TimelineRuntimeState:
    """Interaction state that is not saved with the file."""

    is_running: bool = False
    host_area: int = 0              # area the running operator belongs to
    run_id: int = 0                  # changes with every start; an older modal operator then stops itself
    known_layers: dict[int, dict[int, str]] = field(default_factory=dict)  # scene -> its objects: {session id: name}
    names_before_undo: dict[int, str] = field(default_factory=dict)
    is_resting: bool = False         # ended for a moment only, see _REST_EVERY
    changes: int = 0                 # goes up with every change of something the timeline shows, see tag_editors
    comes_with_frame: bool = False   # Blender shows a change together with a new frame, see _before_frame_change
    known_range: tuple | None = None  # (what it depends on, first and last frame), see timeline_range
    known_groups: tuple | None = None  # (what it depends on, groups of the open layers), see listed_layers
    checked_visibility: tuple | None = None  # what was the case when all layers were looked at, see _follow_frame
    timed_layers: tuple[str, ...] = ()       # those that can come and go when only the frame changes
    visibility_paused: bool = False  # True while an operation shows hidden objects for a moment
    hidden_linked: dict[int, tuple[bool, bool]] = field(default_factory=dict)  # see show_linked
    left_unfaded: frozenset = frozenset()  # materials that the last undo disconnected, see refresh_opacity
    is_scrubbing: bool = False
    playhead_range: tuple[int, int] = (0, 0)  # where a drag can put the playhead
    play_start_frame: int | None = None  # frame where the running playback began
    is_panning: bool = False
    is_dragging_splitter: bool = False
    drag_col: int = 0               # 1 / 2 while a header column line is dragged
    drag_initial_col_w: float = 0.0
    resize_column: str | None = None    # column whose right edge is dragged
    move_column: str | None = None      # column whose header is pressed or dragged
    move_column_x: float | None = None  # pointer while it is dragged, None before the mouse moved
    is_dragging_keyframes: bool = False
    is_box_selecting: bool = False
    box_zone: str = ""
    splitter_grip: str = ""  # "SPLITTER" or "COLUMN_DIVIDER": which grip started the sidebar drag
    cursor_kind: str = ""    # window modal cursor currently applied ("" = default)
    box_start_x: float = 0.0
    box_start_y: float = 0.0
    box_end_x: float = 0.0
    box_end_y: float = 0.0

    # Dragging or typing a blue number
    is_dragging_value: bool = False
    value_target: Target | None = None
    value_start: float = 0.0
    value_start_all: tuple[float, ...] = ()  # all components of the property when the drag started
    value_travel: float = 0.0  # distance the pointer went
    value_change: float = 0.0  # what it counts for: more with Shift, less with Ctrl
    value_moved: bool = False
    editing_value: Target | None = None
    edit_text: str = ""
    edit_start: str = ""  # its text when it was opened
    edit_is_selected: bool = False  # all of it, so the first key replaces it

    # Search box: only layers whose name contains the text are listed
    search_text: str = ""
    is_editing_search: bool = False

    # Work area bar ("TRIM_IN", "TRIM_OUT", "MOVE" or "") and zoom slider
    work_area_drag: str = ""
    work_area_initial: tuple[int, int] = (1, 250)
    is_dragging_zoom: bool = False
    scroll_drag: str = ""  # "SCROLL_X" / "SCROLL_Y" while a scroll bar is dragged
    # What there is to scroll through, as of the last redraw
    layers_height: float = 0.0
    frame_span: tuple[int, int] | None = None

    # Graph Editor drag: "", "MOVE", "SCALE" or "HANDLE"
    graph_drag: str = ""
    graph_view_lock: tuple[float, float] | None = None  # frozen (vmin, vmax) while dragging
    graph_handle_info: tuple | None = None               # (channel, point_index, side)
    graph_box_handle: str = ""
    graph_speed_drag: tuple = ()  # what a drag in the speed graph started with, see _begin_speed_drag
    graph_axis: str = ""          # "X" (time) or "Y" (speed) once a key is dragged in the speed graph
    graph_anchor: tuple[float, float] = (0.0, 0.0)       # screen anchor for scaling
    graph_start: tuple[float, float] = (0.0, 0.0)        # mouse position at drag start
    graph_moved: bool = False
    graph_edited: bool = False  # a click already changed the curve (Alt + click on a handle)
    graph_auto_height: bool = True  # fit the value axis to the shown curves (AE auto-zoom graph height)
    graph_manual_view: tuple[float, float] | None = None  # value range used when auto-height is off

    # Layer duration bar drag state ("MOVE", "TRIM_IN", "TRIM_OUT", or None)
    drag_bar_layer: str | None = None
    drag_bar_mode: str | None = None
    drag_initial_frame_in: int = 1
    drag_initial_frame_out: int = 250
    drag_bar_last_delta: int = 0  # frames the layer's keyframes already followed
    drag_bar_targets: dict[str, tuple[int, int]] = field(default_factory=dict)  # layer -> initial (in, out) of every layer moved together
    drag_bar_select_on_click: bool = False  # plain click inside a multi-selection

    # Layer reorder drag (dragging a layer name up or down)
    layer_drag_anchor: str | None = None  # layer under the pointer when the drag started
    layer_drag_names: set[str] = field(default_factory=set)  # every layer being moved
    layer_drag_moved: bool = False  # False while it is still just a click
    layer_drag_y: float = 0.0
    layer_drag_select_on_click: bool = False  # plain click inside a multi-selection

    # Parent pick whip drag
    whip_source: str | None = None  # layer whose pick whip is being dragged
    whip_target: str | None = None  # layer under the pointer that can become the parent
    whip_x: float = 0.0
    whip_y: float = 0.0

    # Dragged layer marker: (layer, marker index, frame when the drag started)
    drag_marker: tuple[str, int, int] | None = None

    # Dropdown of the parent box or the label color
    context_layer: str | None = None  # layer whose right click menu was opened
    header_column: str | None = None  # column under the pointer when the header menu was opened
    menu_kind: str = "PARENT"  # "LABEL", or "LIST" of a heading or property
    menu_row: str = ""         # that heading or property
    menu_layer: str | None = None  # layer whose dropdown is open
    menu_anchor: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)  # x, y, w, h of its box
    menu_hover: int | None = None
    menu_scroll: float = 0.0

    # Keyframe drag state (timeline and graph editor)
    drag_kf_last_delta: int = 0
    drag_curves: list = field(default_factory=list)  # the F-Curves as they were when the drag started
    drag_selection: set[tuple[str, str, int]] = field(default_factory=set)  # selected keys at that time

    # Snapping while Shift is held: frames of what is dragged, and the frames it can snap to
    snap_edges: tuple[int, ...] = ()
    snap_targets: frozenset[int] = frozenset()
    shift_clicked_key: tuple[str, str, int] | None = None  # deselected on release unless it was dragged

    color_target: tuple[str, str] | None = None  # (layer, property) the color picker was opened for

    key_clipboard: Any = None         # KeyClipboard of the copied keyframes
    layer_clipboard: Any = None       # LayerClipboard. Only one of the two is there: what was copied last
    paste_to_selection: bool = False  # a layer was selected since copying: paste there, not where they came from

    drag_start_x: float = 0.0
    drag_start_y: float = 0.0
    drag_initial_scroll_x: float = 0.0
    drag_initial_scroll_y: float = 0.0
    drag_initial_split_ratio: float = 0.38

    # What the pointer is on
    hovered_zone: str = "NONE"
    hovered_layer_name: str | None = None
    hovered: Target | None = None
    expanded_layers: set[str] = field(default_factory=set)
    open_groups: dict[str, set[str]] = field(default_factory=dict)  # layer -> its open headings
    # Layers that show only these properties, after one of the shortcuts P, S, R, T, A or U
    visible_props: dict[str, tuple[str, ...]] = field(default_factory=dict)
    selected_layers: set[str] = field(default_factory=set)
    selection_anchor: str | None = None  # layer clicked last without Shift; start of a Shift range
    selected_keyframes: set[tuple[str, str, int]] = field(default_factory=set)
    selected_props: set[tuple[str, str]] = field(default_factory=set)
    # Layers that became selected only because one of their properties was selected first.
    # They get a white border around the name instead of the full selected-name pill.
    implicit_layers: set[str] = field(default_factory=set)
    # Blender's selection when the timeline last looked: (selected names, hidden names). None = not looked yet
    native_selection: tuple[frozenset[str], frozenset[str]] | None = None
    # The same for bones, as (layer, row). None = no rig is in Pose Mode
    native_bones: frozenset[tuple[str, str]] | None = None
    passed_on_bones: frozenset[tuple[str, str]] = frozenset()  # the selected rows of bones that Blender knows about
    picked_bones: frozenset[tuple[str, str]] = frozenset()  # just selected in Blender: to be scrolled into sight
    window_id: int = 0  # window the timeline runs in

    def hovered_part(self, layer_name: str, prop_name: str = "") -> str | int | None:
        """The button of this layer or property row under the pointer."""
        return self.hovered[2] if self.hovered is not None and self.hovered[:2] == (layer_name, prop_name) else None

    def forget_rows(self, layer_name: str) -> None:
        """Close a layer with all its headings. Also for a deleted one: another layer can get its name later."""
        self.expanded_layers.discard(layer_name)
        self.open_groups.pop(layer_name, None)
        self.visible_props.pop(layer_name, None)

    def toggle_layer(self, layer_name: str, groups: tuple[str, ...] = ()) -> None:
        """The arrow of a layer. ``groups`` (Ctrl + click) are its headings: they all open or close with it."""
        if layer_name in self.expanded_layers:
            self.expanded_layers.remove(layer_name)
            if groups:
                self.open_groups.pop(layer_name, None)
            return
        self.expanded_layers.add(layer_name)
        self.visible_props.pop(layer_name, None)
        if groups:
            self.open_groups[layer_name] = set(groups)

    def toggle_layers(self, headings: dict[str, set[str]]) -> None:
        """Open these layers {name: its headings} with everything in them, or close them when they all are open like that."""
        is_open = all(
            name in self.expanded_layers and name not in self.visible_props and titles <= self.open_groups.get(name, set())
            for name, titles in headings.items()
        )
        for name, titles in headings.items():
            self.forget_rows(name)
            if not is_open:
                self.expanded_layers.add(name)
                self.open_groups[name] = set(titles)

    def toggle_group(self, layer_name: str, title: str, rows: tuple[str, ...], is_open: bool) -> None:
        """The arrow of a heading with these properties."""
        opened = self.open_groups.setdefault(layer_name, set())
        wanted = self.visible_props.get(layer_name)
        if wanted is not None and title not in wanted:  # only some of them were shown: now it is the whole group
            self.visible_props[layer_name] = (*(row for row in wanted if row not in rows), title)
        if is_open:
            opened.discard(title)
        else:
            opened.add(title)

    def clear_prop_selection(self) -> None:
        """Forget selected properties and the layers that were selected only through them."""
        self.selected_props.clear()
        self.implicit_layers.clear()

    def follow_native_selection(self, selected: frozenset[str], hidden: frozenset[str]) -> bool:
        """Take over Blender's selection if something other than the timeline changed it.

        Layers hidden since the last look are no longer selected in Blender, but nobody deselected them:
        they stay selected in the timeline until something else is selected. Keyframes do not: what was selected last
        counts, for the Delete key above all.
        """
        before = self.native_selection
        self.native_selection = (selected, hidden)
        if before is None:
            return False
        was_selected, was_hidden = before
        if not (selected - was_selected - was_hidden) and not (was_selected - selected - hidden):
            return False
        self.paste_to_selection = True
        self._set_layer_selection(set(selected - self.implicit_layers), set(selected & self.implicit_layers))
        self.selected_keyframes = set()
        return True

    def follow_native_bones(self, bones: frozenset[tuple[str, str]] | None) -> bool:
        """Take over the bones that something other than the timeline selected in Pose Mode."""
        before, self.native_bones = self.native_bones or frozenset(), bones
        if bones is None or bones == before:
            return False
        self.selected_props = set(bones)
        self.selected_keyframes = {key for key in self.selected_keyframes if key[:2] in bones}
        self.passed_on_bones = bones
        self.picked_bones = bones - before
        self.paste_to_selection = True
        return True

    def selected_bones(self) -> frozenset[tuple[str, str]]:
        """The selected rows of bones. A selected keyframe selects its bone too, to go on posing there."""
        self.selected_props |= {key[:2] for key in self.selected_keyframes if is_bone(key[1])}
        return frozenset(key for key in self.selected_props if is_bone(key[1]))

    def rename_layers(self, names: dict[str, str]) -> None:
        """Layers are remembered by name: carry everything over to the new ones, {old: new}. Two can swap theirs."""
        def renamed(name: str) -> str:
            return names.get(name, name)

        def in_rows(keys):
            return type(keys)((renamed(key[0]), *key[1:]) for key in keys)

        for field_name in ("selected_layers", "implicit_layers", "expanded_layers"):
            setattr(self, field_name, set(map(renamed, getattr(self, field_name))))
        for field_name in ("visible_props", "open_groups"):
            setattr(self, field_name, {renamed(name): rows for name, rows in getattr(self, field_name).items()})
        self.selected_props = in_rows(self.selected_props)
        self.selected_keyframes = in_rows(self.selected_keyframes)
        self.passed_on_bones = in_rows(self.passed_on_bones)
        if self.native_bones is not None:
            self.native_bones = in_rows(self.native_bones)
        if self.native_selection is not None:
            self.native_selection = tuple(frozenset(map(renamed, there)) for there in self.native_selection)
        if self.selection_anchor is not None:
            self.selection_anchor = renamed(self.selection_anchor)

    def selection_text(self) -> str:
        """Everything that is selected as text, to be saved in the scene so that undo brings it back."""
        selected, hidden = self.native_selection or ((), ())
        layers = [sorted(names) for names in (self.selected_layers, self.implicit_layers, selected, hidden)]
        rows_on: dict[tuple[int, ...], list] = {}  # many bones have their keyframes on the same frames
        for row, frames in sorted(frames_by_row(self.selected_keyframes).items()):
            rows_on.setdefault(tuple(sorted(frames)), []).append(row)
        return json.dumps([*layers, sorted(self.selected_props), [[rows, frames] for frames, rows in rows_on.items()]])

    def restore_selection(self, text: str) -> None:
        """Select what was saved by ``selection_text``. An undo step can be older than the add-on's last update."""
        saved = json.loads(text) if text else []
        selected, implicit, native_selected, native_hidden, props, keys = saved + [()] * (6 - len(saved))
        self._set_layer_selection(set(selected), set(implicit))
        self.native_selection = (frozenset(native_selected), frozenset(native_hidden)) if text else None
        self.selected_props = {tuple(row) for row in props}
        self.selected_keyframes = {(*row, frame) for rows, frames in keys for row in rows for frame in frames}

    def _set_layer_selection(self, selected: set[str], implicit: set[str]) -> None:
        dropped = (self.selected_layers | self.implicit_layers) - selected - implicit
        self.selected_layers = selected
        self.implicit_layers = implicit
        self.selected_props = {key for key in self.selected_props if key[0] not in dropped}
        if self.selection_anchor in dropped:
            self.selection_anchor = None

    def clear_layer_drag(self) -> None:
        self.layer_drag_anchor = None
        self.layer_drag_names = set()
        self.layer_drag_moved = False
        self.layer_drag_select_on_click = False

    def clear_pick_whip(self) -> None:
        self.whip_source = None
        self.whip_target = None

    def close_menu(self) -> None:
        self.menu_layer = None
        self.menu_hover = None
        self.menu_scroll = 0.0

    def clear_key_drag(self) -> None:
        self.drag_kf_last_delta = 0
        self.drag_curves = []
        self.drag_selection = set()
        self.shift_clicked_key = None

    def reset_for_new_file(self) -> None:
        """Forget everything that belongs to the previous .blend file."""
        self.reset_interactions()
        self.clear_prop_selection()
        self.is_running = False
        self.is_resting = False
        self.run_id += 1
        self.known_layers.clear()
        self.names_before_undo.clear()
        self.left_unfaded = frozenset()
        self.changes += 1
        self.known_range = self.known_groups = self.checked_visibility = None
        self.timed_layers = ()
        self.visibility_paused = False
        self.hidden_linked.clear()
        self.play_start_frame = None
        self.cursor_kind = ""
        self.graph_auto_height = True
        self.graph_manual_view = None
        self.expanded_layers.clear()
        self.open_groups.clear()
        self.visible_props.clear()
        self.selected_layers.clear()
        self.native_selection = None
        self.native_bones = None
        self.passed_on_bones = self.picked_bones = frozenset()
        self.selected_keyframes.clear()
        self.selection_anchor = None
        self.search_text = ""
        self.color_target = None
        self.key_clipboard = self.layer_clipboard = None

    def reset_interactions(self) -> None:
        self.is_scrubbing = False
        self.is_panning = False
        self.is_dragging_splitter = False
        self.drag_col = 0
        self.resize_column = None
        self.move_column = None
        self.move_column_x = None
        self.splitter_grip = ""
        self.is_dragging_keyframes = False
        self.is_box_selecting = False
        self.box_zone = ""
        self.is_dragging_value = False
        self.value_target = None
        self.editing_value = None
        self.edit_text = ""
        self.edit_is_selected = False
        self.is_editing_search = False
        self.work_area_drag = ""
        self.is_dragging_zoom = False
        self.scroll_drag = ""
        self.graph_drag = ""
        self.graph_view_lock = None
        self.graph_handle_info = None
        self.graph_box_handle = ""
        self.graph_speed_drag = ()
        self.graph_axis = ""
        self.graph_moved = False
        self.graph_edited = False
        self.clear_key_drag()
        self.drag_bar_layer = None
        self.drag_bar_mode = None
        self.drag_bar_last_delta = 0
        self.drag_bar_targets = {}
        self.clear_layer_drag()
        self.clear_pick_whip()
        self.drag_marker = None
        self.close_menu()
        self.hovered_zone = "NONE"
        self.hovered_layer_name = None
        self.hovered = None


_STATE = TimelineRuntimeState()


def get_runtime_state() -> TimelineRuntimeState:
    """Return the global singleton runtime state."""
    return _STATE
