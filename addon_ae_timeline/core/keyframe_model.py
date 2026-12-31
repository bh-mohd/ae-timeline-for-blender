"""Blender 5.x F-Curves as the keyframes of property rows."""

from __future__ import annotations

from array import array
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .channels import block_fcurves, bone_path, can_animate, channelbags, key_channels, single_channels
from .opacity import connect_opacity

if TYPE_CHECKING:
    import bpy

_CONSTANT, _LINEAR, _BEZIER = 0, 1, 2  # Blender's numbers of interpolations. The others are curves too: Sine, Bounce...
_SHAPES = {_CONSTANT: "CONSTANT", _LINEAR: "LINEAR"}
_STRAIGHT = 2  # its number of the handle type VECTOR
_STRENGTH = ("LINEAR", "CONSTANT", "BEZIER")  # which one is shown when the values of a property differ: the last
_MOST_KEPT = 500_000  # keyframes, about 50 MB


@dataclass(frozen=True, slots=True)
class KeyframeMarker:
    """A keyframe of a property. The halves of its icon show how the motion arrives and how it goes on."""

    frame: int
    left: str  # "LINEAR", "BEZIER" or "CONSTANT"
    right: str
    has_left: bool  # False when no motion arrives: it is the first one, or the one before it holds
    has_right: bool  # False for the last one

    @property
    def interpolation(self) -> str:
        if self.right == "CONSTANT":
            return self.right
        return "BEZIER" if "BEZIER" in (self.left, self.right) else "LINEAR"


def find_fcurve(block, data_path: str, index: int):
    """Return the F-Curve for (data_path, index) of a data-block, or None."""
    for fcurve in block_fcurves(block):
        if fcurve.data_path == data_path and fcurve.array_index == index:
            return fcurve
    return None


def property_fcurves(obj: "bpy.types.Object", prop_name: str) -> list:
    """F-Curves that belong to one property row: one per channel, or everything on a bone."""
    channels = key_channels(obj, prop_name)
    return channels.fcurves() if channels is not None else []


def is_locked_curve(fcurve) -> bool:
    """Protected in Blender's own editors, by itself or together with its group."""
    return fcurve.lock or (fcurve.group is not None and fcurve.group.lock)


def has_keyframes(obj: "bpy.types.Object", prop_name: str) -> bool:
    return any(len(fcurve.keyframe_points) for fcurve in property_fcurves(obj, prop_name))


_Halves = tuple[str, str, bool, bool]  # the fields of a KeyframeMarker from ``left`` on
_Timing = tuple[bytes, bytes, bytes, bytes]


def _timing(fcurve) -> _Timing:
    """All that the icons of an F-Curve depend on: places of its keys, their interpolation, types of both handles.

    As raw data: a character has thousands of curves, and asking Blender for every single key takes many times longer.
    """
    points = fcurve.keyframe_points
    count = len(points)
    if not count:
        return b"", b"", b"", b""
    places = array("f", bytes(8 * count))
    points.foreach_get("co", places)
    kinds = []
    for name in ("interpolation", "handle_left_type", "handle_right_type"):
        numbers = array("B", bytes(count))
        points.foreach_get(name, numbers)
        kinds.append(numbers.tobytes())
    return places[::2].tobytes(), *kinds


def _keys_of(timing: _Timing) -> dict[int, _Halves]:
    """{frame: halves of the key} of one F-Curve."""
    by_frame: dict[int, _Halves] = {}
    places, *kinds = timing
    last = len(places) // 4 - 1
    before = _CONSTANT  # interpolation of the segment that ends at this key
    for index, (place, after, left_handle, right_handle) in enumerate(zip(array("f", places), *kinds)):
        # A straight handle is only there to ease the other end of the segment
        right = "LINEAR" if after == _BEZIER and right_handle == _STRAIGHT else _SHAPES.get(after, "BEZIER")
        has_left = before != _CONSTANT
        if has_left:
            left = "LINEAR" if before == _BEZIER and left_handle == _STRAIGHT else _SHAPES.get(before, "BEZIER")
        else:  # the dark half looks like the other one
            left = "BEZIER" if right == "BEZIER" and left_handle != _STRAIGHT else "LINEAR"
        by_frame[int(round(place))] = (left, right, has_left, index < last)
        before = after
    return by_frame


