"""Layer markers: a frame and an optional comment, stored on the object and moving with its layer."""

from __future__ import annotations


def add_marker(ae, frame: int) -> bool:
    """Add a marker; False when the layer already has one on that frame."""
    if any(marker.frame == frame for marker in ae.markers):
        return False
    ae.markers.add().frame = frame
    return True


def remove_marker(ae, index: int) -> bool:
    """False for one that belongs to the original of a library override: Blender does not let it be removed."""
    try:
        ae.markers.remove(index)
    except TypeError:
        return False
    return True


def shift_markers(ae, step: int) -> None:
    for marker in ae.markers:
        marker.frame += step


def marker_label_end(x: float, others, bar_right: float) -> float:
    """Where the comment of a marker at ``x`` has to stop: the next marker or the end of the layer bar."""
    limits = [other - 5.0 for other in others if other > x]
    if bar_right > x:
        limits.append(bar_right)
    return min(limits, default=float("inf"))
