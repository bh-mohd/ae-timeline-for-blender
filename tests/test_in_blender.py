"""Tests that need a real Blender (skipped by a normal test run).

    blender --background --factory-startup --python-exit-code 1 --python tests/test_in_blender.py
"""

from __future__ import annotations

import math
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import bpy
except ImportError:
    bpy = None

from addon_ae_timeline.core import channels as ch
from addon_ae_timeline.core import groups as gr
from addon_ae_timeline.core import key_clipboard as kc
from addon_ae_timeline.core import key_drag as kd
from addon_ae_timeline.core import keyframe_model as km
from addon_ae_timeline.core import values as vl


class Timeline:
    """The timeline without a window: the real handling of input, in an area that is not there.

    Menus, dialogs and undo steps are only noted. Positions are in units of the timeline, ``my`` from the bottom.
    """

    def __init__(self, width: int = 1600, height: int = 500) -> None:
        from types import SimpleNamespace

        from addon_ae_timeline.core.state import get_runtime_state
        from addon_ae_timeline.operators import timeline_modal as modal
        from addon_ae_timeline.ui.editor import EDITOR_ID

        self.popups: list = []
        self.undo_steps: list[str] = []
        self.messages: list[str] = []
        self.state = get_runtime_state()
        self.state.reset_for_new_file()
        self.state.is_running = True
        self.settings = bpy.context.scene.ae_timeline
        self.settings.pixels_per_frame, self.settings.scroll_x, self.settings.scroll_y = 5.0, -3.0, 0.0
        space = SimpleNamespace(tree_type=EDITOR_ID)
        area = SimpleNamespace(  # with a header above the timeline
            type="NODE_EDITOR", spaces=SimpleNamespace(active=space), x=0, y=0, width=width, height=height + 30
        )
        window = SimpleNamespace(
            cursor_set=lambda _kind: None, cursor_modal_set=lambda _kind: None, cursor_modal_restore=lambda: None
        )
        self.context = SimpleNamespace(
            scene=bpy.context.scene, view_layer=bpy.context.view_layer, active_object=None, area=area, window=window,
            region=SimpleNamespace(width=width, height=height), preferences=bpy.context.preferences,
            screen=SimpleNamespace(areas=[area], is_animation_playing=False),
        )
        methods = {
            name: value for source in (modal.LayerActions, modal.AE_TIMELINE_OT_canvas_modal)
            for name, value in vars(source).items() if not name.startswith(("__", "bl_"))
        }
        self.operator = type("Operator", (), methods)()
        self.operator._run_id = self.state.run_id
        self.operator._set_timer = lambda _context, seconds: setattr(self.operator, "_timer_seconds", seconds)
        self.operator.report = lambda _kind, text: self.messages.append(text)

        def undo_push(name: str) -> None:
            self.operator._pushed_undo = True
            self.undo_steps.append(name)

        self.operator._undo_push = undo_push

        def popup(opener, *_args, **_options) -> None:
            self.operator._opened_popup = True
            self.popups.append(opener)

        self.operator._popup = popup

    @property
    def layout(self):
        from addon_ae_timeline.ui.layout import layout_for

        return layout_for(self.context.region, self.settings)

    @property
    def drag(self) -> str | None:
        return self.operator._active_drag_cursor(self.state)

    def x(self, frame: float) -> float:
        return self.layout.track_body.x + frame * self.settings.pixels_per_frame - self.settings.scroll_x

    def row(self, name: str, prop_name: str | None = None) -> float:
        """The middle of a row."""
        from addon_ae_timeline.core.layer_model import listed_layers

        y = self.layout.layer_body.top
        for layer in listed_layers(self.context):
            y -= 22.0
            if layer.name == name and prop_name is None:
                return y + 11.0
            for shown in layer.properties:
                y -= 20.0
                if (layer.name, shown) == (name, prop_name):
                    return y + 10.0
        raise ValueError(name)

    def event(self, kind: str, value: str, mx: float, my: float, **keys) -> set[str]:
        from types import SimpleNamespace

        event = SimpleNamespace(
            type=kind, value=value, mouse_region_x=mx, mouse_region_y=my, mouse_x=mx, mouse_y=my, unicode="",
            **{key: keys.get(key, False) for key in ("shift", "ctrl", "alt", "oskey")},
        )
        self.context.active_object = bpy.context.view_layer.objects.active
        self.context.selected_pose_bones = bpy.context.selected_pose_bones
        return self.operator._next_event(self.context, event)

    def move(self, mx: float, my: float, **keys) -> None:
        self.event("MOUSEMOVE", "NOTHING", mx, my, **keys)

    def key(self, kind: str, mx: float, my: float, **keys) -> None:
        for value in ("PRESS", "RELEASE"):
            self.event(kind, value, mx, my, **keys)


