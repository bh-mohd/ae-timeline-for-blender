"""Blender After Effects Timeline Add-on for Blender 5.x LTS."""

from __future__ import annotations

bl_info = {
    "name": "AE Timeline",
    "author": "AE Timeline Contributors",
    "version": (1, 0, 0),
    "blender": (5, 0, 0),
    "location": "Editor Type menu > AE Timeline",
    "description": "Adobe After Effects-style timeline and animation workflow inside Blender 5.x",
    "category": "Animation",
}

def register() -> None:
    from . import operators
    from .properties import timeline_props
    from .ui import editor

    timeline_props.register()
    operators.register()
    editor.register()


def unregister() -> None:
    from . import operators
    from .properties import timeline_props
    from .ui import editor

    editor.unregister()
    operators.unregister()
    timeline_props.unregister()
