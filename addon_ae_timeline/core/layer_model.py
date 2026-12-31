"""Layer model mapping Blender scene objects into AE-style timeline layers."""

from __future__ import annotations

import math
from array import array
from collections.abc import Collection, Mapping
from functools import cached_property, partial
from types import MappingProxyType
from typing import TYPE_CHECKING

from .channels import (
    animated_blocks, animation_of, block_fcurves, data_blocks, find_object, has_linked_keys, is_linked, key_channels, row_label,
    row_spec,
)
from .groups import OTHER, Group, expand_property_names, layer_groups, shown_rows
from .keyframe_model import RowData, keyframe_rows, shift_keyframes
from .render_pause import in_window_thread
from .state import get_runtime_state
from .time_math import work_area_range
from .values import get_property_values
from .visibility import ensure_object_ae_range, is_soloed, is_soloed_out, layer_range, soloed_kinds

if TYPE_CHECKING:
    import bpy

# AE-inspired layer label colors (RGBA)
AE_LABEL_COLORS: tuple[tuple[float, float, float, float], ...] = (
    (0.451, 0.494, 0.788, 1.0),  # Periwinkle Blue (Mesh / Shape)
    (0.320, 0.570, 0.650, 1.0),  # Cyan/Teal (Camera)
    (0.750, 0.560, 0.280, 1.0),  # Amber/Sand (Light)
    (0.722, 0.565, 0.588, 1.0),  # Dusty Rose (Empty / Null)
    (0.380, 0.580, 0.420, 1.0),  # Sage Green (Armature / Curve)
    (0.510, 0.365, 0.294, 1.0),  # Warm Brown (Other)
)

# After Effects' label names and colors. A layer's ``label`` is 1 + the position here, 0 = by object type
LABELS: tuple[tuple[str, tuple[float, float, float, float]], ...] = tuple(
    (name, (red / 255.0, green / 255.0, blue / 255.0, 1.0))
    for name, red, green, blue in (
        ("Red", 181, 56, 56),
        ("Yellow", 228, 216, 76),
        ("Aqua", 169, 203, 199),
        ("Pink", 229, 188, 201),
        ("Lavender", 169, 169, 202),
        ("Peach", 231, 193, 158),
        ("Sea Foam", 179, 199, 179),
        ("Blue", 103, 125, 224),
        ("Green", 74, 164, 76),
        ("Purple", 142, 44, 154),
        ("Orange", 232, 146, 13),
        ("Brown", 127, 69, 42),
        ("Fuchsia", 244, 109, 214),
        ("Cyan", 61, 162, 165),
        ("Sandstone", 168, 150, 119),
        ("Dark Green", 30, 64, 30),
    )
)


class _Stack:
    """What the layers of a list have in common, read when the first of them needs it."""

    def __init__(self, scene, objects: list, selected: Collection[str]) -> None:
        self.scene = scene
        self.objects = objects  # all layers, top first
        self.selected = selected

    @cached_property
    def numbers(self) -> dict[str, int]:
        return {obj.name_full: number for number, obj in enumerate(self.objects, start=1)}

    @cached_property
    def soloed(self) -> set[str]:
        return soloed_kinds(self.objects)


