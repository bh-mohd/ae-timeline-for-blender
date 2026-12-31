"""Main 2D GPU draw handler renderer matching Adobe After Effects' timeline UI."""

from __future__ import annotations

import math

import bpy
import gpu

from ..core.channels import can_animate, find_object, is_editable, row_spec
from ..core.columns import COLUMNS, timing_value
from ..core.graph_model import (
    box_handle_points,
    format_axis_value,
    nice_grid_values,
    screen_box,
    selected_screen_points,
)
from ..core.groups import Group, choices
from ..core.layer_model import (
    LABELS,
    LayerItem,
    label_color,
    layer_objects,
    listed_layers,
    sort_by_stack_order,
    used_frames,
)
from ..core.markers import marker_label_end
from ..core.parenting import parent_menu_entries
from ..core.selection import follow_blender
from ..core.state import TIME_NUMBER, Target, get_runtime_state
from ..core.time_math import (
    frame_rate,
    format_timecode,
    frame_to_x,
    playhead_frames,
    ruler_label,
    ruler_scale,
    visible_frame_range,
    work_area_range,
    zoom_to_slider,
)
from ..core.values import color_on_screen, value_texts
from . import scale
from .gpu_primitives import (
    Boxes,
    draw_aa_circle,
    draw_aa_line,
    draw_aa_polyline,
    draw_line,
    draw_poly_filled,
    draw_rect,
    draw_rect_outline,
    draw_segments,
    draw_text,
    fit_text,
    measure_text_width,
    outline,
)
from .graph_view import ShownGraph
from .icons import (
    Shape,
    draw_ae_keyframe,
    draw_box,
    draw_button,
    draw_dark_box,
    draw_disclosure,
    draw_icon_chain,
    draw_icon_chevron_down,
    draw_icon_graph,
    draw_icon_graph_auto_height,
    draw_icon_label,
    draw_icon_layer,
    draw_icon_mountains,
    draw_icon_pickwhip,
    draw_icon_search,
    draw_icon_stopwatch,
    draw_key_arrow,
    draw_key_button,
    draw_key_dot,
    draw_marker,
    draw_range_handle,
    draw_switch,
    draw_switch_icon,
)
from .layout import (
    COLUMN_EDGE,
    KEY_ARROW_X,
    LAYER_ICON_ROOM,
    column_drop,
    MENU_SEPARATOR_H,
    dropdown_menu,
    label_chip_rect,
    Rect,
    TimelineLayout,
    layer_block_heights,
    layer_drop_target,
    layer_row_bottoms,
    list_rect,
    parent_box_rect,
    pickwhip_rect,
    scale_chain_rect,
    search_clear_rect,
    swatch_rect,
    ZOOM_SLIDER_PAD,
)
from .row_parts import name_x, value_cells, value_part
from .scrollbars import ScrollBar, horizontal_bar, vertical_bar, zoom_limit
from .theme import AETheme


_COLUMN_TITLES = {column.key: column.title for column in COLUMNS}


def _set_scissor(rect: Rect) -> None:
    gpu.state.scissor_test_set(True)
    s = scale.factor
    gpu.state.scissor_set(
        max(0, int(rect.x * s)),  # scissor boxes ignore the GPU matrix
        max(0, int(rect.y * s)),
        max(1, int(rect.w * s)),
        max(1, int(rect.h * s)),
    )


def _text_y(y: float, height: float, size: int = 10) -> float:
    """Where to draw a text so that its letters are in the middle of a row, like the icons."""
    return y + (height - size * 0.6) * 0.5


def _draw_top_left_bar(context: bpy.types.Context, layout: TimelineLayout, settings) -> None:
    tl = layout.top_left_bar
    draw_rect(tl.x, tl.y, tl.w, tl.h, AETheme.BG_HEADER)
    draw_line(tl.x, tl.y, tl.right, tl.y, AETheme.BORDER_DARK)

    scene = context.scene
    state = get_runtime_state()
    fps = frame_rate(scene)
    current_frame = scene.frame_current

    # AE Blue Timecode + Frame/FPS readout (top-left corner)
    tc, x = format_timecode(current_frame, fps), tl.x + 13.0
    right = x + measure_text_width(tc, 13)
    _draw_number(tc, x, right, tl.y + 12.0, 20.0, TIME_NUMBER, AETheme.TEXT_ACCENT, state, size=13)
    draw_text(f"{current_frame:05d} ({fps:.2f} fps)", x, tl.y + 5.0, size=9, color=AETheme.TEXT_ACCENT)

    _draw_search_box(layout.search_box)

    # Hide Shy Layers button
    sb = layout.hide_shy_btn
    if sb.w > 0.0:
        color = draw_button(sb.x, sb.y, sb.w, sb.h, settings.hide_shy, state.hovered_zone == "HIDE_SHY")
        draw_switch_icon(sb.x + sb.w * 0.5, sb.y + sb.h * 0.5, "SHY", color, settings.hide_shy)

    # Graph Editor toggle icon button right next to splitter
    gb = layout.graph_toggle_btn
    color = draw_button(gb.x, gb.y, gb.w, gb.h, settings.show_graph_editor, state.hovered_zone == "GRAPH_TOGGLE")
    draw_icon_graph(gb.x + gb.w * 0.5, gb.y + gb.h * 0.5, color)


def _draw_search_box(box: Rect) -> None:
    if box.w <= 0.0:
        return
    state = get_runtime_state()
    editing = state.is_editing_search
    draw_box(box.x, box.y, box.w, box.h, AETheme.BG_INPUT, AETheme.TEXT_ACCENT if editing else AETheme.BORDER_SUBTLE)
    draw_icon_search(box.x + 10.0, box.y + 10.0, AETheme.TEXT_SECONDARY)

    text = state.search_text + ("|" if editing else "")
    room = box.w - 40.0
    while text and measure_text_width(text, 10) > room:
        text = text[1:]  # keep the end visible, that is where the user types
    draw_text(text, box.x + 20.0, _text_y(box.y, box.h), size=10, color=AETheme.TEXT_PRIMARY)
    if state.search_text:
        clear = search_clear_rect(box)
        cx, cy = clear.x + clear.w * 0.5, clear.y + clear.h * 0.5
        color = AETheme.ICON_HOVER if state.hovered_zone == "SEARCH_CLEAR" else AETheme.TEXT_SECONDARY
        draw_aa_line(cx - 3.0, cy - 3.0, cx + 3.0, cy + 3.0, color)
        draw_aa_line(cx - 3.0, cy + 3.0, cx + 3.0, cy - 3.0, color)


def _draw_number_cell(text: str, layout: TimelineLayout, y: float) -> None:
    """Text in the middle of the # column, between the lines on both sides of it."""
    left, right = layout.spans["NUMBER"]
    x = (left - 1.0 + right - measure_text_width(text, 10)) * 0.5
    draw_text(text, x, y, size=10, color=AETheme.TEXT_SECONDARY)


