"""Size of the timeline: it follows Blender's own interface size (Preferences > Interface > Resolution Scale).

Layout, drawing and mouse positions all use units of one pixel at size 1. Only three places know about real
pixels: ``layout_for`` and the mouse position divide by ``factor``, and the drawing is enlarged by it. Only the
width of lines is not enlarged with the drawing: ``line`` is what to ask Blender for to get one unit.
"""

from __future__ import annotations

factor = 1.0
line = 1.0


def refresh() -> float:
    """Read the current interface size; it can change at any time and differ between screens."""
    global factor, line
    import bpy

    system = bpy.context.preferences.system
    factor = max(0.25, float(system.ui_scale))
    line = factor / max(1, system.dpi // 64)  # Blender doubles all lines from size 1.8 on, and triples them from 2.7 on
    return factor