class LayerItem:
    """A layer as a row of the timeline.

    What the row shows is read from Blender when it is asked for: a big scene has many more layers than there are rows
    on screen. So an item is only good for the moment, it is made anew for every drawing and every event.
    """

    expanded = False
    properties: tuple[str, ...] = ()  # rows below the layer while it is open: headings and properties
    groups: Mapping[str, Group] = MappingProxyType({})  # heading -> what is in it

    def __init__(self, stack: _Stack, index: int, name: str, obj) -> None:
        self._stack = stack
        self.index = index  # its number in the whole stack
        self.name = name  # also what it is known by, see find_object
        self.obj = obj

    def open(self, wanted: tuple[str, ...] | None, opened: Collection[str], known: dict[int, tuple[Group, ...]]) -> None:
        """Show its groups, or only the ``wanted`` rows, see ``shown_rows``. ``known`` are groups that were read already."""
        uid = self.obj.session_uid
        groups = known.get(uid)
        if groups is None:
            groups = known[uid] = layer_groups(self.obj)
        self.expanded = True
        self.groups = {group.title: group for group in groups}
        self.properties = shown_rows(groups, wanted, opened, self.separate_position)

    @cached_property
    def _range(self) -> tuple[int, int]:
        return ensure_object_ae_range(self.obj, self._stack.scene)

    @property
    def frame_in(self) -> int:
        return self._range[0]

    @property
    def frame_out(self) -> int:
        return self._range[1]

    @property
    def visible(self) -> bool:
        """The eye. A layer the timeline has not seen before gets it from Blender first, a linked one always."""
        if self.obj.library is not None:
            return not get_runtime_state().hidden_linked.get(self.obj.session_uid, (self.obj.hide_viewport,))[0]
        return self._range is not None and self.obj.ae_timeline.enabled

    @cached_property
    def selected(self) -> bool:
        return self.name in self._stack.selected or self.obj.select_get()

    @cached_property
    def locked(self) -> bool:
        return is_locked(self.obj)

    @property
    def is_linked(self) -> bool:
        return is_linked(self.obj)

    @property
    def solo(self) -> bool:
        return is_soloed(self.obj)

    @property
    def soloed_out(self) -> bool:
        """Hidden because another layer is soloed."""
        return is_soloed_out(self.obj, self._stack.soloed)

    @property
    def shy(self) -> bool:
        return self.obj.ae_timeline.shy

    @property
    def separate_position(self) -> bool:
        return self.obj.ae_timeline.separate_position

    @property
    def link_scale(self) -> bool:
        return self.obj.ae_timeline.link_scale

    @property
    def comment(self) -> str:
        return self.obj.ae_timeline.comment

    @cached_property
    def markers(self) -> tuple[tuple[int, str], ...]:
        """(frame, comment) of its markers."""
        return tuple((marker.frame, marker.comment) for marker in self.obj.ae_timeline.markers)

    @property
    def icon(self) -> str:
        return layer_icon(self.obj)

    @cached_property
    def label_color(self) -> tuple[float, float, float, float]:
        return label_color(self.obj.type, self.obj.ae_timeline.label)

    @property
    def parent_name(self) -> str:
        return self.obj.parent.name_full if self.obj.parent else "None"

    @property
    def parent_index(self) -> int:
        """Stack number of the parent layer, 0 without one."""
        return self._stack.numbers.get(self.obj.parent.name_full, 0) if self.obj.parent else 0

    @cached_property
    def keyframes(self) -> RowData:
        """property -> its KeyframeMarkers"""
        return keyframe_rows(self.obj)

    @cached_property
    def values(self) -> RowData:
        """property -> its displayed (scaled) values"""
        return RowData(partial(get_property_values, self.obj))

    @cached_property
    def specs(self) -> RowData:
        """property -> its PropSpec"""
        return RowData(partial(row_spec, self.obj))

    def rows_in(self, title: str) -> tuple[str, ...]:
        """All property rows of a heading, also while it is closed."""
        return expand_property_names(self.groups[title].rows, self.separate_position)

    def is_open(self, title: str) -> bool:
        """Whether properties of this heading are on screen."""
        after = self.properties[self.properties.index(title) + 1:]
        return bool(after) and after[0] not in self.groups

    def label_of(self, prop_name: str) -> str:
        """Name of a property row. Among the others it also says what it belongs to."""
        return row_label(self.obj, prop_name, with_owner=OTHER in self.groups and prop_name in self.groups[OTHER].rows)


def is_locked(obj) -> bool:
    """Its layer can be looked at but not changed. Always so for one that is linked from another file."""
    return obj.hide_select or is_linked(obj)


def prepare_overrides(objects) -> None:
    """Blender saves how an object with a library override differs from its original, but only if that has our settings too."""
    for obj in objects:
        override = obj.override_library if obj.library is None else None
        if override is not None and override.reference is not None:
            _settings = override.reference.ae_timeline  # made as soon as somebody asks for them


def layer_icon(obj) -> str:
    """Which icon a layer gets: the type of its object, or what an empty is used for."""
    if obj.type == "EMPTY":
        if obj.instance_type == "COLLECTION" and obj.instance_collection is not None:
            return "COLLECTION"
        if obj.empty_display_type == "IMAGE":
            return "IMAGE"
    return obj.type


def label_color(obj_type: str, label: int) -> tuple[float, float, float, float]:
    """Color of a layer: the chosen label, or the one of its object type (label 0)."""
    return LABELS[label - 1][1] if 0 < label <= len(LABELS) else _label_color_for_type(obj_type)