@unittest.skipIf(bpy is None, "needs Blender")
class InBlender(unittest.TestCase):
    """Starts every test with the add-on switched on and one cube in the scene, ``self.obj``."""

    @classmethod
    def setUpClass(cls) -> None:
        import addon_ae_timeline

        cls.addon = addon_ae_timeline
        addon_ae_timeline.register()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.addon.unregister()

    def setUp(self) -> None:
        from addon_ae_timeline.core.state import get_runtime_state
        from addon_ae_timeline.properties import timeline_props
        from addon_ae_timeline.ui import scale

        self.props = timeline_props
        get_runtime_state().reset_for_new_file()
        for name, value in (("factor", 1.0), ("line", 1.0), ("refresh", lambda: 1.0)):  # no interface size without a window
            patch = mock.patch.object(scale, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.scene = bpy.context.scene
        self.scene.ae_timeline.is_active = False
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        self.scene.frame_start, self.scene.frame_end = 1, 250
        self.scene.use_preview_range = False
        self.scene.render.use_lock_interface = self.scene.ae_timeline.locks_renders = False
        self.scene.frame_set(1)
        bpy.ops.mesh.primitive_cube_add(size=4.0)
        self.obj = bpy.context.object


class TestInBlender(InBlender):
    def test_selecting_layers_works_in_every_mode(self) -> None:
        from addon_ae_timeline.core.selection import select_objects

        bpy.ops.object.armature_add()
        rig = bpy.context.object
        for edited, mode, other in ((self.obj, "EDIT", rig), (rig, "POSE", self.obj)):
            with self.subTest(mode=mode):
                select_objects(bpy.context, [edited], active=edited)
                bpy.ops.object.mode_set(mode=mode)
                select_objects(bpy.context, [edited], active=edited)
                self.assertEqual(edited.mode, mode)  # its own layer: go on editing
                select_objects(bpy.context, [])
                self.assertEqual(edited.mode, mode)
                select_objects(bpy.context, [other], active=other)
                self.assertEqual((edited.mode, edited.select_get(), other.select_get()), ("OBJECT", False, True))
                self.assertEqual(bpy.context.view_layer.objects.active, other)

    def test_selecting_a_layer_that_blender_cannot_select(self) -> None:
        from addon_ae_timeline.core.selection import select_objects

        away = bpy.data.collections.new("Away")
        self.scene.collection.children.link(away)
        lost = bpy.data.objects.new("Lost", None)
        away.objects.link(lost)
        bpy.context.view_layer.layer_collection.children["Away"].exclude = True
        select_objects(bpy.context, [lost, self.obj], active=lost)
        self.assertEqual(list(bpy.context.view_layer.objects.selected), [self.obj])
        select_objects(bpy.context, [])
        self.assertEqual(list(bpy.context.view_layer.objects.selected), [])
        bpy.data.collections.remove(away)

    @staticmethod
    def _operator(**extra):
        """The timeline's operator without a window: its own methods on a plain object."""
        from types import SimpleNamespace

        from addon_ae_timeline.operators.timeline_modal import AE_TIMELINE_OT_canvas_modal as Operator

        fake = SimpleNamespace(_undo_push=lambda _name: None, report=lambda *_args: None, _last_press=None, _last_error="", _timer=None)
        names = "_commit_value_edit", "_say_if_not_kept", "_can_change_keys", "_second_press", "_can_rest", "_show_error"
        for name in (*names, "_stop_timer", "modal"):
            setattr(fake, name, getattr(Operator, name).__get__(fake))
        fake._active_drag_cursor = Operator._active_drag_cursor
        for name, value in extra.items():
            setattr(fake, name, value)
        return fake

    def test_a_number_that_was_only_clicked_stays_as_it_is(self) -> None:
        from addon_ae_timeline.core.state import get_runtime_state

        self.obj.location.x = 1.23456
        km.insert_property_keyframe(self.obj, "Position", 10)
        self.scene.frame_set(30)
        state, operator = get_runtime_state(), self._operator()
        for typed, expected, keys in (("1.23", 1.23456, [10]), ("1.5", 1.5, [10, 30])):
            state.editing_value, state.edit_start, state.edit_text = (self.obj.name, "Position", 0), "1.23", typed
            operator._commit_value_edit(bpy.context)
            self.assertAlmostEqual(self.obj.location.x, expected, places=5)
            self.assertEqual([key.frame for key in km.get_property_keyframes(self.obj, "Position")], keys)
            self.assertIsNone(state.editing_value)

    def test_a_typed_number_keeps_what_was_changed_by_hand(self) -> None:
        """Going through the frame again would reset the rotation to its keyframes."""
        from addon_ae_timeline.core.state import get_runtime_state

        for frame, x in ((10, 0.0), (50, 1.0)):
            self.obj.location.x = self.obj.rotation_euler.x = x
            for prop_name in ("Position", "Rotation"):
                km.insert_property_keyframe(self.obj, prop_name, frame)
        self.scene.frame_set(30)
        self.obj.rotation_euler.x = 2.0
        state = get_runtime_state()
        state.editing_value, state.edit_start, state.edit_text = (self.obj.name, "Position", 0), "", "7"
        self._operator()._commit_value_edit(bpy.context)
        bpy.context.view_layer.update()
        self.assertEqual((self.obj.location.x, self.obj.rotation_euler.x), (7.0, 2.0))

    def test_a_typed_number_counts_once_with_relative_editing(self) -> None:
        """The add-on Animation Auto Offset moves all keyframes when a value changes, but the timeline sets them itself."""
        from addon_ae_timeline.core.state import get_runtime_state

        def remember(_scene) -> None:
            depsgraph = bpy.context.view_layer.depsgraph
            if self.scene.use_anim_offset_mode and any(update.id.name == self.obj.name for update in depsgraph.updates):
                before.append(self.obj.evaluated_get(depsgraph).location.x)

        def move_keyframes(_scene) -> None:
            change = self.obj.location.x - before.pop() if before else 0.0
            for key in km.find_fcurve(self.obj, "location", 0).keyframe_points if change else ():
                key.co.y += change

        def keys() -> list[tuple[int, float]]:
            bpy.context.view_layer.update()
            points = km.find_fcurve(self.obj, "location", 0).keyframe_points
            return [(round(key.co.x), round(key.co.y, 4)) for key in points]

        before: list[float] = []
        for frame, x in ((10, 1.0), (50, 5.0)):
            self.obj.location.x = x
            km.insert_property_keyframe(self.obj, "Position", frame)
        self.scene.frame_set(30)
        app, state, operator = bpy.app.handlers, get_runtime_state(), self._operator()
        bpy.types.Scene.use_anim_offset_mode = bpy.props.BoolProperty()
        app.depsgraph_update_pre.append(remember)
        app.depsgraph_update_post.append(move_keyframes)
        try:
            self.scene.use_anim_offset_mode = True
            self.obj.location.x += 1.0
            self.assertEqual(keys(), [(10, 2.0), (50, 6.0)])  # what the add-on is there for
            for prop_name, typed, expected in (
                ("Position", "7", [(10, 2.0), (30, 7.0), (50, 6.0)]),
                ("Anchor Point", "1", [(10, 3.0), (30, 8.0), (50, 7.0)]),
            ):
                state.editing_value, state.edit_start, state.edit_text = (self.obj.name, prop_name, 0), "", typed
                operator._commit_value_edit(bpy.context)
                self.assertEqual(keys(), expected, prop_name)
                self.assertTrue(self.scene.use_anim_offset_mode)
        finally:
            app.depsgraph_update_pre.remove(remember)
            app.depsgraph_update_post.remove(move_keyframes)
            del bpy.types.Scene.use_anim_offset_mode

    def test_each_half_of_a_keyframe_shows_its_side(self) -> None:
        from addon_ae_timeline.core.easing import set_interpolation

        def halves(prop_name: str = "Position") -> list[str]:
            """Per key: how the motion arrives and leaves, in lower case where there is none."""
            return [
                (key.left[0] if key.has_left else key.left[0].lower()) + (key.right[0] if key.has_right else key.right[0].lower())
                for key in km.get_property_keyframes(self.obj, prop_name)
            ]

        self.scene.frame_set(1)
        km.insert_property_keyframe(self.obj, "Position", 1)
        self.assertEqual(halves(), ["ll"])  # alone
        for frame in (31, 61):
            self.obj.location.x = frame
            km.insert_property_keyframe(self.obj, "Position", frame)
        self.assertEqual(halves(), ["lL", "LL", "Ll"])
        set_interpolation(self.obj, "Position", {31}, "EASE_IN")
        self.assertEqual(halves(), ["lL", "BL", "Ll"])
        set_interpolation(self.obj, "Position", {31}, "EASE")
        self.assertEqual(halves(), ["lL", "BB", "Ll"])
        set_interpolation(self.obj, "Position", {1, 61}, "EASE")
        self.assertEqual(halves(), ["bB", "BB", "Bb"])
        set_interpolation(self.obj, "Position", {31}, "HOLD")
        self.assertEqual(halves(), ["bB", "BC", "bb"])  # nothing arrives at a key after a hold
        # X, Y and Z are one keyframe: it shows the one that is not linear, and motion in any of them
        for index, value in ((0, "LINEAR"), (1, "SINE")):
            for frame in (1, 31):
                self.obj.keyframe_insert("scale", index=index, frame=frame)
            for point in km.find_fcurve(self.obj, "scale", index).keyframe_points:
                point.interpolation = value
        self.obj.keyframe_insert("scale", index=2, frame=31)
        self.assertEqual(halves("Scale"), ["bB", "Bb"])

    def test_the_first_key_replaces_a_number(self) -> None:
        from types import SimpleNamespace

        from addon_ae_timeline.core.state import TIME_NUMBER, get_runtime_state
        from addon_ae_timeline.operators.timeline_modal import AE_TIMELINE_OT_canvas_modal as Operator

        state = get_runtime_state()
        position = (self.obj.name, "Position", 0)
        for target, keys, expected in (
            (position, ("7",), "7"), (position, ("7", ",", "5"), "7.5"), (position, ("BACK_SPACE",), ""), (position, ("DEL",), ""),
            (position, ("END", "5"), "0.005"), (position, ("RIGHT_ARROW", "BACK_SPACE"), "0.0"), (position, ("x", "f", ":"), "0.00"),
            (TIME_NUMBER, ("1", ":", "0"), "1:0"), (TIME_NUMBER, ("9", "f"), "9f"), (TIME_NUMBER, ("x",), "00:00:01:06"),
        ):
            self.scene.frame_set(30)
            Operator._open_number(self.scene, target)
            for key in keys:
                Operator._number_key(SimpleNamespace(type=key, unicode=key if len(key) == 1 else ""))
            self.assertEqual((state.edit_text, state.editing_value), (expected, target), keys)
        state.reset_interactions()

    def _row_layout(self):
        """The timeline's layout, and the x of everything that can be pressed in a row of the test object."""
        from addon_ae_timeline.ui import layout as ui
        from addon_ae_timeline.ui.gpu_primitives import measure_text_width

        layout = ui.compute_layout(1600.0, 400.0, 0.4)
        left, right = layout.right_columns["PARENT"]
        whip, box = ui.pickwhip_rect(right, 0.0, left), ui.parent_box_rect(right, 0.0, left)
        layer = {**layout.switch_x, "LABEL": layout.label_x + 10.0, "NAME": layout.col2_x + 40.0,
                 "WHIP": whip.x + 9.0, "PARENT": box.x + 20.0}
        middle = layout.navigator_x
        prop = {"PREVIOUS": middle - ui.KEY_ARROW_X, "KEY": middle, "NEXT": middle + ui.KEY_ARROW_X,
                "STOPWATCH": layout.col2_x + 9.0}
        texts = vl.value_texts(ch.PROP_SPECS["Scale"], vl.get_property_values(self.obj, "Scale"))
        x0, spans = ui.value_field_layout(
            texts, layout.values_right, lambda text: measure_text_width(text, 10), ui.SCALE_CHAIN_SLOT, layout.values_left
        )
        prop["CHAIN"] = ui.scale_chain_rect(x0, 0.0, 20.0).x + 7.0
        prop.update({index: sum(span) * 0.5 for index, span in enumerate(spans)})
        return layout, layer, prop

    @staticmethod
    def _layer(obj, *wanted: str):
        """A layer as it is listed right now, open with only these properties, or with all its headings."""
        from addon_ae_timeline.core.layer_model import listed_layers
        from addon_ae_timeline.core.state import get_runtime_state

        state = get_runtime_state()
        state.expanded_layers.add(obj.name)
        state.visible_props.pop(obj.name, None)
        if wanted:
            state.visible_props[obj.name] = wanted
        return next(layer for layer in listed_layers(bpy.context) if layer.name == obj.name)

    def test_what_is_under_the_pointer_in_a_row(self) -> None:
        from addon_ae_timeline.operators.timeline_modal import AE_TIMELINE_OT_canvas_modal as Operator

        name = self.obj.name
        layout, layer, prop = self._row_layout()

        def parts(prop_name, places):
            shown = self._layer(self.obj, "Scale")
            found = (Operator._target_at(layout, shown, prop_name, x) for x in places.values())
            return [target and (target if target[:2] != (name, prop_name or "") else target[2]) for target in found]

        self.assertEqual(parts(None, layer), list(layer))
        self.assertEqual(parts("Scale", prop), [None, None, None, "STOPWATCH", "CHAIN", 0, 1, 2])  # not animated yet
        km.insert_property_keyframe(self.obj, "Scale", 1)
        self.assertEqual(parts("Scale", prop), list(prop))
        self.obj.hide_select = True  # locked: only what does not change the layer
        self.assertEqual(parts(None, layer), [part if part in layout.switch_x else None for part in layer])
        self.assertEqual(parts("Scale", prop), [part if part in ("PREVIOUS", "NEXT") else None for part in prop])

    def test_a_click_does_what_is_highlighted(self) -> None:
        from types import SimpleNamespace

        from addon_ae_timeline.core.state import get_runtime_state
        from addon_ae_timeline.operators.timeline_modal import AE_TIMELINE_OT_canvas_modal as Operator

        layout, layer, prop = self._row_layout()
        done, state, row = [], get_runtime_state(), [None, None]
        calls = ("_click_switch", "_open_menu", "_press_number", "_begin_layer_drag", "_select_properties", "_start_box_select", "_go_to_frame")
        operator = self._operator(_target_at=Operator._target_at, _row_at=lambda *_args: (row[1], row[0]), **{
            name: lambda *args, _name=name, **_extra: done.append((_name, [arg for arg in args if isinstance(arg, (str, int, tuple))]))
            for name in calls
        })
        event = SimpleNamespace(alt=False, shift=False, ctrl=False, oskey=False)

        def click(prop_name, x):
            done.clear()
            was_open = self.obj.name in state.expanded_layers
            row[:] = prop_name, self._layer(self.obj, "Scale")
            if not was_open:
                state.expanded_layers.discard(self.obj.name)
            Operator._handle_layer_click(operator, bpy.context, layout, self.scene.ae_timeline, x, 0.0, event)
            return done[0] if done else None

        name = self.obj.name
        for part in ("EYE", "SOLO", "LOCK", "SHY"):
            self.assertEqual(click(None, layer[part])[0], "_click_switch")
            self.assertIn(part, done[0][1])
        self.assertEqual(click(None, layer["LABEL"]), ("_open_menu", [name, "LABEL", ""]))
        self.assertEqual(click(None, layer["PARENT"]), ("_open_menu", [name, "PARENT", ""]))
        self.assertEqual(click(None, layer["NAME"])[0], "_begin_layer_drag")
        self.assertIsNone(click(None, layer["WHIP"]))
        self.assertEqual(state.whip_source, name)
        state.clear_pick_whip()
        for _ in range(2):  # opens and closes the layer
            was_open = name in state.expanded_layers
            click(None, layer["ARROW"])
            self.assertEqual(name in state.expanded_layers, not was_open)

        click("Scale", prop["STOPWATCH"])
        self.assertEqual([key.frame for key in km.get_property_keyframes(self.obj, "Scale")], [1])
        self.scene.frame_set(20)
        click("Scale", prop["KEY"])
        self.assertEqual([key.frame for key in km.get_property_keyframes(self.obj, "Scale")], [1, 20])
        self.assertEqual(click("Scale", prop["PREVIOUS"]), ("_go_to_frame", [1]))
        self.assertIsNone(click("Scale", prop["NEXT"]))  # there is none
        linked = self.obj.ae_timeline.link_scale
        click("Scale", prop["CHAIN"])
        self.assertEqual(self.obj.ae_timeline.link_scale, not linked)
        call, (target, *_rest) = click("Scale", prop[1])
        self.assertEqual((call, target), ("_press_number", (name, "Scale", 1)))
        self.assertEqual(click("Scale", layout.col2_x + 40.0)[0], "_select_properties")
        click("Scale", prop["KEY"])
        click("Scale", prop["STOPWATCH"])
        self.assertEqual(km.get_property_keyframes(self.obj, "Scale"), ())

        self.obj.hide_select = True
        for part in ("LABEL", "NAME", "WHIP", "PARENT"):
            self.assertIsNone(click(None, layer[part]), part)
        for part in ("KEY", "STOPWATCH", "CHAIN", 0):
            self.assertIsNone(click("Scale", prop[part]), part)
        self.assertIsNone(state.whip_source)
        self.assertEqual(km.get_property_keyframes(self.obj, "Scale"), ())
        state.expanded_layers.clear()

    def _drags(self):
        """name -> (start of the drag, how far it goes, what it changes) for a layer with keyframes and a marker."""
        name, scene = self.obj.name, self.scene
        ae = self.obj.ae_timeline
        for frame, x in ((10, 0.0), (40, 3.0)):
            self.obj.location.x = x
            km.insert_property_keyframe(self.obj, "Position", frame)
        ae.markers.add().frame = 60
        scene.use_preview_range, scene.frame_preview_start, scene.frame_preview_end = True, 20, 150
        timeline = Timeline()
        settings, layout = timeline.settings, timeline.layout
        timeline.state.expanded_layers.add(name)
        timeline.state.visible_props[name] = ("Position",)
        left, right = layout.right_columns["PARENT"]
        row, keys_row = timeline.row(name), timeline.row(name, "Position")

        def keys() -> list[int]:
            return [key.frame for key in km.get_property_keyframes(self.obj, "Position")]

        return timeline, {
            "keyframe": ((timeline.x(40), keys_row), 50.0, keys),
            "layer bar": ((timeline.x(100), row), 50.0, lambda: ae.frame_in),
            "end of the layer": ((timeline.x(1), row + 6.0), 50.0, lambda: ae.frame_in),
            "marker": ((timeline.x(60), row - 6.0), 50.0, lambda: ae.markers[0].frame),
            "value": ((layout.values_left + 12.0, keys_row), 40.0, lambda: round(self.obj.location.x, 3)),
            "time": ((layout.timecode.x + 20.0, layout.timecode.y + 20.0), 40.0, lambda: scene.frame_current),
            "playhead": ((timeline.x(100), layout.ruler.y + 8.0), 50.0, lambda: scene.frame_current),
            "work area": ((timeline.x(90), layout.work_area.y + 8.0), 50.0, lambda: scene.frame_preview_start),
            "width of a column": ((right - 4.0, layout.layer_header.y + 10.0), 30.0, lambda: settings.column_widths),
            "column": (((left + right) * 0.5, layout.layer_header.y + 10.0), -200.0, lambda: settings.column_order),
            "splitter": ((layout.splitter.x + 2.0, 200.0), 30.0, lambda: round(settings.split_ratio, 4)),
            "parent": ((left + 9.0, row), -60.0, lambda: self.obj.parent),
            "layer order": ((layout.col2_x + 50.0, row), 0.0, lambda: ae.stack_order),
            "box": ((timeline.x(150), 40.0), 60.0, lambda: None),
        }

    def _begin(self, timeline, place, distance: float) -> tuple[float, float]:
        (x, y), end = place, place[0] + distance
        timeline.event("LEFTMOUSE", "PRESS", x, y)
        for part in (0.5, 1.0):
            timeline.move(x + distance * part, y - 6.0 * part)
        return end, y - 6.0

    def test_nothing_gets_in_the_way_of_a_drag(self) -> None:
        """A menu that opened in the middle of a drag took the release of the button: the drag never ended."""
        timeline, drags = self._drags()
        for name, (place, distance, result) in drags.items():
            with self.subTest(drag=name):
                before = result()
                x, y = self._begin(timeline, place, distance)
                self.assertIsNotNone(timeline.drag)
                changed = result()
                timeline.key("DEL", x, y)
                timeline.key("D", x, y, ctrl=True)
                timeline.key("RIGHTMOUSE", x, y)
                self.assertEqual(timeline.popups, [])
                self.assertEqual([obj.name for obj in self.scene.objects], [self.obj.name])
                if name in {"column", "parent", "layer order"}:  # a right click cancels these
                    self.assertIsNone(timeline.drag)
                    self.assertEqual(result(), before)
                else:
                    self.assertIsNotNone(timeline.drag)
                    self.assertEqual(result(), changed)
                timeline.event("LEFTMOUSE", "RELEASE", x, y)
                self.assertIsNone(timeline.drag)

    def test_a_drag_never_hangs_on_the_pointer(self) -> None:
        """Blender does not get to know that the button is released while another program is in front."""
        for ending in (("LEFTMOUSE", "PRESS"), ("WINDOW_DEACTIVATE", "NOTHING"), ("WINDOW_DEACTIVATE", "PRESS")):
            for obj in list(bpy.data.objects):
                bpy.data.objects.remove(obj)
            bpy.ops.mesh.primitive_cube_add()
            self.obj = bpy.context.object
            timeline, drags = self._drags()
            for name, (place, distance, result) in drags.items():
                with self.subTest(drag=name, ending=ending):
                    x, y = self._begin(timeline, place, distance)
                    timeline.event(*ending, x, y)
                    self.assertIsNone(timeline.drag)
                    after = result()
                    timeline.move(x + 40.0, y)
                    self.assertEqual(result(), after)
                    if ending[0] == "LEFTMOUSE":  # this click only ends the drag, it does not start another one
                        timeline.event("LEFTMOUSE", "RELEASE", x + 40.0, y)
                        self.assertIsNone(timeline.drag)
                    self.assertIsNone(timeline.state.editing_value)

    def test_the_view_can_be_dragged_with_the_middle_button(self) -> None:
        timeline, _drags = self._drags()
        x, y = timeline.x(150), 40.0
        for ending in (("MIDDLEMOUSE", "RELEASE"), ("WINDOW_DEACTIVATE", "NOTHING")):
            timeline.settings.scroll_x = 100.0
            timeline.event("MIDDLEMOUSE", "PRESS", x, y)
            timeline.move(x - 30.0, y)
            self.assertEqual((timeline.drag, timeline.settings.scroll_x), ("", 130.0))
            timeline.event(*ending, x - 30.0, y)
            timeline.move(x - 60.0, y)
            self.assertEqual((timeline.drag, timeline.settings.scroll_x), (None, 130.0))

    def test_a_menu_gets_a_normal_pointer(self) -> None:
        timeline, _drags = self._drags()
        x, y = timeline.layout.label_x + 10.0, timeline.row(self.obj.name)
        for open_popup in (lambda: timeline.key("RIGHTMOUSE", x, y), lambda: timeline.key("RET", x, y)):
            timeline.popups.clear()
            timeline.move(x, y)
            self.assertEqual((timeline.state.cursor_kind, timeline.state.hovered), ("HAND_POINT", (self.obj.name, "", "LABEL")))
            open_popup()
            self.assertEqual(len(timeline.popups), 1)
            self.assertEqual((timeline.state.cursor_kind, timeline.state.hovered), ("", None))
        timeline.move(x, y)
        for kind, keys, expected in (("LEFT_SHIFT", {"shift": True}, "HAND_POINT"), ("F3", {}, ""), ("Z", {"ctrl": True}, "")):
            timeline.event(kind, "PRESS", x, y, **keys)  # the last two go on to Blender: its search, and undo
            self.assertEqual(timeline.state.cursor_kind, expected, kind)
            timeline.move(x, y)
            self.assertEqual(timeline.state.cursor_kind, "HAND_POINT")

    def test_the_hand_means_the_color_its_finger_is_on(self) -> None:
        """Blender counts the middle of the hand, 15 pixels below the tip of its finger."""
        others = [bpy.data.objects.new(f"Layer {number}", None) for number in range(3)]
        for obj in others:
            self.scene.collection.objects.link(obj)
        timeline = Timeline()
        x = timeline.layout.label_x + 10.0
        for obj in (*others, self.obj):
            for reached_by, distance in (("arrow", 0.0), ("finger", 15.0)):
                for place in (-3.0, 0.0, 3.0):  # on the color
                    with self.subTest(layer=obj.name, reached_by=reached_by, place=place):
                        y = timeline.row(obj.name) + place - distance
                        timeline.move(x, y)
                        self.assertEqual(timeline.state.hovered, (obj.name, "", "LABEL"))
                        timeline.event("LEFTMOUSE", "PRESS", x, y)
                        self.assertEqual((timeline.state.menu_layer, timeline.state.menu_kind), (obj.name, "LABEL"))
                        timeline.event("LEFTMOUSE", "RELEASE", x, y)  # does not pick an entry
                        self.assertEqual(timeline.state.menu_layer, obj.name)
                        timeline.key("ESC", x, y)
                        self.assertIsNone(timeline.state.menu_layer)
        # The color of a locked layer cannot be changed: there the pointer is an arrow, and its tip counts
        top = 10.0
        for number, obj in enumerate((*others, self.obj)):
            obj.hide_select = number != 1
        for obj, expected in zip((*others, self.obj), (None, "LABEL", "LABEL", None)):
            timeline.move(x, timeline.row(obj.name) + top)
            self.assertEqual(timeline.state.hovered and timeline.state.hovered[2], expected, obj.name)
        self.assertEqual(timeline.state.hovered_layer_name, self.obj.name)
        timeline.move(x, timeline.row(others[2].name) + top)  # the finger is on the color above it
        self.assertEqual(timeline.state.hovered_layer_name, others[1].name)
        # At the top of the first layer, and of one below the properties of another layer
        for obj in (*others, self.obj):
            obj.hide_select = False
        timeline.state.expanded_layers.add(others[1].name)
        for obj in (others[0], others[2]):
            timeline.move(x, timeline.row(obj.name) + top)
            self.assertEqual(timeline.state.hovered, (obj.name, "", "LABEL"))

    def test_keys_that_would_change_the_editor_also_work_on_its_header(self) -> None:
        """Blender turns an editor into the shader editor with Shift + F3, and into the Outliner with Shift + F9."""
        timeline, _drags = self._drags()
        place = 300.0, 515.0
        timeline.state.selected_keyframes = {(self.obj.name, "Position", 40)}
        timeline.key("F9", *place, shift=True)
        first, last = km.find_fcurve(self.obj, "location", 0).keyframe_points
        self.assertEqual((first.interpolation, last.co.y - last.handle_left.y), ("BEZIER", 0.0))
        for is_on in (True, False):
            self.assertEqual(timeline.event("F3", "PRESS", *place, shift=True), {"RUNNING_MODAL"})
            self.assertEqual(timeline.settings.show_graph_editor, is_on)
        for kind, keys in (("F3", {}), ("DEL", {}), ("C", {"ctrl": True}), ("PAGE_DOWN", {})):  # for the header itself
            self.assertEqual(timeline.event(kind, "PRESS", *place, **keys), {"PASS_THROUGH"}, kind)
        self.assertIn(self.obj.name, bpy.data.objects)

    def test_home_and_end_go_to_the_ends_of_the_scene(self) -> None:
        timeline, _drags = self._drags()
        place = timeline.x(150), 40.0
        for in_graph in (False, True):
            timeline.settings.show_graph_editor = in_graph
            for auto_height in (True, False):
                timeline.state.graph_auto_height = auto_height
                frames = []
                for kind, shift in (("HOME", False), ("END", False), ("HOME", True), ("END", True)):
                    timeline.key(kind, *place, shift=shift)
                    frames.append(self.scene.frame_current)
                self.assertEqual(frames, [1, 250, 20, 150])
        timeline.settings.show_graph_editor = False

    def test_keys_between_two_frames(self) -> None:
        """Imported or scaled keyframes are not always on whole frames; the timeline shows them on the nearest one."""
        def places(index: int = 0) -> list[float]:
            curve = km.find_fcurve(self.obj, "location", index)
            return [round(key.co.x, 2) for key in curve.keyframe_points] if curve is not None else []

        def between() -> None:
            for index in range(3):
                curve = km.find_fcurve(self.obj, "location", index)
                for key in curve.keyframe_points:
                    if round(key.co.x) == 40:
                        for point in (key.co, key.handle_left, key.handle_right):
                            point.x += 0.3
                curve.update()

        for frame, x in ((10, 0.0), (40, 3.0), (80, 1.0)):
            self.obj.location.x = x
            km.insert_property_keyframe(self.obj, "Position", frame)
        between()
        self.assertEqual(places(), [10.0, 40.3, 80.0])
        self.obj.location.x = 7.0
        km.insert_property_keyframe(self.obj, "Position", 40)  # changes this key, there is no second one
        self.assertEqual([places(index) for index in range(3)], [[10.0, 40.0, 80.0]] * 3)
        self.assertAlmostEqual(km.find_fcurve(self.obj, "location", 0).evaluate(40), 7.0, places=5)
        between()
        self.assertFalse(km.delete_property_keyframes(self.obj, "Position", {41}))
        self.assertTrue(km.delete_property_keyframes(self.obj, "Position", {40}))
        self.assertEqual([places(index) for index in range(3)], [[10.0, 80.0]] * 3)
        for index in range(3):
            points = km.find_fcurve(self.obj, "location", index).keyframe_points
            for step in range(20):  # five in every frame, like motion capture
                points.insert(50.0 + step * 0.2, float(step))
        km.delete_property_keyframes(self.obj, "Position", {51, 52})
        self.assertEqual([key.frame for key in km.get_property_keyframes(self.obj, "Position")], [10, 50, 53, 54, 80])
        km.delete_property_keyframes(self.obj, "Position")
        self.assertEqual([places(index) for index in range(3)], [[]] * 3)
        self.assertFalse(km.delete_property_keyframes(self.obj, "Position"))

    def test_only_the_curves_of_its_own_slot_belong_to_an_object(self) -> None:
        """Several objects can share an action. Without a slot of its own, nothing in it moves an object."""
        other = bpy.data.objects.new("Other", None)
        self.scene.collection.objects.link(other)
        for obj, frames in ((self.obj, (10, 40)), (other, (20, 60, 70))):
            for frame in frames:
                km.insert_property_keyframe(obj, "Position", frame)
        action, slot = self.obj.animation_data.action, self.obj.animation_data.action_slot

        def shown(obj) -> list[int]:
            return [key.frame for key in km.get_property_keyframes(obj, "Position")]

        other.animation_data.action = action
        other.animation_data.action_slot = None
        self.assertEqual((shown(self.obj), shown(other)), ([10, 40], []))
        km.insert_property_keyframe(other, "Position", 30)  # Blender gives it a slot now
        self.assertNotEqual(other.animation_data.action_slot, None)
        self.assertEqual((shown(self.obj), shown(other)), ([10, 40], [30]))
        other.animation_data.action_slot = slot  # both really share the curves
        self.assertEqual(shown(other), [10, 40])
        self.obj.animation_data.action = None
        self.assertEqual(shown(self.obj), [])

    def test_the_graph_leaves_out_curves_that_do_nothing(self) -> None:
        """The rotation in X, Y and Z of an object that turns by quaternion."""
        from addon_ae_timeline.core.graph_model import collect_graph_channels
        from addon_ae_timeline.core.speed_graph import collect_speed_channels

        for frame, angle in ((10, 0.0), (40, 1.0)):
            self.obj.rotation_euler.x = angle
            km.insert_property_keyframe(self.obj, "Rotation", frame)
        shown = [(self.obj.name, "X Rotation")]
        for mode, count in (("XYZ", 1), ("QUATERNION", 0), ("AXIS_ANGLE", 0), ("ZYX", 1)):
            self.obj.rotation_mode = mode
            self.assertEqual(len(collect_graph_channels(self.scene, shown, set())), count, mode)
            self.assertEqual(len(collect_speed_channels(self.scene, shown, set(), 24.0, 0.0, 0.0, 0.0)), count, mode)

    def test_a_typed_time_moves_the_playhead(self) -> None:
        from types import SimpleNamespace

        from addon_ae_timeline.core.state import TIME_NUMBER, get_runtime_state

        self.scene.frame_set(100)
        frames, state = [], get_runtime_state()
        operator = self._operator(_go_to_frame=lambda *args: frames.append(args[-1]))
        context = SimpleNamespace(scene=self.scene, region=SimpleNamespace(width=1000, height=300))
        for text in ("205", "+10", "120f", "no time", "", "00:00:04:04"):
            state.editing_value, state.edit_start, state.edit_text = TIME_NUMBER, "00:00:04:04", text
            operator._commit_value_edit(context)
            self.assertIsNone(state.editing_value)
        self.assertEqual(frames, [53, 110, 120])

    def test_the_playhead_stays_inside_the_timeline(self) -> None:
        from addon_ae_timeline.operators.timeline_modal import AE_TIMELINE_OT_canvas_modal as Operator

        limits = Operator._playhead_range
        self.assertEqual(limits(self.scene), (1, 250))
        self.scene.frame_set(400)  # Blender itself can put it anywhere
        self.assertEqual(limits(self.scene), (1, 250))
        km.insert_property_keyframe(self.obj, "Position", 300)
        self.assertEqual(limits(self.scene), (1, 300))
        self.scene.frame_start = 0
        km.insert_property_keyframe(self.obj, "Position", -20)
        self.assertEqual(limits(self.scene), (0, 300))

    def test_double_clicks_are_recognized(self) -> None:
        from types import SimpleNamespace
        from unittest import mock

        operator = self._operator()
        with mock.patch("addon_ae_timeline.operators.timeline_modal.time.monotonic") as clock:
            def press(at, x=100, kind="LEFTMOUSE", value="PRESS"):
                clock.return_value = at
                return operator._second_press(bpy.context, SimpleNamespace(type=kind, value=value, mouse_x=x, mouse_y=50))

            self.assertEqual([press(1.0), press(1.2), press(1.3)], [False, True, False])  # the third one starts anew
            self.assertFalse(press(3.0))
            self.assertFalse(press(3.1, x=160))  # somewhere else
            self.assertFalse(press(4.0) or press(4.8))  # too slow
            self.assertFalse(press(6.0) or press(6.05, value="RELEASE") or press(6.1, kind="RIGHTMOUSE"))
            self.assertTrue(press(6.2))

    def test_an_error_does_not_end_the_timeline(self) -> None:
        import contextlib
        import io
        from types import SimpleNamespace

        def fail(*_args):
            raise ValueError("broken")

        told = []
        operator = self._operator(_can_rest=lambda *_args: False, _next_event=fail, report=lambda kind, text: told.append(text))
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            for _ in range(3):
                self.assertEqual(operator.modal(bpy.context, SimpleNamespace(type="MOUSEMOVE")), {"RUNNING_MODAL"})
        self.assertEqual(told, ["AE Timeline: ValueError: broken"])  # once, not with every mouse move
        self.assertEqual(errors.getvalue().count("Traceback"), 1)

    def test_rests_for_auto_save_only_while_nobody_uses_the_timeline(self) -> None:
        from types import SimpleNamespace
        from unittest import mock

        from addon_ae_timeline.core.state import get_runtime_state

        state = get_runtime_state()
        files = SimpleNamespace(use_auto_save_temporary_files=True)
        context = SimpleNamespace(
            preferences=SimpleNamespace(filepaths=files), region=SimpleNamespace(width=800, height=300)
        )
        operator = self._operator(_started=0.0, _last_input=0.0, _run_id=state.run_id)

        def can_rest(at=100.0, idle=10.0, x=400, kind="TIMER", dirty=True):
            operator._last_input = at - idle
            with (
                mock.patch("addon_ae_timeline.operators.timeline_modal.time.monotonic", return_value=at),
                mock.patch("addon_ae_timeline.operators.timeline_modal.bpy", SimpleNamespace(
                    data=SimpleNamespace(is_dirty=dirty), app=SimpleNamespace(is_job_running=lambda _kind: False)
                )),
            ):
                return operator._can_rest(context, SimpleNamespace(type=kind, mouse_region_x=x, mouse_region_y=100))

        self.assertTrue(can_rest())
        self.assertTrue(can_rest(idle=0.0, x=-50))  # the pointer is somewhere else
        self.assertFalse(can_rest(idle=1.0))
        self.assertFalse(can_rest(kind="MOUSEMOVE"))
        self.assertFalse(can_rest(at=25.0))
        self.assertFalse(can_rest(dirty=False))
        state.is_editing_search = True
        self.assertFalse(can_rest())
        state.is_editing_search = False
        files.use_auto_save_temporary_files = False
        self.assertFalse(can_rest())

    def test_header_gets_along_with_other_addons(self) -> None:
        """Kease also takes the place of the node editor's header, and calls what was there before."""
        from types import SimpleNamespace

        from addon_ae_timeline.ui import editor

        functions = bpy.types.NODE_HT_header._dyn_ui_initialize()
        built_in, drawn, before = functions[0], [], {}

        def other(panel, context):
            drawn.append("other")
            before["function"](panel, context)

        def switch_other(on):
            if on:
                before["function"], functions[0] = functions[0], other
            elif other in functions:
                functions[functions.index(other)] = before["function"]

        panel = SimpleNamespace(layout=SimpleNamespace(operator_context="INVOKE_DEFAULT"))
        context = SimpleNamespace(area=None, workspace=SimpleNamespace(use_filter_by_owner=False))
        functions[0] = lambda _panel, _context: drawn.append("built-in")
        try:
            # O / o: the other one on / off, A / a: the timeline. It starts and ends with only the timeline on
            for steps in ("OaAo", "aOoA", "aOAo", "OaoA", "OaAoOaAo"):
                for step in steps:
                    if step in "Oo":
                        switch_other(step == "O")
                    else:
                        editor._install_header() if step == "A" else editor._remove_header()
                    drawn.clear()
                    bpy.types.NODE_HT_header.draw(panel, context)
                    self.assertEqual(drawn[-1], "built-in", steps)
                    self.assertLessEqual(len(drawn), 2, steps)
        finally:
            functions[0] = built_in

    def test_every_kind_of_layer_has_its_icon(self) -> None:
        from addon_ae_timeline.core.layer_model import layer_icon

        bpy.ops.object.empty_add()
        empty = bpy.context.object
        self.assertEqual((layer_icon(self.obj), layer_icon(empty)), ("MESH", "EMPTY"))
        empty.empty_display_type = "IMAGE"
        self.assertEqual(layer_icon(empty), "IMAGE")
        empty.instance_type = "COLLECTION"
        empty.instance_collection = bpy.data.collections.new("Comp")
        self.assertEqual(layer_icon(empty), "COLLECTION")
        bpy.ops.object.text_add()
        self.assertEqual(layer_icon(bpy.context.object), "FONT")

    def test_timeline_covers_every_frame_in_use(self) -> None:
        from addon_ae_timeline.core.layer_model import used_frames

        self.scene.frame_start, self.scene.frame_end = 20, 100
        self.scene.frame_set(30)
        self.assertEqual(used_frames(self.scene), (20, 100))
        for frame, expected in ((25, (20, 100)), (12, (12, 100)), (130, (12, 130))):
            km.insert_property_keyframe(self.obj, "Position", frame)
            self.assertEqual(used_frames(self.scene), expected)
        self.scene.frame_set(5)
        self.assertEqual(used_frames(self.scene), (5, 130))

    def open(self) -> None:
        self.scene.ae_timeline.is_active = True
        self.props.sync_scene_layer_visibility(self.scene)

    def close(self) -> None:
        self.props.restore_scene_layer_visibility(self.scene)
        self.scene.ae_timeline.is_active = False

    def trim(self, frame_out: int) -> None:
        from addon_ae_timeline.core.visibility import mark_trimmed_ends

        self.obj.ae_timeline.frame_out = frame_out
        mark_trimmed_ends(self.obj.ae_timeline, self.scene)

    # ------------------------------------------------------------ keyframes

    def test_real_curves_survive_a_drag(self) -> None:
        for frame, x in ((10, 1.0), (11, 2.0), (15, 3.0), (30, 4.0)):
            self.obj.location.x = x
            km.insert_property_keyframe(self.obj, "Position", frame)
        curve = km.find_fcurve(self.obj, "location", 0)
        curve.keyframe_points[0].interpolation = "CONSTANT"
        curve.keyframe_points[1].handle_left_type = curve.keyframe_points[1].handle_right_type = "FREE"
        curve.keyframe_points[1].handle_right = (12.5, 2.25)
        curve.update()

        def keys():
            return [(k.co.x, k.co.y, k.interpolation, k.handle_right_type, tuple(k.handle_right))
                    for k in km.find_fcurve(self.obj, "location", 0).keyframe_points]

        before = keys()
        snaps = kd.snapshot_curves(self.scene, {(self.obj.name, "Position", 10), (self.obj.name, "Position", 11)})
        for delta in range(1, 11):
            kd.apply_drag(self.scene, snaps, delta)
        self.assertEqual([(k[0], k[1]) for k in keys()], [(15, 3.0), (20, 1.0), (21, 2.0), (30, 4.0)])
        self.assertEqual(keys()[1][2], "CONSTANT")
        self.assertEqual(keys()[2][3:], ("FREE", (22.5, 2.25)))
        kd.apply_drag(self.scene, snaps, 5)  # on top of the unselected key at 15 ...
        self.assertEqual(len(keys()), 3)
        kd.apply_drag(self.scene, snaps, 0)  # ... and back again
        self.assertEqual(keys(), before)

    # ------------------------------------------------------------ rotation

    def test_quaternion_and_axis_angle_objects_rotate(self) -> None:
        from mathutils import Euler

        for mode in ("QUATERNION", "AXIS_ANGLE"):
            with self.subTest(mode=mode):
                self.obj.rotation_euler = (0.0, 0.0, 0.0)
                self.obj.rotation_mode = mode
                vl.set_property_value(self.obj, "X Rotation", 0, 20.0)
                for degrees in range(0, 135, 5):  # past 90, where angles read back from a quaternion flip
                    vl.set_property_value(self.obj, "Y Rotation", 0, float(degrees))
                shown = [vl.get_property_values(self.obj, f"{axis} Rotation")[0] for axis in "XYZ"]
                for value, expected in zip(shown, (20.0, 130.0, 0.0)):
                    self.assertAlmostEqual(value, expected, places=3)
                expected = Euler((math.radians(20), math.radians(130), 0.0)).to_matrix()
                actual = self.obj.matrix_basis.to_3x3()
                for i in range(3):
                    for j in range(3):
                        self.assertAlmostEqual(actual[i][j], expected[i][j], places=4)
                self.obj.rotation_mode = "XYZ"

    def test_quaternion_rows_share_keyframes(self) -> None:
        self.obj.rotation_mode = "QUATERNION"
        km.insert_property_keyframe(self.obj, "X Rotation", 5)
        self.assertEqual(len(ch.block_fcurves(self.obj)), 4)
        self.assertEqual([k.frame for k in km.get_property_keyframes(self.obj, "Z Rotation")], [5])
        rows = {(self.obj.name, f"{axis} Rotation", 5) for axis in "XYZ"}
        kd.apply_drag(self.scene, kd.snapshot_curves(self.scene, rows), 7, 30.0)
        self.assertEqual([k.frame for k in km.get_property_keyframes(self.obj, "X Rotation")], [12])
        self.assertAlmostEqual(km.find_fcurve(self.obj, "rotation_quaternion", 0).evaluate(12), 1.0)
        for axis in "XYZ":  # deleting the same key through every row must not fail
            km.delete_property_keyframes(self.obj, f"{axis} Rotation", {12})
        self.assertEqual(km.get_property_keyframes(self.obj, "X Rotation"), ())

    # ------------------------------------------------------------ anchor point

    def _world_points(self, obj):
        bpy.context.view_layer.update()
        return [tuple(round(v, 4) for v in obj.matrix_world @ vert.co) for vert in obj.data.vertices]

    def test_anchor_moves_the_pivot_but_not_the_object(self) -> None:
        from mathutils import Vector

        obj = self.obj
        obj.location, obj.rotation_euler, obj.scale = (1.0, 2.0, 3.0), (0.3, 0.6, 0.9), (2.0, 1.0, 0.5)
        obj.shape_key_add(name="Basis")
        obj.shape_key_add(name="Key").data[0].co.x += 1.0
        bpy.ops.mesh.primitive_cube_add(location=(5.0, 0.0, 0.0))
        child = bpy.context.object
        child.parent = obj
        twin = bpy.data.objects.new("Twin", obj.data)
        twin.rotation_euler.z = 1.0
        self.scene.collection.objects.link(twin)
        before = [self._world_points(o) for o in (obj, child, twin)]
        pivot = obj.matrix_world @ Vector((1.5, 0.0, -2.0))
        shape = obj.data.shape_keys.key_blocks["Key"].data[0].co.copy()

        self.assertTrue(vl.set_property_value(obj, "Anchor Point", 0, 1.5))
        self.assertTrue(vl.set_property_value(obj, "Anchor Point", 2, -2.0))
        for old, now in zip(before, [self._world_points(o) for o in (obj, child, twin)]):
            for a, b in zip(old, now):
                for x, y in zip(a, b):
                    self.assertAlmostEqual(x, y, places=3)
        self.assertLess((obj.matrix_world.translation - pivot).length, 1e-4)
        self.assertEqual(vl.get_property_values(twin, "Anchor Point"), (1.5, 0.0, -2.0))
        moved = obj.data.shape_keys.key_blocks["Key"].data[0].co
        self.assertLess((moved - shape - Vector((-1.5, 0.0, 2.0))).length, 1e-4)

    def test_anchor_shifts_position_keyframes(self) -> None:
        for frame, x in ((1, 0.0), (20, 8.0)):
            self.obj.location.x = x
            km.insert_property_keyframe(self.obj, "Position", frame)
        self.scene.frame_set(10)
        before = self._world_points(self.obj)
        vl.set_property_value(self.obj, "Anchor Point", 0, 2.0)
        for frame in (1, 10):
            self.scene.frame_set(frame)
        self.assertEqual(self._world_points(self.obj), before)
        curve = km.find_fcurve(self.obj, "location", 0)
        self.assertEqual([k.co.y for k in curve.keyframe_points], [2.0, 10.0])
        self.assertFalse(km.insert_property_keyframe(self.obj, "Anchor Point", 5))

    def test_anchor_on_other_object_types(self) -> None:
        from mathutils import Vector

        add = bpy.ops.object
        for create in (add.text_add, add.armature_add, add.metaball_add, bpy.ops.curve.primitive_bezier_circle_add):
            create()
            obj = bpy.context.object
            with self.subTest(type=obj.type):
                bpy.context.view_layer.update()
                before = [tuple(obj.matrix_world @ Vector(c)) for c in obj.bound_box]
                self.assertTrue(vl.set_property_value(obj, "Anchor Point", 0, 1.0))
                bpy.context.view_layer.update()
                after = [tuple(obj.matrix_world @ Vector(c)) for c in obj.bound_box]
                self.assertAlmostEqual(obj.location.x, 1.0)
                for a, b in zip(before, after):
                    self.assertAlmostEqual(a[0], b[0], places=3)
        for create in (add.camera_add, add.light_add, add.empty_add):
            create()
            self.assertIsNone(vl.get_property_values(bpy.context.object, "Anchor Point"))
            self.assertFalse(vl.set_property_value(bpy.context.object, "Anchor Point", 0, 1.0))

    def test_anchor_is_locked_in_edit_mode(self) -> None:
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            self.assertFalse(vl.set_property_value(self.obj, "Anchor Point", 0, 1.0))
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
        self.assertEqual(tuple(self.obj.location), (0.0, 0.0, 0.0))

    # ------------------------------------------------------------ visibility

    def test_closing_brings_trimmed_layers_back(self) -> None:
        self.open()
        self.trim(20)
        self.scene.frame_set(50)
        self.assertTrue(self.obj.hide_viewport and self.obj.hide_render)
        self.close()
        self.assertFalse(self.obj.hide_viewport or self.obj.hide_render)

    def test_solo_hides_the_others_until_closed(self) -> None:
        cube = self.obj
        bpy.ops.mesh.primitive_cone_add()
        cone = bpy.context.object
        bpy.ops.object.light_add()
        light = bpy.context.object
        self.open()
        cube.ae_timeline.solo = True
        self.props.sync_scene_layer_visibility(self.scene)
        self.assertEqual([(o.hide_viewport, o.hide_render) for o in (cube, cone, light)],
                         [(False, False), (True, True), (False, False)])
        self.close()
        self.assertFalse(cone.hide_viewport or cone.hide_render)

    def test_disabling_the_addon_brings_trimmed_layers_back(self) -> None:
        self.open()
        self.trim(20)
        self.scene.frame_set(50)
        self.addon.unregister()
        try:
            self.assertFalse(self.obj.hide_viewport or self.obj.hide_render)
        finally:
            self.addon.register()

    # Blender crashes when an object is hidden during a render while the window is drawn

    def lock(self) -> bool:
        """Render > Lock Interface, after the timeline has looked at the layers."""
        self.props.sync_scene_layer_visibility(self.scene)
        return self.scene.render.use_lock_interface

    def as_with_a_window(self) -> None:
        patch = mock.patch.object(self.props, "changes_are_counted", lambda: True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_render_lets_the_window_stand_still(self) -> None:
        """It calls the frame change handler from its own thread."""
        import threading

        self.open()
        self.trim(20)
        pauses, hidden = [], []

        @contextmanager
        def window_stands_still():
            hidden.append(self.obj.hide_render)
            yield
            pauses.append(threading.current_thread())
            hidden.append(self.obj.hide_render)

        with mock.patch.object(self.props, "window_stands_still", window_stands_still):
            self.scene.frame_set(10)
            self.assertEqual(pauses, [])  # in the window itself
            render = threading.Thread(target=self.scene.frame_set, args=(50,))
            render.start()
            render.join()
            self.assertEqual((pauses, hidden), ([render], [False, True]))
            self.close()
            render = threading.Thread(target=self.scene.frame_set, args=(10,))
            render.start()
            render.join()
            self.assertEqual(len(pauses), 1)  # nothing to hide while the timeline is closed

    def test_window_waits_for_renders_while_a_layer_can_come_and_go(self) -> None:
        self.as_with_a_window()
        self.open()
        self.assertFalse(self.lock())
        self.obj.ae_timeline.enabled = False
        self.obj.ae_timeline.solo = True
        self.assertFalse(self.lock())  # hidden in every frame, or in none
        self.trim(20)
        self.assertTrue(self.lock())
        self.trim(250)
        self.assertFalse(self.lock())
        self.obj.keyframe_insert("hide_render", frame=5)
        self.assertTrue(self.lock())
        self.obj.animation_data_clear()
        self.assertFalse(self.lock())

    def test_closing_gives_the_render_setting_back(self) -> None:
        self.as_with_a_window()
        for close in (self.close, self.addon.unregister):
            with self.subTest(close.__name__):
                self.open()
                self.trim(20)
                self.assertTrue(self.lock())
                close()
                self.assertFalse(self.scene.render.use_lock_interface)
        self.addon.register()

    def test_render_setting_of_the_user_is_respected(self) -> None:
        self.as_with_a_window()
        self.scene.render.use_lock_interface = True  # always wanted
        self.open()
        self.trim(20)
        self.assertTrue(self.lock())
        self.trim(250)
        self.assertTrue(self.lock())
        self.scene.render.use_lock_interface = False
        self.trim(20)
        self.assertTrue(self.lock())
        self.scene.render.use_lock_interface = False  # not wanted, although it is needed
        for frame in (10, 30, 30):
            self.scene.frame_set(frame)
            self.assertFalse(self.lock())
        self.trim(250)
        self.assertFalse(self.lock())
        self.trim(20)  # another time
        self.assertTrue(self.lock())
        self.close()

    def test_render_setting_without_a_window(self) -> None:
        self.open()
        self.trim(20)
        self.assertFalse(self.lock())
        self.close()

    def test_opened_file_of_an_older_version(self) -> None:
        from addon_ae_timeline.operators import timeline_modal as modal

        self.as_with_a_window()
        self.scene.ae_timeline.is_active = True
        self.props.ensure_object_ae_range(self.obj, self.scene)
        self.trim(20)
        with mock.patch.object(modal, "schedule_resume"):  # there is nothing to resume: no timeline is on screen
            modal._on_load_post()
        self.assertTrue(self.scene.render.use_lock_interface)
        self.close()

    def test_parenting_does_not_flip_the_eye(self) -> None:
        from addon_ae_timeline.core.parenting import set_layer_parents
        from addon_ae_timeline.core.visibility import toggle_eye

        child = self.obj
        bpy.ops.object.empty_add()
        parent = bpy.context.object
        self.open()
        toggle_eye(child.ae_timeline)
        self.props.sync_scene_layer_visibility(self.scene)
        self.assertEqual(set_layer_parents(self.scene, [child.name], parent.name), [child.name])
        self.assertFalse(child.ae_timeline.enabled)
        self.assertTrue(child.hide_viewport)

    def _child(self, mode: str, keys=(1, 24), deltas: bool = False, turn=(0.3, 0.7, -0.4)):
        """A layer that moves, on a parent that is turned."""
        from mathutils import Euler

        parent = bpy.data.objects.new("Parent", None)
        self.scene.collection.objects.link(parent)
        parent.location, parent.rotation_euler, parent.scale = (1.0, 2.0, 3.0), turn, (2.0, 2.0, 2.0)
        child = self.obj
        child.parent, child.rotation_mode = parent, mode
        path = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}.get(mode, "rotation_euler")
        if deltas:
            child.delta_location, child.delta_rotation_euler = (1.0, 0.0, 0.5), (0.2, 0.1, 0.5)
            child.delta_rotation_quaternion = Euler((0.2, 0.1, 0.5)).to_quaternion()
        for frame, angles in zip(keys, ((0.1, 0.2, 0.3), (0.9, -0.5, 1.2))):
            child.location = angles
            turned = Euler(angles).to_quaternion()
            axis, angle = turned.to_axis_angle()
            setattr(child, path, {"QUATERNION": turned, "AXIS_ANGLE": (angle, *axis)}.get(mode, angles))
            child.keyframe_insert("location", frame=frame)
            child.keyframe_insert(path, frame=frame)
        return child, path

    def _worlds(self, obj, frames) -> dict:
        worlds = {}
        for frame in frames:
            self.scene.frame_set(frame)
            worlds[frame] = obj.matrix_world.copy()
        return worlds

    def _largest_change(self, old, new) -> float:
        return max(abs(a - b) for row, other in zip(old, new) for a, b in zip(row, other))

    def test_a_layer_without_its_parent_stays_where_it_is(self) -> None:
        """In the current frame, whatever its rotation is made of. On a keyframe all other keyframes have their old pose too."""
        from addon_ae_timeline.core.parenting import set_layer_parents

        for mode in ("XYZ", "ZXY", "QUATERNION", "AXIS_ANGLE"):
            for deltas in (False, True):
                for now in (1, 12, 24, 40):
                    with self.subTest(mode=mode, deltas=deltas, frame=now):
                        self.setUp()
                        child, _path = self._child(mode, deltas=deltas)
                        before = self._worlds(child, (1, 6, 12, 24, 40))
                        self.scene.frame_set(now)
                        self.assertEqual(set_layer_parents(self.scene, [child.name], None), [child.name])
                        self.assertLess(self._largest_change(before[now], child.matrix_world), 1e-4)
                        after = self._worlds(child, before)
                        exact = (1, 6, 12, 24, 40) if mode == "QUATERNION" else (1, 24, 40) if now != 12 else (12,)
                        for frame in exact:
                            self.assertLess(self._largest_change(before[frame], after[frame]), 1e-4, frame)
                        self.assertLess(max(self._largest_change(before[f], after[f]) for f in before), 0.5)

    def test_keyframes_of_a_layer_without_its_parent(self) -> None:
        """No more of them than it takes, with the same shape as before."""
        from addon_ae_timeline.core.parenting import set_layer_parents

        for turn, x_keys in (((0.0, 0.0, 0.8), 0), ((0.8, 0.0, 0.0), 3)):
            with self.subTest(turn):
                self.setUp()
                child, _path = self._child("XYZ", keys=(), turn=turn)
                for frame, angle in ((1, 0.0), (20, 8.0), (30, 9.0)):  # more than once around
                    child.rotation_euler.z = angle
                    child.keyframe_insert("rotation_euler", index=2, frame=frame)
                z_curve = km.find_fcurve(child, "rotation_euler", 2)
                z_curve.keyframe_points[1].interpolation = "CONSTANT"
                self.scene.frame_set(1)
                set_layer_parents(self.scene, [child.name], None)
                x_curve = km.find_fcurve(child, "rotation_euler", 0)
                self.assertEqual(len(x_curve.keyframe_points) if x_curve is not None else 0, x_keys)
                if x_curve is not None:
                    self.assertEqual([key.interpolation for key in x_curve.keyframe_points], ["BEZIER", "CONSTANT", "BEZIER"])
                z_curve = km.find_fcurve(child, "rotation_euler", 2)
                self.assertEqual(len(z_curve.keyframe_points), 3)
                self.assertAlmostEqual(z_curve.keyframe_points[1].co.y, 8.0 + turn[2], delta=0.9)  # not back to the first turn

    def _render_alpha(self, frame: int) -> float:
        """Render one animation frame and return the alpha of its middle pixel."""
        with tempfile.TemporaryDirectory() as folder:
            self.scene.render.filepath = str(Path(folder) / "f_")
            self.scene.frame_start = self.scene.frame_end = frame
            bpy.ops.render.render(animation=True)
            image = bpy.data.images.load(str(next(Path(folder).glob("*.png"))))
            pixels = list(image.pixels)
            bpy.data.images.remove(image)
        return pixels[(len(pixels) // 8) * 4 + 3]

    def _setup_render(self) -> None:
        camera = bpy.data.objects.new("Cam", bpy.data.cameras.new("Cam"))
        camera.location.z = 10.0
        self.scene.collection.objects.link(camera)
        self.scene.camera = camera
        render = self.scene.render
        render.engine = "CYCLES"
        self.scene.cycles.samples = 1
        self.scene.cycles.device = "CPU"
        render.resolution_x = render.resolution_y = 9
        render.film_transparent = True
        render.image_settings.file_format = "PNG"
        render.image_settings.color_mode = "RGBA"

    # ------------------------------------------------------------ easy ease

    def _ramp(self):
        """X goes 0, 10, 20 at the frames 1, 31, 61: constant speed."""
        for frame, x in ((1, 0.0), (31, 10.0), (61, 20.0)):
            self.obj.location.x = x
            km.insert_property_keyframe(self.obj, "Position", frame)
        curve = km.find_fcurve(self.obj, "location", 0)
        return curve, lambda frame: curve.evaluate(frame + 0.1) - curve.evaluate(frame - 0.1)

    def test_locked_curves_are_left_alone(self) -> None:
        """The lock next to a channel in Blender's own editors protects its keyframes here too."""
        curve, _slope = self._ramp()
        curves = [km.find_fcurve(self.obj, "location", axis) for axis in range(3)]
        timeline = Timeline(height=900)
        timeline.state.selected_layers = {self.obj.name}
        timeline.state.expanded_layers.add(self.obj.name)
        timeline.state.open_groups[self.obj.name] = {"Transform"}
        timeline.move(900.0, 60.0)
        y = timeline.row(self.obj.name, "Position")
        looks = lambda: [[(key.co.x, key.co.y, key.interpolation) for key in curve.keyframe_points] for curve in curves]
        before = looks()

        def drag() -> None:
            x = timeline.x(31)
            timeline.event("LEFTMOUSE", "PRESS", x, y)
            timeline.move(x + 50.0, y)
            timeline.event("LEFTMOUSE", "RELEASE", x + 50.0, y)

        def copy_and_paste() -> None:
            timeline.key("C", 900.0, 60.0, ctrl=True)
            timeline.key("V", 900.0, 60.0, ctrl=True)

        def click(part_x: float) -> None:
            timeline.event("LEFTMOUSE", "PRESS", part_x, y)
            timeline.event("LEFTMOUSE", "RELEASE", part_x, y)

        def type_value(text: str) -> None:
            timeline.operator._open_number(self.scene, (self.obj.name, "Position", 0))
            timeline.state.edit_text = text
            timeline.operator._commit_value_edit(timeline.context)

        actions = {
            "drag": drag, "paste": copy_and_paste, "ease": lambda: timeline.key("F9", 900.0, 60.0),
            "nudge": lambda: timeline.key("RIGHT_ARROW", 900.0, 60.0, alt=True), "delete": lambda: timeline.key("DEL", 900.0, 60.0),
            "add": lambda: click(timeline.layout.navigator_x), "stopwatch": lambda: click(timeline.layout.col2_x + 23.0),
            "shortcut": lambda: timeline.key("P", 900.0, 60.0, alt=True, shift=True),
            "typed value": lambda: type_value("5"),
        }
        for curve in curves:
            curve.lock = True
        for name, action in actions.items():
            with self.subTest(name):
                timeline.state.selected_keyframes = {(self.obj.name, "Position", 31)}
                self.scene.frame_set(45)
                timeline.messages.clear()
                action()
                self.assertEqual(looks(), before)
                self.assertLessEqual(set(timeline.undo_steps), {"AE Timeline: Select", "AE Timeline: Edit Value"})
                self.assertIn("locked", "".join(timeline.messages))
        timeline.undo_steps.clear()
        timeline.settings.show_graph_editor = True
        timeline.state.selected_keyframes = {(self.obj.name, "Position", 31)}
        graph = timeline.operator._graph_context(timeline.context, timeline.layout, timeline.settings)
        x, y_key = graph.to_x(31), graph.to_y(graph.channels[0].keys[1].value)
        timeline.messages.clear()
        timeline.event("LEFTMOUSE", "PRESS", x, y_key)
        timeline.move(x + 50.0, y_key + 20.0)
        timeline.event("LEFTMOUSE", "RELEASE", x + 50.0, y_key + 20.0)
        self.assertEqual((looks(), timeline.drag), (before, None))
        self.assertLessEqual(set(timeline.undo_steps), {"AE Timeline: Select"})
        self.assertIn("locked", "".join(timeline.messages))
        timeline.settings.show_graph_editor = False
        curves[1].lock = curves[2].lock = False  # those of the other axes can be moved
        timeline.state.selected_keyframes = {(self.obj.name, "Position", 31)}
        drag()
        self.assertEqual([[key.co.x for key in curve.keyframe_points] for curve in curves], [[1, 31, 61], [1, 41, 61], [1, 41, 61]])

    def test_new_keys_are_linear_but_fit_in_between_eased_ones(self) -> None:
        from addon_ae_timeline.core.easing import set_interpolation

        curve, _speed = self._ramp()
        self.assertEqual([k.interpolation for k in curve.keyframe_points], ["LINEAR"] * 3)
        self.assertAlmostEqual(curve.evaluate(16), 5.0, places=4)
        set_interpolation(self.obj, "Position", {1, 31, 61}, "EASE")
        km.insert_property_keyframe(self.obj, "Position", 40)
        self.assertEqual([k.interpolation for k in curve.keyframe_points], ["BEZIER"] * 4)
        km.insert_property_keyframe(self.obj, "Position", 31)  # keying again keeps the ease
        self.assertEqual(curve.keyframe_points[1].interpolation, "BEZIER")

    def test_only_the_eased_key_looks_eased(self) -> None:
        from addon_ae_timeline.core.easing import set_interpolation

        self._ramp()
        look = lambda: [key.interpolation for key in km.get_property_keyframes(self.obj, "Position")]
        for frame, expected in ((31, ["LINEAR", "BEZIER", "LINEAR"]), (61, ["LINEAR", "BEZIER", "BEZIER"])):
            set_interpolation(self.obj, "Position", {frame}, "EASE")
            self.assertEqual(look(), expected)

    def test_a_last_key_eased_by_its_velocity_looks_eased(self) -> None:
        from addon_ae_timeline.core.speed_graph import KeyVelocity, set_key_velocities

        self._ramp()
        set_key_velocities(self.scene, self.obj.name, "Position", {61: {"L": KeyVelocity((0.0,), 0.5)}}, 24.0)
        look = [key.interpolation for key in km.get_property_keyframes(self.obj, "Position")]
        self.assertEqual(look, ["LINEAR", "LINEAR", "BEZIER"])

    def test_easy_ease_stops_at_the_key_and_keeps_the_rest(self) -> None:
        from addon_ae_timeline.core.easing import set_interpolation

        for mode, before, after in (("EASE", True, True), ("EASE_IN", True, False), ("EASE_OUT", False, True)):
            with self.subTest(mode):
                self.obj.animation_data_clear()
                curve, _speed = self._ramp()
                full = 10.0 / 30.0
                self.assertEqual(set_interpolation(self.obj, "Position", {31}, mode), 1)
                rate = lambda a, b: (curve.evaluate(b) - curve.evaluate(a)) / (b - a)
                for eased, near, far in ((before, (30.8, 31.0), (1.0, 1.2)), (after, (31.0, 31.2), (60.8, 61.0))):
                    self.assertAlmostEqual(curve.evaluate(31), 10.0, places=4)
                    if eased:
                        self.assertLess(abs(rate(*near)), full * 0.1)
                    else:
                        self.assertAlmostEqual(rate(*near), full, delta=full * 0.02)
                        self.assertAlmostEqual(rate(*far), full, delta=full * 0.02)

    def test_linear_and_hold(self) -> None:
        from addon_ae_timeline.core.easing import set_interpolation

        curve, _speed = self._ramp()
        set_interpolation(self.obj, "Position", {1, 31, 61}, "EASE")
        self.assertLess(curve.evaluate(4), 0.5)
        set_interpolation(self.obj, "Position", {1, 31, 61}, "LINEAR")
        for frame in (4, 16, 45):
            self.assertAlmostEqual(curve.evaluate(frame), (frame - 1) / 3.0, places=3)
        set_interpolation(self.obj, "Position", {31}, "HOLD")
        self.assertAlmostEqual(curve.evaluate(60), 10.0, places=4)
        set_interpolation(self.obj, "Position", {61}, "EASE")  # the hold before it stays
        self.assertAlmostEqual(curve.evaluate(60), 10.0, places=4)

    # ------------------------------------------------------------ speed graph

    def _speed(self, prop="Position", ppf=8.0):
        from addon_ae_timeline.core.speed_graph import collect_speed_channels

        return collect_speed_channels(self.scene, [(self.obj.name, prop)], set(), 24.0, 0.0, 200.0, ppf)

    def _random_curve(self, rng, reach: float):
        self.obj.animation_data_clear()
        for frame in (1, 20, 50, 64):
            self.obj.scale.x = rng.uniform(-3.0, 3.0)
            km.insert_property_keyframe(self.obj, "Scale", frame)
        curve = km.find_fcurve(self.obj, "scale", 0)
        for kp in curve.keyframe_points:
            kp.interpolation = "BEZIER"
            kp.handle_left_type = kp.handle_right_type = "FREE"
            kp.handle_left = (kp.co.x - rng.uniform(1.0, reach), rng.uniform(-3.0, 3.0))
            kp.handle_right = (kp.co.x + rng.uniform(1.0, reach), rng.uniform(-3.0, 3.0))
        curve.update()
        return curve

    def test_speed_uses_the_curve_blender_draws(self) -> None:
        import random

        from addon_ae_timeline.core.speed_graph import _Curve

        rng = random.Random(3)
        for _ in range(30):
            curve = self._random_curve(rng, 40.0)  # many handles reach past the next key and get cut
            for index in range(3):
                points = _Curve(curve).segment(index)
                for step in range(1, 20):
                    t, u = step / 20.0, 1.0 - step / 20.0
                    x, y = (
                        u * u * u * a + 3.0 * u * u * t * b + 3.0 * u * t * t * c + t * t * t * d
                        for a, b, c, d in zip(*points)
                    )
                    self.assertAlmostEqual(curve.evaluate(x), y, delta=0.02)

    def test_speed_is_the_slope_of_the_value_curve(self) -> None:
        import random

        rng = random.Random(3)
        for _ in range(12):
            curve = self._random_curve(rng, 6.0)
            curve.keyframe_points[rng.randint(0, 2)].interpolation = rng.choice(("LINEAR", "CONSTANT", "BEZIER"))
            channel = self._speed("Scale")[0]
            for frame, value in channel.samples:
                if min(abs(frame - f) for f in (1, 20, 50, 64)) < 1.0:
                    continue
                expected = (curve.evaluate(frame + 0.05) - curve.evaluate(frame - 0.05)) / 0.1 * 100.0 * 24.0
                self.assertAlmostEqual(value, expected, delta=max(8.0, abs(expected) * 0.02))

    def test_position_has_one_curve_with_the_speed_along_the_path(self) -> None:
        for frame, place in ((1, (0.0, 0.0, 0.0)), (25, (3.0, 4.0, 0.0)), (49, (3.0, 4.0, 6.0))):
            self.obj.location = place
            km.insert_property_keyframe(self.obj, "Position", frame)
        (channel,) = self._speed()
        self.assertEqual([(k.frame, round(k.value, 3)) for k in channel.keys], [(1, 5.0), (25, 5.0), (25, 6.0), (49, 6.0)])

    def test_changing_speed_and_influence(self) -> None:
        from addon_ae_timeline.core.easing import set_interpolation
        from addon_ae_timeline.core.speed_graph import path_curves, path_direction, set_key_speeds

        for frame, place in ((1, (0.0, 0.0, 0.0)), (25, (3.0, 4.0, 0.0)), (49, (6.0, 8.0, 0.0))):
            self.obj.location = place
            km.insert_property_keyframe(self.obj, "Position", frame)
        set_interpolation(self.obj, "Position", {1, 25, 49}, "EASE")
        (channel,) = self._speed()
        self.assertEqual([round(k.value, 3) for k in channel.keys], [0.0, 0.0, 0.0])
        self.assertAlmostEqual(channel.keys[1].hr[0], 25 + 8.0, places=3)  # influence 33.33%
        direction = path_direction(channel, path_curves(self.scene, channel), 25, "R")
        self.assertAlmostEqual(direction[0], 0.6, places=4)
        self.assertEqual(set_key_speeds(self.scene, [(channel, 25, "R", 10.0, 0.75, direction)], 24.0), {25})
        (channel,) = self._speed()
        self.assertEqual([(k.frame, round(k.value, 2)) for k in channel.keys], [(1, 0.0), (25, 0.0), (25, 10.0), (49, 0.0)])
        self.assertAlmostEqual(channel.keys[2].hr[0], 25 + 18.0, places=2)
        self.scene.frame_set(25)
        self.assertAlmostEqual(self.obj.location.x, 3.0, places=4)  # the keys themselves stay
        self.scene.frame_set(37)
        self.assertAlmostEqual(self.obj.location.x / self.obj.location.y, 0.75, places=3)  # and the path too

    def test_typed_velocity_is_what_the_key_gets(self) -> None:
        from addon_ae_timeline.core.speed_graph import KeyVelocity, key_velocities, set_key_velocities

        for prop, count in (("Position", 1), ("Scale", 3), ("Z Rotation", 1), ("Opacity", 1)):
            with self.subTest(prop):
                for frame, a in ((1, 0.1), (25, 0.5), (61, 0.9)):
                    self.obj.location = self.obj.scale = (a, a * 2.0, a * a)
                    self.obj.rotation_euler.z = self.obj.color[3] = a
                    km.insert_property_keyframe(self.obj, prop, frame)
                name = self.obj.name
                before = key_velocities(self.scene, name, prop, (1, 25, 61, 70), 24.0)
                self.assertEqual({frame: "".join(sides) for frame, sides in before.items()}, {1: "R", 25: "LR", 61: "L", 70: ""})
                self.assertEqual(set_key_velocities(self.scene, name, prop, before, 24.0), 0)
                self.assertEqual([k.interpolation for k in km.get_property_keyframes(self.obj, prop)], ["LINEAR"] * 3)
                wanted = {"L": KeyVelocity((12.5, 7.0, 3.0)[:count], 0.5), "R": KeyVelocity((40.0, 2.0, 0.0)[:count], 0.8)}
                self.assertEqual(set_key_velocities(self.scene, name, prop, {25: wanted}, 24.0), 1)
                got = key_velocities(self.scene, name, prop, (25,), 24.0)[25]
                for side in "LR":
                    self.assertAlmostEqual(got[side].influence, wanted[side].influence, places=3)
                    for new, old in zip(got[side].speeds, wanted[side].speeds):
                        self.assertAlmostEqual(new, old, delta=0.02)

    def test_a_key_that_is_selected_already_can_be_dragged_in_the_graph(self) -> None:
        """Its handles are shorter than the reach of the pointer when the keys are close to each other."""
        for frame in range(1, 20, 2):
            self.obj.location.x = frame % 4
            km.insert_property_keyframe(self.obj, "X Position", frame)
        curve = km.find_fcurve(self.obj, "location", 0)
        for key in curve.keyframe_points:
            key.interpolation = "BEZIER"
        curve.update()
        timeline = Timeline(height=900)
        timeline.settings.show_graph_editor = True
        timeline.state.selected_props = {(self.obj.name, "X Position")}
        handles = [tuple(key.handle_right) for key in curve.keyframe_points]
        for frame in (11, 12):  # the second time it is selected
            graph = timeline.operator._graph_context(timeline.context, timeline.layout, timeline.settings)
            key = next(key for key in graph.channels[0].keys if key.frame == frame)
            x, y = graph.to_x(frame), graph.to_y(key.value)
            timeline.event("LEFTMOUSE", "PRESS", x, y)
            self.assertEqual(timeline.state.graph_drag, "MOVE")
            timeline.move(x + 5.0, y)
            timeline.event("LEFTMOUSE", "RELEASE", x + 5.0, y)
            self.assertEqual(timeline.state.selected_keyframes, {(self.obj.name, "X Position", frame + 1)})
        self.assertEqual([tuple(key.handle_right) for key in curve.keyframe_points][:4], handles[:4])

    # ------------------------------------------------------------ whole layers

    def _order(self) -> list[str]:
        from addon_ae_timeline.core.layer_model import sort_by_stack_order

        return [obj.name for obj in sort_by_stack_order(self.scene.objects)]

    def test_added_objects_go_on_top_and_in_sight(self) -> None:
        from addon_ae_timeline.core.state import get_runtime_state
        from addon_ae_timeline.ui.editor import place_new_layers, remember_layers

        state = get_runtime_state()
        remember_layers()
        self.scene.ae_timeline.scroll_y = 90.0
        self.assertEqual(place_new_layers(self.scene), [])
        self.assertEqual(self.scene.ae_timeline.scroll_y, 90.0)
        state.search_text = "cube"
        bpy.ops.mesh.primitive_cone_add()
        self.assertEqual(place_new_layers(self.scene), ["Cone"])
        self.assertEqual((self._order()[0], self.scene.ae_timeline.scroll_y, state.search_text), ("Cone", 0.0, ""))
        bpy.data.objects["Cone"].name = "Renamed"  # a new name is not a new layer
        self.assertEqual(place_new_layers(self.scene), [])

    def _layer_collection(self, name: str, inside=None):
        """The switches of a new collection in the view layer."""
        collection = bpy.data.collections.new(name)
        self.addCleanup(lambda: bpy.data.collections.remove(collection))
        (inside.collection if inside is not None else self.scene.collection).children.link(collection)
        parent = inside if inside is not None else bpy.context.view_layer.layer_collection
        return parent.children[collection.name]

    def _add_empty(self, name: str, *layer_collections):
        obj = bpy.data.objects.new(name, None)
        for place in layer_collections or (bpy.context.view_layer.layer_collection,):
            place.collection.objects.link(obj)
        return obj

    def test_what_is_switched_off_agrees_with_blender(self) -> None:
        import random

        from addon_ae_timeline.core.layer_model import switched_off

        rng, view_layer = random.Random(35), bpy.context.view_layer
        places = [view_layer.layer_collection.collection]
        for number in range(12):
            places.append(bpy.data.collections.new(f"Place {number}"))
            rng.choice(places[:-1]).children.link(places[-1])
        self.addCleanup(lambda: [bpy.data.collections.remove(place) for place in places[1:]])
        objects = [self._add_empty(f"Thing {number}") for number in range(30)]
        for obj in objects:
            self.scene.collection.objects.unlink(obj)
            for place in rng.sample(places[1:], rng.choice((1, 1, 1, 2, 3))):
                place.objects.link(obj)

        def switches(layer_collection):
            for child in layer_collection.children:
                if child.collection in places:
                    yield child
                    yield from switches(child)

        found = set()
        for number in range(300):
            in_renders = number % 3 == 0  # Blender only tells what the viewport shows: else renders must not count
            for child in switches(view_layer.layer_collection):
                child.exclude = rng.random() < 0.2
                child.collection.hide_viewport = not in_renders and rng.random() < 0.3
                child.collection.hide_render = not in_renders or rng.random() < 0.3
            view_layer.update()
            gone = switched_off(view_layer)
            self.assertEqual({obj.name for obj in gone}, {obj.name for obj in objects if not obj.visible_get()})
            found.add(len(gone))
        self.assertGreater(len(found), 8)

    def test_objects_of_switched_off_collections_are_no_layers(self) -> None:
        """A character rig can bring hundreds of helpers in such a collection."""
        from addon_ae_timeline.core.layer_model import collect_scene_layers, timeline_range
        from addon_ae_timeline.ui.renderer import open_menu

        rig = self._layer_collection("Rig")
        helpers = self._layer_collection("Helpers", rig)
        control, shape, other = self._add_empty("Control", rig), self._add_empty("Shape", helpers), self._add_empty("Other")
        control.parent = shape
        shape.ae_timeline.frame_in, shape.ae_timeline.frame_out, shape.ae_timeline.initialized = 1, 900, True
        timeline = Timeline()
        cube = self.obj.name

        def listed() -> list[str]:
            return [layer.name for layer in collect_scene_layers(bpy.context)]

        everything = listed()
        self.assertEqual(sorted(everything), sorted([cube, "Control", "Shape", "Other"]))
        self.assertEqual(timeline_range(self.scene), (1, 900))
        everything.remove("Shape")
        for name, value, is_layer in (
            ("hide_viewport", True, True), ("hide_render", True, False), ("hide_viewport", False, True),
            ("hide_render", False, True),
        ):
            setattr(helpers.collection, name, value)
            self.assertEqual("Shape" in listed(), is_layer, name)
        helpers.hide_viewport = True  # the eye: only for now
        self.assertIn("Shape", listed())
        helpers.exclude = True
        self.assertEqual(listed(), everything)
        self.assertEqual(timeline_range(self.scene), (1, 250))

        # Numbers without gaps, also in the list of parents; a parent that is no layer still shows its name
        layers = {layer.name: layer for layer in collect_scene_layers(bpy.context)}
        self.assertEqual([layer.index for layer in layers.values()], [1, 2, 3])
        self.assertEqual((layers["Control"].parent_name, layers["Control"].parent_index), ("Shape", 0))
        timeline.state.menu_layer, timeline.state.menu_kind = "Other", "PARENT"
        entries, _geometry = open_menu(bpy.context, 1600.0, 500.0)
        self.assertEqual([value for _text, value, _on in entries], ["", *everything])
        timeline.state.close_menu()

        # Everything that is for all layers
        place = timeline.x(150), 40.0
        timeline.key("A", *place, ctrl=True)
        self.assertEqual(timeline.state.selected_layers, set(everything))
        other.hide_select = shape.hide_select = True
        timeline.key("L", *place, ctrl=True, shift=True)
        self.assertEqual((other.hide_select, shape.hide_select), (False, True))
        shape.ae_timeline.solo = True
        self.open()
        self.assertFalse(any(obj.hide_viewport for obj in (self.obj, control, other)))
        shape.ae_timeline.solo = False

        # Selected before it was switched off
        helpers.exclude = False
        timeline.state.selected_layers, timeline.state.selected_props = {"Shape", "Other"}, {("Shape", "Position")}
        shape.hide_select = False
        helpers.exclude = True
        timeline.key("F4", *place)  # any key
        self.assertEqual((timeline.state.selected_layers, timeline.state.selected_props), ({"Other"}, set()))
        timeline.key("DEL", *place)
        self.assertIn("Shape", bpy.data.objects)
        self.assertNotIn("Other", bpy.data.objects)

    def test_layers_move_past_objects_that_are_not_listed(self) -> None:
        from addon_ae_timeline.core.layer_model import collect_scene_layers

        helpers = self._layer_collection("Helpers")
        names = ["Upper", "Helper 1", "Helper 2", "Lower", "Helper 3"]
        for place, name in enumerate(names, start=1):
            obj = self._add_empty(name, *((helpers,) if name.startswith("Helper") else ()))
            obj.ae_timeline.stack_order = place
        self.obj.ae_timeline.stack_order = len(names) + 1
        self.obj.select_set(False)
        helpers.exclude = True
        timeline = Timeline()
        timeline.state.selected_layers = {"Lower"}
        place = timeline.x(150), 40.0

        def listed() -> list[str]:
            return [layer.name for layer in collect_scene_layers(bpy.context)]

        timeline.key("RIGHT_BRACKET", *place, ctrl=True)
        self.assertEqual(listed(), ["Lower", "Upper", self.obj.name])  # one step, not one for every hidden helper
        self.assertEqual(self._order(), ["Lower", "Helper 3", "Upper", "Helper 1", "Helper 2", self.obj.name])
        timeline.key("LEFT_BRACKET", *place, ctrl=True)
        self.assertEqual(self._order(), [*names, self.obj.name])
        helpers.exclude = False  # they come back at their place
        self.assertEqual(listed(), [*names, self.obj.name])

    def test_helpers_that_are_added_do_not_scroll_the_list(self) -> None:
        from addon_ae_timeline.core.state import get_runtime_state
        from addon_ae_timeline.ui.editor import place_new_layers, remember_layers

        helpers = self._layer_collection("Helpers")
        helpers.exclude = True
        state = get_runtime_state()
        remember_layers()
        self.scene.ae_timeline.scroll_y, state.search_text = 90.0, "cube"
        self._add_empty("Helper", helpers)
        self.assertEqual(place_new_layers(self.scene), [])
        self.assertEqual((self.scene.ae_timeline.scroll_y, state.search_text), (90.0, "cube"))
        self._add_empty("Second helper", helpers)
        self._add_empty("Real layer")
        self.assertEqual(place_new_layers(self.scene), ["Real layer"])
        self.assertEqual((self.scene.ae_timeline.scroll_y, state.search_text), (0.0, ""))
        self.assertEqual(place_new_layers(self.scene), [])

    def test_split_and_duplicate(self) -> None:
        from addon_ae_timeline.core.layer_actions import duplicate_layers, split_layers

        for frame in (10, 40):
            km.insert_property_keyframe(self.obj, "Position", frame)
        self.open()
        name = self.obj.name
        self.assertEqual(split_layers(self.scene, [self.obj], 1), [])  # nothing would be left of the first part
        (part,) = split_layers(self.scene, [self.obj], 25)
        ranges = [(o.ae_timeline.frame_in, o.ae_timeline.frame_out) for o in (self.obj, part)]
        self.assertEqual(ranges, [(1, 24), (25, 250)])
        self.assertEqual(self._order(), [part.name, name])
        self.assertIs(part.data, self.obj.data)
        for frame in (24, 25):  # exactly one of them shows, at the same place
            self.scene.frame_set(frame)
            self.assertEqual([self.obj.hide_viewport, part.hide_viewport], [frame == 25, frame == 24])
            self.assertAlmostEqual(self.obj.location.x, part.location.x)
        km.delete_property_keyframes(part, "Position", {40})
        self.assertEqual([k.frame for k in km.get_property_keyframes(self.obj, "Position")], [10, 40])

        child = bpy.data.objects.new("Child", None)
        self.scene.collection.objects.link(child)
        child.parent = self.obj
        copy, child_copy = duplicate_layers(self.scene, [self.obj, child])
        self.assertIsNot(copy.data, self.obj.data)
        self.assertEqual((child_copy.parent, child.parent), (copy, self.obj))
        self.close()

    def test_deleting_a_parent_leaves_its_children_in_place(self) -> None:
        from addon_ae_timeline.core.layer_actions import delete_layers

        self.obj.location = (3.0, 1.0, 0.0)
        child = bpy.data.objects.new("Child", None)
        self.scene.collection.objects.link(child)
        child.parent = self.obj
        bpy.context.view_layer.update()
        delete_layers(self.scene, [self.obj])
        bpy.context.view_layer.update()
        self.assertEqual([obj.name for obj in self.scene.objects], ["Child"])
        self.assertAlmostEqual(child.matrix_world.translation.x, 3.0, places=5)

    # ------------------------------------------------------------ columns

    def test_every_column_has_a_setting(self) -> None:
        from addon_ae_timeline.core.columns import DEFAULT_COLUMNS, HIDEABLE, visible_columns

        settings = self.scene.ae_timeline
        self.assertEqual(visible_columns(settings), DEFAULT_COLUMNS)
        for column in HIDEABLE:
            self.assertEqual(settings.bl_rna.properties[column.setting].name, column.title)
            bpy.ops.ae_timeline.hide_column(column=column.key)
        self.assertEqual(visible_columns(settings), frozenset())
        bpy.ops.ae_timeline.reset_columns()
        self.assertEqual(visible_columns(settings), DEFAULT_COLUMNS)

    def test_timing_columns_change_the_layer(self) -> None:
        from addon_ae_timeline.core.columns import set_timing_value

        km.insert_property_keyframe(self.obj, "Position", 5)
        self.open()
        ae = self.obj.ae_timeline
        keys = lambda: [round(k.co.x) for k in km.find_fcurve(self.obj, "location", 0).keyframe_points]
        self.assertTrue(set_timing_value(self.scene, self.obj, "IN", 11))
        self.assertEqual((ae.frame_in, ae.frame_out, keys()), (11, 260, [15]))
        self.assertTrue(set_timing_value(self.scene, self.obj, "OUT", 250))
        self.assertEqual((ae.frame_in, ae.frame_out, keys()), (1, 250, [5]))
        self.assertTrue(set_timing_value(self.scene, self.obj, "DURATION", 20))
        self.assertEqual((ae.frame_in, ae.frame_out, keys()), (1, 20, [5]))
        self.assertTrue(set_timing_value(self.scene, self.obj, "DURATION", -3))  # never shorter than a frame
        self.assertEqual((ae.frame_in, ae.frame_out), (1, 1))
        self.assertFalse(set_timing_value(self.scene, self.obj, "IN", 1))
        self.scene.frame_set(10)
        self.assertTrue(self.obj.hide_viewport)  # past its new end
        self.close()

    # ------------------------------------------------------------ opacity

    def _render_pixel(self) -> list[float]:
        with tempfile.TemporaryDirectory() as folder:
            self.scene.render.filepath = str(Path(folder) / "still.png")
            bpy.ops.render.render(write_still=True)
            image = bpy.data.images.load(self.scene.render.filepath)
            pixels = list(image.pixels)
            bpy.data.images.remove(image)
        middle = (len(pixels) // 8) * 4
        return pixels[middle:middle + 4]

    def test_opacity_fades_the_render_and_each_object_on_its_own(self) -> None:
        self._setup_render()
        for engine, samples in (("CYCLES", "cycles.samples"), ("BLENDER_EEVEE", "eevee.taa_render_samples")):
            with self.subTest(engine):
                self.scene.render.engine = engine
                group, name = samples.split(".")
                setattr(getattr(self.scene, group), name, 256)
                self.obj.location.x = 0.0
                vl.set_property_value(self.obj, "Opacity", 0, 100.0)
                self.assertAlmostEqual(self._render_pixel()[3], 1.0, delta=0.01)
                vl.set_property_value(self.obj, "Opacity", 0, 0.0)
                self.assertAlmostEqual(self._render_pixel()[3], 0.0, delta=0.01)
                # Another object with the same mesh and material stays opaque
                twin = bpy.data.objects.new("Twin", self.obj.data)
                self.scene.collection.objects.link(twin)
                self.obj.location.x = 50.0
                self.assertAlmostEqual(self._render_pixel()[3], 1.0, delta=0.01)
                bpy.data.objects.remove(twin)

    def test_half_opacity_is_half_transparent_and_follows_keyframes(self) -> None:
        self._setup_render()
        self.scene.cycles.samples = 1024
        bpy.data.meshes.remove(self.obj.data)
        bpy.ops.mesh.primitive_plane_add(size=4.0)
        self.obj = bpy.context.object
        for frame, value in ((1, 100.0), (11, 0.0)):
            vl.set_property_value(self.obj, "Opacity", 0, value)
            km.insert_property_keyframe(self.obj, "Opacity", frame)
        self.scene.frame_set(6)
        self.assertAlmostEqual(self._render_pixel()[3], 0.5, delta=0.06)

    def test_full_opacity_keeps_the_look(self) -> None:
        self._setup_render()
        self.scene.cycles.samples = 64
        before = self._render_pixel()  # no material at all
        vl.set_property_value(self.obj, "Opacity", 0, 100.0)
        for old, new in zip(before, self._render_pixel()):
            self.assertAlmostEqual(old, new, delta=0.02)

    def test_opacity_group_is_added_once_and_to_later_materials(self) -> None:
        from addon_ae_timeline.core.opacity import GROUP_NAME, refresh_opacity

        def groups(material) -> int:
            return sum(1 for node in material.node_tree.nodes if node.type == "GROUP")

        for value in (50.0, 40.0):
            vl.set_property_value(self.obj, "Opacity", 0, value)
        self.assertEqual(groups(self.obj.material_slots[0].material), 1)
        later = bpy.data.materials.new("Later")
        self.obj.material_slots[0].material = later
        other = bpy.data.materials.new("Untouched")
        bpy.ops.mesh.primitive_cube_add()
        bpy.context.object.data.materials.append(other)
        refresh_opacity(self.scene)
        self.assertEqual((groups(later), groups(other)), (1, 0))
        self.assertEqual(sum(1 for group in bpy.data.node_groups if group.name.startswith(GROUP_NAME)), 1)

    def test_rows_that_do_nothing_are_left_out(self) -> None:
        bpy.ops.object.light_add()
        rows = self._layer(self.obj).rows_in(gr.TRANSFORM)
        self.assertIn("Opacity", rows)
        self.assertIn("Anchor Point", rows)
        self.assertEqual(
            self._layer(bpy.context.object).rows_in(gr.TRANSFORM), ("Position", "Scale", "X Rotation", "Y Rotation", "Z Rotation")
        )

    def test_new_materials_follow_the_opacity_but_not_right_after_undo(self) -> None:
        from addon_ae_timeline.core.opacity import refresh_opacity, unconnected
        from addon_ae_timeline.core.values import change_property

        change_property(bpy.context, self.obj, "Opacity", {0: 50.0})
        self.assertEqual((unconnected(self.scene), refresh_opacity(self.scene)), (frozenset(), False))
        other = bpy.data.materials.new("Other")
        other.use_nodes = True
        timeline = Timeline()
        self.scene.ae_timeline.is_active = True
        for change in (lambda: self.obj.data.materials.append(other), self.obj.data.materials.clear):
            change()
            late = unconnected(self.scene)
            self.assertEqual(len(late), 1)
            timeline.undo_steps.clear()
            timeline.state.left_unfaded = late  # as after an undo
            timeline.key("Z", timeline.x(50), 100.0, ctrl=True)
            self.assertEqual((unconnected(self.scene), timeline.undo_steps), (late, []))
            timeline.key("F12", timeline.x(50), 100.0)
            self.assertEqual((unconnected(self.scene), timeline.undo_steps), (frozenset(), ["AE Timeline: Opacity of New Materials"]))
        self.assertEqual(len(self.obj.data.materials), 1)

    def test_a_faded_object_from_another_file_is_left_alone(self) -> None:
        from addon_ae_timeline.core.opacity import refresh_opacity, unconnected

        self.obj.data.materials.append(None)
        self.obj.ae_timeline.use_opacity = True
        name = self.obj.name
        self.assertEqual(len(unconnected(self.scene)), 1)
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "faded.blend")
            bpy.data.libraries.write(path, {self.obj})
            bpy.data.objects.remove(self.obj)
            with bpy.data.libraries.load(path, link=True) as (_there, wanted):
                wanted.objects = [name]
            linked, = wanted.objects
            self.scene.collection.objects.link(linked)
            self.assertTrue(linked.ae_timeline.use_opacity)
            count = len(bpy.data.materials)
            self.assertEqual((unconnected(self.scene), refresh_opacity(self.scene)), (frozenset(), False))
            self.assertEqual(len(bpy.data.materials), count)
            bpy.data.libraries.remove(linked.library)

    # ------------------------------------------------------------ speed

    def test_listing_layers_does_not_read_their_keyframes(self) -> None:
        from unittest import mock

        from addon_ae_timeline.core.layer_model import collect_scene_layers

        for frame in (10, 20):
            km.insert_property_keyframe(self.obj, "Position", frame)
        with mock.patch.object(km, "_timing", wraps=km._timing) as read:
            layer = collect_scene_layers(bpy.context)[0]
            self.assertEqual(read.call_count, 0)
            self.assertEqual([key.frame for key in layer.keyframes.get("Position", ())], [10, 20])
            self.assertEqual(layer.keyframes.get("Scale", ()), ())
            self.assertEqual(read.call_count, 3)  # X, Y and Z of the position
        self.assertEqual(layer.values.get("Scale"), vl.get_property_values(self.obj, "Scale"))

    # ------------------------------------------------------------ markers

    def test_markers_move_with_their_layer_and_survive_saving(self) -> None:
        from addon_ae_timeline.core.layer_model import move_layer_bars
        from addon_ae_timeline.core.markers import add_marker

        ae = self.obj.ae_timeline
        self.assertTrue(add_marker(ae, 20))
        self.assertFalse(add_marker(ae, 20))
        add_marker(ae, 50)
        bpy.ops.ae_timeline.edit_marker(layer_name=self.obj.name, index=1, comment="Beat", frame=60)
        ae.label = 3
        move_layer_bars(self.scene, {self.obj.name: (1, 250)}, 5, 5)
        self.assertEqual([(m.frame, m.comment) for m in ae.markers], [(25, ""), (65, "Beat")])

        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "markers.blend")
            bpy.data.libraries.write(path, {self.obj})
            with bpy.data.libraries.load(path) as (_source, target):
                target.objects = [self.obj.name]
            loaded = target.objects[0].ae_timeline
            self.assertEqual([(m.frame, m.comment) for m in loaded.markers], [(25, ""), (65, "Beat")])
            self.assertEqual(loaded.label, 3)

        bpy.ops.ae_timeline.delete_marker(layer_name=self.obj.name, index=0)
        self.assertEqual([m.frame for m in ae.markers], [65])
        bpy.ops.ae_timeline.delete_marker(layer_name=self.obj.name)
        self.assertEqual(len(ae.markers), 0)

    # ------------------------------------------------------------ copy and paste

    def _two_layers(self):
        cube = self.obj
        for frame, x in ((10, 1.0), (20, 5.0), (30, 2.0)):
            cube.location.x = x
            km.insert_property_keyframe(cube, "Position", frame)
        bpy.ops.mesh.primitive_cone_add()
        return cube, bpy.context.object

    def _curve(self, obj, path="location", index=0):
        return [
            (round(k.co.x), round(k.co.y, 3), k.interpolation) for k in km.find_fcurve(obj, path, index).keyframe_points
        ]

    def test_paste_onto_another_layer_keeps_the_easing(self) -> None:
        cube, cone = self._two_layers()
        key = km.find_fcurve(cube, "location", 0).keyframe_points[0]
        key.interpolation = "CONSTANT"
        key.handle_left_type = key.handle_right_type = "FREE"
        key.handle_right = (13.0, 1.5)
        clip = kc.copy_keys(self.scene, {(cube.name, "Position", 10), (cube.name, "Position", 20)}, [cone.name, cube.name])
        pasted, skipped = kc.paste_keys(self.scene, clip, [(cube.name, cone.name)], 50)
        self.assertEqual(pasted, {(cone.name, "Position", 50), (cone.name, "Position", 60)})
        self.assertFalse(skipped)
        self.assertEqual(self._curve(cone), [(50, 1.0, "CONSTANT"), (60, 5.0, "LINEAR")])
        copy = km.find_fcurve(cone, "location", 0).keyframe_points[0]
        self.assertEqual((copy.handle_right_type, tuple(copy.handle_right)), ("FREE", (53.0, 1.5)))
        self.assertEqual(len(self._curve(cube)), 3)

    def test_paste_replaces_keys_on_the_same_frame(self) -> None:
        cube, _cone = self._two_layers()
        clip = kc.copy_keys(self.scene, {(cube.name, "Position", 10), (cube.name, "Position", 20)}, [cube.name])
        kc.paste_keys(self.scene, clip, [(cube.name, cube.name)], 20)
        self.assertEqual([key[:2] for key in self._curve(cube)], [(10, 1.0), (20, 1.0), (30, 5.0)])

    def test_paste_fits_the_target(self) -> None:
        cube, cone = self._two_layers()
        km.insert_property_keyframe(cube, "X Rotation", 10)
        cone.rotation_mode = "QUATERNION"
        cone.ae_timeline.separate_position = True
        clip = kc.copy_keys(self.scene, {(cube.name, "Position", 10), (cube.name, "X Rotation", 10)}, [cube.name])
        pasted, skipped = kc.paste_keys(self.scene, clip, [(cube.name, cone.name)], 5)
        self.assertEqual(pasted, {(cone.name, f"{axis} Position", 5) for axis in "XYZ"})
        self.assertTrue(skipped)
        self.assertIsNone(km.find_fcurve(cone, "rotation_euler", 0))

    def test_copy_ignores_keys_that_are_gone(self) -> None:
        cube, _cone = self._two_layers()
        clip = kc.copy_keys(self.scene, {(cube.name, "Position", 3), (cube.name, "Position", 20)}, [cube.name])
        self.assertEqual(clip.first_frame, 20)
        self.assertIsNone(kc.copy_keys(self.scene, {(cube.name, "Position", 3)}, [cube.name]))

    def test_render_respects_trim_and_eye(self) -> None:
        self._setup_render()
        self.open()
        self.trim(20)
        self.assertGreater(self._render_alpha(10), 0.9)
        self.assertLess(self._render_alpha(50), 0.1)
        self.assertGreater(self._render_alpha(10), 0.9)
        self.close()
        self.assertGreater(self._render_alpha(50), 0.9)

    def test_render_keeps_keyframed_visibility(self) -> None:
        self._setup_render()
        for frame, hidden in ((1, False), (30, True), (60, False)):
            self.obj.hide_render = hidden
            self.obj.keyframe_insert("hide_render", frame=frame)
        self.open()
        for frame, visible in ((10, True), (30, False), (40, False), (60, True), (61, True)):
            with self.subTest(frame=frame):
                self.assertEqual(self._render_alpha(frame) > 0.5, visible)

    def test_untrimmed_layer_renders_outside_the_old_scene_range(self) -> None:
        self._setup_render()
        self.open()
        self.assertGreater(self._render_alpha(400), 0.9)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_bones_in_blender
    import test_groups_in_blender
    import test_layers_in_blender
    import test_other_files_in_blender
    import test_speed_in_blender

    load = unittest.defaultTestLoader.loadTestsFromModule
    tests = unittest.TestSuite(map(load, (
        sys.modules["__main__"], test_groups_in_blender, test_bones_in_blender, test_layers_in_blender, test_speed_in_blender,
        test_other_files_in_blender,
    )))
    if not unittest.TextTestRunner().run(tests).wasSuccessful():
        raise SystemExit(1)
