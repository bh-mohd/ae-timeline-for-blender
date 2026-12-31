"""Unit tests for pure-Python core math and layout geometry."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from addon_ae_timeline.core.layer_model import (
    apply_stack_order,
    LABELS,
    full_insert_index,
    label_color,
    is_listed,
    layer_range_names,
    matches_search,
    neighbour_frame,
    reorder_names,
    sort_by_stack_order,
    switched_off,
)
from addon_ae_timeline.core.state import TimelineRuntimeState
from addon_ae_timeline.core.key_clipboard import paste_pairs
from addon_ae_timeline.core.markers import marker_label_end
from addon_ae_timeline.core.time_math import (
    drag_work_area,
    format_timecode,
    frame_to_x,
    playhead_frames,
    parse_time,
    ruler_label,
    ruler_scale,
    slider_to_zoom,
    snap_delta,
    visible_frame_range,
    work_area_range,
    x_to_frame,
    zoom_to_slider,
)
from addon_ae_timeline.ui import scale
from addon_ae_timeline.ui.scrollbars import belongs_to_blender, horizontal_bar, scroll_range_x, vertical_bar, zoom_limit
from addon_ae_timeline.ui.theme import AETheme
from addon_ae_timeline.ui.layout import (
    KEY_ARROW_X,
    label_chip_rect,
    marker_hit,
    navigator_at,
    bar_hit_mode,
    compute_layout,
    cursor_for_part,
    cursor_for_zone,
    hit_test_zone,
    layer_drop_target,
    layer_part_at,
    parent_box_rect,
    pickwhip_rect,
    search_clear_rect,
    slider_position,
    switch_at,
    value_field_layout,
    value_start_x,
)


class TestScale(unittest.TestCase):
    def test_lines_grow_like_everything_else(self) -> None:
        """Blender multiplies the width of lines itself, by a whole number that depends on the size."""
        self.addCleanup(setattr, scale, "factor", scale.factor)
        self.addCleanup(setattr, scale, "line", scale.line)
        for size, blender_multiplies_by in (
            (0.5, 1), (1.0, 1), (1.5, 1), (1.75, 1), (1.8, 2), (2.0, 2), (2.5, 2), (2.7, 3), (3.0, 3), (4.0, 4),
        ):
            system = SimpleNamespace(ui_scale=size, dpi=int(size * 72.0))
            bpy = SimpleNamespace(context=SimpleNamespace(preferences=SimpleNamespace(system=system)))
            with self.subTest(size=size), mock.patch.dict(sys.modules, bpy=bpy):
                self.assertEqual(scale.refresh(), size)
                self.assertAlmostEqual(scale.line * blender_multiplies_by, size)


class TestTimeMath(unittest.TestCase):
    def test_frame_x_roundtrip(self) -> None:
        track_left = 300.0
        scroll_x = -40.0
        ppf = 12.0
        for frame in (-10, 0, 1, 24, 150):
            x = frame_to_x(frame, track_left, scroll_x, ppf)
            recovered = x_to_frame(x, track_left, scroll_x, ppf)
            self.assertAlmostEqual(recovered, frame, places=6)

    def test_ruler_counts_seconds_from_240_frames_in_view(self) -> None:
        for fps in (1.0, 12.0, 23.976, 24.0, 25.0, 29.97, 30.0, 50.0, 60.0, 120.0):
            for width in (40.0, 300.0, 1239.0, 3800.0):
                for frames in (*range(3, 300), 500, 1000, 5000, 100000):
                    ruler = ruler_scale(width / frames, width, fps)
                    where = (fps, width, frames, ruler)
                    self.assertEqual(ruler.in_seconds, frames >= 240, where)
                    self.assertEqual(ruler.major % ruler.minor, 0, where)
                    self.assertTrue(not ruler.in_seconds or ruler.major % round(fps) == 0, where)
                    if width > 100.0 and ruler.major < 3600 * round(fps):  # the labels do not overlap
                        self.assertGreaterEqual(ruler.major * width / frames, 45.0, where)
        self.assertEqual([ruler_label(f, True) for f in (0, 48, 24 * 65)], ["00s", "02s", "1:05s"])
        self.assertEqual([ruler_label(f, False) for f in (5, 48)], ["05f", "48f"])

    def test_typed_times_are_read_as_in_after_effects(self) -> None:
        for text, frame in (
            ("205", 53), ("2:05", 53), ("2.05", 53), ("00:00:02:05", 53), ("53", 53), ("1200", 288), ("5:", 120),
            ("1:02:03:04", 89356), ("120f", 120), (" 7 ", 7), ("+10", 110), ("-10", 90), ("+1:00", 124), ("+5f", 105),
        ):
            self.assertEqual(parse_time(text, 100, 24.0), frame, text)
        self.assertEqual(parse_time("205", 0, 29.97), 65)
        for text in ("", " ", "+", "-", ":", "::", "abc", "f", "1f2", "2-5", "1:2:3:4:5"):
            self.assertIsNone(parse_time(text, 100, 24.0), text)
        for frame in (0, 1, 23, 24, 53, 1439, 86400):  # what is shown can be typed again
            self.assertEqual(parse_time(format_timecode(frame, 24.0), 7, 24.0), frame)

    def test_playhead_frames(self) -> None:
        # Playing: the CTI holds at the start frame, the preview line follows the current frame
        self.assertEqual(playhead_frames(30, 10, True), (10, 30))
        # Stopped: the CTI is at the current frame and there is no preview line
        self.assertEqual(playhead_frames(30, 10, False), (30, None))
        # Playback whose start was never seen falls back to a normal CTI
        self.assertEqual(playhead_frames(30, None, True), (30, None))

    def test_format_timecode(self) -> None:
        self.assertEqual(format_timecode(0, 24.0), "00:00:00:00")
        self.assertEqual(format_timecode(24, 24.0), "00:00:01:00")
        self.assertEqual(format_timecode(25, 24.0), "00:00:01:01")
        self.assertEqual(format_timecode(-5, 24.0), "-00:00:00:05")

    def test_visible_frame_range(self) -> None:
        start, end = visible_frame_range(300.0, 600.0, 0.0, 10.0)
        self.assertEqual(start, 0)
        self.assertEqual(end, 60)


class TestLayoutAndHitTest(unittest.TestCase):
    def test_layout_zones(self) -> None:
        layout = compute_layout(1200.0, 300.0, 0.38)
        self.assertEqual(layout.panel.w, 1200.0)
        self.assertEqual(layout.panel.h, 300.0)
        self.assertEqual(hit_test_zone(600.0, 500.0, layout), "OUTSIDE")
        self.assertEqual(hit_test_zone(50.0, layout.top_left_bar.y + 10.0, layout), "TIMECODE")
        self.assertEqual(hit_test_zone(2.0, layout.top_left_bar.y + 10.0, layout), "TOP_LEFT_BAR")
        self.assertLessEqual(layout.timecode.right, layout.search_box.x)
        self.assertEqual(hit_test_zone(layout.splitter.x + 1.0, 100.0, layout), "SPLITTER")
        self.assertEqual(hit_test_zone(layout.work_area.x + 20.0, layout.work_area.y + 6.0, layout), "WORK_AREA")
        self.assertEqual(hit_test_zone(layout.ruler.x + 20.0, layout.ruler.y + 10.0, layout), "RULER")
        self.assertEqual(hit_test_zone(layout.ruler.x, layout.ruler.y + 10.0, layout), "RULER")
        self.assertEqual(hit_test_zone(layout.ruler.x - 1.0, layout.ruler.y + 10.0, layout), "SPLITTER")
        self.assertEqual(hit_test_zone(layout.layer_body.x + 20.0, 50.0, layout), "LAYER_BODY")
        self.assertEqual(hit_test_zone(layout.track_body.x + 20.0, 50.0, layout), "TRACK_BODY")
        self.assertEqual(hit_test_zone(50.0, 10.0, layout), "FOOTER")


    def test_keyframe_arrows_and_button(self) -> None:
        layout = compute_layout(1200.0, 300.0, 0.38)
        middle = layout.navigator_x
        parts = [navigator_at(middle + offset, layout) for offset in (-25.0, -23.0, -16.0, -9.0, -7.0, 0.0, 7.0, 9.0, 16.0, 23.0, 25.0)]
        self.assertEqual(parts, [None, "PREVIOUS", "PREVIOUS", "PREVIOUS", "KEY", "KEY", "KEY", "NEXT", "NEXT", "NEXT", None])
        # Right below the eye, the solo and the lock switch
        for switch, part in (("EYE", "PREVIOUS"), ("SOLO", "KEY"), ("LOCK", "NEXT")):
            self.assertEqual(navigator_at(layout.switch_x[switch], layout), part)
        self.assertEqual(layout.switch_x["SOLO"], middle)
        self.assertEqual((layout.switch_x["EYE"], layout.switch_x["LOCK"]), (middle - KEY_ARROW_X, middle + KEY_ARROW_X))
        self.assertIsNone(navigator_at(23.0, compute_layout(1200.0, 300.0, 0.38, columns=frozenset())))
        from addon_ae_timeline.core.columns import DEFAULT_COLUMNS

        left, right = (keys := compute_layout(1200.0, 300.0, 0.38, columns=DEFAULT_COLUMNS | {"KEYS"})).spans["KEYS"]
        reached = [x for x in range(1200) if navigator_at(float(x), keys)]  # inside a column of its own when that is shown
        self.assertTrue(left - 1.0 <= reached[0] and reached[-1] <= right, (left, right, reached[0], reached[-1]))

    def test_what_a_layer_row_has_under_the_pointer(self) -> None:
        from addon_ae_timeline.core.columns import DEFAULT_COLUMNS

        layout = compute_layout(1600.0, 300.0, 0.5, columns=DEFAULT_COLUMNS | {"COMMENT", "IN"})
        for switch, x in layout.switch_x.items():
            self.assertEqual({layer_part_at(x + offset, layout) for offset in (-6.0, 0.0, 6.0)}, {switch})
        chip = label_chip_rect(layout.label_x, 0.0)
        left, right = layout.right_columns["PARENT"]
        whip, box = pickwhip_rect(right, 0.0, left), parent_box_rect(right, 0.0, left)
        for x, part in (
            (chip.x, "LABEL"), (chip.right, "LABEL"), (layout.number_x + 8.0, None), (layout.col2_x + 30.0, "NAME"),
            (layout.name_right - 1.0, None), (whip.x + 1.0, "WHIP"), (whip.right, "WHIP"), (whip.right + 1.0, None),
            (box.x, "PARENT"), (box.right, "PARENT"), (box.right + 2.0, None),
            (sum(layout.right_columns["COMMENT"]) * 0.5, "COMMENT"), (sum(layout.right_columns["IN"]) * 0.5, "IN"),
        ):
            self.assertEqual(layer_part_at(x, layout), part, x)

    def test_a_wide_label_column_is_empty_beside_the_colors(self) -> None:
        from addon_ae_timeline.core.columns import DEFAULT_COLUMNS

        # Without the # column, its line widens the label column
        layout = compute_layout(1600.0, 300.0, 0.4, col_num_w=160.0, columns=DEFAULT_COLUMNS - {"NUMBER"})
        left, right = layout.spans["LABEL"]
        self.assertGreater(right - left, 100.0)
        chip = label_chip_rect(layout.label_x, 0.0)
        found = [layer_part_at(x, layout) for x in (chip.x, chip.right, chip.right + 8.0, right - 1.0)]
        self.assertEqual(found, ["LABEL", "LABEL", None, None])

    def test_pointer_over_the_parts_of_a_row(self) -> None:
        """As in After Effects: a hand on the color, arrows on numbers, the normal pointer on everything else."""
        self.assertEqual(cursor_for_part("LABEL"), "HAND_POINT")
        self.assertEqual((cursor_for_part(0), cursor_for_part(2)), ("SCROLL_X", "SCROLL_X"))
        for part in ("EYE", "SOLO", "LOCK", "SHY", "ARROW", "WHIP", "PARENT", "STOPWATCH", "KEY", "NEXT", "NAME"):
            self.assertEqual(cursor_for_part(part), "")

    def test_only_the_row_under_the_pointer_is_hovered(self) -> None:
        state = TimelineRuntimeState()
        self.assertIsNone(state.hovered_part("Cube"))
        state.hovered = ("Cube", "", "LOCK")
        self.assertEqual((state.hovered_part("Cube"), state.hovered_part("Lamp")), ("LOCK", None))
        self.assertIsNone(state.hovered_part("Cube", "Scale"))
        state.hovered = ("Cube", "Scale", "CHAIN")
        self.assertEqual((state.hovered_part("Cube", "Scale"), state.hovered_part("Cube")), ("CHAIN", None))
        state.reset_interactions()
        self.assertIsNone(state.hovered)


class TestColumnDividerAndCursors(unittest.TestCase):
    def test_column_divider_zone(self) -> None:
        layout = compute_layout(1200.0, 300.0, 0.38)
        cd = layout.column_divider
        self.assertGreater(cd.w, 0.0)
        self.assertLess(cd.right, layout.splitter.x)
        self.assertEqual(hit_test_zone(cd.x + cd.w * 0.5, cd.y + 4.0, layout), "COLUMN_DIVIDER")

    def test_column_divider_hidden_on_narrow_sidebar(self) -> None:
        layout = compute_layout(600.0, 300.0, 0.30, columns=frozenset({"AV", "LABEL", "NUMBER", "PARENT"}))
        self.assertEqual(layout.column_divider.w, 0.0)

    def test_wider_sidebar_shrinks_track_area(self) -> None:
        narrow = compute_layout(1200.0, 300.0, 0.30)
        wide = compute_layout(1200.0, 300.0, 0.50)
        self.assertGreater(wide.layer_body.w, narrow.layer_body.w)
        self.assertLess(wide.track_body.w, narrow.track_body.w)

    def test_cursor_for_zone(self) -> None:
        self.assertEqual(cursor_for_zone("SPLITTER"), "MOVE_X")
        self.assertEqual(cursor_for_zone("COLUMN_DIVIDER"), "MOVE_X")
        self.assertEqual(cursor_for_zone("TRACK_BODY"), "")

    def test_bar_hit_mode(self) -> None:
        self.assertEqual(bar_hit_mode(101.0, 100.0, 300.0), "TRIM_IN")
        self.assertEqual(bar_hit_mode(298.0, 100.0, 300.0), "TRIM_OUT")
        self.assertEqual(bar_hit_mode(200.0, 100.0, 300.0), "MOVE")
        self.assertIsNone(bar_hit_mode(50.0, 100.0, 300.0))
        self.assertIsNone(bar_hit_mode(400.0, 100.0, 300.0))


class TestRuntimeState(unittest.TestCase):
    def test_reset_interactions(self) -> None:
        state = TimelineRuntimeState(is_scrubbing=True, is_panning=True, hovered_zone="RULER")
        state.reset_interactions()
        self.assertFalse(state.is_scrubbing)
        self.assertFalse(state.is_panning)
        self.assertEqual(state.hovered_zone, "NONE")

    def test_clear_prop_selection_also_clears_implicit_layers(self) -> None:
        state = TimelineRuntimeState()
        state.selected_props.add(("Cube", "Position"))
        state.implicit_layers.add("Cube")
        state.clear_prop_selection()
        self.assertFalse(state.selected_props)
        self.assertFalse(state.implicit_layers)

    def test_reset_clears_splitter_grip_but_keeps_selection(self) -> None:
        state = TimelineRuntimeState(is_dragging_splitter=True, splitter_grip="COLUMN_DIVIDER")
        state.selected_props.add(("Cube", "Position"))
        state.reset_interactions()
        self.assertEqual(state.splitter_grip, "")
        self.assertIn(("Cube", "Position"), state.selected_props)

    def test_layer_range_names(self) -> None:
        names = ["a", "b", "c", "d", "e"]
        self.assertEqual(layer_range_names(names, "b", "d"), ["b", "c", "d"])
        self.assertEqual(layer_range_names(names, "d", "b"), ["b", "c", "d"])
        self.assertEqual(layer_range_names(names, "c", "c"), ["c"])
        self.assertEqual(layer_range_names(names, "a", "e"), names)
        self.assertEqual(layer_range_names(names, "b", "missing"), [])
        self.assertEqual(layer_range_names(names, "missing", "b"), [])


class TestResizableColumns(unittest.TestCase):
    def test_default_column_lines(self) -> None:
        layout = compute_layout(1200.0, 300.0, 0.38)
        self.assertEqual((layout.col1_x, layout.col2_x), (69.0, 110.0))

    def test_every_header_line_has_a_drag_zone(self) -> None:
        layout = compute_layout(1200.0, 300.0, 0.38)
        y = layout.layer_header.y + 5.0
        self.assertEqual(hit_test_zone(layout.col1_x, y, layout), "COL_DIVIDER_1")
        self.assertEqual(hit_test_zone(layout.col2_x, y, layout), "COL_DIVIDER_2")
        self.assertEqual(hit_test_zone(layout.column_divider.x + 4.0, y, layout), "COLUMN_DIVIDER")
        for zone in ("COL_DIVIDER_1", "COL_DIVIDER_2", "COLUMN_DIVIDER"):
            self.assertEqual(cursor_for_zone(zone), "MOVE_X")

    def test_widening_a_column_grows_the_sidebar_and_shifts_name(self) -> None:
        base = compute_layout(1200.0, 300.0, 0.38)
        wide = compute_layout(1200.0, 300.0, 0.38, 104.0, 41.0)
        self.assertEqual(wide.col1_x, 89.0)
        self.assertEqual(wide.col2_x, 130.0)
        self.assertEqual(wide.layer_body.w, base.layer_body.w + 20.0)

    def test_column_widths_never_shrink_below_default(self) -> None:
        layout = compute_layout(1200.0, 300.0, 0.38, 5.0, 5.0)
        self.assertEqual((layout.col1_x, layout.col2_x), (69.0, 110.0))


class TestValuePlacement(unittest.TestCase):
    def test_values_start_after_the_divider(self) -> None:
        self.assertEqual(value_start_x(460.0, 40.0), 460.0 - AETheme.PARENT_COL_WIDTH - 3.0 + 6.0)

    def test_long_values_slide_left_to_fit(self) -> None:
        self.assertEqual(value_start_x(460.0, 120.0), 460.0 - 120.0 - 6.0)

    def test_field_layout_spans_follow_start(self) -> None:
        x0, spans = value_field_layout(["1", "22"], 460.0, lambda t: 6.0 * len(t))
        self.assertEqual(spans[0][0], x0)


class TestLayerReorder(unittest.TestCase):
    NAMES = ["a", "b", "c", "d", "e"]

    def test_single_layer_moves_up_and_down(self) -> None:
        self.assertEqual(reorder_names(self.NAMES, {"d"}, 1), ["a", "d", "b", "c", "e"])
        self.assertEqual(reorder_names(self.NAMES, {"b"}, 4), ["a", "c", "d", "b", "e"])
        self.assertEqual(reorder_names(self.NAMES, {"a"}, 5), ["b", "c", "d", "e", "a"])

    def test_multiple_layers_move_together_and_keep_their_order(self) -> None:
        self.assertEqual(reorder_names(self.NAMES, {"b", "d"}, 0), ["b", "d", "a", "c", "e"])
        self.assertEqual(reorder_names(self.NAMES, {"b", "d"}, 5), ["a", "c", "e", "b", "d"])
        self.assertEqual(reorder_names(self.NAMES, {"a", "e"}, 2), ["b", "a", "e", "c", "d"])

    def test_dropping_in_place_changes_nothing(self) -> None:
        for insert_at in (1, 2, 3):
            self.assertEqual(reorder_names(self.NAMES, {"b", "c"}, insert_at), self.NAMES)

    def test_stored_order_and_new_layers_on_top(self) -> None:
        class Objects(dict):
            def __iter__(self):
                return iter(self.values())

        def layer(name):
            return SimpleNamespace(name=name, name_full=name, library=None, ae_timeline=SimpleNamespace(stack_order=0))

        scene = SimpleNamespace(objects=Objects({n: layer(n) for n in "abc"}))
        self.assertEqual([o.name for o in sort_by_stack_order(scene.objects)], ["a", "b", "c"])
        apply_stack_order(scene, ["c", "a", "b"])
        scene.objects["d"] = layer("d")
        self.assertEqual([o.name for o in sort_by_stack_order(scene.objects)], ["d", "c", "a", "b"])

    def test_objects_that_are_not_listed_stay_below_their_layer(self) -> None:
        class Objects(dict):
            def __iter__(self):
                return iter(self.values())

        scene = SimpleNamespace(objects=Objects({
            name: SimpleNamespace(name=name, name_full=name, library=None, ae_timeline=SimpleNamespace(stack_order=place))
            for place, name in enumerate(("top", "a", "a1", "a2", "b", "c", "c1"), start=1)
        }))
        apply_stack_order(scene, ["c", "b", "a"])
        self.assertEqual([o.name for o in sort_by_stack_order(scene.objects)], ["top", "c", "c1", "b", "a", "a1", "a2"])
        self.assertEqual(sorted(o.ae_timeline.stack_order for o in scene.objects), [1, 2, 3, 4, 5, 6, 7])

    def test_drop_target_uses_the_middle_of_each_layer(self) -> None:
        heights = [20.0, 100.0, 20.0]  # the second layer is expanded
        self.assertEqual(layer_drop_target(500.0, heights, 200.0), (0, 200.0))
        self.assertEqual(layer_drop_target(185.0, heights, 200.0), (1, 180.0))
        self.assertEqual(layer_drop_target(131.0, heights, 200.0), (1, 180.0))
        self.assertEqual(layer_drop_target(129.0, heights, 200.0), (2, 80.0))
        self.assertEqual(layer_drop_target(0.0, heights, 200.0), (3, 60.0))


class TestSwitchedOffCollections(unittest.TestCase):
    @staticmethod
    def _collection(objects, *children, viewports=True, renders=True, checkbox=True):
        collection = SimpleNamespace(objects=list(objects), hide_viewport=not viewports, hide_render=not renders)
        return SimpleNamespace(collection=collection, exclude=not checkbox, children=children)

    def _off(self, *children) -> str:
        return "".join(sorted(switched_off(SimpleNamespace(layer_collection=self._collection("m", *children)))))

    def test_off_means_no_checkbox_or_off_in_viewports_and_renders(self) -> None:
        make = self._collection
        self.assertEqual(self._off(make("ab")), "")
        self.assertEqual(self._off(make("ab", checkbox=False), make("c")), "ab")
        self.assertEqual(self._off(make("ab", viewports=False, renders=False)), "ab")
        self.assertEqual(self._off(make("ab", viewports=False), make("c", renders=False)), "")

    def test_the_switches_of_a_collection_also_count_for_the_ones_inside(self) -> None:
        make = self._collection
        self.assertEqual(self._off(make("a", make("b"), viewports=False, renders=False)), "ab")
        self.assertEqual(self._off(make("a", make("b", renders=False), viewports=False)), "b")
        self.assertEqual(self._off(make("a", make("b"), checkbox=False)), "a")  # each one has its own checkbox

    def test_an_object_in_two_collections_needs_only_one_that_is_on(self) -> None:
        make = self._collection
        self.assertEqual(self._off(make("ab", checkbox=False), make("bc")), "a")


class TestSearch(unittest.TestCase):
    def test_every_word_must_match_in_any_case(self) -> None:
        self.assertTrue(matches_search("Main Camera.001", "camera main"))
        self.assertFalse(matches_search("Main Camera.001", "camera light"))
        self.assertTrue(matches_search("Cube", "  "))

    def test_reorder_in_a_searched_list_lands_next_to_the_shown_layers(self) -> None:
        names, shown = ["a", "x1", "b", "x2", "c"], ["x1", "x2"]
        self.assertEqual([full_insert_index(names, shown, i) for i in range(3)], [1, 3, 4])
        self.assertEqual(full_insert_index(names, names, 5), 5)
        self.assertEqual(reorder_names(names, {"x2"}, full_insert_index(names, shown, 0)), ["a", "x2", "x1", "b", "c"])

    def test_zone_and_narrow_panel(self) -> None:
        layout = compute_layout(1400.0, 300.0, 0.38)
        box = layout.search_box
        self.assertEqual(hit_test_zone(box.x + 5.0, box.y + 5.0, layout), "SEARCH")
        self.assertTrue(box.contains(search_clear_rect(box).x, box.y))
        self.assertEqual(compute_layout(500.0, 300.0, 0.22).search_box.w, 0.0)


class TestZoomSlider(unittest.TestCase):
    def test_ends_and_roundtrip(self) -> None:
        for smallest in (0.05, 1.0, 3.4):
            self.assertAlmostEqual(slider_to_zoom(0.0, smallest), smallest)
            self.assertAlmostEqual(slider_to_zoom(1.0, smallest), 80.0)
            self.assertAlmostEqual(slider_to_zoom(zoom_to_slider(8.0, smallest), smallest), 8.0)
        self.assertEqual(zoom_to_slider(80.0, 80.0), 0.0)  # a scene of a few frames

    def test_zoomed_out_the_scene_fills_the_width(self) -> None:
        layout = compute_layout(1200.0, 300.0, 0.38)
        for span in ((1, 250), (0, 20000), (1001, 1100)):
            zoom = zoom_limit(layout, span)
            first, last = scroll_range_x(span, zoom, layout.track_body.w)
            self.assertAlmostEqual(first, last)
            self.assertAlmostEqual(frame_to_x(span[0], 0.0, first, zoom), 8.0)  # the playhead fits there
            self.assertAlmostEqual(frame_to_x(span[1], 0.0, first, zoom), layout.track_body.w - 7.0)

    def test_mouse_position(self) -> None:
        layout = compute_layout(1400.0, 300.0, 0.38)
        slider = layout.zoom_slider
        self.assertEqual(hit_test_zone(slider.x + 20.0, slider.y + 5.0, layout), "ZOOM_SLIDER")
        self.assertEqual(slider_position(slider.x - 50.0, slider), 0.0)
        self.assertEqual(slider_position(slider.right + 50.0, slider), 1.0)
        self.assertAlmostEqual(slider_position(slider.x + slider.w * 0.5, slider), 0.5)


class TestWorkArea(unittest.TestCase):
    def test_follows_preview_range_or_scene(self) -> None:
        scene = SimpleNamespace(
            use_preview_range=False, frame_start=1, frame_end=250, frame_preview_start=20, frame_preview_end=60
        )
        self.assertEqual(work_area_range(scene), (1, 250))
        scene.use_preview_range = True
        self.assertEqual(work_area_range(scene), (20, 60))

    def test_ends_stay_in_order_and_inside_the_scene(self) -> None:
        self.assertEqual(drag_work_area("TRIM_IN", (20, 60), 100, 1, 250), (60, 60))
        self.assertEqual(drag_work_area("TRIM_IN", (20, 60), -100, 1, 250), (1, 60))
        self.assertEqual(drag_work_area("TRIM_OUT", (20, 60), -100, 1, 250), (20, 20))
        self.assertEqual(drag_work_area("TRIM_OUT", (20, 60), 900, 1, 250), (20, 250))

    def test_moving_keeps_the_length(self) -> None:
        self.assertEqual(drag_work_area("MOVE", (20, 60), 900, 1, 250), (210, 250))
        self.assertEqual(drag_work_area("MOVE", (20, 60), -900, 1, 250), (1, 41))


class TestLayerSwitches(unittest.TestCase):
    def test_every_switch_can_be_hit_inside_its_column(self) -> None:
        layout = compute_layout(1200.0, 300.0, 0.38)
        switches = layout.switch_x
        for name, x in switches.items():
            self.assertEqual(switch_at(x, switches), name)
            self.assertLess(x, layout.layer_body.right)
        self.assertIsNone(switch_at(layout.number_x + 8.0, switches))

    def test_shy_layers_are_left_out_only_when_hidden(self) -> None:
        layer = SimpleNamespace(name_full="Cube", ae_timeline=SimpleNamespace(shy=True))
        self.assertTrue(is_listed(layer, "", False))
        self.assertFalse(is_listed(layer, "", True))
        layer.ae_timeline.shy = False
        self.assertTrue(is_listed(layer, "cub", True))
        self.assertFalse(is_listed(layer, "light", True))

    def test_hide_shy_button(self) -> None:
        layout = compute_layout(1400.0, 300.0, 0.38)
        button = layout.hide_shy_btn
        self.assertEqual(hit_test_zone(button.x + 5.0, button.y + 5.0, layout), "HIDE_SHY")
        self.assertLessEqual(layout.search_box.right, button.x)
        self.assertLessEqual(button.right, layout.graph_toggle_btn.x)

    def test_neighbour_frame(self) -> None:
        self.assertEqual(neighbour_frame({1, 10, 30}, 10, 1), 30)
        self.assertEqual(neighbour_frame({1, 10, 30}, 10, -1), 1)
        self.assertIsNone(neighbour_frame({1, 10, 30}, 30, 1))


class TestSelectionUndo(unittest.TestCase):
    def test_saved_selection_comes_back(self) -> None:
        props = {("Cube", "Position"), ("Light", 'OBJECT|["a \\"b\\""]')}
        keys = {(layer, prop, frame) for layer, prop in props for frame in (-5, 10, 30)} | {("Cube", "Scale", 7)}
        state = TimelineRuntimeState(
            selected_layers={"Cube", 'A "quoted" name'}, implicit_layers={"Light"}, selected_props=set(props), selected_keyframes=set(keys),
        )
        saved = state.selection_text()
        state.selected_layers, state.implicit_layers = {"Cone"}, set()
        state.selected_props, state.selected_keyframes = {("Cone", "Scale"), ("Cube", "Position")}, {("Cone", "Scale", 1)}
        state.selection_anchor = "Cone"
        state.restore_selection(saved)
        self.assertEqual(state.selected_layers, {"Cube", 'A "quoted" name'})
        self.assertEqual(state.implicit_layers, {"Light"})
        self.assertEqual((state.selected_props, state.selected_keyframes), (props, keys))
        self.assertIsNone(state.selection_anchor)

    def test_nothing_selected(self) -> None:
        for text in ("", TimelineRuntimeState().selection_text()):
            state = TimelineRuntimeState(selected_layers={"Cube"}, selected_props={("Cube", "Scale")}, selected_keyframes={("Cube", "Scale", 1)})
            state.restore_selection(text)
            self.assertEqual((state.selected_layers, state.selected_props, state.selected_keyframes), (set(), set(), set()))

    def test_a_step_from_before_the_last_update(self) -> None:
        state = TimelineRuntimeState()
        state.restore_selection('[["Cube"], [], ["Cube"], []]')
        self.assertEqual((state.selected_layers, state.native_selection), ({"Cube"}, (frozenset({"Cube"}), frozenset())))

    def test_many_keyframes_on_the_same_frames_take_little_room(self) -> None:
        keys = {("Rig", f"Bone {bone}", frame) for bone in range(65) for frame in range(1000)}
        self.assertLess(len(TimelineRuntimeState(selected_keyframes=keys).selection_text()), 10_000)


class TestFollowBlenderSelection(unittest.TestCase):
    def state(self, *selected, native=(), hidden=()) -> TimelineRuntimeState:
        return TimelineRuntimeState(selected_layers=set(selected), native_selection=(frozenset(native), frozenset(hidden)))

    def follow(self, state, selected=(), hidden=()) -> set[str]:
        state.follow_native_selection(frozenset(selected), frozenset(hidden))
        return state.selected_layers

    def test_selecting_and_deselecting_elsewhere(self) -> None:
        self.assertEqual(self.follow(self.state("Cube", native=["Cube"]), ["Light"]), {"Light"})
        self.assertEqual(self.follow(self.state("Cube", native=["Cube"]), ["Cube", "Light"]), {"Cube", "Light"})
        self.assertEqual(self.follow(self.state("Cube", native=["Cube"])), set())

    def test_keyframes_do_not_stay_selected_when_a_layer_is(self) -> None:
        state = self.state("Cube", native=["Cube"])
        state.selected_keyframes = {("Cube", "Position", 5)}
        self.follow(state, ["Cube"])  # nothing new
        self.assertEqual(len(state.selected_keyframes), 1)
        self.follow(state, hidden=["Cube"])  # out of its range now
        self.assertEqual(len(state.selected_keyframes), 1)
        self.follow(state, ["Light"], ["Cube"])
        self.assertEqual(state.selected_keyframes, set())

    def test_hiding_and_showing_is_not_deselecting(self) -> None:
        state = self.state("Cube", native=["Cube"])
        self.assertEqual(self.follow(state, hidden=["Cube"]), {"Cube"})
        self.assertEqual(self.follow(state), {"Cube"})  # visible again, Blender does not reselect it
        self.assertEqual(self.follow(state, ["Light"]), {"Light"})

    def test_hidden_layers_are_dropped_when_something_else_is_selected(self) -> None:
        self.assertEqual(self.follow(self.state("Cube", hidden=["Cube"]), ["Light"], ["Cube"]), {"Light"})

    def test_undo_to_a_step_made_in_the_viewport(self) -> None:
        # The saved list is from before the viewport click, Blender's own selection is from after it
        saved = self.state("Cube", native=["Cube"]).selection_text()
        state = self.state("Cone", native=["Cone"])
        state.restore_selection(saved)
        self.assertEqual(self.follow(state, ["Light"]), {"Light"})


class TestSnapping(unittest.TestCase):
    def test_nearest_edge_wins(self) -> None:
        self.assertEqual(snap_delta((10,), 8.8, {20, 50}, 8.0), 10)
        self.assertEqual(snap_delta((10, 30), 18.9, {20, 50}, 8.0), 20)  # the out point reaches 50

    def test_out_of_reach_only_rounds(self) -> None:
        self.assertEqual(snap_delta((10,), 6.6, {20}, 8.0), 7)
        self.assertEqual(snap_delta((10,), 6.6, set(), 8.0), 7)
        self.assertEqual(snap_delta((10,), 6.6, {20}, 2.0), 10)  # zoomed out the same frames are closer


class TestPastePairs(unittest.TestCase):
    def test_pairs(self) -> None:
        self.assertEqual(paste_pairs(("A",), ["B", "C"]), [("A", "B"), ("A", "C")])
        self.assertEqual(paste_pairs(("A", "B"), ["C", "D", "E"]), [("A", "C"), ("B", "D")])
        self.assertEqual(paste_pairs(("A", "B"), []), [])


class TestColumns(unittest.TestCase):
    def _layout(self, columns, width=1200.0, split=0.38):
        return compute_layout(width, 300.0, split, columns=frozenset(columns))

    def test_hidden_columns_close_up(self) -> None:
        from addon_ae_timeline.core.columns import DEFAULT_COLUMNS

        full = self._layout(DEFAULT_COLUMNS)
        no_shy = self._layout(DEFAULT_COLUMNS - {"SWITCHES"})
        self.assertNotIn("SHY", no_shy.switch_x)
        self.assertGreater(full.switch_x["SHY"], full.name_right)  # right of the name, as in After Effects
        line_after = full.spans["SWITCHES"][1] - 4.0
        self.assertAlmostEqual(full.switch_x["SHY"] - full.name_right, line_after - full.switch_x["SHY"])  # centered
        self.assertLess(no_shy.layer_body.w, full.layer_body.w)
        nothing = self._layout(())
        self.assertEqual(list(nothing.switch_x), ["ARROW"])
        self.assertEqual((nothing.label_x, nothing.number_x, nothing.navigator_x), (None, None, None))
        self.assertEqual(nothing.col1_x, nothing.col2_x)
        self.assertNotEqual(hit_test_zone(nothing.col2_x, nothing.layer_header.y + 5.0, nothing), "COL_DIVIDER_2")

    def test_columns_do_not_overlap_and_are_found_under_the_pointer(self) -> None:
        from addon_ae_timeline.core.columns import HIDEABLE
        from addon_ae_timeline.ui.layout import column_at

        layout = self._layout(column.key for column in HIDEABLE)
        edges = [layout.name_right, *(x for span in layout.right_columns.values() for x in span)]
        self.assertEqual(edges, sorted(edges))
        self.assertEqual(edges[-1], layout.layer_body.right)
        for key, (left, right) in layout.right_columns.items():
            self.assertEqual(column_at((left + right) * 0.5, layout), key)
        for x, key in ((layout.switch_x["SOLO"], "AV"), (layout.switch_x["SHY"], "SWITCHES"), (layout.switch_x["ARROW"], None),
                       (layout.label_x + 5.0, "LABEL"), (layout.number_x + 5.0, "NUMBER"), (layout.keys_x + 20.0, "KEYS"),
                       (layout.col2_x + 20.0, "NAME")):
            self.assertEqual(column_at(x, layout), key)

    def test_layer_name_keeps_its_room_in_any_viewport(self) -> None:
        from itertools import combinations

        from addon_ae_timeline.core.columns import HIDEABLE

        keys = [column.key for column in HIDEABLE]
        for width in (400.0, 700.0, 1200.0, 2500.0):
            for split in (0.22, 0.38, 0.65):
                for count in (0, 1, 5, 9, 10):
                    for columns in combinations(keys, count):
                        layout = self._layout(columns, width, split)
                        self.assertGreaterEqual(layout.name_right - layout.col2_x, 60.0)
                        self.assertLessEqual(layout.layer_body.w, width - 60.0)


class TestColumnOrder(unittest.TestCase):
    def test_saved_order_is_repaired(self) -> None:
        from addon_ae_timeline.core.columns import DEFAULT_ORDER, column_order

        order = lambda text: column_order(SimpleNamespace(column_order=text))
        self.assertEqual(order(""), DEFAULT_ORDER)
        self.assertEqual(order("nonsense,,NAME,NAME")[0], "AV")
        for text in ("", "NAME", "DURATION,AV", "OUT,IN,x", ",".join(reversed(DEFAULT_ORDER))):
            self.assertEqual(sorted(order(text)), sorted(DEFAULT_ORDER))
        self.assertEqual(order(",".join(reversed(DEFAULT_ORDER))), tuple(reversed(DEFAULT_ORDER)))

    def test_move_column(self) -> None:
        from addon_ae_timeline.core.columns import move_column

        order = ("A", "B", "C", "D")
        self.assertEqual(move_column(order, "D", "B"), ("A", "D", "B", "C"))
        self.assertEqual(move_column(order, "A", None), ("B", "C", "D", "A"))
        self.assertEqual(move_column(order, "B", "B"), order)

    def test_widths_are_kept_in_limits(self) -> None:
        from addon_ae_timeline.core.columns import MAX_WIDTH, WIDTHS, column_widths, set_column_width

        settings = SimpleNamespace(column_widths="")
        self.assertEqual(column_widths(settings)["IN"], WIDTHS["IN"][0])
        set_column_width(settings, "COMMENT", 200.4)
        set_column_width(settings, "IN", 1.0)
        set_column_width(settings, "OUT", 9999.0)
        widths = column_widths(settings)
        self.assertEqual((widths["COMMENT"], widths["IN"], widths["OUT"]), (200.0, WIDTHS["IN"][1], MAX_WIDTH))
        for text in ("broken", "[]", "5", "null", '{"IN": null}', '{"IN": "wide"}', '{"IN": [1]}', "[" * 100000):
            settings.column_widths = text
            self.assertEqual(column_widths(settings), {key: normal for key, (normal, _smallest) in WIDTHS.items()})

    def test_any_arrangement_is_usable(self) -> None:
        import random

        from addon_ae_timeline.core.columns import DEFAULT_ORDER, WIDTHS

        rng = random.Random(7)
        for _ in range(1500):
            order = rng.sample(DEFAULT_ORDER, len(DEFAULT_ORDER))
            columns = frozenset(rng.sample(DEFAULT_ORDER, rng.randint(0, len(DEFAULT_ORDER)))) - {"NAME"}
            widths = {key: rng.uniform(smallest, 160.0) for key, (_normal, smallest) in WIDTHS.items()}
            region = rng.choice((1100.0, 1600.0, 2400.0))
            layout = compute_layout(region, 300.0, rng.uniform(0.27, 0.5), columns=columns, order=tuple(order), widths=widths)
            info = (order, sorted(columns), region)
            edges = [round(x, 6) for span in layout.spans.values() for x in span]
            self.assertEqual(edges, sorted(edges), info)
            self.assertGreaterEqual(layout.name_right - layout.col2_x, 57.0, info)
            self.assertEqual([key for key in order if key in layout.spans], list(layout.spans), info)
            for switch, x in layout.switch_x.items():  # no icon reaches into the next column
                if switch != "ARROW":
                    column = "SWITCHES" if switch == "SHY" else "AV"
                    later = [left for left, _right in layout.spans.values() if left > layout.spans[column][0]]
                    icons = [other for other in layout.switch_x.values() if other > x]
                    self.assertLessEqual(x + 7.0, min(later + [layout.layer_body.right]) + (5.0 if icons else 0.0), info)
                    self.assertGreaterEqual(min(icons, default=1e9) - x, 13.0, info)
            if "SWITCHES" in layout.spans:  # the lines around the ghost do not run through a switch
                left, right = layout.spans["SWITCHES"]
                for line in (left - 3.0, right - 4.0):
                    self.assertTrue(all(abs(line - x) > 6.5 for key, x in layout.switch_x.items() if key != "ARROW"), info)
            if region > 2000.0 and layout.shows_values and layout.navigator_x is not None:
                # "100.0, 100.0, 100.0%" with its chain never lies on the keyframe arrows
                left, _spans = value_field_layout(["1"], layout.values_right, lambda _t: 98.0, 19.0, layout.values_left)
                self.assertTrue(
                    left - 19.0 >= layout.navigator_x + 19.0 or left + 98.0 <= layout.navigator_x - 19.0, info
                )

    def test_drop_position(self) -> None:
        from addon_ae_timeline.ui.layout import column_drop

        layout = compute_layout(1600.0, 300.0, 0.38)
        left, right = layout.spans["PARENT"]
        self.assertEqual(column_drop(left + 5.0, layout), ("PARENT", left))
        self.assertEqual(column_drop(right - 5.0, layout), (None, right))
        self.assertEqual(column_drop(-50.0, layout), ("AV", 0.0))


class TestArrange(unittest.TestCase):
    def test_layers_move_as_a_group_and_stop_at_the_ends(self) -> None:
        from addon_ae_timeline.core.layer_actions import arranged

        names = ["a", "b", "c", "d", "e"]
        for where, moving, expected in (
            ("FRONT", "ce", "ceabd"), ("BACK", "ac", "bdeac"), ("FORWARD", "ce", "acbed"),
            ("BACKWARD", "ac", "badce"), ("FORWARD", "ab", "abcde"), ("BACKWARD", "de", "abcde"), ("FORWARD", "bc", "bcade"),
        ):
            self.assertEqual("".join(arranged(names, set(moving), where)), expected, (where, moving))


class TestRenameInState(unittest.TestCase):
    def test_everything_follows_the_new_name(self) -> None:
        state = TimelineRuntimeState()
        state.selected_layers = {"A", "B"}
        state.expanded_layers = {"A"}
        state.visible_props = {"A": ("Position",)}
        state.open_groups = {"A": {"Transform"}}
        state.selected_keyframes = {("A", "Position", 5), ("B", "Scale", 1)}
        state.native_selection = (frozenset({"A"}), frozenset())
        state.rename_layers({"A": "Z"})
        self.assertEqual((state.selected_layers, state.expanded_layers), ({"Z", "B"}, {"Z"}))
        self.assertEqual(state.visible_props, {"Z": ("Position",)})
        self.assertEqual(state.open_groups, {"Z": {"Transform"}})
        self.assertEqual(state.selected_keyframes, {("Z", "Position", 5), ("B", "Scale", 1)})
        self.assertEqual(state.native_selection[0], frozenset({"Z"}))
        state.rename_layers({"Z": "B", "B": "Z"})  # two layers can swap their names
        self.assertEqual((state.selected_keyframes, state.expanded_layers), ({("B", "Position", 5), ("Z", "Scale", 1)}, {"B"}))
        self.assertEqual((state.visible_props, state.selected_layers), ({"B": ("Position",)}, {"Z", "B"}))

    def test_arrows_of_layers_and_headings(self) -> None:
        state = TimelineRuntimeState()
        state.visible_props["A"] = ("Position",)
        state.toggle_layer("A")
        self.assertEqual((state.expanded_layers, state.visible_props, state.open_groups), ({"A"}, {}, {}))
        state.toggle_group("A", "Transform", ("Position",), is_open=False)
        self.assertEqual(state.open_groups, {"A": {"Transform"}})
        state.toggle_layer("A")  # what was open stays open for the next time
        self.assertEqual((state.expanded_layers, state.open_groups), (set(), {"A": {"Transform"}}))
        state.toggle_layer("A", ("Transform", "Material"))  # with Ctrl
        self.assertEqual(state.open_groups, {"A": {"Transform", "Material"}})
        state.toggle_layer("A", ("Transform", "Material"))
        self.assertEqual((state.expanded_layers, state.open_groups), (set(), {}))
        state.forget_rows("A")
        self.assertEqual((state.expanded_layers, state.open_groups, state.visible_props), (set(), {}, {}))

    def test_several_layers_open_with_everything_and_close_together(self) -> None:
        state = TimelineRuntimeState()
        headings = {"A": {"Transform", "Material"}, "B": {"Transform"}}
        state.expanded_layers, state.visible_props = {"A", "C"}, {"A": ("Position",)}
        state.toggle_layers(headings)
        self.assertEqual((state.expanded_layers, state.open_groups, state.visible_props), ({"A", "B", "C"}, headings, {}))
        state.open_groups["A"].discard("Material")  # not everything is open any more
        state.toggle_layers(headings)
        self.assertEqual(state.open_groups, headings)
        state.toggle_layers(headings)
        self.assertEqual((state.expanded_layers, state.open_groups), ({"C"}, {}))

    def test_a_heading_with_some_properties_closes_and_opens_completely(self) -> None:
        state = TimelineRuntimeState()
        state.expanded_layers, state.visible_props = {"A"}, {"A": ("Position", "DATA|energy")}
        state.toggle_group("A", "Light Options", ("DATA|energy", "DATA|color"), is_open=True)
        self.assertEqual(state.visible_props, {"A": ("Position", "Light Options")})
        self.assertEqual(state.open_groups, {"A": set()})
        state.toggle_group("A", "Light Options", ("DATA|energy", "DATA|color"), is_open=False)
        self.assertEqual((state.visible_props, state.open_groups), ({"A": ("Position", "Light Options")}, {"A": {"Light Options"}}))


class TestKeptKeyframes(unittest.TestCase):
    def test_there_are_never_too_many_and_the_oldest_go_first(self) -> None:
        from array import array
        from unittest import mock

        from addon_ae_timeline.core import keyframe_model as km

        def row(first: int, count: int = 4) -> frozenset:
            return frozenset({(array("f", range(first, first + count)).tobytes(), *[bytes(count)] * 3)})

        kept = km._KeptMarkers()
        with mock.patch.object(km, "_MOST_KEPT", 10), mock.patch.object(km, "_put_together", wraps=km._put_together) as put:
            self.assertEqual([key.frame for key in kept.get(row(5))], [5, 6, 7, 8])
            kept.get(row(20))
            kept.get(row(5))
            self.assertEqual((put.call_count, kept.count), (2, 8))
            kept.get(row(30))  # 12 now: the one not used for the longest time goes
            self.assertEqual((set(kept.rows), kept.count), ({row(5), row(30)}, 8))
            kept.get(row(5))
            self.assertEqual(put.call_count, 3)
            self.assertEqual(len(kept.get(row(100, 50))), 50)  # one row alone can be longer than that
            self.assertEqual(kept.count, sum(map(len, kept.rows.values())))
            kept.get(row(5))
            self.assertEqual((set(kept.rows), kept.count), ({row(5)}, 4))


class TestSmoothShapes(unittest.TestCase):
    COLOR = (1.0, 1.0, 1.0, 1.0)

    def _area(self, verts, tris) -> float:
        return sum(
            abs((verts[b][0] - verts[a][0]) * (verts[c][1] - verts[a][1])
                - (verts[c][0] - verts[a][0]) * (verts[b][1] - verts[a][1])) / 2.0
            for a, b, c in tris
        )

    def test_polygon_fades_out_around_its_edge(self) -> None:
        from addon_ae_timeline.ui.aa_geometry import build_polygon_mesh

        square = [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)]
        for points in (square, square[::-1], [*square, square[0]]):  # either direction, closed or not
            verts, cols, tris = build_polygon_mesh(points, self.COLOR)
            self.assertAlmostEqual(self._area(verts, tris), 25.0)  # half a pixel wider on every side
            self.assertEqual([c[3] for c in cols], [1.0] * 4 + [0.0] * 4)

    def test_polygon_without_area_is_not_drawn(self) -> None:
        from addon_ae_timeline.ui.aa_geometry import build_polygon_mesh

        self.assertEqual(build_polygon_mesh([(0.0, 0.0), (1.0, 1.0), (2.0, 2.0)], self.COLOR), ([], [], []))
        self.assertEqual(build_polygon_mesh([], self.COLOR), ([], [], []))

    def test_closed_line_has_no_gap_at_its_seam(self) -> None:
        from addon_ae_timeline.ui.aa_geometry import build_polyline_mesh

        square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
        verts, cols, tris = build_polyline_mesh(square, self.COLOR, 2.0, closed=True)
        self.assertEqual(len(verts), len(cols))
        self.assertLess(max(max(tri) for tri in tris), len(verts))
        self.assertAlmostEqual(self._area(verts, tris), 13.0 ** 2 - 7.0 ** 2)


class TestScrollBars(unittest.TestCase):
    def setUp(self) -> None:
        self.layout = compute_layout(1200.0, 300.0, 0.38)
        self.settings = SimpleNamespace(pixels_per_frame=8.0, scroll_x=0.0, scroll_y=0.0, show_graph_editor=False)

    def test_vertical_bar_only_when_layers_do_not_fit(self) -> None:
        height = self.layout.track_body.h
        self.assertIsNone(vertical_bar(self.layout, self.settings, height))
        bar = vertical_bar(self.layout, self.settings, height * 2.0)
        self.assertEqual((bar.first, bar.last), (0.0, height))
        self.assertGreaterEqual(bar.track.x, self.layout.track_body.right)  # beside the tracks, not on them
        self.assertLessEqual(bar.track.right, self.layout.panel.right)
        self.assertAlmostEqual(bar.thumb.top, bar.track.top)
        self.assertAlmostEqual(bar.thumb.h, height * 0.5)
        self.settings.scroll_y = bar.last
        self.assertAlmostEqual(vertical_bar(self.layout, self.settings, height * 2.0).thumb.y, bar.track.y)

    def test_horizontal_bar_is_always_there(self) -> None:
        for ppf in (1.0, 8.0, 80.0):
            for self.settings.show_graph_editor in (False, True):
                self.settings.pixels_per_frame = ppf
                bar = horizontal_bar(self.layout, self.settings, (1, 250))
                self.assertGreaterEqual(bar.thumb.w, 18.0)
                self.assertLessEqual(bar.thumb.right, bar.track.right + 0.01)
                self.assertLessEqual(bar.track.right, self.layout.footer_right.right)
                self.assertEqual(bar.per_unit == 0.0, ppf == 1.0)  # everything fits: nothing to drag

    def test_dragging_the_thumb_reaches_both_ends(self) -> None:
        bar = horizontal_bar(self.layout, self.settings, (1, 250))
        self.assertAlmostEqual(bar.thumb.x, bar.track.x)
        self.assertAlmostEqual(bar.first + (bar.track.w - bar.thumb.w) * bar.per_unit, bar.last)
        self.assertEqual((bar.limit(-1e6), bar.limit(1e6)), (bar.first, bar.last))
        last_x = frame_to_x(250, self.layout.track_body.x, bar.last, 8.0)
        self.assertAlmostEqual(last_x, self.layout.track_body.right - 7.0)

    def test_bars_stay_clear_of_the_borders_of_the_area(self) -> None:
        everywhere = frozenset({"LEFT", "RIGHT", "BOTTOM"})
        width = self.layout.panel.w
        for bar in (horizontal_bar(self.layout, self.settings, (1, 250)), vertical_bar(self.layout, self.settings, 900.0)):
            for x in (bar.track.x, bar.track.right):
                for y in (bar.track.y, bar.track.top):
                    self.assertFalse(belongs_to_blender(x, y, width, everywhere), (x, y))
        self.assertTrue(belongs_to_blender(width - 2.0, 100.0, width, everywhere))
        self.assertFalse(belongs_to_blender(width - 2.0, 100.0, width, frozenset()))  # the edge of the window
        self.assertTrue(belongs_to_blender(3.0, 3.0, width, frozenset()))  # a corner splits the area

    def test_zoom_buttons(self) -> None:
        for button, zone in ((self.layout.zoom_out_btn, "ZOOM_OUT"), (self.layout.zoom_in_btn, "ZOOM_IN")):
            self.assertEqual(hit_test_zone(button.x + button.w * 0.5, button.y + 5.0, self.layout), zone)


class TestLabelsAndMarkers(unittest.TestCase):
    def test_label_color(self) -> None:
        self.assertEqual(len(LABELS), 16)
        self.assertEqual(label_color("MESH", 1), LABELS[0][1])
        self.assertEqual(label_color("MESH", 16), LABELS[15][1])
        self.assertNotEqual(label_color("MESH", 0), label_color("LIGHT", 0))
        self.assertEqual(label_color("MESH", 99), label_color("MESH", 0))

    def test_color_chip_stays_inside_its_column(self) -> None:
        layout = compute_layout(1200.0, 300.0, 0.38)
        chip = label_chip_rect(layout.label_x, 100.0)
        self.assertEqual(chip.w, chip.h)
        left, right = layout.spans["LABEL"]
        self.assertAlmostEqual(chip.x - left, right - chip.right)  # centered, with room on both sides
        self.assertGreaterEqual(chip.x - left, 4.0)
        self.assertEqual(layout.spans["NUMBER"][0], right)

    def test_marker_hit(self) -> None:
        xs = [100.0, 108.0, 200.0]
        self.assertEqual(marker_hit(xs, 103.0, 55.0, 50.0), 0)
        self.assertEqual(marker_hit(xs, 105.0, 55.0, 50.0), 1)
        self.assertIsNone(marker_hit(xs, 150.0, 55.0, 50.0))
        self.assertIsNone(marker_hit(xs, 100.0, 66.0, 50.0))  # the upper half belongs to the layer bar

    def test_comment_stops_at_the_next_marker_or_bar_end(self) -> None:
        self.assertEqual(marker_label_end(100.0, [100.0, 160.0, 130.0], 400.0), 125.0)
        self.assertEqual(marker_label_end(160.0, [100.0, 160.0], 400.0), 400.0)
        self.assertEqual(marker_label_end(500.0, [500.0], 400.0), float("inf"))


if __name__ == "__main__":
    unittest.main()
