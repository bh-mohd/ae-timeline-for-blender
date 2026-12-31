"""Changing objects while Blender renders an animation beside its window.

A render has a thread of its own and calls the frame change handlers from there; exports and bakes do the same. When
the window uses the objects at that moment, Blender crashes. Render > Lock Interface makes this rare, but not
impossible. So the window stands still while layers are shown and hidden: a timer in its thread looks again and
again whether that is asked for, and then waits until it is done.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

_LONGEST = 3.0  # seconds. The window does not answer while it waits for the end of the render, like when quitting
_STAYS_READY = 5.0  # seconds after a frame in which it answers at once

_asked, _stands, _goes_on = threading.Event(), threading.Event(), threading.Event()
_one_at_a_time = threading.Lock()
_is_watched = False
_asked_at = -_STAYS_READY


def in_window_thread() -> bool:
    return threading.current_thread() is threading.main_thread()


@contextmanager
def window_stands_still() -> Iterator[None]:
    """For the thread of a render: the window does nothing in the meantime."""
    with _one_at_a_time:
        if _is_watched:
            _stands.clear()
            _goes_on.clear()
            _asked.set()
            _stands.wait(_LONGEST)
        try:
            yield
        finally:
            _asked.clear()
            _goes_on.set()


def _look() -> float:
    """The timer of the window. Returns the seconds until it looks again."""
    global _asked_at
    if _asked.is_set():
        _asked_at = time.monotonic()
        _stands.set()
        _goes_on.wait(_LONGEST)
    return 0.0 if time.monotonic() - _asked_at < _STAYS_READY else 0.5


def watch_renders() -> None:
    global _is_watched
    import bpy

    if not bpy.app.background and not bpy.app.timers.is_registered(_look):
        bpy.app.timers.register(_look, persistent=True)
        _is_watched = True


def stop_watching() -> None:
    global _is_watched
    import bpy

    _is_watched = False
    if bpy.app.timers.is_registered(_look):
        bpy.app.timers.unregister(_look)
