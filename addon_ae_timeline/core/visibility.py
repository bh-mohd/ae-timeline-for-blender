"""Layer visibility: the eye switch, the in/out range and what the user set outside the timeline.

While the timeline is open it drives ``hide_viewport`` and ``hide_render``. The last values it wrote are
stored on the object, so a different value means the user (or another tool) changed it and it is kept.

Nothing is ever stored on an object that is linked from another file. Blender would not save it, and a library override
is saved as the difference to that object.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from .state import get_runtime_state


@contextmanager
def shown_for_a_moment(objects) -> Iterator[None]:
    """Blender does not calculate hidden objects, and layers outside their in/out range are hidden.

    The timeline must not take it for a change by the user.
    """
    state = get_runtime_state()
    state.visibility_paused = True
    hidden = [obj for obj in dict.fromkeys(objects) if obj.hide_viewport]
    try:
        for obj in hidden:
            obj.hide_viewport = False
        yield
    finally:
        for obj in hidden:
            obj.hide_viewport = True
        state.visibility_paused = False


def capture_visibility(obj, ae) -> None:
    """Remember an object's own visibility the first time the timeline sees it."""
    ae.render_hidden = bool(obj.hide_render)
    # Hidden in the viewport but rendered is a normal Blender setup: opening the timeline keeps it
    ae.render_when_disabled = not ae.enabled and not obj.hide_render
    ae.applied_hide_viewport = bool(obj.hide_viewport)
    ae.applied_hide_render = bool(obj.hide_render)


def adopt_outside_changes(obj, ae, animated_viewport: bool | None = None, animated_render: bool | None = None) -> None:
    """Take over visibility changes that were not made by the timeline.

    ``animated_*`` are the values of keyframed visibility at the current frame, None when not keyframed.
    """
    hidden = animated_viewport
    if hidden is None and obj.hide_viewport != ae.applied_hide_viewport:
        hidden = bool(obj.hide_viewport)
    if hidden is not None and ae.enabled == hidden:
        ae.enabled = not hidden
        ae.render_when_disabled = hidden  # Blender's viewport switch does not affect renders

    render_hidden = animated_render
    if render_hidden is None and obj.hide_render != ae.applied_hide_render:
        render_hidden = bool(obj.hide_render)
    if render_hidden is not None and ae.render_hidden != render_hidden:
        ae.render_hidden = render_hidden


def toggle_eye(ae) -> None:
    """Click on the eye: unlike Blender's viewport switch it also affects renders (as in After Effects)."""
    ae.enabled = not ae.enabled
    ae.render_when_disabled = False


_SOLO_KINDS = {"LIGHT": "LIGHT", "LIGHT_PROBE": "LIGHT", "CAMERA": "CAMERA", "SPEAKER": "SPEAKER"}


def solo_kind(obj) -> str:
    """Solo only hides layers of the same kind: soloing an object keeps lights and cameras on."""
    return _SOLO_KINDS.get(obj.type, "OBJECT")


def is_soloed(obj) -> bool:
    """One of another file can be saved like that. It does not count: nobody could switch it off here."""
    return obj.ae_timeline.solo and obj.library is None


def soloed_kinds(objects) -> set[str]:
    """Kinds of layers that have at least one soloed layer."""
    return {solo_kind(obj) for obj in objects if is_soloed(obj)}


def is_soloed_out(obj, soloed: set[str]) -> bool:
    """True when another layer of this kind is soloed and this one is not."""
    return bool(soloed) and not is_soloed(obj) and solo_kind(obj) in soloed


def is_in_range(ae, frame: int) -> bool:
    """True inside the layer's in/out range; an end that was never trimmed has no limit."""
    return (ae.auto_in or ae.frame_in <= frame) and (ae.auto_out or frame <= ae.frame_out)


def layer_range(ae, scene) -> tuple[int, int]:
    """In and out point of a layer. Ends that were never trimmed are those of the scene, up to the other end."""
    first, last = ae.frame_in, ae.frame_out
    if ae.auto_in:
        first = scene.frame_start if ae.auto_out else min(scene.frame_start, last)
    if ae.auto_out:
        last = max(scene.frame_end, first)
    return first, last


def ensure_object_ae_range(obj, scene) -> tuple[int, int]:
    """In and out point of a layer, which is set up when the timeline sees it for the first time."""
    ae = obj.ae_timeline
    if obj.library is not None:
        return layer_range(ae, scene) if ae.captured else (scene.frame_start, scene.frame_end)
    if not ae.initialized:
        ae.frame_in, ae.frame_out = scene.frame_start, scene.frame_end
        ae.enabled = not obj.hide_viewport
        ae.initialized = True
    if not ae.captured:  # new objects, and files saved before these settings existed
        mark_trimmed_ends(ae, scene)
        capture_visibility(obj, ae)
        ae.captured = True
    first, last = layer_range(ae, scene)
    if ae.frame_in != first:
        ae.frame_in = first
    if ae.frame_out != last:
        ae.frame_out = last
    return first, last


def mark_trimmed_ends(ae, scene) -> None:
    """After a trim or move: an end follows the scene only while it sits on the scene's own end."""
    ae.auto_in = ae.frame_in == scene.frame_start
    ae.auto_out = ae.frame_out == scene.frame_end


def apply_visibility(obj, ae, in_range: bool) -> None:
    """Write the resulting visibility to the object (only when it changes)."""
    hide_viewport = not (ae.enabled and in_range)
    hide_render = ae.render_hidden or not in_range or not (ae.enabled or ae.render_when_disabled)
    if obj.hide_viewport != hide_viewport:
        obj.hide_viewport = hide_viewport
    if obj.hide_render != hide_render:
        obj.hide_render = hide_render
    if ae.applied_hide_viewport != hide_viewport:
        ae.applied_hide_viewport = hide_viewport
    if ae.applied_hide_render != hide_render:
        ae.applied_hide_render = hide_render


def show_linked(obj, is_shown: bool) -> None:
    """The same for an object of another file. How it is in its own file is remembered as long as it is hidden here."""
    hidden, uid = get_runtime_state().hidden_linked, obj.session_uid
    if is_shown and uid in hidden:
        obj.hide_viewport, obj.hide_render = hidden.pop(uid)
    elif not is_shown:
        hidden.setdefault(uid, (obj.hide_viewport, obj.hide_render))
        for name in ("hide_viewport", "hide_render"):
            if not getattr(obj, name):
                setattr(obj, name, True)
