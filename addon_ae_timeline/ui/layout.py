"""Layout geometry and hit-testing of the timeline."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ..core.columns import DEFAULT_COLUMNS, DEFAULT_ORDER, WIDTHS, column_order, column_widths, visible_columns
from ..core.time_math import clamp
from . import scale
from .theme import AETheme


@dataclass(frozen=True)
class Rect:
    """Axis-aligned 2D rectangle in Blender region pixel coordinates (origin bottom-left)."""

    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def top(self) -> float:
        return self.y + self.h

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px <= self.right and self.y <= py <= self.top


# Switches of each column, relative to its left edge; ARROW opens a layer and is always there
_SWITCH_COLUMNS: dict[str, dict[str, float]] = {
    "AV": {"EYE": 14.0, "SOLO": 30.0, "LOCK": 46.0}, "SWITCHES": {"SHY": 11.0}, "ARROW": {"ARROW": 12.0},
}
_FIXED_WIDTHS = {"AV": 49.0, "SWITCHES": 20.0, "ARROW": 20.0, "LABEL": 20.0, "NUMBER": 21.0, "KEYS": 48.0}
_SWITCH_PADDING = 9.0
_VALUES_ROOM = 210.0      # for the name and the values of a property
_NAMES_ROOM, _NUMBERS_ROOM = 118.0, 142.0  # the same when both are in the Layer Name column
_NARROW_PANEL = 280.0     # up to this width there is no room for values and parents
LAYER_ICON_ROOM = 18.0     # in front of a layer name
GROUP_INDENT = 14.0        # of the properties below a heading
_LIST_WIDTH = 104.0        # box next to a heading
_MIN_NAME_WIDTH = 60.0 + LAYER_ICON_ROOM
_MIN_PANEL_WIDTH = 250.0  # when columns are hidden: keeps the search box
_NORMAL_NUM_WIDTH = 28.0  # the split ratio is for a panel with this much room for label and number


@dataclass(frozen=True)
class TimelineLayout:
    """Computed pixel rectangles for every section of the AE Timeline."""

    panel: Rect
    top_left_bar: Rect
    timecode: Rect
    graph_toggle_btn: Rect
    layer_header: Rect
    layer_body: Rect
    splitter: Rect
    column_divider: Rect
    work_area: Rect
    ruler: Rect
    track_body: Rect
    footer_left: Rect
    footer_right: Rect
    zoom_slider: Rect
    zoom_out_btn: Rect  # mountains at both ends of the slider
    zoom_in_btn: Rect
    col_divider_1: Rect  # after the switches column (eye / arrow)
    col_divider_2: Rect  # after the label colour / # column, i.e. before Layer Name
    col1_x: float        # x of the first column line, relative to the layer panel's left edge
    col2_x: float        # x of the second column line = where the Layer Name column starts
    name_right: float    # where the Layer Name column ends
    switch_x: Mapping[str, float]  # centre x of the shown switches of a layer row
    label_x: float | None          # x of the label color chips, None when hidden
    number_x: float | None         # x of the layer numbers, None when hidden
    navigator_x: float | None      # middle of the keyframe arrows of property rows, None when hidden
    keys_x: float | None           # x of the Keys column, None when hidden
    right_columns: Mapping[str, tuple[float, float]]  # (left, right) of the columns after Layer Name
    spans: Mapping[str, tuple[float, float]]    # (left, right) of every shown column, from left to right
    column_edges: Mapping[str, Rect]            # grab zones at the right edge of columns with a width of their own
    values_left: float   # property values start after this...
    values_right: float  # ...and end before this
    shows_values: bool             # False when the panel is too narrow for property values
    graph_auto_btn: Rect
    graph_type_btn: Rect
    search_box: Rect  # zero width when there is no room for it
    hide_shy_btn: Rect


def compute_layout(
    region_width: float,
    region_height: float,
    split_ratio: float,
    col_switch_w: float = AETheme.COL_SWITCH_WIDTH,
    col_num_w: float = AETheme.COL_NUM_WIDTH,
    columns: frozenset[str] = DEFAULT_COLUMNS,
    order: tuple[str, ...] = DEFAULT_ORDER,
    widths: Mapping[str, float] | None = None,
) -> TimelineLayout:
    """Compute all rectangles of the timeline, which fills its editor."""
    panel_h = float(region_height)
    clamped_split = clamp(split_ratio, 0.22, 0.65)

    panel = Rect(0.0, 0.0, float(region_width), panel_h)
    # Header columns the user can widen shift everything after them; the sidebar grows with them.
    col1_w = clamp(col_switch_w, AETheme.COL_SWITCH_WIDTH, AETheme.COL_MAX_WIDTH)
    col2_w = clamp(col_num_w, AETheme.COL_NUM_WIDTH, AETheme.COL_MAX_WIDTH)
    max_left_w = max(60.0, float(region_width) - 60.0)
    base_w = min(
        round(float(region_width) * clamped_split) + (col1_w - AETheme.COL_SWITCH_WIDTH) + (col2_w - AETheme.COL_NUM_WIDTH),
        max_left_w,
    )
    shows_values = base_w > _NARROW_PANEL
    widths = widths or {key: normal for key, (normal, _smallest) in WIDTHS.items()}
    sizes = {**_FIXED_WIDTHS, **widths}
    sizes["ARROW"] += col1_w - AETheme.COL_SWITCH_WIDTH
    number_key = "NUMBER" if "NUMBER" in columns else "LABEL"
    sizes[number_key] += col2_w - AETheme.COL_NUM_WIDTH

    shown = [key for key in order if key == "NAME" or (key in columns and (key != "PARENT" or shows_values))]
    # The arrow that opens a layer stays in front of its label, number and name
    shown.insert(next(i for i, key in enumerate(shown) if key in {"LABEL", "NUMBER", "KEYS", "NAME"}), "ARROW")
    # Switch columns bring their own space on the left only: add some, except between the lock and the arrow
    for key, follower in zip(shown, [*shown[1:], None]):
        if key == "SWITCHES" or (key == "AV" and follower != "ARROW"):
            sizes[key] += _SWITCH_PADDING

    # The panel grows and shrinks with the columns; the width set by the user is for the normal ones
    normal_w = col1_w + col2_w - AETheme.COL_NUM_WIDTH + _NORMAL_NUM_WIDTH + (AETheme.PARENT_COL_WIDTH if shows_values else 0.0)
    wanted = base_w - normal_w + sum(sizes[key] for key in shown if key != "NAME") + LAYER_ICON_ROOM
    if not shows_values:
        wanted = max(wanted, base_w)

    # The keyframe arrows of property rows: in the Keys column, else below the A/V switches as in After Effects
    navigator_key = next((key for key in ("KEYS", "AV") if key in shown), None)
    while True:
        split = shown.index("NAME")
        col2_x = sum(sizes[key] for key in shown[:split])
        after_w = sum(sizes[key] for key in shown[split + 1:])
        # Values go right after Layer Name, or after the keyframe arrows when those are there
        values_in_name = False
        values_offset = 0.0
        if navigator_key in shown[split + 1:]:
            before = sum(sizes[key] for key in shown[split + 1:shown.index(navigator_key)])
            if before < _VALUES_ROOM - 40.0:
                values_offset = before + sizes[navigator_key]
                values_in_name = after_w - values_offset < _VALUES_ROOM - 40.0
        name_room = _MIN_NAME_WIDTH
        smallest = 0.0
        if shows_values:
            smallest = max(_MIN_PANEL_WIDTH, col2_x + _VALUES_ROOM)
            if values_in_name:
                name_room = _NAMES_ROOM + _NUMBERS_ROOM
        left_w = min(max(wanted, smallest, col2_x + name_room + 3.0 + after_w), max_left_w)
        if left_w - 3.0 - after_w - col2_x >= _MIN_NAME_WIDTH:
            break
        # No room in a small viewport: leave out the last column that is not needed
        spare = next((key for key in reversed(shown) if key in WIDTHS), None)
        if spare is None:
            break
        shown.remove(spare)

    spans = {}
    x = 0.0
    for key in shown:
        width = left_w - after_w - col2_x if key == "NAME" else sizes[key]
        spans[key] = (x, x + width)
        x += width
    name_right = spans["NAME"][1] - 3.0
    spans["NAME"] = (col2_x, name_right)
    if values_in_name:
        values_left, values_right = name_right - _NUMBERS_ROOM, name_right
    else:
        values_left, values_right = name_right + values_offset, left_w
    arrow_x, col1_x = spans.pop("ARROW")
    switch_x = {
        switch: left + offset
        for key, left in (*((key, span[0]) for key, span in spans.items()), ("ARROW", arrow_x))
        for switch, offset in _SWITCH_COLUMNS.get(key, {}).items()
    }
    label_x, number_x, keys_x = (spans[key][0] if key in spans else None for key in ("LABEL", "NUMBER", "KEYS"))
    navigator_x = None
    if navigator_key is not None:
        navigator_x = keys_x + 23.0 if navigator_key == "KEYS" else switch_x["SOLO"]
    right_columns = {key: span for key, span in spans.items() if key in WIDTHS}
    splitter_w = AETheme.SPLITTER_WIDTH
    right_x = left_w + splitter_w
    right_w = max(40.0, float(region_width) - right_x)

    # Top header height = TOP_BAR_HEIGHT (36) + LAYER_HEADER_HEIGHT (22) = 58px
    header_total_h = AETheme.TOP_BAR_HEIGHT + AETheme.LAYER_HEADER_HEIGHT
    body_top_y = max(AETheme.FOOTER_HEIGHT, panel_h - header_total_h)
    body_h = max(0.0, body_top_y - AETheme.FOOTER_HEIGHT)

    # Left top bar & layer header
    top_left_y = panel_h - AETheme.TOP_BAR_HEIGHT
    top_left_bar = Rect(0.0, top_left_y, left_w, AETheme.TOP_BAR_HEIGHT)
    timecode = Rect(10.0, top_left_y + 3.0, min(92.0, left_w - 10.0), AETheme.TOP_BAR_HEIGHT - 6.0)
    layer_header = Rect(0.0, body_top_y, left_w, AETheme.LAYER_HEADER_HEIGHT)

    # Graph Editor icon button at the right end of top_left_bar (next to splitter)
    btn_size = 22.0
    graph_toggle_btn = Rect(
        max(4.0, left_w - btn_size - 6.0),
        top_left_y + (AETheme.TOP_BAR_HEIGHT - btn_size) * 0.5,
        btn_size,
        btn_size,
    )

    # Hide Shy Layers button, left of the graph button
    hide_shy_btn = Rect(graph_toggle_btn.x - 28.0, graph_toggle_btn.y, btn_size, btn_size)
    if hide_shy_btn.x < 108.0:  # it would cover the timecode
        hide_shy_btn = Rect(0.0, 0.0, 0.0, 0.0)

    # Search box between the timecode and the graph button
    search_x = 112.0
    search_w = graph_toggle_btn.x - search_x - 36.0
    search_box = Rect(search_x, top_left_y + 8.0, search_w, 20.0) if search_w > 45.0 else Rect(0.0, 0.0, 0.0, 0.0)

    # Right work area + time ruler aligned with left header_total_h
    work_area_y = panel_h - AETheme.WORK_AREA_HEIGHT
    track_w = max(40.0, right_w - AETheme.SCROLL_STRIP_WIDTH)  # the vertical scroll bar has a strip of its own
    work_area = Rect(right_x, work_area_y, track_w, AETheme.WORK_AREA_HEIGHT)
    ruler = Rect(right_x, body_top_y, track_w, header_total_h - AETheme.WORK_AREA_HEIGHT)

    # Bodies & splitter
    layer_body = Rect(0.0, AETheme.FOOTER_HEIGHT, left_w, body_h)
    track_body = Rect(right_x, AETheme.FOOTER_HEIGHT, track_w, body_h)
    splitter = Rect(left_w, AETheme.FOOTER_HEIGHT, splitter_w, panel_h - AETheme.FOOTER_HEIGHT)

    # Small divider between "Layer Name" and the next column (header row only).
    # Zero-width when no column follows it, e.g. in a narrow sidebar.
    if after_w > 0.0:
        divider_cx = name_right
        divider_w = AETheme.COLUMN_DIVIDER_HIT_WIDTH
        column_divider = Rect(divider_cx - divider_w * 0.5, body_top_y, divider_w, AETheme.LAYER_HEADER_HEIGHT)
    else:
        column_divider = Rect(0.0, 0.0, 0.0, 0.0)

    col_div_w = AETheme.COLUMN_DIVIDER_HIT_WIDTH
    col_divider_1 = Rect(col1_x - col_div_w * 0.5, body_top_y, col_div_w, AETheme.LAYER_HEADER_HEIGHT)
    if number_key in spans:
        number_right = spans[number_key][1]
        col_divider_2 = Rect(number_right - col_div_w * 0.5, body_top_y, col_div_w, AETheme.LAYER_HEADER_HEIGHT)
    else:
        col_divider_2 = Rect(0.0, 0.0, 0.0, 0.0)
    column_edges = {
        key: Rect(right - 8.0, body_top_y, col_div_w, AETheme.LAYER_HEADER_HEIGHT)
        for key, (_left, right) in right_columns.items()
    }

    # Footer
    footer_left = Rect(0.0, 0.0, left_w, AETheme.FOOTER_HEIGHT)
    footer_right = Rect(right_x, 0.0, right_w, AETheme.FOOTER_HEIGHT)
    zoom_w = min(130.0, max(60.0, right_w * 0.25))
    zoom_out_btn = Rect(right_x + 4.0, 1.0, 20.0, AETheme.FOOTER_HEIGHT - 2.0)
    zoom_slider = Rect(zoom_out_btn.right, 3.0, zoom_w, AETheme.FOOTER_HEIGHT - 6.0)
    zoom_in_btn = Rect(zoom_slider.right, 1.0, 24.0, AETheme.FOOTER_HEIGHT - 2.0)
    # Auto-height toggle of the graph editor (magnifier with up/down arrows), right of the zoom
    auto_btn_w = 34.0
    graph_auto_btn = Rect(zoom_in_btn.right + 10.0, 2.0, auto_btn_w, AETheme.FOOTER_HEIGHT - 4.0)
    if graph_auto_btn.right > right_x + right_w - 4.0:
        graph_auto_btn = Rect(0.0, 0.0, 0.0, 0.0)
    # Value / speed graph switch next to it; the most useful one stays when there is only room for one
    graph_type_btn = Rect(graph_auto_btn.right + 8.0, 2.0, 82.0, AETheme.FOOTER_HEIGHT - 4.0)
    if graph_auto_btn.w <= 0.0 or graph_type_btn.right > right_x + right_w - 4.0:
        graph_auto_btn, graph_type_btn = Rect(0.0, 0.0, 0.0, 0.0), Rect(zoom_in_btn.right + 10.0, 2.0, 82.0, AETheme.FOOTER_HEIGHT - 4.0)
        if graph_type_btn.right > right_x + right_w - 4.0:
            graph_type_btn = Rect(0.0, 0.0, 0.0, 0.0)

    return TimelineLayout(
        panel=panel,
        top_left_bar=top_left_bar,
        timecode=timecode,
        graph_toggle_btn=graph_toggle_btn,
        layer_header=layer_header,
        layer_body=layer_body,
        splitter=splitter,
        column_divider=column_divider,
        work_area=work_area,
        ruler=ruler,
        track_body=track_body,
        footer_left=footer_left,
        footer_right=footer_right,
        zoom_slider=zoom_slider,
        zoom_out_btn=zoom_out_btn,
        zoom_in_btn=zoom_in_btn,
        col_divider_1=col_divider_1,
        col_divider_2=col_divider_2,
        col1_x=col1_x,
        col2_x=col2_x,
        name_right=name_right,
        switch_x=switch_x,
        label_x=label_x,
        number_x=number_x,
        navigator_x=navigator_x,
        keys_x=keys_x,
        right_columns=right_columns,
        spans=spans,
        column_edges=column_edges,
        values_left=values_left,
        values_right=values_right,
        shows_values=shows_values,
        graph_auto_btn=graph_auto_btn,
        graph_type_btn=graph_type_btn,
        search_box=search_box,
        hide_shy_btn=hide_shy_btn,
    )


def layout_for(region, settings) -> TimelineLayout:
    """Layout of the timeline in this region, in units of the timeline (see scale.py)."""
    return compute_layout(
        region.width / scale.factor,
        region.height / scale.factor,
        settings.split_ratio,
        settings.col_switch_w,
        settings.col_num_w,
        visible_columns(settings),
        column_order(settings),
        column_widths(settings),
    )


COLUMN_EDGE = "COLUMN_EDGE_"  # zone of a draggable column edge, followed by the column


def hit_test_zone(px: float, py: float, layout: TimelineLayout) -> str:
    """Return the semantic UI zone under cursor (px, py)."""
    if not layout.panel.contains(px, py):
        return "OUTSIDE"
    if layout.graph_toggle_btn.contains(px, py):
        return "GRAPH_TOGGLE"
    if layout.hide_shy_btn.w > 0.0 and layout.hide_shy_btn.contains(px, py):
        return "HIDE_SHY"
    if layout.search_box.w > 0.0 and layout.search_box.contains(px, py):
        return "SEARCH"
    if layout.timecode.contains(px, py):
        return "TIMECODE"
    if layout.top_left_bar.contains(px, py):
        return "TOP_LEFT_BAR"
    if layout.splitter.contains(px, py) and px < layout.splitter.right:  # the first frame starts there
        return "SPLITTER"
    if layout.column_divider.w > 0.0 and layout.column_divider.contains(px, py):
        return "COLUMN_DIVIDER"
    if layout.col_divider_1.contains(px, py):
        return "COL_DIVIDER_1"
    if layout.col_divider_2.w > 0.0 and layout.col_divider_2.contains(px, py):
        return "COL_DIVIDER_2"
    for key, edge in layout.column_edges.items():
        if edge.contains(px, py):
            return COLUMN_EDGE + key
    if layout.work_area.contains(px, py):
        return "WORK_AREA"
    if layout.ruler.contains(px, py):
        return "RULER"
    if layout.layer_header.contains(px, py):
        return "LAYER_HEADER"
    if layout.layer_body.contains(px, py):
        return "LAYER_BODY"
    if layout.track_body.contains(px, py):
        return "TRACK_BODY"
    if layout.zoom_slider.contains(px, py):
        return "ZOOM_SLIDER"
    if layout.zoom_out_btn.contains(px, py):
        return "ZOOM_OUT"
    if layout.zoom_in_btn.contains(px, py):
        return "ZOOM_IN"
    if layout.graph_auto_btn.w > 0.0 and layout.graph_auto_btn.contains(px, py):
        return "GRAPH_AUTO"
    if layout.graph_type_btn.w > 0.0 and layout.graph_type_btn.contains(px, py):
        return "GRAPH_TYPE"
    if layout.footer_left.contains(px, py) or layout.footer_right.contains(px, py):
        return "FOOTER"
    return "PANEL"


def switch_at(mx: float, switch_x: Mapping[str, float]) -> str | None:
    """Switch of the layer row under a mouse X (relative to the layer panel), or None."""
    name = min(switch_x, key=lambda key: abs(mx - switch_x[key]))
    return name if abs(mx - switch_x[name]) <= 8.0 else None


KEY_ARROW_X = 16.0  # from the keyframe button to the arrows on both sides, which are below the eye and the lock


def navigator_at(mx: float, layout: TimelineLayout) -> str | None:
    """"PREVIOUS", "KEY" or "NEXT": the part of the keyframe arrows under a mouse X."""
    if layout.navigator_x is None:
        return None
    from_button = mx - layout.navigator_x
    if abs(from_button) > KEY_ARROW_X + 8.0:
        return None
    if abs(from_button) <= 8.0:
        return "KEY"
    return "PREVIOUS" if from_button < 0.0 else "NEXT"


def right_column_at(mx: float, layout: TimelineLayout) -> str | None:
    """Column after Layer Name under a mouse X."""
    return next((key for key, (left, right) in layout.right_columns.items() if left <= mx < right), None)


def column_at(mx: float, layout: TimelineLayout) -> str | None:
    """Any column of the layer panel under a mouse X, None between them."""
    return next((key for key, (left, right) in layout.spans.items() if left <= mx < right), None)


def is_on_label(mx: float, layout: TimelineLayout) -> bool:
    """On the label colors or right beside them. Their column can be wider than that."""
    return layout.label_x is not None and layout.label_x <= mx < layout.label_x + _FIXED_WIDTHS["LABEL"]


def layer_part_at(mx: float, layout: TimelineLayout) -> str | None:
    """What a layer row has under a mouse X: a switch, "ARROW", "LABEL", "NAME", "WHIP", "PARENT" or another column."""
    column = right_column_at(mx, layout)
    if column == "PARENT":
        left, right = layout.right_columns["PARENT"]
        whip, box = pickwhip_rect(right, 0.0, left), parent_box_rect(right, 0.0, left)
        return "WHIP" if whip.x <= mx <= whip.right else "PARENT" if box.x <= mx <= box.right else None
    if column is not None:
        return column
    if layout.col2_x <= mx <= layout.name_right:
        return "NAME" if mx <= layout.name_right - 3.0 else None
    return switch_at(mx, layout.switch_x) or ("LABEL" if is_on_label(mx, layout) else None)


def column_drop(mx: float, layout: TimelineLayout) -> tuple[str | None, float]:
    """(column a dragged header would land in front of, None for the end; x of that gap)."""
    x = 0.0
    for key, (left, right) in layout.spans.items():
        if mx < (left + right) * 0.5:
            return key, left
        x = right
    return None, x


def search_clear_rect(search_box: Rect) -> Rect:
    """The x at the right end of the search box (shown while there is text)."""
    return Rect(search_box.right - 18.0, search_box.y, 18.0, search_box.h)


ZOOM_SLIDER_PAD = 10.0  # the line is shorter than the hit box so the knob fits at both ends


def slider_position(mx: float, slider: Rect) -> float:
    """Knob position (0..1) for a mouse X on the zoom slider."""
    return clamp((mx - slider.x - ZOOM_SLIDER_PAD) / max(1.0, slider.w - ZOOM_SLIDER_PAD * 2.0), 0.0, 1.0)


def pickwhip_rect(right: float, row_y: float, left: float | None = None) -> Rect:
    """Hit box of the parent pick whip icon at the start of the Parent & Link column."""
    return Rect(right - AETheme.PARENT_COL_WIDTH if left is None else left, row_y + 2.0, 18.0, AETheme.ROW_HEIGHT - 4.0)


def parent_box_rect(right: float, row_y: float, left: float | None = None) -> Rect:
    """Hit/draw box of the parent dropdown, right of the pick whip."""
    x = pickwhip_rect(right, row_y, left).right + 2.0
    return Rect(x, row_y + 3.0, right - x - 6.0, AETheme.ROW_HEIGHT - 6.0)


def list_rect(layout: TimelineLayout, row_y: float) -> Rect:
    """Box of the list next to a heading. It starts where the values do, or ends there without room to the right of them."""
    x = min(layout.values_left + 6.0, layout.values_right - _LIST_WIDTH - 6.0)
    return Rect(x, row_y + 2.0, _LIST_WIDTH, AETheme.SUB_ROW_HEIGHT - 4.0)


def swatch_rect(layout: TimelineLayout, row_y: float) -> Rect:
    """The color of a property."""
    x = min(layout.values_left + 6.0, layout.values_right - 32.0)
    return Rect(x, row_y + 4.0, 26.0, AETheme.SUB_ROW_HEIGHT - 8.0)


MENU_ITEM_H = 20.0
MENU_SEPARATOR_H = 7.0  # gap with a line below the "None" row
MENU_PAD = 4.0


@dataclass(frozen=True)
class DropdownMenu:
    """Geometry of the open dropdown."""

    panel: Rect
    items: tuple[Rect, ...]  # one per entry, already scrolled; may lie outside the panel
    max_scroll: float

    def item_at(self, px: float, py: float) -> int | None:
        if not (self.panel.x <= px <= self.panel.right and self.panel.y + MENU_PAD <= py <= self.panel.top - MENU_PAD):
            return None
        return next((i for i, item in enumerate(self.items) if item.contains(px, py)), None)


def dropdown_menu(anchor: Rect, count: int, width: float, region_w: float, region_h: float,
                  scroll: float = 0.0, gap: float = MENU_SEPARATOR_H) -> DropdownMenu:
    """Place a menu below ``anchor``, or above it when there is more room there.

    It never covers ``anchor``: releasing the click that opened it must not pick an entry. ``gap`` is the room
    below the first entry.
    """
    content = count * MENU_ITEM_H + (gap if count > 1 else 0.0) + MENU_PAD * 2
    below = anchor.y - 4.0
    above = region_h - anchor.top - 4.0
    opens_down = content <= below or below >= above
    height = max(0.0, min(content, below if opens_down else above))
    x = max(0.0, min(anchor.x, region_w - width))
    y = anchor.y - 2.0 - height if opens_down else anchor.top + 2.0
    panel = Rect(x, y, width, height)
    max_scroll = max(0.0, content - height)
    cursor = panel.top - MENU_PAD + max(0.0, min(scroll, max_scroll))
    items = []
    for index in range(count):
        cursor -= MENU_ITEM_H
        items.append(Rect(x, cursor, width, MENU_ITEM_H))
        if index == 0:
            cursor -= gap
    return DropdownMenu(panel, tuple(items), max_scroll)


def layer_row_bottoms(layers, first_top: float) -> list[float]:
    """Bottom y of every layer's own row, listed top to bottom starting at ``first_top``."""
    bottoms: list[float] = []
    y = first_top
    for height in layer_block_heights(layers):
        bottoms.append(y - AETheme.ROW_HEIGHT)
        y -= height
    return bottoms


