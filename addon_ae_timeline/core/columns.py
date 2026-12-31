"""Columns of the layer panel that can be shown or hidden, and the values of the timing columns."""

from __future__ import annotations

import json
from dataclasses import dataclass


@dataclass(frozen=True)
class Column:
    key: str
    title: str
    default: bool
    description: str

    @property
    def setting(self) -> str:
        """Name of the scene setting that shows this column."""
        return f"show_col_{self.key.lower()}"


# In the order of the Columns menu; the Layer Name column is always shown
COLUMNS: tuple[Column, ...] = (
    Column("AV", "A/V Features", True, "Eye, solo and lock switches"),
    Column("LABEL", "Label", True, "Label colors"),
    Column("NUMBER", "#", True, "Layer numbers"),
    Column("KEYS", "Keys", False, "Give the keyframe arrows a column of their own"),
    Column("NAME", "Layer Name", True, "Always shown"),
    Column("COMMENT", "Comment", False, "A note for every layer; click to edit it"),
    Column("SWITCHES", "Switches", True, "Shy switch"),
    Column("PARENT", "Parent & Link", True, "Pick whip and parent list"),
    Column("IN", "In", False, "First frame of the layer; changing it moves the layer"),
    Column("OUT", "Out", False, "Last frame of the layer; changing it moves the layer"),
    Column("DURATION", "Duration", False, "Length of the layer in frames; changing it moves its end"),
)
HIDEABLE: tuple[Column, ...] = tuple(column for column in COLUMNS if column.key != "NAME")
DEFAULT_COLUMNS: frozenset[str] = frozenset(column.key for column in HIDEABLE if column.default)
TIMING_COLUMNS: tuple[str, ...] = ("IN", "OUT", "DURATION")


# From left to right, until the user drags a header somewhere else
DEFAULT_ORDER: tuple[str, ...] = (
    "AV", "LABEL", "NUMBER", "KEYS", "NAME", "COMMENT", "SWITCHES", "PARENT", "IN", "OUT", "DURATION",
)
# Columns with a width of their own: (normal, smallest)
WIDTHS: dict[str, tuple[float, float]] = {
    "COMMENT": (110.0, 50.0), "PARENT": (112.0, 80.0), "IN": (52.0, 36.0), "OUT": (52.0, 36.0), "DURATION": (60.0, 36.0),
}
MAX_WIDTH = 400.0
_LAST_FRAME = 1048574  # Blender's own limit


def column_order(settings) -> tuple[str, ...]:
    """Every column from left to right; ones missing in the saved order go to their normal neighbour."""
    order = [key for key in dict.fromkeys(settings.column_order.split(",")) if key in DEFAULT_ORDER]
    for index, key in enumerate(DEFAULT_ORDER):
        if key not in order:
            before = DEFAULT_ORDER[index - 1] if index else None
            order.insert(order.index(before) + 1 if before in order else 0, key)
    return tuple(order)


def move_column(order: tuple[str, ...], key: str, before: str | None) -> tuple[str, ...]:
    """The order with ``key`` right before another column, or last."""
    if key == before:
        return order
    rest = [other for other in order if other != key]
    rest.insert(rest.index(before) if before is not None else len(rest), key)
    return tuple(rest)


def column_widths(settings) -> dict[str, float]:
    """The widths the user has set. When their text in the file is damaged, all columns have their normal width."""
    try:
        saved = {key: float(width) for key, width in json.loads(settings.column_widths or "{}").items()}
    except (AttributeError, RecursionError, TypeError, ValueError):
        saved = {}
    return {key: min(MAX_WIDTH, max(smallest, saved.get(key, normal))) for key, (normal, smallest) in WIDTHS.items()}


def set_column_width(settings, key: str, width: float) -> None:
    settings.column_widths = json.dumps({**column_widths(settings), key: round(width)})


def visible_columns(settings) -> frozenset[str]:
    return frozenset(column.key for column in HIDEABLE if getattr(settings, column.setting))


def timing_value(frame_in: int, frame_out: int, key: str) -> int:
    """Number shown in a timing column. Both ends are visible frames, so 1 to 10 lasts 10 frames."""
    return {"IN": frame_in, "OUT": frame_out, "DURATION": frame_out - frame_in + 1}[key]


def set_timing_value(scene, obj, key: str, value: float) -> bool:
    """Change a timing column: In and Out move the whole layer with its keyframes, Duration moves its end."""
    from .layer_model import move_layer_bars
    from .visibility import mark_trimmed_ends

    ae = obj.ae_timeline
    value = max(-_LAST_FRAME, min(_LAST_FRAME, value))
    delta = int(round(value)) - timing_value(ae.frame_in, ae.frame_out, key)
    if key == "DURATION":
        delta = max(delta, ae.frame_in - ae.frame_out)  # at least one frame
        ae.frame_out += delta
    elif delta:
        move_layer_bars(scene, {obj.name_full: (ae.frame_in, ae.frame_out)}, delta, delta)
    if delta:
        mark_trimmed_ends(ae, scene)
    return delta != 0
