"""Core time and frame coordinate conversion utilities."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass


def frame_to_x(frame: float, track_left_x: float, scroll_x: float, pixels_per_frame: float) -> float:
    """Convert a timeline frame number to screen X coordinate (pixels)."""
    return track_left_x + (frame * pixels_per_frame) - scroll_x


def x_to_frame(x: float, track_left_x: float, scroll_x: float, pixels_per_frame: float) -> float:
    """Convert a screen X coordinate (pixels) to a floating-point frame number."""
    if pixels_per_frame <= 0.0:
        return 0.0
    return (x - track_left_x + scroll_x) / pixels_per_frame


SECONDS_FROM = 240  # with so many frames in view, the ruler counts seconds instead of frames
_FRAME_STEPS = (1, 2, 5, 10, 15, 20, 25, 30, 50, 60, 100, 200)
# (seconds between two labels, ticks between them)
_SECOND_STEPS = (
    (2, 2), (5, 5), (10, 5), (15, 3), (30, 6), (60, 6), (120, 2), (300, 5), (600, 5), (1800, 6), (3600, 6),
)


@dataclass(frozen=True)
class RulerScale:
    """What the ruler shows at some zoom."""

    major: int  # frames from one label to the next
    minor: int  # frames from one tick to the next
    in_seconds: bool


def ruler_scale(
    pixels_per_frame: float, view_w: float, fps: float = 24.0, min_frames_px: float = 70.0, min_second_px: float = 45.0
) -> RulerScale:
    """Labels and ticks of the ruler: frames while zoomed in, whole seconds from ``SECONDS_FROM`` frames in view."""
    pixels_per_frame = max(1e-6, pixels_per_frame)
    if view_w / pixels_per_frame < SECONDS_FROM:
        step = next((step for step in _FRAME_STEPS if step * pixels_per_frame >= min_frames_px), _FRAME_STEPS[-1])
        return RulerScale(step, step // next((count for count in (5, 4, 2) if step % count == 0), 1), False)

    second = frames_per_second(fps)
    second_px = second * pixels_per_frame
    if second_px >= min_second_px:
        parts = [count for count in (12, 10, 8, 6, 5, 4, 2) if second % count == 0]
        usual = next((count for count in (4, 5, 2) if count in parts), 1)
        return RulerScale(second, second // next((c for c in parts if c > usual and second_px / c >= 30.0), usual), True)
    for seconds, parts in _SECOND_STEPS:
        if seconds * second_px >= min_second_px:
            break
    return RulerScale(seconds * second, seconds * second // parts, True)


def ruler_label(frame: int, in_seconds: bool, fps: float = 24.0) -> str:
    """Text of a ruler tick: frames such as 15f, or seconds such as 05s and 1:05s."""
    if not in_seconds:
        return f"{frame:02d}f"
    minutes, seconds = divmod(frame // frames_per_second(fps), 60)
    return f"{minutes}:{seconds:02d}s" if minutes else f"{seconds:02d}s"


def frame_rate(scene) -> float:
    return scene.render.fps / max(0.001, scene.render.fps_base)


def frames_per_second(fps: float) -> int:
    """Whole frames that the timecode and the ruler count as one second."""
    return max(1, int(round(fps)))


def format_timecode(frame: int, fps: float = 24.0) -> str:
    """Format a frame index into AE-style SMPTE-like timecode (HH:MM:SS:FF)."""
    fps_int = frames_per_second(fps)
    sign = "-" if frame < 0 else ""
    total_frames = abs(int(frame))
    ff = total_frames % fps_int
    total_seconds = total_frames // fps_int
    ss = total_seconds % 60
    total_minutes = total_seconds // 60
    mm = total_minutes % 60
    hh = total_minutes // 60
    return f"{sign}{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def parse_time(text: str, current: int, fps: float = 24.0) -> int | None:
    """Frame of a typed time, None when it is not a time. The same rules as in After Effects:

    ``205`` or ``2:05`` is 2 seconds and 5 frames, ``+10`` is 10 frames further on and ``-10`` back.
    With an f it is a frame, as on the ruler: ``120f``.
    """
    match = re.fullmatch(r"([+-]?)(?:(\d+)f|([\d:;.,]*\d[\d:;.,]*))", text.strip().lower())
    if match is None:
        return None
    sign, frames, time = match.groups()
    if frames is None:
        if time.isdigit():  # without separators, two digits belong together
            time = ":".join((time[:-6], time[-6:-4], time[-4:-2], time[-2:]))
        parts = [int(part or 0) for part in re.split("[:;.,]", time)]
        if len(parts) > 4:
            return None
        second = frames_per_second(fps)
        sizes = (1, second, second * 60, second * 3600)
        frames = sum(part * size for part, size in zip(reversed(parts), sizes))
    return int(f"{sign}{int(frames)}") + (current if sign else 0)


def clamp(value: float, min_val: float, max_val: float) -> float:
    """Clamp value between min_val and max_val."""
    return max(min_val, min(max_val, value))


def visible_frame_range(
    track_left_x: float,
    track_width: float,
    scroll_x: float,
    pixels_per_frame: float,
) -> tuple[int, int]:
    """Compute inclusive (start_frame, end_frame) visible in the track viewport."""
    start = math.floor(x_to_frame(track_left_x, track_left_x, scroll_x, pixels_per_frame))
    end = math.ceil(x_to_frame(track_left_x + track_width, track_left_x, scroll_x, pixels_per_frame))
    return start, end


def playhead_frames(current: int, play_start: int | None, is_playing: bool) -> tuple[int, int | None]:
    """Return ``(cti_frame, preview_frame)`` for the blue CTI and the red playback line.

    While playing, the CTI stays where playback started and only the preview line advances.
    """
    if is_playing and play_start is not None:
        return play_start, current
    return current, None


MIN_ZOOM = 0.01  # pixels per frame
MAX_ZOOM = 80.0


def fitting_zoom(span: tuple[int, int], width: float) -> float:
    """Zoom at which the frames of ``span`` fill ``width``; as in After Effects there is nothing further out."""
    return clamp(width / max(1, span[1] - span[0]), MIN_ZOOM, MAX_ZOOM)


def zoom_to_slider(pixels_per_frame: float, smallest: float) -> float:
    """Knob position (0..1) of the zoom slider; every step along it zooms by the same factor."""
    if smallest >= MAX_ZOOM:
        return 0.0
    return math.log(clamp(pixels_per_frame, smallest, MAX_ZOOM) / smallest) / math.log(MAX_ZOOM / smallest)


def slider_to_zoom(position: float, smallest: float) -> float:
    """Zoom level in pixels per frame for a knob position (0..1)."""
    return smallest * (MAX_ZOOM / smallest) ** clamp(position, 0.0, 1.0)


def work_area_range(scene) -> tuple[int, int]:
    """The work area is Blender's preview range; without one it covers the whole scene."""
    if scene.use_preview_range:
        return int(scene.frame_preview_start), int(scene.frame_preview_end)
    return int(scene.frame_start), int(scene.frame_end)


def drag_work_area(
    mode: str, initial: tuple[int, int], delta: int, first: int, last: int
) -> tuple[int, int]:
    """New (start, end) of the work area; it always stays inside the scene range."""
    start, end = (int(clamp(frame, first, last)) for frame in initial)
    if mode == "TRIM_IN":
        return int(clamp(start + delta, first, end)), end
    if mode == "TRIM_OUT":
        return start, int(clamp(end + delta, start, last))
    delta = int(clamp(delta, first - start, last - end))
    return start + delta, end + delta


SNAP_PIXELS = 12.0  # how close an edge must be to something before it snaps


def snap_delta(edges, delta: float, targets, pixels_per_frame: float) -> int:
    """Whole frames to move by so that the nearest of ``edges`` lands on one of ``targets``.

    ``delta`` is the unrounded distance dragged so far. Without a target close enough it is just rounded.
    """
    reach = SNAP_PIXELS / max(0.001, pixels_per_frame)
    distance, snapped = min(
        ((abs(target - edge - delta), target - edge) for edge in edges for target in targets),
        default=(reach + 1.0, 0),
    )
    return snapped if distance <= reach else int(round(delta))