def _put_together(timings: frozenset[_Timing]) -> tuple[KeyframeMarker, ...]:
    """The keyframes of a property from those of its F-Curves."""
    by_frame: dict[int, _Halves] = {}
    for timing in timings:
        for frame, halves in _keys_of(timing).items():
            other = by_frame.get(frame)
            if other is not None:  # X, Y and Z are one keyframe: it shows what is not linear in any of them
                sides = (max(pair, key=_STRENGTH.index) for pair in zip(halves[:2], other[:2]))
                halves = (*sides, halves[2] or other[2], halves[3] or other[3])
            by_frame[frame] = halves
    return tuple(KeyframeMarker(frame, *by_frame[frame]) for frame in sorted(by_frame))


class _KeptMarkers:
    """Keyframes that were put together before. Those of most bones are in the same places, and few change at a time.

    The ones not used for the longest time go first, as soon as there are more than ``_MOST_KEPT`` in all: a single
    row of motion capture can have thousands, and every step of a drag makes new ones.
    """

    def __init__(self) -> None:
        self.rows: dict[frozenset[_Timing], tuple[KeyframeMarker, ...]] = {}
        self.count = 0

    def get(self, timings: frozenset[_Timing]) -> tuple[KeyframeMarker, ...]:
        markers = self.rows.pop(timings, None)
        if markers is None:
            markers = _put_together(timings)
            self.count += len(markers)
            while self.count > _MOST_KEPT and self.rows:
                self.count -= len(self.rows.pop(next(iter(self.rows))))
        self.rows[timings] = markers
        return markers


_KEPT = _KeptMarkers()


def _markers_for(fcurves) -> tuple[KeyframeMarker, ...]:
    return _KEPT.get(frozenset(map(_timing, fcurves)))


def get_property_keyframes(obj: "bpy.types.Object", prop_name: str) -> tuple[KeyframeMarker, ...]:
    """Return sorted unique-frame KeyframeMarkers for a property."""
    return _markers_for(property_fcurves(obj, prop_name))


class RowData:
    """Data of a layer's property rows, read when a row asks for it.

    Reading the keyframes of every layer is by far the slowest part of a big scene, and most layers are
    collapsed or scrolled away. Nothing is kept longer than the layer list it belongs to.
    """

    def __init__(self, load: Callable[[str], object]) -> None:
        self._load = load
        self._rows: dict[str, object] = {}

    def get(self, prop_name: str, default=None):
        if prop_name not in self._rows:
            self._rows[prop_name] = self._load(prop_name)
        value = self._rows[prop_name]
        return default if value is None else value


def keyframe_rows(obj: "bpy.types.Object") -> RowData:
    """``get(prop_name)`` returns the sorted KeyframeMarkers of a property; the F-Curves are listed once."""
    curves: dict[object, dict] = {}  # data-block -> {(path, index), or path of a bone: its F-Curves}

    def load(prop_name: str) -> tuple[KeyframeMarker, ...] | None:
        channels = key_channels(obj, prop_name)
        if channels is None:
            return None
        block, path, indices, _is_array = channels
        if block not in curves:
            curves[block] = {}
            for fcurve in block_fcurves(block):
                place = fcurve.data_path
                curves[block].setdefault(bone_path(place) or (place, fcurve.array_index), []).append(fcurve)
        places = [(path, index) for index in indices] or [path]
        return _markers_for(fcurve for place in places for fcurve in curves[block].get(place, ()))

    return RowData(load)


