"""How far the timeline scrolls, and the scroll bars that show it."""

from __future__ import annotations

from dataclasses import dataclass

from ..core.time_math import clamp, fitting_zoom
from .layout import Rect, TimelineLayout

# Room before the first and after the last frame, so the playhead, handles and keyframes there are not cut off
START_MARGIN = 8.0
END_MARGIN = 7.0
_MIN_THUMB = 18.0
_BAR_WIDTH = 10.0
# Blender keeps the outer edge of an area for resizing it, and the corners for splitting it
EDGE_X = 4.0
EDGE_Y = 2.0
CORNER = (10.0, 12.0)


def belongs_to_blender(mx: float, my: float, width: float, neighbours: frozenset[str]) -> bool:
    """True on the borders and corners of the editor, where Blender resizes and splits areas.

    ``neighbours`` are the sides with another area: "LEFT", "RIGHT" and "BOTTOM".
    """
    if my < CORNER[1] and (mx < CORNER[0] or mx > width - CORNER[0]):
        return True
    return (
        ("LEFT" in neighbours and mx < EDGE_X)
        or ("RIGHT" in neighbours and mx > width - EDGE_X)
        or ("BOTTOM" in neighbours and my < EDGE_Y)
    )


def zoom_limit(layout: TimelineLayout, span: tuple[int, int]) -> float:
    """Smallest zoom: the whole timeline fits exactly."""
    return fitting_zoom(span, layout.track_body.w - START_MARGIN - END_MARGIN)


@dataclass(frozen=True)
class ScrollBar:
    track: Rect
    thumb: Rect
    first: float  # smallest and largest scroll value
    last: float
    per_unit: float  # change of the scroll value for every unit the thumb is dragged

    def limit(self, scroll: float) -> float:
        return clamp(scroll, self.first, self.last)


def scroll_range_x(span: tuple[int, int], pixels_per_frame: float, view_w: float) -> tuple[float, float]:
    """(smallest, largest) horizontal scroll for a timeline from one frame to another."""
    first = span[0] * pixels_per_frame - START_MARGIN
    return first, max(first, span[1] * pixels_per_frame - view_w + END_MARGIN)


def scroll_range_y(layers_height: float, view_h: float) -> tuple[float, float]:
    """(smallest, largest) vertical scroll: none while every layer fits."""
    return 0.0, max(0.0, layers_height - view_h)


def _thumb(length: float, view: float, first: float, last: float, scroll: float) -> tuple[float, float, float]:
    """(offset, size, scroll per unit) of the thumb in a track of ``length``."""
    size = min(length, max(_MIN_THUMB, length * view / max(1.0, view + last - first)))
    free = length - size
    if last <= first or free <= 0.0:
        return 0.0, length, 0.0
    return free * clamp((scroll - first) / (last - first), 0.0, 1.0), size, (last - first) / free


def horizontal_bar(layout: TimelineLayout, settings, span: tuple[int, int]) -> ScrollBar | None:
    """Always shown right of the zoom slider; None when there is no room for it."""
    left = layout.zoom_in_btn.right
    if settings.show_graph_editor:
        left = max(left, layout.graph_auto_btn.right, layout.graph_type_btn.right)
    footer = layout.footer_right
    track = Rect(left + 8.0, 5.0, footer.right - left - 10.0 - CORNER[0], footer.h - 10.0)
    if track.w < _MIN_THUMB * 2.0:
        return None
    first, last = scroll_range_x(span, settings.pixels_per_frame, layout.track_body.w)
    offset, size, per_unit = _thumb(track.w, layout.track_body.w, first, last, settings.scroll_x)
    return ScrollBar(track, Rect(track.x + offset, track.y, size, track.h), first, last, per_unit)


def vertical_bar(layout: TimelineLayout, settings, layers_height: float) -> ScrollBar | None:
    """In its strip right of the tracks, only while there are layers out of sight."""
    body = layout.track_body
    first, last = scroll_range_y(layers_height, body.h)
    if last <= first or body.h < _MIN_THUMB * 2.0:
        return None
    track = Rect(body.right, body.y, _BAR_WIDTH, body.h)
    offset, size, per_unit = _thumb(track.h, body.h, first, last, settings.scroll_y)
    return ScrollBar(track, Rect(track.x, track.top - offset - size, track.w, size), first, last, per_unit)