def _label_color_for_type(obj_type: str) -> tuple[float, float, float, float]:
    mapping = {
        "MESH": AE_LABEL_COLORS[0],
        "CAMERA": AE_LABEL_COLORS[1],
        "LIGHT": AE_LABEL_COLORS[2],
        "EMPTY": AE_LABEL_COLORS[3],
        "ARMATURE": AE_LABEL_COLORS[4],
        "CURVE": AE_LABEL_COLORS[4],
    }
    return mapping.get(obj_type, AE_LABEL_COLORS[5])


def collect_scene_layers(
    context: "bpy.types.Context",
    expanded_layers: set[str] | None = None,
    selected_layers: set[str] | None = None,
    visible_props: dict[str, tuple[str, ...]] | None = None,
    search: str = "",
    open_groups: dict[str, set[str]] | None = None,
    known_groups: dict[int, tuple[Group, ...]] | None = None,
) -> list[LayerItem]:
    """Collect objects from the active Blender scene as AE-style LayerItems.

    Layers left out by the ``search`` text or as shy layers are skipped; the others keep their number
    in the full stack. An open layer shows its groups, or only its ``visible_props`` (see ``shown_rows``).
    """
    scene = context.scene
    if scene is None:
        return []

    expanded, wanted, opened = expanded_layers or (), visible_props or {}, open_groups or {}
    known = known_groups if known_groups is not None else {}
    stack = _Stack(scene, sort_by_stack_order(layer_objects(scene)), selected_layers or ())
    hide_shy = scene.ae_timeline.hide_shy
    layers: list[LayerItem] = []
    for number, obj in enumerate(stack.objects, start=1):
        if (search or hide_shy) and not is_listed(obj, search, hide_shy):
            continue
        layer = LayerItem(stack, number, obj.name_full, obj)
        if layer.name in expanded:
            layer.open(wanted.get(layer.name), opened.get(layer.name, ()), known)
        layers.append(layer)
    return layers


def listed_layers(context: "bpy.types.Context", only_looking: bool = False) -> list[LayerItem]:
    """The layers as the timeline shows them right now.

    ``only_looking``: for drawing and for what is under the pointer. Until something changes, these do not read
    again what is in the open layers. Not for an action: it can have changed something itself just before.
    """
    state = get_runtime_state()
    known = None
    if only_looking and changes_are_counted():
        key = state.changes, context.scene.session_uid, context.scene.frame_current
        if state.known_groups is None or state.known_groups[0] != key:
            state.known_groups = key, {}
        known = state.known_groups[1]
    return collect_scene_layers(
        context, state.expanded_layers, state.selected_layers, state.visible_props, state.search_text, state.open_groups, known
    )


def switched_off(view_layer) -> set:
    """Objects that can be seen nowhere, because every collection they are in is switched off.

    That is: without its checkbox in the Outliner, or off in viewports and in renders. One that is only hidden for
    now, with its eye, still counts as on.
    """
    on, off = [], []

    def sort_out(layer_collection, in_viewports: bool, in_renders: bool) -> None:
        collection = layer_collection.collection
        in_viewports = in_viewports and not collection.hide_viewport
        in_renders = in_renders and not collection.hide_render
        (on if (in_viewports or in_renders) and not layer_collection.exclude else off).append(collection)
        for child in layer_collection.children:
            sort_out(child, in_viewports, in_renders)

    sort_out(view_layer.layer_collection, True, True)
    gone = {obj for collection in off for obj in collection.objects}
    return gone.difference(*(collection.objects for collection in on)) if gone else gone


def view_layer_of(scene):
    """The view layer on screen. A handler can also run for a scene that is not shown: then its first one."""
    import bpy

    view_layer = bpy.context.view_layer
    return view_layer if view_layer is not None and view_layer.id_data == scene else scene.view_layers[0]


def layer_objects(scene):
    """The objects that are layers of the timeline: all of the scene, except the ones that are ``switched_off``."""
    gone = switched_off(view_layer_of(scene))
    return [obj for obj in scene.objects if obj not in gone] if gone else scene.objects