def layer_drop_target(my: float, block_heights, first_top: float) -> tuple[int, float]:
    """Gap where dragged layers would be dropped: (insert index, y of that gap).

    ``block_heights`` is the height of every layer including its expanded property rows, listed top
    to bottom starting at ``first_top``. The upper half of a block drops above it, the lower half below.
    """
    y = first_top
    for index, height in enumerate(block_heights):
        if my > y - height * 0.5:
            return index, y
        y -= height
    return len(block_heights), y


def layer_block_heights(layers) -> list[float]:
    """Pixel height of each layer row together with the rows below it."""
    return [
        AETheme.ROW_HEIGHT + (AETheme.SUB_ROW_HEIGHT * len(layer.properties) if layer.expanded else 0.0)
        for layer in layers
    ]


# Blender window cursor names (``Window.cursor_set``) for resizable zones.
_ZONE_CURSORS: dict[str, str] = {
    "SPLITTER": "MOVE_X",
    "COLUMN_DIVIDER": "MOVE_X",
    "COL_DIVIDER_1": "MOVE_X",
    "COL_DIVIDER_2": "MOVE_X",
    "SEARCH": "TEXT",
}

BAR_EDGE_HIT_PX = 6.0
BAR_MIN_WIDTH_PX = 6.0


def cursor_for_zone(zone: str) -> str:
    """Return the Blender cursor name for a hovered zone ("" means default arrow)."""
    return "MOVE_X" if zone.startswith(COLUMN_EDGE) else _ZONE_CURSORS.get(zone, "")


