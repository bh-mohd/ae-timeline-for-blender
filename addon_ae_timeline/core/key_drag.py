"""Dragging keyframes without losing any of them.

Blender merges keyframes that share a frame as soon as an F-Curve is updated. Moving keys step by step
therefore destroys every key the dragged ones pass over. Here the curves are copied when the drag starts
and rebuilt from that copy on every mouse move, so only the place where the keys end up matters.
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass

from .channels import block_fcurves, can_animate, find_object, find_row, key_channels
from .keyframe_model import is_locked_curve

_PLACES = ("co", "handle_left", "handle_right")  # two numbers for every key: frame and value
_COLUMNS = {
    **dict.fromkeys((*_PLACES, "back", "amplitude", "period"), "f"),
    **dict.fromkeys(("interpolation", "easing", "type", "handle_left_type", "handle_right_type"), "B"),
    **dict.fromkeys(("select_control_point", "select_left_handle", "select_right_handle"), "B"),
}


class Keys:
    """Copied keyframes of an F-Curve, with everything Blender stores about them.

    In columns of raw numbers: a character has hundreds of curves, and Blender reads or writes such a column about as
    fast as a single value.
    """

    def __init__(self, columns: dict[str, array]) -> None:
        self.columns = columns

    @classmethod
    def of(cls, fcurve) -> Keys:
        points = fcurve.keyframe_points
        columns = {}
        for name, code in _COLUMNS.items():
            columns[name] = array(code, [0]) * (len(points) * (2 if name in _PLACES else 1))
            if len(points):
                points.foreach_get(name, columns[name])
        return cls(columns)

    def __len__(self) -> int:
        return len(self.columns["type"])

    @property
    def frames(self) -> list[int]:
        """The frame where the timeline shows each key. It can lie a little beside it."""
        return [int(round(place)) for place in self.columns["co"][::2]]

    def pick(self, positions: list[int]) -> Keys:
        """Only these keys, in this order."""
        columns = {}
        for name, numbers in self.columns.items():
            if name in _PLACES:  # frame and value together are one number of 8 bytes
                pairs = array("Q", numbers.tobytes())
                columns[name] = array("f", array("Q", map(pairs.__getitem__, positions)).tobytes())
            else:
                columns[name] = array(numbers.typecode, map(numbers.__getitem__, positions))
        return Keys(columns)

    def moved(self, shifts: dict[int, int], change=None, sx: float = 1.0) -> Keys:
        """A copy with some keys on other frames: {position: frames to go}.

        ``change`` gives them new values too, and ``sx`` makes their handles longer or shorter.
        """
        places, left, right = (array("f", self.columns[name]) for name in _PLACES)
        for position, shift in shifts.items():
            at = position * 2
            before = places[at]
            places[at] = after = before + shift
            left[at] = after + (left[at] - before) * sx
            right[at] = after + (right[at] - before) * sx
            if change is not None:
                for column in (places, left, right):
                    column[at + 1] = change(column[at + 1])
        return Keys({**self.columns, "co": places, "handle_left": left, "handle_right": right})

    def joined(self, other: Keys) -> Keys:
        """All keys of both, by frame."""
        both = Keys({name: numbers + other.columns[name] for name, numbers in self.columns.items()})
        return both.pick(sorted(range(len(both)), key=both.columns["co"][::2].__getitem__))

    def write(self, fcurve, only_places: bool = False) -> None:
        """Give a curve exactly these keys. ``only_places``: it has them already, but on other frames."""
        points = fcurve.keyframe_points
        if len(points) != len(self):
            points.clear()
            points.add(len(self))
        for name in _PLACES if only_places else _COLUMNS:
            points.foreach_set(name, self.columns[name])
        fcurve.update()


@dataclass
class CurveSnapshot:
    """One F-Curve as it was when the drag started."""

    layer: str
    prop: str
    data_path: str
    index: int
    scale: float | None  # displayed units per raw unit; None = values cannot be dragged
    keys: Keys
    frames: list[int]
    moving: set[int]     # frames of the dragged keys
    is_reordered: bool = False  # the dragged keys passed or replaced others

    @property
    def positions(self) -> list[int]:
        """Which of its keys are dragged."""
        return [position for position, frame in enumerate(self.frames) if frame in self.moving]


def frames_by_row(selected_keyframes) -> dict[tuple[str, str], set[int]]:
    """{(layer, property): frames} of the selected ``(layer, property, frame)`` keys."""
    rows: dict[tuple[str, str], set[int]] = {}
    for layer, prop, frame in selected_keyframes:
        rows.setdefault((layer, prop), set()).add(frame)
    return rows


def snapshot_curves(scene, selected_keyframes, to_change: bool = False) -> list[CurveSnapshot]:
    """Copy every F-Curve that holds a selected ``(layer, property, frame)`` key.

    ``to_change`` leaves out what is locked in Blender or linked from another file.
    """
    snaps: dict[tuple[object, str, int], CurveSnapshot] = {}
    for (layer, prop), wanted in sorted(frames_by_row(selected_keyframes).items()):
        obj = find_object(scene, layer)
        found = find_row(obj, prop) if obj is not None else None
        if found is None or (to_change and not can_animate(obj, prop)):
            continue
        spec = found[1]
        channels = key_channels(obj, prop)
        for fc in channels.fcurves():
            if to_change and is_locked_curve(fc):
                continue
            data_path = fc.data_path
            key = (channels.block, data_path, fc.array_index)
            # Several rows can share a curve: the rotation rows of a quaternion object, or layers with one material
            snap = snaps.get(key)
            if snap is None:
                has_values = data_path == spec.data_path and fc.array_index in spec.curves
                scale = spec.scale if has_values and spec.kind in {"NUMBER", "COLOR"} else None
                keys = Keys.of(fc)
                snap = snaps[key] = CurveSnapshot(layer, prop, data_path, fc.array_index, scale, keys, keys.frames, set())
            snap.moving |= wanted.intersection(snap.frames)
    return [snap for snap in snaps.values() if snap.moving]


def map_frames(frames, dx: int, sx: float = 1.0, ax: float = 0.0) -> dict[int, int]:
    """New frame of every dragged frame; two different frames never end up on the same one.

    The whole group stops at frame 0, so its spacing is kept.
    """
    old = sorted(set(frames))
    if not old:
        return {}
    lowest = min(0, old[0])
    if sx == 1.0:
        dx = max(dx, lowest - old[0])
        return {f: f + dx for f in old}

    new = [int(round(ax + (f - ax) * sx)) + dx for f in old]
    if ax > (old[0] + old[-1]) * 0.5:  # anchored on the right: make room towards the left
        for i in range(len(new) - 2, -1, -1):
            new[i] = min(new[i], new[i + 1] - 1)
    previous = lowest - 1
    for i, frame in enumerate(new):
        previous = new[i] = max(frame, previous + 1)
    return dict(zip(old, new))


def apply_drag(
    scene,
    snaps: list[CurveSnapshot],
    dx: int,
    dy: float = 0.0,
    sx: float = 1.0,
    sy: float = 1.0,
    ax: float = 0.0,
    ay: float = 0.0,
) -> dict[int, int]:
    """Rebuild the curves with the dragged keys moved/scaled; returns {old frame: new frame}.

    ``dx`` is in frames, ``dy`` / ``ay`` in displayed value units. As in After Effects, a dragged key
    replaces an unselected key on the frame where it is dropped.
    """
    sx = max(0.05, sx)
    mapping = map_frames((f for snap in snaps for f in snap.moving), dx, sx, ax)
    blocks: dict[tuple[str, str], object] = {}  # (layer, property) -> its data-block
    curves: dict[object, dict] = {None: {}}     # data-block -> {(path, index): F-Curve}
    for snap in snaps:
        row = snap.layer, snap.prop
        if row not in blocks:
            obj = find_object(scene, snap.layer)
            place = key_channels(obj, snap.prop) if obj is not None else None
            block = blocks[row] = place.block if place is not None else None
            if block not in curves:
                curves[block] = {(fc.data_path, fc.array_index): fc for fc in block_fcurves(block)}
        fc = curves[blocks[row]].get((snap.data_path, snap.index))
        if fc is not None:
            _drag_curve(fc, snap, mapping, dy, sx, sy, ay)
    return mapping


def _drag_curve(fc, snap: CurveSnapshot, mapping: dict[int, int], dy: float, sx: float, sy: float, ay: float) -> None:
    scale, change = snap.scale, None
    if scale is not None and (dy or sy != 1.0):
        def change(raw: float) -> float:
            return (ay + (raw * scale - ay) * sy + dy) / scale

    shifts = {position: mapping[snap.frames[position]] - snap.frames[position] for position in snap.positions}
    keys = snap.keys.moved(shifts, change, sx)
    targets = {mapping[frame] for frame in snap.moving}
    left_over = [i for i, frame in enumerate(snap.frames) if i in shifts or frame not in targets]
    order = sorted(left_over, key=keys.columns["co"][::2].__getitem__)
    was_reordered, snap.is_reordered = snap.is_reordered, order != list(range(len(keys)))
    if snap.is_reordered:
        keys = keys.pick(order)
    keys.write(fc, only_places=not (snap.is_reordered or was_reordered))


def remap_selection(selected, mapping: dict[int, int]) -> set[tuple[str, str, int]]:
    """The selection after ``apply_drag`` (``selected`` is the one from the start of the drag)."""
    return {(layer, prop, mapping.get(frame, frame)) for layer, prop, frame in selected}