def _draw_column_line(x: float, lh: Rect, is_active: bool = False) -> None:
    """Line between two column titles. One that can be dragged lights up under the pointer."""
    draw_line(x, lh.y + 4.0, x, lh.top - 4.0, AETheme.SPLITTER_HOVER if is_active else AETheme.COLUMN_LINE, width=2.0)


def _draw_layer_header(layout: TimelineLayout) -> None:
    lh = layout.layer_header
    state = get_runtime_state()
    draw_rect(lh.x, lh.y, lh.w, lh.h, AETheme.BG_RULER)
    draw_line(lh.x, lh.y, lh.right, lh.y, AETheme.BORDER_DARK)

    _set_scissor(lh)
    y_text = _text_y(lh.y, lh.h)
    icon_y = lh.y + lh.h * 0.5
    for kind, x in layout.switch_x.items():
        if kind != "ARROW":
            draw_switch_icon(lh.x + x, icon_y, kind, AETheme.TEXT_SECONDARY)
    if layout.label_x is not None:
        draw_icon_label(lh.x + layout.label_x + 10.0, icon_y, AETheme.TEXT_SECONDARY)
    if layout.number_x is not None:
        _draw_number_cell("#", layout, y_text)
    if layout.keys_x is not None:
        draw_text("Keys", lh.x + layout.keys_x + 9.0, y_text, size=10, color=AETheme.TEXT_SECONDARY)
    draw_text("Layer Name", lh.x + layout.col2_x + 5.0, y_text, size=10, color=AETheme.TEXT_SECONDARY)
    for key, (left, right) in layout.right_columns.items():
        draw_text(fit_text(_COLUMN_TITLES[key], right - left - 6.0, 10), left, y_text, size=10, color=AETheme.TEXT_SECONDARY)
        active = state.hovered_zone == COLUMN_EDGE + key or state.resize_column == key
        if active or right < lh.right:  # the last one ends at the splitter
            _draw_column_line(right - 4.0, lh, active)
    for key, inset in (("LABEL", 1.0), ("SWITCHES", 4.0)):
        line_x = layout.spans[key][1] - inset if key in layout.spans else lh.right
        if line_x < lh.right - 2.0:
            _draw_column_line(line_x, lh)
    gpu.state.scissor_test_set(False)

    # Each of these widens the column before it: switches | label, # | Layer Name | Parent & Link
    for zone, grip in (("COL_DIVIDER_1", layout.col_divider_1), ("COL_DIVIDER_2", layout.col_divider_2)):
        if grip.w > 0.0:
            active = state.hovered_zone == zone or state.drag_col == int(zone[-1])
            _draw_column_line(grip.x + grip.w * 0.5, lh, active)
    cd = layout.column_divider
    if cd.w > 0.0:
        active = state.hovered_zone == "COLUMN_DIVIDER" or (
            state.is_dragging_splitter and state.splitter_grip == "COLUMN_DIVIDER"
        )
        _draw_column_line(cd.x + cd.w * 0.5, lh, active)


def _draw_column_move(layout: TimelineLayout) -> None:
    """The header that is dragged, and the line where it would land."""
    state = get_runtime_state()
    if state.move_column is None or state.move_column_x is None or state.move_column not in layout.spans:
        return
    lh, lb = layout.layer_header, layout.layer_body
    left, right = layout.spans[state.move_column]
    x = state.move_column_x - state.drag_start_x + left
    _set_scissor(lh)
    draw_rect(x, lh.y + 1.0, right - left, lh.h - 2.0, AETheme.COLUMN_MOVE)
    gpu.state.scissor_test_set(False)
    gap = max(1.0, min(lh.right - 1.0, column_drop(state.move_column_x, layout)[1] - 1.0))
    draw_line(gap, lb.y, gap, lh.top, AETheme.TEXT_ACCENT, width=2.0)


