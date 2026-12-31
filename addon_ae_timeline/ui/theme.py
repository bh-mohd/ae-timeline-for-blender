"""Adobe After Effects-inspired dark color palette and metrics."""

from __future__ import annotations

RGBA = tuple[float, float, float, float]


class AETheme:
    """Color constants and sizing metrics matching After Effects' dark timeline."""

    # Backgrounds
    BG_PANEL: RGBA = (0.114, 0.114, 0.114, 0.97)       # #1D1D1D
    BG_HEADER: RGBA = (0.141, 0.141, 0.141, 0.98)      # #242424
    BG_MENU: RGBA = (0.141, 0.141, 0.141, 1.0)         # nothing shines through
    BG_INPUT: RGBA = (0.086, 0.086, 0.086, 1.0)        # #161616
    BG_TEXT_SELECTED: RGBA = (0.160, 0.350, 0.580, 1.0)  # behind text that the first key replaces
    BG_RULER: RGBA = (0.118, 0.118, 0.118, 0.98)       # #1E1E1E
    BG_ROW_EVEN: RGBA = (0.137, 0.137, 0.137, 0.96)    # #232323
    BG_ROW_ODD: RGBA = (0.153, 0.153, 0.153, 0.96)     # #272727
    BG_ROW_SUB: RGBA = (0.118, 0.118, 0.118, 0.96)     # #1E1E1E
    BG_PROP_NAME_SELECTED: RGBA = (0.300, 0.300, 0.300, 1.0)  # lighter pill behind a selected property name
    BG_LAYER_SELECTED: RGBA = (0.240, 0.240, 0.250, 0.98)     # selected layer row (sidebar)
    BG_TRACK_LAYER_SELECTED: RGBA = (0.200, 0.200, 0.210, 0.96)  # selected layer row (track area)
    BG_ROW_HOVER: RGBA = (0.188, 0.188, 0.200, 0.96)
    NAME_SELECTED_BG: RGBA = (0.640, 0.640, 0.640, 1.0)
    TEXT_ON_SELECTED: RGBA = (0.100, 0.100, 0.100, 1.0)
    BAR_BORDER_SELECTED: RGBA = (0.960, 0.960, 0.960, 1.0)  # white top/left edge of a selected bar
    BG_FOOTER: RGBA = (0.110, 0.110, 0.110, 0.98)

    # Borders & Dividers
    BORDER_DARK: RGBA = (0.065, 0.065, 0.065, 1.0)     # #101010
    BORDER_SUBTLE: RGBA = (0.220, 0.220, 0.220, 1.0)   # #383838
    SPLITTER: RGBA = (0.075, 0.075, 0.075, 1.0)
    COLUMN_MOVE: RGBA = (0.290, 0.620, 1.000, 0.28)     # header of a column that is dragged
    COLUMN_LINE: RGBA = (0.188, 0.188, 0.188, 1.0)      # #303030, between two column titles
    SPLITTER_HOVER: RGBA = (0.290, 0.620, 1.000, 0.85)

    # Ruler & Work Area
    TICK_MAJOR: RGBA = (0.480, 0.480, 0.480, 1.0)
    TICK_MINOR: RGBA = (0.290, 0.290, 0.290, 1.0)
    GRID_VERTICAL: RGBA = (0.210, 0.210, 0.210, 0.35)
    WORK_AREA_TRACK: RGBA = (0.095, 0.095, 0.095, 1.0)
    WORK_AREA_BG: RGBA = (0.310, 0.310, 0.310, 0.95)
    WORK_AREA_HANDLE: RGBA = (0.251, 0.588, 0.953, 1.0)  # #4096F3

    # Playhead / CTI (AE Blue)
    PLAYHEAD: RGBA = (0.251, 0.588, 0.953, 1.0)        # #4096F3
    PLAYBACK_LINE: RGBA = (0.800, 0.050, 0.050, 1.000)     # red line that runs during playback
    PLAYHEAD_FRAME_BOX: RGBA = (1.000, 1.000, 1.000, 0.12)  # one-frame-wide box right of the CTI line
    PLAYHEAD_BOX_MIN_PPF: float = 12.0  # box only shows when zoomed in at least this many px/frame

    # Graph Editor
    BG_GRAPH: RGBA = (0.176, 0.176, 0.176, 1.0)
    BG_GRAPH_OUTSIDE: RGBA = (0.118, 0.118, 0.118, 1.0)   # beyond the work area
    GRAPH_GRID: RGBA = (0.255, 0.255, 0.255, 1.0)
    GRAPH_AXIS_TEXT: RGBA = (0.600, 0.600, 0.600, 0.85)
    GRAPH_CURVE_X: RGBA = (0.860, 0.100, 0.100, 1.0)      # X / single-dimension (red)
    GRAPH_CURVE_Y: RGBA = (0.420, 0.800, 0.200, 1.0)      # Y (green)
    GRAPH_CURVE_Z: RGBA = (0.260, 0.520, 0.930, 1.0)      # Z (blue)
    GRAPH_HANDLE: RGBA = (0.930, 0.780, 0.150, 1.0)       # bezier handles / selected keys (yellow)
    GRAPH_KEY_FILL: RGBA = (0.120, 0.120, 0.120, 1.0)
    GRAPH_KEY_BORDER: RGBA = (0.900, 0.900, 0.900, 1.0)
    GRAPH_BOX_FILL: RGBA = (0.620, 0.620, 0.620, 0.34)
    GRAPH_BOX_BORDER: RGBA = (0.780, 0.780, 0.780, 0.95)
    GRAPH_BOX_HANDLE: RGBA = (0.980, 0.980, 0.980, 1.0)

    # Scroll bars
    SCROLL_TRACK: RGBA = (0.085, 0.085, 0.085, 1.0)
    SCROLL_THUMB: RGBA = (0.270, 0.270, 0.270, 1.0)
    SCROLL_THUMB_HOVER: RGBA = (0.400, 0.400, 0.400, 1.0)

    # Icons, and the dark boxes behind switches and buttons; HOVER is for what the pointer is on
    ICON: RGBA = (0.690, 0.690, 0.690, 1.0)             # #B0B0B0
    ICON_OFF: RGBA = (0.416, 0.416, 0.416, 1.0)         # #6A6A6A: no keyframe on that side, or not switched on
    ICON_HOVER: RGBA = (0.941, 0.941, 0.941, 1.0)       # #F0F0F0
    BOX: RGBA = (0.055, 0.055, 0.055, 1.0)              # #0E0E0E
    BOX_BORDER: RGBA = (0.188, 0.188, 0.188, 1.0)       # #303030
    BOX_HOVER: RGBA = (0.0, 0.0, 0.0, 1.0)
    BOX_BORDER_HOVER: RGBA = (0.298, 0.298, 0.298, 1.0)  # #4C4C4C

    # Text
    TEXT_PRIMARY: RGBA = (0.830, 0.830, 0.830, 1.0)
    TEXT_SECONDARY: RGBA = (0.580, 0.580, 0.580, 1.0)
    TEXT_MUTED: RGBA = (0.420, 0.420, 0.420, 1.0)
    TEXT_ACCENT: RGBA = (0.251, 0.588, 0.953, 1.0)     # #4096F3
    ACCENT_HOVER: RGBA = (0.369, 0.667, 0.973, 1.0)    # #5EAAF8

    MARKER: RGBA = (0.880, 0.880, 0.880, 1.0)          # layer marker

    # Buttons / Switches
    BTN_BG: RGBA = (0.180, 0.180, 0.180, 1.0)
    BTN_HOVER: RGBA = (0.240, 0.240, 0.240, 1.0)
    BTN_ACTIVE: RGBA = (0.200, 0.450, 0.780, 1.0)
    ICON_LAYER: RGBA = (0.700, 0.700, 0.700, 1.0)      # what kind of layer it is

    # Layout Metrics (px) matching AE proportions
    TOP_BAR_HEIGHT: float = 36.0
    LAYER_HEADER_HEIGHT: float = 22.0
    WORK_AREA_HEIGHT: float = 16.0
    FOOTER_HEIGHT: float = 22.0
    ROW_HEIGHT: float = 22.0
    SUB_ROW_HEIGHT: float = 20.0
    SPLITTER_WIDTH: float = 4.0
    SCROLL_STRIP_WIDTH: float = 14.0       # right of the tracks; the outer edge is where Blender resizes the area
    PARENT_COL_WIDTH: float = 112.0        # "Parent & Link" column width (shown when left panel > 280px)
    COL_SWITCH_WIDTH: float = 84.0   # default width of the switches column (eye, solo, lock, shy, arrow)
    COL_NUM_WIDTH: float = 41.0      # default width of the label colour and # columns together
    COL_MAX_WIDTH: float = 160.0
    COLUMN_DIVIDER_HIT_WIDTH: float = 8.0  # grab zone of the small divider between Layer Name and Parent