def sort_by_stack_order(objects) -> list:
    """Objects in timeline order, top layer first.

    The sort is stable: objects that were never reordered (order 0, e.g. newly added ones) keep the
    scene's order and sit on top, like new layers in After Effects. Those linked from other files are below all
    others: a place of their own could not be saved.
    """
    return sorted(objects, key=lambda obj: (obj.library is not None, obj.ae_timeline.stack_order))


def matches_search(name: str, search: str) -> bool:
    """Every word of the search text has to appear in the layer name (upper/lower case is ignored)."""
    name = name.casefold()
    return all(word in name for word in search.casefold().split())


def switches(scene, name: str) -> array:
    """One of Blender's switches of every object in the scene, like ``hide_viewport``, as 0 and 1.

    Never ask a view layer for them like this: Blender crashes when the first of its objects was just deleted.
    """
    values = array("b", bytes(len(scene.objects)))
    scene.objects.foreach_get(name, values)
    return values


def native_selection(view_layer) -> tuple[frozenset[str], frozenset[str]]:
    """Names of the objects selected in Blender, and of the hidden ones (these cannot be selected)."""
    objects = view_layer.objects
    _active = objects.active  # Blender's list still has just deleted objects in it, as None, until it is asked for this
    selected = frozenset(obj.name_full for obj in objects.selected if not obj.hide_viewport)
    some_are_hidden = any(switches(view_layer.id_data, "hide_viewport"))
    return selected, frozenset(obj.name_full for obj in objects if obj.hide_viewport) if some_are_hidden else frozenset()


def find_objects(scene, names) -> list:
    """The objects with these names, in the same order, and None for each that is gone.

    Blender goes through the whole scene to find a single one, so many are looked up together.
    """
    if len(names) < 8:
        return [find_object(scene, name) for name in names]
    known = {obj.name_full: obj for obj in scene.objects}
    return [known.get(name) for name in names]


def is_listed(obj, search: str, hide_shy: bool) -> bool:
    """False for layers the timeline leaves out: no search match, or shy while shy layers are hidden."""
    return not (hide_shy and obj.ae_timeline.shy) and matches_search(obj.name_full, search)


def neighbour_frame(frames, current: int, direction: int) -> int | None:
    """Closest frame before (``direction`` -1) or after (+1) ``current``, or None."""
    if direction < 0:
        return max((f for f in frames if f < current), default=None)
    return min((f for f in frames if f > current), default=None)


def full_insert_index(names: list[str], shown: list[str], insert_at: int) -> int:
    """Translate a drop position in the ``shown`` (searched) layers to one in the whole stack."""
    if insert_at < len(shown):
        return names.index(shown[insert_at])
    return names.index(shown[-1]) + 1 if shown else len(names)


def reorder_names(names: list[str], moving: set[str], insert_at: int) -> list[str]:
    """Move the ``moving`` layers into the gap before ``names[insert_at]``.

    ``insert_at`` is counted in the current list (``len(names)`` = below the last layer). The moved
    layers end up next to each other and keep their relative order, even if they were apart.
    """
    block = [name for name in names if name in moving]
    rest = [name for name in names if name not in moving]
    at = sum(1 for name in names[:insert_at] if name not in moving)
    return rest[:at] + block + rest[at:]


def apply_stack_order(scene, names: list[str]) -> None:
    """Store the stack order (top layer first) on the objects so it is saved with the .blend.

    An object that is missing in ``names`` stays right below the one it was below.
    """
    listed, above = set(names), ""
    below: dict[str, list[str]] = {}
    for obj in sort_by_stack_order(scene.objects):
        if obj.name_full in listed:
            above = obj.name_full
        else:
            below.setdefault(above, []).append(obj.name_full)
    order = below.get("", []) + [name for above in names for name in (above, *below.get(above, ()))]
    for position, obj in enumerate(find_objects(scene, order), start=1):
        if obj is not None and obj.library is None and obj.ae_timeline.stack_order != position:
            obj.ae_timeline.stack_order = position


def layer_range_names(names: list[str], anchor: str, target: str) -> list[str]:
    """Return every layer from ``anchor`` to ``target`` (inclusive) in the given timeline order.

    The result follows the order of ``names`` regardless of which end was clicked first. Returns an
    empty list when either layer is not in ``names``.
    """
    if anchor not in names or target not in names:
        return []
    start = names.index(anchor)
    end = names.index(target)
    if start > end:
        start, end = end, start
    return names[start : end + 1]