def cursor_for_part(part: str | int) -> str:
    """The same for something in a row, as in After Effects: arrows on a number, a hand on the label color."""
    return "SCROLL_X" if isinstance(part, int) else "HAND_POINT" if part == "LABEL" else ""


def label_chip_rect(label_x: float, row_y: float) -> Rect:
    """The square label color of a layer row, in the middle of the Label column."""
    size = AETheme.ROW_HEIGHT - 10.0
    return Rect(label_x + 4.0, row_y + 5.0, size, size)


def marker_hit(marker_xs, mx: float, my: float, row_y: float) -> int | None:
    """Index of the layer marker under the pointer.

    Markers sit in the lower half of the layer bar, so the ends of the bar stay reachable above them.
    """
    if not row_y <= my <= row_y + 12.0:
        return None
    hits = [(abs(mx - x), index) for index, x in enumerate(marker_xs) if abs(mx - x) <= 6.0]
    return min(hits)[1] if hits else None


def bar_hit_mode(mx: float, bar_x1: float, bar_x2: float, edge_px: float = BAR_EDGE_HIT_PX) -> str | None:
    """Classify a mouse X against a layer duration bar: "TRIM_IN", "TRIM_OUT", "MOVE" or None."""
    bar_x2 = max(bar_x1 + BAR_MIN_WIDTH_PX, bar_x2)
    if mx < bar_x1 - 4.0 or mx > bar_x2 + 4.0:
        return None
    if abs(mx - bar_x1) <= edge_px:
        return "TRIM_IN"
    if abs(mx - bar_x2) <= edge_px:
        return "TRIM_OUT"
    return "MOVE"