def _draw_work_area_and_ruler(context: bpy.types.Context, layout: TimelineLayout, settings) -> None:
    wa = layout.work_area
    ruler = layout.ruler
    scene = context.scene
    ppf = settings.pixels_per_frame
    scroll_x = settings.scroll_x

    # Work Area strip
    draw_rect(wa.x, wa.y, wa.w, wa.h, AETheme.WORK_AREA_TRACK)
    draw_line(wa.x, wa.y, wa.right, wa.y, AETheme.BORDER_DARK)

    _set_scissor(wa)
    work_start, work_end = work_area_range(scene)
    wa_x1 = frame_to_x(work_start, wa.x, scroll_x, ppf)
    wa_x2 = frame_to_x(work_end, wa.x, scroll_x, ppf)
    wa_left = max(wa.x, wa_x1)
    wa_right = min(wa.right, wa_x2)
    if wa_right > wa_left:
        draw_rect(wa_left, wa.y + 3.0, wa_right - wa_left, wa.h - 6.0, AETheme.WORK_AREA_BG)
    # The handles mark the real ends, also when both sit on the same frame
    for x, side in ((wa_x1, -1), (wa_x2, 1)):
        draw_range_handle(x, wa.y + wa.h * 0.5, side, wa.h - 4.0, AETheme.WORK_AREA_HANDLE)
    gpu.state.scissor_test_set(False)

    # Time Ruler
    draw_rect(ruler.x, ruler.y, ruler.w, ruler.h, AETheme.BG_RULER)
    draw_line(ruler.x, ruler.y, ruler.right, ruler.y, AETheme.BORDER_DARK)

    _set_scissor(ruler)
    start_f, end_f = visible_frame_range(ruler.x, ruler.w, scroll_x, ppf)
    start_f = max(0, start_f)
    fps = frame_rate(scene)
    steps = ruler_scale(ppf, ruler.w, fps)

    # From one label earlier, so that a label is still there when its tick is just outside
    first_tick = max(0, (start_f // steps.major) * steps.major)
    major, minor = [], []
    for f in range(first_tick, end_f + 1, steps.minor):
        tx = frame_to_x(f, ruler.x, scroll_x, ppf)
        is_major = (f % steps.major == 0)
        ticks, tick_h = (major, 9.0) if is_major else (minor, 4.0)
        ticks += ((tx, ruler.y + 3.0), (tx, ruler.y + 3.0 + tick_h))
        # No remains of a label in the margin before the first frame
        if is_major and (tx >= ruler.x or f >= scene.frame_start):
            draw_text(ruler_label(f, steps.in_seconds, fps), tx + 2.0, ruler.y + 16.0, size=10, color=AETheme.TEXT_SECONDARY)
    draw_segments(minor, AETheme.TICK_MINOR)
    draw_segments(major, AETheme.TICK_MAJOR)

    gpu.state.scissor_test_set(False)


def _draw_number(
    text: str, x0: float, x1: float, row_y: float, row_h: float, target: Target, color, state, size: int = 10
) -> None:
    """One editable number: a text field while it is typed, lighter under the pointer."""
    y_text = _text_y(row_y, row_h, size)
    if state.editing_value == target:
        shown = state.edit_text + ("" if state.edit_is_selected else "|")
        text_w = measure_text_width(shown, size)
        box_w = max(x1 - x0, text_w) + 8.0
        draw_rect(x0 - 4.0, row_y + 2.0, box_w, row_h - 4.0, AETheme.BG_INPUT)
        if state.edit_is_selected:
            draw_rect(x0 - 1.0, row_y + 4.0, text_w + 2.0, row_h - 8.0, AETheme.BG_TEXT_SELECTED)
        draw_rect_outline(x0 - 4.0, row_y + 2.0, box_w, row_h - 4.0, AETheme.TEXT_ACCENT)
        draw_text(shown, x0, y_text, size=size, color=AETheme.TEXT_PRIMARY)
        return
    draw_text(text, x0, y_text, size=size, color=AETheme.ACCENT_HOVER if state.hovered == target else color)


def _draw_right_columns(layer: LayerItem, layout: TimelineLayout, row_y: float, state) -> None:
    """Comment, Parent & Link and timing cells of one layer row."""
    for key, (left, right) in layout.right_columns.items():
        if key == "PARENT":
            _draw_parent_cell(layer, left, right, row_y, state)
        elif key == "COMMENT":
            text = fit_text(layer.comment, right - left - 8.0, 10)
            draw_text(text, left, _text_y(row_y, AETheme.ROW_HEIGHT), size=10, color=AETheme.TEXT_SECONDARY)
        else:
            text = str(timing_value(layer.frame_in, layer.frame_out, key))
            color = AETheme.TEXT_SECONDARY if layer.locked else AETheme.TEXT_ACCENT
            width = measure_text_width(text, 10)
            _draw_number(text, left, left + width, row_y, AETheme.ROW_HEIGHT, (layer.name, key, 0), color, state)


def _draw_values(layer: LayerItem, prop_name: str, layout: TimelineLayout, sub_y: float) -> float:
    """Values next to a property: blue numbers (click to type, drag to scrub), On / Off, or a color. Returns their left edge."""
    state = get_runtime_state()
    spec, values = layer.specs.get(prop_name), layer.values.get(prop_name)
    if spec.kind == "COLOR":
        box = swatch_rect(layout, sub_y)
        is_hovered = state.hovered_part(layer.name, prop_name) == "SWATCH"
        draw_rect(box.x, box.y, box.w, box.h, (*color_on_screen(spec, values), 1.0))
        draw_rect_outline(box.x, box.y, box.w, box.h, AETheme.ICON_HOVER if is_hovered else AETheme.TEXT_SECONDARY)
        return box.x
    is_fixed = layer.locked or not is_editable(layer.obj, prop_name)
    color = AETheme.TEXT_SECONDARY if is_fixed else AETheme.TEXT_ACCENT
    texts = value_texts(spec, values)
    left, spans = value_cells(layout, prop_name, texts)
    if prop_name == "Scale":
        chain = scale_chain_rect(left, sub_y, AETheme.SUB_ROW_HEIGHT)
        hovered = state.hovered_part(layer.name, prop_name) == "CHAIN"
        draw_icon_chain(chain.x + chain.w * 0.5, chain.y + chain.h * 0.5, layer.link_scale, hovered)
    for i, (text, (x0, x1)) in enumerate(zip(texts, spans)):
        target = (layer.name, prop_name, value_part(spec.kind, i))
        _draw_number(text, x0, x1, sub_y, AETheme.SUB_ROW_HEIGHT, target, color, state)
        if i < len(texts) - 1:
            draw_text(",", x1, _text_y(sub_y, AETheme.SUB_ROW_HEIGHT), size=10, color=color)
    return left


def _draw_parent_cell(layer: LayerItem, left: float, right: float, row_y: float, state) -> None:
    """Pick whip icon and parent dropdown box of one layer row."""
    part = state.hovered_part(layer.name)
    icon = pickwhip_rect(right, row_y, left)
    draw_icon_pickwhip(icon.x + icon.w * 0.5, icon.y + icon.h * 0.5, layer.name == state.whip_source, part == "WHIP")
    label = f"{layer.parent_index}. {layer.parent_name}" if layer.parent_index else layer.parent_name
    _draw_list_box(parent_box_rect(right, row_y, left), label, part == "PARENT")


def _draw_list_box(box: Rect, text: str, hovered: bool) -> None:
    """Dark box that opens a list."""
    draw_dark_box(box.x, box.y, box.w, box.h, hovered)
    color = AETheme.ICON_HOVER if hovered else AETheme.TEXT_SECONDARY
    draw_text(fit_text(text, box.w - 22.0, 10), box.x + 6.0, _text_y(box.y, box.h), size=10, color=color)
    draw_icon_chevron_down(box.right - 9.0, box.y + box.h * 0.5, color)


def _draw_pick_whip(layout: TimelineLayout, layers: list[LayerItem], settings) -> None:
    """Blue line from the dragged pick whip icon to the pointer."""
    state = get_runtime_state()
    if state.whip_source is None or "PARENT" not in layout.right_columns:
        return
    lb = layout.layer_body
    for layer, row_y in zip(layers, layer_row_bottoms(layers, lb.top + settings.scroll_y)):
        if layer.name != state.whip_source:
            continue
        left, right = layout.right_columns["PARENT"]
        icon = pickwhip_rect(right, row_y, left)
        start_y = max(lb.y, min(lb.top, icon.y + icon.h * 0.5))  # stay attached when scrolled away
        _set_scissor(layout.panel)
        draw_aa_line(icon.x + icon.w * 0.5, start_y, state.whip_x, state.whip_y, AETheme.TEXT_ACCENT, width=1.6)
        gpu.state.scissor_test_set(False)
        return


def open_menu(context, region_w: float, region_h: float):
    """(entries, geometry) of the open dropdown, or None when it is closed.

    An entry is (text, value, enabled); the value is a parent name, a label number or what ``groups.choices`` says.
    """
    state = get_runtime_state()
    obj = find_object(context.scene, state.menu_layer) if state.menu_layer else None
    if obj is None:
        return None
    gap = MENU_SEPARATOR_H
    if state.menu_kind == "LABEL":
        entries = [("Automatic", 0, True), *((name, number, True) for number, (name, _color) in enumerate(LABELS, 1))]
    elif state.menu_kind == "LIST":
        entries, gap = [(text, value, True) for text, value in choices(obj, state.menu_row)[0]], 0.0
        if not entries:
            return None
    else:
        entries = parent_menu_entries(sort_by_stack_order(layer_objects(context.scene)), obj)
    width = max(140.0, max(measure_text_width(label, 11) for label, _value, _on in entries) + 36.0)
    anchor = Rect(*state.menu_anchor)
    return entries, dropdown_menu(anchor, len(entries), width, region_w, region_h, state.menu_scroll, gap)


def _draw_menu(context, region_w: float, region_h: float) -> None:
    menu = open_menu(context, region_w, region_h)
    if menu is None:
        return
    entries, geo = menu
    state = get_runtime_state()
    obj = find_object(context.scene, state.menu_layer)
    is_label, is_list = state.menu_kind == "LABEL", state.menu_kind == "LIST"
    if is_list:
        current = choices(obj, state.menu_row)[1]
    else:
        current = obj.ae_timeline.label if is_label else (obj.parent.name_full if obj.parent else "")
    p = geo.panel
    draw_rect(p.x, p.y, p.w, p.h, AETheme.BG_MENU)
    _set_scissor(p)
    for index, ((label, value, enabled), item) in enumerate(zip(entries, geo.items)):
        if enabled and state.menu_hover == index:
            draw_rect(item.x, item.y, item.w, item.h, AETheme.BTN_ACTIVE)
        if value == current:
            draw_aa_circle(item.x + 11.0, item.y + item.h * 0.5, 2.5, AETheme.TEXT_PRIMARY)
        color = AETheme.TEXT_PRIMARY if enabled else AETheme.TEXT_MUTED
        text_x = item.x + 22.0
        if is_label:
            draw_rect(text_x, item.y + 5.0, 10.0, item.h - 10.0, label_color(obj.type, value))
            text_x += 17.0
        draw_text(label, text_x, item.y + 6.0, size=11, color=color)
        if index == 0 and not is_list:
            line_y = item.y - MENU_SEPARATOR_H * 0.5
            draw_line(item.x + 6.0, line_y, item.right - 6.0, line_y, AETheme.BORDER_SUBTLE)
    gpu.state.scissor_test_set(False)
    draw_rect_outline(p.x, p.y, p.w, p.h, AETheme.BORDER_SUBTLE)


def _draw_layer_switches(layer: LayerItem, switch_x, cy: float, state) -> None:
    """The shown switches of one layer row and the arrow that opens it."""
    part = state.hovered_part(layer.name)
    for kind, is_on in (("EYE", layer.visible), ("SOLO", layer.solo), ("LOCK", layer.locked), ("SHY", layer.shy)):
        if kind in switch_x:
            draw_switch(switch_x[kind], cy, kind, is_on, part == kind, is_dimmed=kind == "EYE" and layer.soloed_out)
    draw_disclosure(switch_x["ARROW"], cy, layer.expanded, AETheme.ICON)


def _draw_markers(layer: LayerItem, xs: list[float], row_y: float, bar_right: float, tb: Rect, selected: bool) -> None:
    """Markers of one layer on its bar, each followed by as much of its comment as fits."""
    red, green, blue, _alpha = layer.label_color
    brightness = 0.3 * red + 0.59 * green + 0.11 * blue
    brightness = brightness + 0.16 if selected else brightness * 0.68 + 0.04  # as the bar is drawn
    on_bar = AETheme.TEXT_ON_SELECTED if brightness > 0.42 else AETheme.TEXT_PRIMARY
    for x, (_frame, comment) in zip(xs, layer.markers):
        if comment and x <= tb.right:
            room = min(marker_label_end(x, xs, bar_right), tb.right) - x - 8.0
            text = fit_text(comment, room, 10)
            draw_text(text, x + 8.0, row_y + 6.0, size=10, color=on_bar if x < bar_right else AETheme.TEXT_PRIMARY)
        if tb.x - 6.0 <= x <= tb.right + 6.0:
            draw_marker(x, row_y + 3.0, AETheme.MARKER)


def _rows_on_screen(layers: list[LayerItem], lb: Rect, scroll_y: float) -> list[tuple[LayerItem, int, str | None, float]]:
    """(layer, its place in the list, heading or property, lower edge) of every row that can be seen.

    The row of a layer itself has None for the heading or property.
    """
    rows, y = [], lb.top + scroll_y
    for index, layer in enumerate(layers):
        if y < lb.y:
            break
        y -= AETheme.ROW_HEIGHT
        if y <= lb.top:
            rows.append((layer, index, None, y))
        for row in layer.properties:
            y -= AETheme.SUB_ROW_HEIGHT
            if y <= lb.top and y + AETheme.SUB_ROW_HEIGHT >= lb.y:
                rows.append((layer, index, row, y))
    return rows


def _draw_layers_and_tracks(
    context: bpy.types.Context,
    layout: TimelineLayout,
    layers: list[LayerItem],
    settings,
) -> None:
    rows = _rows_on_screen(layers, layout.layer_body, settings.scroll_y)
    _set_scissor(layout.track_body)
    _draw_frame_grid(context.scene, layout.track_body, settings)
    _draw_tracks(rows, layout.track_body, settings)
    _set_scissor(layout.layer_body)
    _draw_layer_list(rows, layout, int(context.scene.frame_current))
    gpu.state.scissor_test_set(False)


def _draw_frame_grid(scene, tb: Rect, settings) -> None:
    """Subtle vertical lines below the bars."""
    start_f, end_f = visible_frame_range(tb.x, tb.w, settings.scroll_x, settings.pixels_per_frame)
    major_step = ruler_scale(settings.pixels_per_frame, tb.w, frame_rate(scene)).major
    first_grid = max(0, (max(0, start_f) // major_step) * major_step)
    lines = []
    for f in range(first_grid, end_f + 1, major_step):
        gx = frame_to_x(f, tb.x, settings.scroll_x, settings.pixels_per_frame)
        lines += ((gx, tb.y), (gx, tb.top))
    draw_segments(lines, AETheme.GRID_VERTICAL)


def _add_row(boxes: Boxes, body: Rect, y: float, height: float, color) -> None:
    """Background of a row and the line below it."""
    boxes.rect(body.x, y, body.w, height, color)
    boxes.line(body.x, body.right, y, AETheme.BORDER_DARK)


def _draw_tracks(rows, tb: Rect, settings) -> None:
    """The right half: the bars of the layers with their markers, and keyframes."""
    state = get_runtime_state()
    boxes, borders, bright_edges, bars = Boxes(), [], [], {}
    for layer, index, row, y in rows:
        if row is not None:
            _add_row(boxes, tb, y, AETheme.SUB_ROW_HEIGHT, AETheme.BG_ROW_SUB)
            continue
        if layer.selected:
            track_bg = AETheme.BG_TRACK_LAYER_SELECTED
        else:
            track_bg = AETheme.BG_ROW_EVEN if index % 2 == 0 else AETheme.BG_ROW_ODD
        _add_row(boxes, tb, y, AETheme.ROW_HEIGHT, track_bg)

        bar_x1 = frame_to_x(layer.frame_in, tb.x, settings.scroll_x, settings.pixels_per_frame)
        bar_x2 = frame_to_x(layer.frame_out, tb.x, settings.scroll_x, settings.pixels_per_frame)
        bar_w, bar_h = max(6.0, bar_x2 - bar_x1), AETheme.ROW_HEIGHT - 4.0
        bars[y] = bar_x1 + bar_w
        r, g, b, _ = layer.label_color
        if layer.selected or state.drag_bar_layer == layer.name:
            col_top = (min(1.0, r + 0.28), min(1.0, g + 0.28), min(1.0, b + 0.28), 0.98)
            col_bot = (min(1.0, r + 0.05), min(1.0, g + 0.05), min(1.0, b + 0.05), 0.96)
            boxes.rect(bar_x1, y + 2.0, bar_w, bar_h, col_bot, col_top)
            # AE style: white edge only on the top and left side of the selected bar
            bar_top = y + AETheme.ROW_HEIGHT - 2.0
            bright_edges += ((bar_x1, bar_top - 0.5), (bar_x1 + bar_w, bar_top - 0.5))
            bright_edges += ((bar_x1 + 0.5, y + 2.0), (bar_x1 + 0.5, bar_top))
        else:
            boxes.rect(bar_x1, y + 2.0, bar_w, bar_h, (r, g, b, 0.68))
            borders += outline(bar_x1, y + 2.0, bar_w, bar_h)
    boxes.draw()
    draw_segments(borders, AETheme.BORDER_DARK)
    draw_segments(bright_edges, AETheme.BAR_BORDER_SELECTED, width=1.5)

    for layer, _index, row, y in rows:
        if row is not None:
            _draw_keyframes(layer, row, tb, y + AETheme.SUB_ROW_HEIGHT * 0.5, settings)
        elif layer.markers:
            xs = [frame_to_x(frame, tb.x, settings.scroll_x, settings.pixels_per_frame) for frame, _comment in layer.markers]
            _draw_markers(layer, xs, y, bars[y], tb, layer.selected)


def _draw_keyframes(layer: LayerItem, row: str, tb: Rect, cy: float, settings) -> None:
    """The keyframes of a property. Next to the heading of a closed group, dots show where there are some."""
    if row not in layer.groups:
        selected = get_runtime_state().selected_keyframes
        for key in layer.keyframes.get(row, ()):
            key_x = frame_to_x(key.frame, tb.x, settings.scroll_x, settings.pixels_per_frame)
            if tb.x - 8.0 <= key_x <= tb.right + 8.0:
                draw_ae_keyframe(key_x, cy, key, (layer.name, row, key.frame) in selected)
    elif not layer.is_open(row):
        # many bones share the same keyframes
        keys = {id(keys): keys for name in layer.rows_in(row) if (keys := layer.keyframes.get(name))}
        for frame in {key.frame for shared in keys.values() for key in shared}:
            key_x = frame_to_x(frame, tb.x, settings.scroll_x, settings.pixels_per_frame)
            if tb.x - 3.0 <= key_x <= tb.right + 3.0:
                draw_key_dot(key_x, cy)


def _name_cell(layout: TimelineLayout) -> tuple[float, float]:
    """Left edge and width of the names of the layers."""
    x = layout.layer_body.x + layout.col2_x + LAYER_ICON_ROOM
    return x, max(20.0, layout.name_right - 3.0 - x)


def _is_border_only(layer: LayerItem, state) -> bool:
    """Selected only because a property was selected first: white border, no fill."""
    return layer.name in state.implicit_layers and layer.name not in state.selected_layers


def _draw_layer_list(rows, layout: TimelineLayout, current_frame: int) -> None:
    """The left half: everything about the layers, and the properties of those that are open."""
    state = get_runtime_state()
    lb = layout.layer_body
    boxes = Boxes()
    for layer, index, row, y in rows:
        if row is None:
            _add_layer_boxes(boxes, layer, index, layout, y, state)
        else:
            _add_row(boxes, lb, y, AETheme.SUB_ROW_HEIGHT, AETheme.BG_ROW_SUB)
    boxes.draw()

    # (layer, property) pairs that count as "selected" (property itself or any of its keyframes)
    selected_prop_keys = set(state.selected_props)
    selected_prop_keys.update((lname, pname) for lname, pname, _ in state.selected_keyframes)
    for layer, _index, row, y in rows:
        if row is None:
            _draw_layer_row(layer, layout, y, current_frame, state)
        elif row in layer.groups:
            _draw_heading(layer, layer.groups[row], layout, y)
        else:
            _draw_property(layer, row, (layer.name, row) in selected_prop_keys, layout, y, current_frame)


def _add_layer_boxes(boxes: Boxes, layer: LayerItem, index: int, layout: TimelineLayout, row_y: float, state) -> None:
    """What is behind the texts and icons of a layer."""
    if layer.selected:
        bg_col = AETheme.BG_LAYER_SELECTED
    elif state.hovered_layer_name == layer.name:
        bg_col = AETheme.BG_ROW_HOVER
    else:
        bg_col = AETheme.BG_ROW_EVEN if index % 2 == 0 else AETheme.BG_ROW_ODD
    _add_row(boxes, layout.layer_body, row_y, AETheme.ROW_HEIGHT, bg_col)
    if layout.label_x is not None:
        chip = label_chip_rect(layout.label_x, row_y)
        boxes.rect(chip.x, chip.y, chip.w, chip.h, layer.label_color)
    if layer.selected and not _is_border_only(layer, state):  # bright light-gray pill, matching AE reference
        name_x, name_w = _name_cell(layout)
        boxes.rect(name_x, row_y + 2.0, name_w, AETheme.ROW_HEIGHT - 4.0, AETheme.NAME_SELECTED_BG)


def _draw_layer_row(layer: LayerItem, layout: TimelineLayout, row_y: float, current_frame: int, state) -> None:
    """Switches, number, icon, name and the columns on the right of one layer."""
    lb, cy = layout.layer_body, row_y + AETheme.ROW_HEIGHT * 0.5
    _draw_layer_switches(layer, layout.switch_x, cy, state)
    if layout.number_x is not None:
        _draw_number_cell(f"{layer.index}", layout, _text_y(row_y, AETheme.ROW_HEIGHT))
    icon_col = AETheme.ICON_LAYER if layer.visible else AETheme.TEXT_MUTED
    draw_icon_layer(lb.x + layout.col2_x + LAYER_ICON_ROOM * 0.5, cy, layer.icon, icon_col)

    name_x, name_w = _name_cell(layout)
    if layer.selected and _is_border_only(layer, state):
        draw_rect_outline(name_x, row_y + 2.0, name_w, AETheme.ROW_HEIGHT - 4.0, AETheme.BAR_BORDER_SELECTED)
        name_col = AETheme.TEXT_PRIMARY
    elif layer.selected:
        name_col = AETheme.TEXT_ON_SELECTED
    else:
        is_shown = layer.visible and layer.frame_in <= current_frame <= layer.frame_out and not layer.soloed_out
        name_col = AETheme.TEXT_PRIMARY if is_shown else AETheme.TEXT_MUTED
    if state.whip_target == layer.name:
        # AE: outline and dim the layer the pick whip would connect to
        draw_rect_outline(name_x, row_y + 2.0, name_w, AETheme.ROW_HEIGHT - 4.0, AETheme.TEXT_SECONDARY)
        if not layer.selected:
            name_col = AETheme.TEXT_SECONDARY
    text_y = _text_y(row_y, AETheme.ROW_HEIGHT, 11)
    draw_text(fit_text(layer.name, name_w - 8.0, 11), name_x + 5.0, text_y, size=11, color=name_col)
    _draw_right_columns(layer, layout, row_y, state)


def _draw_row_name(text: str, x: float, end: float, sub_y: float, color, selected: bool) -> None:
    """Name of a heading or property. Selected ones have a lighter pill behind it, up to ``end``, not in the whole row."""
    if selected:
        draw_rect(x, sub_y + 2.0, max(0.0, end - x), AETheme.SUB_ROW_HEIGHT - 4.0, AETheme.BG_PROP_NAME_SELECTED)
    draw_text(fit_text(text, end - x - 7.0, 10), x + 5.0, _text_y(sub_y, AETheme.SUB_ROW_HEIGHT), size=10, color=color)


def _draw_heading(layer: LayerItem, group: Group, layout: TimelineLayout, sub_y: float) -> None:
    """Heading of a group: its arrow, its name and what is next to it."""
    state = get_runtime_state()
    part = state.hovered_part(layer.name, group.title)
    x, cy = layout.layer_body.x + layout.col2_x, sub_y + AETheme.SUB_ROW_HEIGHT * 0.5
    rows = layer.rows_in(group.title)
    if rows:
        draw_disclosure(x + LAYER_ICON_ROOM * 0.5, cy, layer.is_open(group.title), AETheme.ICON)
    text = group.choice or group.note or group.button
    text_x = list_rect(layout, sub_y).x if group.choice else value_cells(layout, group.title, [text])[0]
    has_text = layout.shows_values and bool(text)
    end = min(layout.name_right - 5.0, text_x - 5.0) if has_text else layout.name_right - 5.0
    is_selected = bool(rows) and all((layer.name, row) in state.selected_props for row in rows)
    _draw_row_name(group.title, x + LAYER_ICON_ROOM, end, sub_y, AETheme.TEXT_PRIMARY, is_selected)
    if has_text and group.choice:
        _draw_list_box(list_rect(layout, sub_y), text, part == "LIST")
    elif has_text:
        is_button = bool(group.button) and not layer.locked
        color = AETheme.TEXT_SECONDARY if not is_button else AETheme.ACCENT_HOVER if part == "BUTTON" else AETheme.TEXT_ACCENT
        text_y = _text_y(sub_y, AETheme.SUB_ROW_HEIGHT)
        draw_text(fit_text(text, layout.values_right - text_x - 6.0, 10), text_x, text_y, size=10, color=color)


def _draw_property(
    layer: LayerItem, prop_name: str, is_selected: bool, layout: TimelineLayout, sub_y: float, current_frame: int
) -> None:
    """Keyframe arrows, stopwatch, name and values of a property."""
    state = get_runtime_state()
    lb = layout.layer_body
    keys = layer.keyframes.get(prop_name, [])
    part = state.hovered_part(layer.name, prop_name)
    cy = sub_y + AETheme.SUB_ROW_HEIGHT * 0.5

    # < ◇ > keyframe navigator, as in After Effects only for animated properties
    if keys and layout.navigator_x is not None:
        key_x, on_key = layout.navigator_x, any(key.frame == current_frame for key in keys)
        draw_key_arrow(key_x - KEY_ARROW_X, cy, -1, keys[0].frame < current_frame, part == "PREVIOUS")
        draw_key_button(key_x, cy, on_key, part == "KEY")
        draw_key_arrow(key_x + KEY_ARROW_X, cy, 1, keys[-1].frame > current_frame, part == "NEXT")

    # Stopwatch icon (blue when animated) + Property Name + Blue Value
    x = lb.x + name_x(layout, layer, prop_name)
    if can_animate(layer.obj, prop_name):
        draw_icon_stopwatch(x + LAYER_ICON_ROOM * 0.5, cy, bool(keys), part == "STOPWATCH")
    name, x = layer.label_of(prop_name), x + LAYER_ICON_ROOM
    end = layout.name_right  # the name has the whole Layer Name column, up to the divider line
    if layout.shows_values and layer.values.get(prop_name) is not None:
        end = min(end, _draw_values(layer, prop_name, layout, sub_y))
    else:  # nothing next to it: a long one, like those of many bones, can go on, up to the keyframe arrows if they are there
        arrows = (layout.navigator_x or 0.0) - KEY_ARROW_X - 8.0
        end = min(arrows if arrows > x else lb.right, max(end, x + measure_text_width(name, 10) + 12.0))
    color = AETheme.TEXT_PRIMARY if keys or is_selected else AETheme.TEXT_SECONDARY
    _draw_row_name(name, x, end - 5.0, sub_y, color, is_selected)


def _draw_layer_drop_line(layout: TimelineLayout, layers: list[LayerItem], settings) -> None:
    """Insertion line shown while layers are dragged to a new place in the stack."""
    state = get_runtime_state()
    if not state.layer_drag_moved:
        return
    lb = layout.layer_body
    _index, gap_y = layer_drop_target(state.layer_drag_y, layer_block_heights(layers), lb.top + settings.scroll_y)
    gap_y = max(lb.y + 1.0, min(lb.top - 1.0, gap_y))  # stay visible when the gap is scrolled away
    draw_line(lb.x, gap_y, lb.right, gap_y, AETheme.TEXT_ACCENT, width=2.0)


def _draw_footer(layout: TimelineLayout, settings, smallest_zoom: float) -> None:
    hovered = get_runtime_state().hovered_zone
    fl = layout.footer_left
    fr = layout.footer_right
    draw_rect(fl.x, fl.y, fl.w, fl.h, AETheme.BG_FOOTER)
    draw_rect(fr.x, fr.y, fr.w, fr.h, AETheme.BG_FOOTER)
    draw_line(fl.x, fl.top, fr.right, fl.top, AETheme.BORDER_DARK)

    # Graph editor: auto-height toggle below the graph
    ab = layout.graph_auto_btn
    if settings.show_graph_editor and ab.w > 0.0:
        auto_on = get_runtime_state().graph_auto_height
        color = draw_button(ab.x, ab.y, ab.w, ab.h, auto_on, hovered == "GRAPH_AUTO")
        draw_icon_graph_auto_height(ab.x + ab.w * 0.5, ab.y + ab.h * 0.5, color)

    # Which graph is shown; a click changes to the other one
    tb = layout.graph_type_btn
    if settings.show_graph_editor and tb.w > 0.0:
        fill = AETheme.BTN_HOVER if hovered == "GRAPH_TYPE" else AETheme.BTN_BG
        draw_box(tb.x, tb.y, tb.w, tb.h, fill, AETheme.BORDER_SUBTLE)
        text = "Speed Graph" if settings.graph_speed else "Value Graph"
        text_x = tb.x + (tb.w - measure_text_width(text, 10)) * 0.5
        draw_text(text, text_x, _text_y(tb.y, tb.h), size=10, color=AETheme.TEXT_PRIMARY)

    # AE-style zoom slider on the right footer
    zs = layout.zoom_slider
    cy = zs.y + zs.h * 0.5
    pad = ZOOM_SLIDER_PAD
    draw_line(zs.x + pad, cy, zs.right - pad, cy, AETheme.BORDER_SUBTLE, width=2.0)
    knob_x = zs.x + pad + zoom_to_slider(settings.pixels_per_frame, smallest_zoom) * max(1.0, zs.w - pad * 2.0)
    draw_aa_circle(knob_x, cy, 4.0, AETheme.TEXT_PRIMARY)
    for zone, button in (("ZOOM_OUT", layout.zoom_out_btn), ("ZOOM_IN", layout.zoom_in_btn)):
        color = AETheme.ICON_HOVER if hovered == zone else AETheme.ICON
        draw_icon_mountains(button.x + button.w * 0.5, cy, zone == "ZOOM_IN", color)


def _draw_scroll_bar(zone: str, bar: ScrollBar | None) -> None:
    if bar is None:
        return
    state = get_runtime_state()
    active = bar.per_unit > 0.0 and zone in (state.hovered_zone, state.scroll_drag)
    draw_rect(bar.track.x, bar.track.y, bar.track.w, bar.track.h, AETheme.SCROLL_TRACK)
    thumb = bar.thumb
    color = AETheme.SCROLL_THUMB_HOVER if active else AETheme.SCROLL_THUMB
    draw_rect(thumb.x + 1.0, thumb.y + 1.0, thumb.w - 2.0, thumb.h - 2.0, color)


def _draw_playhead(context: bpy.types.Context, layout: TimelineLayout, settings) -> None:
    ruler = layout.ruler
    tb = layout.track_body
    screen = context.screen
    cti_frame, preview_frame = playhead_frames(
        context.scene.frame_current,
        get_runtime_state().play_start_frame,
        screen is not None and screen.is_animation_playing,
    )

    # Red playback line: track body only, no head
    if preview_frame is not None:
        rx = frame_to_x(preview_frame, ruler.x, settings.scroll_x, settings.pixels_per_frame)
        if ruler.x <= rx <= ruler.right:
            draw_line(rx, tb.y, rx, tb.top, AETheme.PLAYBACK_LINE, width=1.0)

    px = frame_to_x(cti_frame, ruler.x, settings.scroll_x, settings.pixels_per_frame)

    # One-frame-wide translucent white box right of the CTI line; only when zoomed in close enough
    frame_w = max(1.0, float(settings.pixels_per_frame))
    box_top = ruler.y + 22.0
    if frame_w >= AETheme.PLAYHEAD_BOX_MIN_PPF and px + frame_w >= ruler.x and px <= ruler.right:
        _set_scissor(Rect(ruler.x, tb.y, ruler.w, box_top - tb.y))
        gpu.state.blend_set("ALPHA")
        draw_rect(px, tb.y, frame_w, box_top - tb.y, AETheme.PLAYHEAD_FRAME_BOX)
        gpu.state.scissor_test_set(False)

    if not ruler.x - 0.5 <= px <= ruler.right + 0.5:  # it does not run through the layer list
        return

    # Vertical CTI line across track body and ruler
    draw_line(px, tb.y, px, box_top, AETheme.PLAYHEAD, width=1.0)

    # AE-style pentagon / shield playhead cap
    top_y = ruler.y + 30.0
    mid_y = ruler.y + 22.0
    tip_y = ruler.y + 15.0
    half_w = 5.5
    head = (
        (px - half_w, top_y),
        (px + half_w, top_y),
        (px + half_w, mid_y),
        (px, tip_y),
        (px - half_w, mid_y),
    )
    draw_poly_filled(head, AETheme.PLAYHEAD)


def _curve_color(channel, selected: bool) -> tuple[float, float, float, float]:
    """AE value-graph colors: X red, Y green, Z blue; single-dimension properties are red."""
    axis = channel.comp
    if channel.ndims <= 1:
        # A single axis split out of a vector keeps its own color (Y Position green, Z Rotation blue)
        axis = channel.index if channel.data_path in {"location", "rotation_euler", "scale"} else 0
    base = (AETheme.GRAPH_CURVE_X, AETheme.GRAPH_CURVE_Y, AETheme.GRAPH_CURVE_Z)[min(axis, 2)]
    k = 1.0 if selected else 0.62
    return (base[0] * k, base[1] * k, base[2] * k, 1.0)


def _dashed_h(x1: float, x2: float, y: float, color, tb: Rect, dash: float = 3.0, gap: float = 3.0) -> None:
    """Dotted horizontal line (curve extrapolation before the first / after the last key), as far as it is in sight."""
    verts = []
    x = x1 + max(0.0, (tb.x - x1) // (dash + gap)) * (dash + gap)
    while x < min(x2, tb.right):
        verts.extend(((x, y), (min(x + dash, x2), y)))
        x += dash + gap
    draw_segments(verts, color)


def _draw_graph_editor(context: bpy.types.Context, layout: TimelineLayout, settings) -> None:
    """Value or speed graph (as in After Effects) that replaces the layer bars in the track area."""
    scene = context.scene
    tb = layout.track_body
    ppf = settings.pixels_per_frame
    scroll_x = settings.scroll_x

    _set_scissor(tb)
    draw_rect(tb.x, tb.y, tb.w, tb.h, AETheme.BG_GRAPH)

    # Everything outside the work area (comp duration) is darker
    ws = frame_to_x(scene.frame_start, tb.x, scroll_x, ppf)
    we = frame_to_x(scene.frame_end, tb.x, scroll_x, ppf)
    if ws > tb.x:
        draw_rect(tb.x, tb.y, min(ws, tb.right) - tb.x, tb.h, AETheme.BG_GRAPH_OUTSIDE)
    if we < tb.right:
        left = max(we, tb.x)
        draw_rect(left, tb.y, tb.right - left, tb.h, AETheme.BG_GRAPH_OUTSIDE)

    # Vertical frame grid
    lo, hi = visible_frame_range(tb.x, tb.w, scroll_x, ppf)
    major_step = ruler_scale(ppf, tb.w, frame_rate(context.scene)).major
    first = max(0, (max(0, lo) // major_step) * major_step)
    verts = []
    for f in range(first, hi + 1, major_step):
        gx = frame_to_x(f, tb.x, scroll_x, ppf)
        verts.extend(((gx, tb.y), (gx, tb.top)))
    draw_segments(verts, AETheme.GRAPH_GRID)

    graph = ShownGraph(scene, layout, settings)
    channels, view, to_x, to_y = graph.channels, graph.view, graph.to_x, graph.to_y
    if not channels:
        has_bone = bool(get_runtime_state().selected_bones())
        text = "The curves of bones are in Blender's own Graph Editor" if has_bone else "Select a property or keyframe to show its graph"
        draw_text(text, tb.x + 14.0, tb.y + tb.h * 0.5, size=11, color=AETheme.TEXT_MUTED)
        gpu.state.scissor_test_set(False)
        return

    # Horizontal value grid + axis labels
    suffix = row_spec(find_object(scene, channels[0].layer), channels[0].prop).suffix + ("/s" if graph.is_speed else "")
    grid_verts = []
    labels = []
    for v in nice_grid_values(view.vmin, view.vmax):
        gy = to_y(v)
        grid_verts.extend(((tb.x, gy), (tb.right, gy)))
        labels.append((format_axis_value(v) + suffix, gy))
    draw_segments(grid_verts, AETheme.GRAPH_GRID)
    for text, gy in labels:
        draw_text(text, tb.x + 6.0, gy + 3.0, size=10, color=AETheme.GRAPH_AXIS_TEXT)

    # Curves (+ dotted extrapolation)
    for ch in channels:
        col = _curve_color(ch, ch.selected)
        if len(ch.samples) >= 2:
            draw_aa_polyline([(to_x(f), to_y(v)) for f, v in ch.samples], col, width=2.6 if ch.selected else 1.7)
        first_key = min(ch.keys, key=lambda k: k.frame)
        last_key = max(ch.keys, key=lambda k: k.frame)
        _dashed_h(tb.x, to_x(first_key.frame), to_y(first_key.value if ch.base is None else ch.base), col, tb)
        _dashed_h(to_x(last_key.frame), tb.right, to_y(last_key.value if ch.base is None else ch.base), col, tb)

    # Bezier handles of selected keys, then keyframe points. There can be thousands: each kind is drawn in one go
    handles, points = Shape(), Boxes()
    for ch in channels:
        for key in ch.keys:
            if key.selected and key.interpolation == "BEZIER":
                kx, ky = to_x(key.frame), to_y(key.value)
                for (hx, hy), shown in ((key.hl, key.has_left), (key.hr, key.has_right)):
                    if not shown:
                        continue
                    px, py = to_x(hx), to_y(hy)
                    if max(kx, px) >= tb.x - 8.0 and min(kx, px) <= tb.right + 8.0:
                        handles.line(((kx, ky), (px, py)), AETheme.GRAPH_HANDLE, 1.4)
                        handles.dot(px, py, 2.8, AETheme.GRAPH_HANDLE)
    handles.draw()
    for ch in channels:
        for key in ch.keys:
            kx, ky = to_x(key.frame), to_y(key.value)
            if kx < tb.x - 8.0 or kx > tb.right + 8.0:
                continue
            if key.selected:
                points.rect(kx - 3.5, ky - 3.5, 7.0, 7.0, AETheme.GRAPH_HANDLE)
            else:
                points.framed(kx - 3.5, ky - 3.5, 7.0, 7.0, AETheme.GRAPH_KEY_FILL, AETheme.GRAPH_KEY_BORDER)
    points.draw()

    # Transform box around two or more selected keys (8 white handles + center target)
    box = None if graph.is_speed else screen_box(selected_screen_points(channels, to_x, to_y))
    if box is not None:
        x1, y1, x2, y2 = box
        draw_rect(x1, y1, x2 - x1, y2 - y1, AETheme.GRAPH_BOX_FILL)
        draw_rect_outline(x1, y1, x2 - x1, y2 - y1, AETheme.GRAPH_BOX_BORDER)
        for hx, hy in box_handle_points(box).values():
            draw_rect(hx - 3.0, hy - 3.0, 6.0, 6.0, AETheme.GRAPH_BOX_HANDLE)
        cx, cy = (x1 + x2) * 0.5, (y1 + y2) * 0.5
        ring = [(cx + math.cos(a * math.pi / 6.0) * 4.5, cy + math.sin(a * math.pi / 6.0) * 4.5) for a in range(13)]
        draw_aa_polyline(ring, AETheme.GRAPH_BOX_HANDLE, width=1.2)
        draw_segments(
            ((cx - 7.0, cy), (cx - 2.5, cy), (cx + 2.5, cy), (cx + 7.0, cy),
             (cx, cy - 7.0), (cx, cy - 2.5), (cx, cy + 2.5), (cx, cy + 7.0)),
            AETheme.GRAPH_BOX_HANDLE,
            width=1.2,
        )
    gpu.state.scissor_test_set(False)


def draw_timeline(context: bpy.types.Context, layout: TimelineLayout) -> None:
    """Draw the whole timeline."""
    scene, region = context.scene, context.region
    settings = scene.ae_timeline
    width = region.width / scale.factor
    state = get_runtime_state()
    is_running_here = context.window is not None and context.window.as_pointer() == state.window_id
    if is_running_here:
        # Show a selection made in the viewport or the Outliner right away
        follow_blender(context)
    layers = listed_layers(context, only_looking=True)
    layers_height = sum(layer_block_heights(layers))
    span = used_frames(scene)
    if is_running_here:
        state.layers_height, state.frame_span = layers_height, span

    gpu.state.blend_set("ALPHA")
    gpu.state.scissor_test_set(False)  # Blender 5.0 leaves it on, and everything up to the first clipped part was missing
    gpu.matrix.push()
    try:
        gpu.matrix.scale_uniform(scale.factor)
        p = layout.panel
        draw_rect(p.x, p.y, p.w, p.h, AETheme.BG_PANEL)

        _draw_top_left_bar(context, layout, settings)
        _draw_layer_header(layout)
        _draw_work_area_and_ruler(context, layout, settings)
        _draw_layers_and_tracks(context, layout, layers, settings)
        if not layers and len(scene.objects) > 0:
            lb = layout.layer_body
            _set_scissor(lb)
            if state.search_text:
                message = "No matching layers"
            elif layer_objects(scene):
                message = "All layers are shy"
            else:
                message = "The collections of all objects are switched off"
            draw_text(message, lb.x + 14.0, lb.top - 20.0, size=11, color=AETheme.TEXT_MUTED)
            gpu.state.scissor_test_set(False)
        _draw_layer_drop_line(layout, layers, settings)
        _draw_column_move(layout)
        if settings.show_graph_editor:
            _draw_graph_editor(context, layout, settings)
        _draw_footer(layout, settings, zoom_limit(layout, span))
        _draw_scroll_bar("SCROLL_X", horizontal_bar(layout, settings, span))

        # Center Splitter
        sp = layout.splitter
        sp_col = AETheme.SPLITTER_HOVER if (state.hovered_zone == "SPLITTER" or state.is_dragging_splitter) else AETheme.SPLITTER
        draw_rect(sp.x, sp.y, sp.w, sp.h, sp_col)

        # Marquee Selection Box (AE / Windows gray translucent box)
        if state.is_box_selecting:
            bx1 = min(state.box_start_x, state.box_end_x)
            bx2 = max(state.box_start_x, state.box_end_x)
            by1 = min(state.box_start_y, state.box_end_y)
            by2 = max(state.box_start_y, state.box_end_y)
            if (bx2 - bx1) >= 3.0 or (by2 - by1) >= 3.0:
                clip_rect = layout.layer_body if state.box_zone == "LAYER_BODY" else layout.track_body
                _set_scissor(clip_rect)
                gpu.state.blend_set("ALPHA")
                draw_rect(bx1, by1, bx2 - bx1, by2 - by1, (0.85, 0.85, 0.85, 0.14))
                draw_rect_outline(bx1, by1, bx2 - bx1, by2 - by1, (0.85, 0.85, 0.85, 0.78), width=2.0)
                gpu.state.scissor_test_set(False)

        # Playhead / CTI
        _draw_playhead(context, layout, settings)
        _draw_scroll_bar("SCROLL_Y", vertical_bar(layout, settings, layers_height))
        _draw_pick_whip(layout, layers, settings)
        _draw_menu(context, width, region.height / scale.factor)
    finally:
        gpu.matrix.pop()
        gpu.state.scissor_test_set(False)
        gpu.state.blend_set("NONE")
        gpu.state.line_width_set(1.0)