def move_layer_bars(scene, targets: dict[str, tuple[int, int]], delta: int, step: int) -> set[tuple[int, int]]:
    """Move several layers' duration bars together.

    ``targets`` maps layer name -> its (frame_in, frame_out) when the drag started and ``delta`` is
    the total shift since then. ``step`` is the part of it not yet applied to the keyframes; the
    keyframes and markers of every moved layer follow by that much. Returns what holds the moved keyframes
    (see ``animation_of``).
    """
    from .markers import shift_markers

    layers = []
    for obj, (initial_in, initial_out) in zip(find_objects(scene, targets), targets.values()):
        if obj is None:
            continue
        layers.append(obj)
        obj.ae_timeline.frame_in = initial_in + delta
        obj.ae_timeline.frame_out = initial_out + delta
        if step != 0:
            shift_markers(obj.ae_timeline, step)
    own = _own_animations(layers) if step != 0 else {}
    for block in own.values():
        shift_keyframes(block, step)
    return set(own)


def _own_animations(layers) -> dict[tuple[int, int], object]:
    """The keyframes that move with these layers: {what holds them: one of the data-blocks that use them}.

    A material or a light that another layer uses too has only one animation for both: it stays where it is. So do
    keyframes that are linked from another file.
    """
    blocks, moving = [block for block in animated_blocks(layers) if not has_linked_keys(block)], set(layers)
    parts = {block for block in blocks if block not in moving}
    if parts:
        import bpy

        shared = set()
        for obj in bpy.data.objects:
            used = () if obj in moving else [block for _name, block in data_blocks(obj) if block in parts]
            if used and obj.users_scene:  # and not one that was cut or lost
                shared.update(used)
        blocks = [block for block in blocks if block not in shared]
    return {place: block for block in blocks if (place := animation_of(block)) is not None}


def moved_selection(scene, selected_keyframes, moved: set[tuple[int, int]], step: int) -> set[tuple[str, str, int]]:
    """The selected ``(layer, property, frame)`` keys after ``move_layer_bars`` moved these keyframes by ``step`` frames."""
    rows = list({(layer, prop) for layer, prop, _frame in selected_keyframes})
    steps: dict[tuple[str, str], int] = {}
    for (layer, prop), obj in zip(rows, find_objects(scene, [layer for layer, _prop in rows])):
        place = key_channels(obj, prop) if obj is not None else None
        steps[layer, prop] = step if place is not None and animation_of(place.block) in moved else 0
    return {(layer, prop, frame + steps[layer, prop]) for layer, prop, frame in selected_keyframes}


def used_frames(scene) -> tuple[int, int]:
    """First and last frame of the timeline, and of the playhead: Blender can put it outside."""
    first, last = timeline_range(scene)
    return min(first, scene.frame_current), max(last, scene.frame_current)


def changes_are_counted() -> bool:
    """Whether ``changes`` in the state goes up with every change of the scene.

    Not without a window, and not while Blender renders: a render calls the handlers from its own thread, from where
    the window must not be touched.
    """
    import bpy

    return in_window_thread() and not bpy.app.background and not bpy.app.is_job_running("RENDER")


def timeline_range(scene) -> tuple[int, int]:
    """First and last frame of the timeline: those of the scene, and further out where something lies outside.

    Going through all keyframes takes a while in a big scene, so this is only done after something has changed.
    """
    state = get_runtime_state()
    key = state.changes, scene.session_uid, scene.frame_start, scene.frame_end, work_area_range(scene)
    if state.known_range is None or state.known_range[0] != key or not changes_are_counted():
        state.known_range = key, _find_range(scene)
    return state.known_range[1]


def _find_range(scene) -> tuple[int, int]:
    work_start, work_end = work_area_range(scene)
    first = min(scene.frame_start, work_start)
    last = max(scene.frame_end, work_end)
    layers = layer_objects(scene)
    for obj in layers:
        ae = obj.ae_timeline
        if ae.initialized and not (ae.auto_in and ae.auto_out):  # else it is as long as the scene
            start, end = layer_range(ae, scene)
            first, last = min(first, start), max(last, end)
    for block in animated_blocks(layers):
        for curve in block_fcurves(block):
            if len(curve.keyframe_points):
                start, end = curve.range()
                first = min(first, math.floor(start))
                last = max(last, math.ceil(end))
    return first, last