def value_field_spans(texts, x_start: float, measure) -> list[tuple[float, float]]:
    """X span (start, end) of each comma-separated value component drawn from x_start."""
    spans: list[tuple[float, float]] = []
    sep_w = float(measure(", "))
    x = x_start
    for text in texts:
        w = float(measure(text))
        spans.append((x, x + w))
        x += w + sep_w
    return spans


def value_start_x(
    layer_right: float, total_w: float, chain_slot: float = 0.0, name_right: float | None = None
) -> float:
    """Left edge of a property's blue values.

    They start just after the Layer Name column (where AE shows them), and slide left when the
    numbers would otherwise run past the sidebar edge.
    """
    divider_x = layer_right - AETheme.PARENT_COL_WIDTH - 3.0 if name_right is None else name_right
    return min(divider_x + 6.0 + chain_slot, layer_right - total_w - 6.0)


def value_field_layout(texts, layer_right: float, measure, chain_slot: float = 0.0, name_right: float | None = None):
    """(x_start, spans) of a property's value components inside the layer panel."""
    base = value_field_spans(texts, 0.0, measure)
    total_w = base[-1][1] if base else 0.0
    x0 = value_start_x(layer_right, total_w, chain_slot, name_right)
    return x0, value_field_spans(texts, x0, measure)


SCALE_CHAIN_SLOT = 19.0  # room taken by the Scale chain toggle in front of the values


def scale_chain_rect(value_x: float, sub_y: float, row_h: float) -> Rect:
    """Hit/draw box of the Scale chain toggle, just left of the first value number."""
    size = 14.0
    return Rect(value_x - size - 5.0, sub_y + (row_h - size) * 0.5, size, size)
