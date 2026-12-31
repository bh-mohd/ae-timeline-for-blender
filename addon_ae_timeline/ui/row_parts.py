"""What can be pressed in the rows below a layer. Drawing and clicking use the same places."""

from __future__ import annotations

from ..core.channels import can_animate, is_editable
from ..core.groups import LIGHT, is_indented, list_property
from ..core.layer_model import LayerItem
from ..core.values import value_texts
from .gpu_primitives import measure_text_width
from .layout import (
    GROUP_INDENT,
    LAYER_ICON_ROOM,
    SCALE_CHAIN_SLOT,
    TimelineLayout,
    list_rect,
    navigator_at,
    scale_chain_rect,
    swatch_rect,
    value_field_layout,
)
from .theme import AETheme

_VALUE_PARTS = {"SWITCH": "SWITCH", "CHOICE": "LIST"}  # kind of property -> what its value does when pressed


def value_cells(layout: TimelineLayout, prop_name: str, texts: list[str]) -> tuple[float, list[tuple[float, float]]]:
    """(left edge, spans) of the texts to the right of a row."""
    slot = SCALE_CHAIN_SLOT if prop_name == "Scale" else 0.0
    return value_field_layout(texts, layout.values_right, lambda t: measure_text_width(t, 10), slot, layout.values_left)


def value_part(kind: str, index: int) -> str | int:
    """The button that a value is: a number is known by its place."""
    return _VALUE_PARTS.get(kind, index)


def name_x(layout: TimelineLayout, layer: LayerItem, prop_name: str) -> float:
    """Where the stopwatch and the name of a property start."""
    return layout.col2_x + (GROUP_INDENT if is_indented(layer.properties, prop_name) else 0.0)


def part_at(layout: TimelineLayout, layer: LayerItem, row: str, mx: float) -> str | int | None:
    """The button or number under a mouse X in a heading or property row."""
    return _heading_part(layout, layer, row, mx) if row in layer.groups else _property_part(layout, layer, row, mx)


def _heading_part(layout: TimelineLayout, layer: LayerItem, title: str, mx: float) -> str | None:
    group = layer.groups[title]
    if group.rows and layout.col2_x <= mx <= layout.col2_x + LAYER_ICON_ROOM:
        return "ARROW"
    if layer.locked or not layout.shows_values:
        return None
    if group.choice:
        box = list_rect(layout, 0.0)
        is_fixed = title == LIGHT and not is_editable(layer.obj, list_property(title))
        return "LIST" if box.x <= mx <= box.right and not is_fixed else None
    if group.button:
        (left, right), = value_cells(layout, title, [group.button])[1]
        return "BUTTON" if left - 3.0 <= mx <= right + 3.0 else None
    return None


def _property_part(layout: TimelineLayout, layer: LayerItem, prop_name: str, mx: float) -> str | int | None:
    is_fixed = layer.locked or not is_editable(layer.obj, prop_name)  # can be looked at but not changed
    part = navigator_at(mx, layout)
    if part is not None and not (is_fixed and part == "KEY") and layer.keyframes.get(prop_name):
        return part
    if is_fixed:
        return None
    left = name_x(layout, layer, prop_name)
    if can_animate(layer.obj, prop_name) and left <= mx <= left + LAYER_ICON_ROOM:
        return "STOPWATCH"
    spec, values = layer.specs.get(prop_name), layer.values.get(prop_name)
    if spec is None or values is None or not layout.shows_values:
        return None
    if spec.kind == "COLOR":
        box = swatch_rect(layout, 0.0)
        return "SWATCH" if box.x <= mx <= box.right else None
    x0, spans = value_cells(layout, prop_name, value_texts(spec, values))
    if prop_name == "Scale":
        chain = scale_chain_rect(x0, 0.0, AETheme.SUB_ROW_HEIGHT)
        if chain.x <= mx <= chain.right:
            return "CHAIN"
    index = next((i for i, (start, end) in enumerate(spans) if start - 3.0 <= mx <= end + 3.0), None)
    return None if index is None else value_part(spec.kind, index)
