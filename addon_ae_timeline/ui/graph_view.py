"""What the graph editor shows right now, shared by drawing and input so that both always agree."""

from __future__ import annotations

from ..core.graph_model import collect_graph_channels, plot_area, resolve_view, shown_properties
from ..core.speed_graph import collect_speed_channels
from ..core.state import get_runtime_state
from ..core.time_math import frame_rate, frame_to_x, visible_frame_range


class ShownGraph:
    """Curves of the value or speed graph and how they map to the screen."""

    def __init__(self, scene, layout, settings) -> None:
        state = get_runtime_state()
        track = layout.track_body
        ppf = settings.pixels_per_frame
        lo, hi = visible_frame_range(track.x, track.w, settings.scroll_x, ppf)
        shown = shown_properties(state.selected_props, state.selected_keyframes)
        self.is_speed = bool(settings.graph_speed)
        self.fps = frame_rate(scene)
        if self.is_speed:
            self.channels = collect_speed_channels(
                scene, shown, state.selected_keyframes, self.fps, float(lo), float(hi), ppf
            )
        else:
            self.channels = collect_graph_channels(
                scene, shown, state.selected_keyframes, float(lo), float(hi), ppf
            )
        self.view = resolve_view(
            self.channels, state.graph_view_lock, None if state.graph_auto_height else state.graph_manual_view
        )
        self.plot_y, self.plot_h = plot_area(track.y, track.h)
        self._to_x = lambda frame: frame_to_x(frame, track.x, settings.scroll_x, ppf)

    def to_x(self, frame: float) -> float:
        return self._to_x(frame)

    def to_y(self, value: float) -> float:
        return self.view.to_y(value, self.plot_y, self.plot_h)