# ---------------------------------------------------------------- keyframe ops


def _key_at(block, data_path: str, index: int, frame: int) -> int | None:
    """Position of the key shown on this frame. It can lie a little beside it, e.g. an imported one."""
    fcurve = find_fcurve(block, data_path, index)
    points = fcurve.keyframe_points if fcurve is not None else ()
    near = [(abs(kp.co.x - frame), i) for i, kp in enumerate(points) if int(round(kp.co.x)) == frame]
    return min(near)[1] if near else None


def _put_on_frame(fcurve, position: int, frame: int) -> None:
    """Move a key that lies between two frames onto the one where it is shown."""
    key = fcurve.keyframe_points[position]
    step = frame - key.co.x
    if step:
        for point in (key.co, key.handle_left, key.handle_right):
            point.x += step
        fcurve.update()


def _start_linear(block, data_path: str, index: int, frame: int) -> None:
    """New keys are linear as in After Effects, except between keys that are eased already."""
    position = _key_at(block, data_path, index, frame)
    if position is None:
        return
    fcurve = find_fcurve(block, data_path, index)
    points = fcurve.keyframe_points
    neighbour = points[position - 1] if position > 0 else (points[1] if len(points) > 1 else None)
    # Another interpolation than Blender's default was chosen in the preferences: keep it
    if points[position].interpolation == "BEZIER" and (neighbour is None or neighbour.interpolation == "LINEAR"):
        points[position].interpolation = "LINEAR"
        fcurve.update()


def insert_property_keyframe(obj: "bpy.types.Object", prop_name: str, frame: int) -> bool:
    """Insert a keyframe at frame for every channel of the property, or for all that is animated on the bone.

    False when Blender takes none, e.g. because the curves are locked.
    """
    channels = single_channels(obj, prop_name) if can_animate(obj, prop_name) else []
    is_done = False
    for block, data_path, (index,), is_array in channels:
        position = _key_at(block, data_path, index, frame)
        if position is not None:  # change this key, instead of adding a second one right beside it
            _put_on_frame(find_fcurve(block, data_path, index), position, frame)
        is_done = block.keyframe_insert(data_path=data_path, index=index if is_array else -1, frame=frame) or is_done
        if position is None:
            _start_linear(block, data_path, index, frame)
    if is_done and prop_name == "Opacity":
        connect_opacity(obj)
    return is_done


def delete_property_keyframes(obj: "bpy.types.Object", prop_name: str, frames: set[int] | None = None) -> bool:
    """Delete the keys the timeline shows on these frames, or all keys of the property (stopwatch off)."""
    channels = key_channels(obj, prop_name) if can_animate(obj, prop_name) else None
    deleted = False
    for fcurve in channels.fcurves() if channels is not None else ():
        points = fcurve.keyframe_points
        going = [i for i, kp in enumerate(points) if frames is None or int(round(kp.co.x)) in frames]
        if not going or is_locked_curve(fcurve):
            continue
        deleted = True
        if len(going) == len(points) and not fcurve.modifiers:
            _remove_curve(channels.block, fcurve)
            continue
        for index in reversed(going):
            points.remove(points[index], fast=True)
        fcurve.update()
    return deleted


def _remove_curve(block, fcurve) -> None:
    for bag in channelbags(block):
        try:
            bag.fcurves.remove(fcurve)
            return
        except RuntimeError:  # it is in another one
            continue


def shift_keyframes(block, step: int) -> None:
    """Move every keyframe (and its handles) of a data-block by ``step`` frames."""
    if step == 0:
        return
    for fcurve in block_fcurves(block):
        points = fcurve.keyframe_points
        for name in ("co", "handle_left", "handle_right") if len(points) else ():
            places = array("f", bytes(8 * len(points)))
            points.foreach_get(name, places)
            places[::2] = array("f", (x + step for x in places[::2]))
            points.foreach_set(name, places)
        fcurve.update()
