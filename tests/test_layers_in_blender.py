"""Tests of selecting, arranging, copying and adding layers with clicks and keys. They need a real Blender, see test_in_blender.py."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_in_blender as base

from addon_ae_timeline.core import groups as gr
from addon_ae_timeline.core import keyframe_model as km
from addon_ae_timeline.core.layer_model import apply_stack_order, layer_objects, listed_layers, sort_by_stack_order

bpy = base.bpy
CTRL, SHIFT, ALT = {"ctrl": True}, {"shift": True}, {"alt": True}
CTRL_SHIFT, CTRL_ALT, ALL_THREE = {**CTRL, **SHIFT}, {**CTRL, **ALT}, {**CTRL, **SHIFT, **ALT}


class TestLayers(base.InBlender):
    def setUp(self) -> None:
        for collection in list(bpy.data.collections):
            bpy.data.collections.remove(collection)
        super().setUp()
        self.obj.name = "A"
        self.layers = {"A": self.obj, **{name: self.add(name) for name in "BCD"}}
        apply_stack_order(self.scene, list("ABCD"))
        self.timeline = base.Timeline(height=900)
        self.state = self.timeline.state
        self.place = self.timeline.x(100), 300.0  # somewhere in the tracks, below the layers

    def add(self, name: str, data="MESH", collection=None):
        obj = bpy.data.objects.new(name, bpy.data.meshes.new(name) if data == "MESH" else data)
        (collection or self.scene.collection).objects.link(obj)
        return obj

    def key(self, kind: str, modifiers=None) -> None:
        self.timeline.key(kind, *self.place, **(modifiers or {}))

    def press(self, x: float, y: float, modifiers=None) -> None:
        for value in ("PRESS", "RELEASE"):
            self.timeline.event("LEFTMOUSE", value, x, y, **(modifiers or {}))

    def click(self, name: str, modifiers=None) -> None:
        """On the name of a layer."""
        self.press(self.timeline.layout.col2_x + 60.0, self.timeline.row(name), modifiers)

    def drag_box(self, start: tuple[float, float], end: tuple[float, float], modifiers=None) -> None:
        keys = modifiers or {}
        self.timeline.event("LEFTMOUSE", "PRESS", *start, **keys)
        self.timeline.move((start[0] + end[0]) / 2, (start[1] + end[1]) / 2, **keys)
        self.timeline.move(*end, **keys)
        self.timeline.event("LEFTMOUSE", "RELEASE", *end, **keys)

    def select(self, names: str) -> None:
        self.timeline.operator._select_layers(self.timeline.context, [self.scene.objects[name] for name in names])

    @property
    def selected(self) -> str:
        """The selected layers; Blender has to agree with the timeline."""
        in_blender = {obj.name for obj in bpy.context.view_layer.objects.selected}
        hidden = {obj.name for obj in self.scene.objects if obj.hide_viewport}
        self.assertEqual(self.state.selected_layers - hidden, in_blender)
        return "".join(sorted(self.state.selected_layers))

    @property
    def order(self) -> list[str]:
        return [obj.name for obj in sort_by_stack_order(layer_objects(self.scene))]

    def frames(self, obj, prop: str = "Position") -> list[int]:
        return [key.frame for key in km.get_property_keyframes(obj, prop)]

    def animate(self, obj, *frames: int, prop: str = "Position") -> None:
        for frame in frames:
            obj.location.x = obj.scale.x = frame
            km.insert_property_keyframe(obj, prop, frame)

    def trim(self, name: str, frame_in: int, frame_out: int) -> None:
        from addon_ae_timeline.core.visibility import mark_trimmed_ends

        obj = self.layers[name]
        self.props.ensure_object_ae_range(obj, self.scene)
        obj.ae_timeline.frame_in, obj.ae_timeline.frame_out = frame_in, frame_out
        mark_trimmed_ends(obj.ae_timeline, self.scene)

    def show(self, obj, *props: str) -> None:
        self.state.expanded_layers.add(obj.name)
        self.state.visible_props[obj.name] = props

    def drag_bar(self, name: str, frame: int, by: int) -> None:
        x, y = self.timeline.x(frame), self.timeline.row(name)
        self.timeline.event("LEFTMOUSE", "PRESS", x, y)
        self.timeline.move(x + by * 2.5, y)
        self.timeline.move(x + by * 5.0, y)
        self.timeline.event("LEFTMOUSE", "RELEASE", x + by * 5.0, y)

    # ------------------------------------------------------------ all selected ones, and no others

    def test_switch_of_a_selected_layer(self) -> None:
        self.select("AC")
        self.press(self.timeline.layout.switch_x["EYE"], self.timeline.row("A"))
        self.assertEqual("".join(n for n, obj in self.layers.items() if obj.ae_timeline.enabled), "BD")
        self.press(self.timeline.layout.switch_x["EYE"], self.timeline.row("B"))  # not one of the selected ones
        self.assertEqual("".join(n for n, obj in self.layers.items() if obj.ae_timeline.enabled), "D")

    def test_bar_only_takes_layers_along_that_were_selected_themselves(self) -> None:
        self.scene.frame_set(40)
        for name in "ABCD":
            self.trim(name, 20, 60)
        self.select("")
        self.show(self.obj, "Position")
        self.press(self.timeline.layout.col2_x + 60.0, self.timeline.row("A", "Position"))  # A only has a frame now
        self.assertEqual((self.state.implicit_layers, self.state.selected_layers), ({"A"}, set()))
        self.click("B", CTRL)
        self.click("C", CTRL)
        self.assertEqual((self.state.implicit_layers, self.state.selected_layers), ({"A"}, {"B", "C"}))
        self.assertTrue(self.obj.select_get())
        self.drag_bar("B", 40, 10)
        self.assertEqual([self.range_of(name) for name in "ABCD"], [(20, 60), (30, 70), (30, 70), (20, 60)])
        self.drag_bar("D", 40, 5)  # none of the selected ones: it goes alone
        self.assertEqual([self.range_of(name) for name in "ABCD"], [(20, 60), (30, 70), (30, 70), (25, 65)])

    def range_of(self, name: str) -> tuple[int, int]:
        ae = self.layers[name].ae_timeline
        return ae.frame_in, ae.frame_out

    def test_bar_takes_all_keyframes_of_its_layer_along(self) -> None:
        """Also those of its light, but not of one that another layer uses too."""
        for name in ("Own", "Shared", "Other"):
            data = self.layers["Shared"].data if name == "Other" else bpy.data.lights.new(name, "POINT")
            self.layers[name] = self.add(name, data)
        for name in ("Own", "Shared"):
            self.animate(self.layers[name], 10, 20)
            for frame in (30, 40):
                self.layers[name].data.keyframe_insert("energy", frame=frame)
        self.select(["Own", "Shared"])
        self.drag_bar("Own", 100, 7)
        for name, energy in (("Own", [37, 47]), ("Shared", [30, 40])):
            self.assertEqual(self.frames(self.layers[name]), [17, 27])
            self.assertEqual(self.frames(self.layers[name], "DATA|energy"), energy)

    def test_u_opens_the_selected_layers_or_else_all(self) -> None:
        for name in "ABC":
            self.animate(self.layers[name], 10)
        self.select("AB")
        self.key("U")
        self.assertEqual(self.state.expanded_layers, {"A", "B"})
        self.select("")
        self.key("U")
        self.assertEqual(self.state.expanded_layers, {"A", "B", "C"})  # D has no keyframes

    def test_dragging_selected_layers_to_another_place(self) -> None:
        self.select("AC")
        x, y = self.timeline.layout.col2_x + 60.0, self.timeline.row("A")
        self.timeline.event("LEFTMOUSE", "PRESS", x, y)
        for my in (y - 30.0, self.timeline.row("D") - 9.0):
            self.timeline.move(x, my)
        self.timeline.event("LEFTMOUSE", "RELEASE", x, my)
        self.assertEqual(self.order, list("BDAC"))

    def test_pointer_over_bars_and_the_work_area(self) -> None:
        self.scene.frame_set(40)
        for name in "ABC":
            self.trim(name, 20, 60)
        self.layers["B"].hide_select = True
        self.layers["C"].ae_timeline.markers.add().frame = 60
        strip = self.timeline.layout.work_area
        self.scene.use_preview_range, self.scene.frame_preview_start, self.scene.frame_preview_end = True, 15, 80
        for x, y, shape in (
            (60, self.timeline.row("A"), "MOVE_X"), (40, self.timeline.row("A"), ""), (60, self.timeline.row("B"), ""),
            (60, self.timeline.row("C"), ""), (20, self.timeline.row("C"), "MOVE_X"),
            (80, strip.y + strip.h * 0.5, "MOVE_X"), (50, strip.y + strip.h * 0.5, ""),
        ):
            with self.subTest(frame=x, y=y):
                self.timeline.move(self.timeline.x(x), y)
                self.assertEqual(self.state.cursor_kind, shape)

    def test_trimming_with_the_mouse_hides_the_layer_at_once(self) -> None:
        self.trim("B", 20, 60)
        self.scene.ae_timeline.is_active = True
        self.scene.frame_set(55)
        self.props.sync_scene_layer_visibility(self.scene)
        x, y = self.timeline.x(60), self.timeline.row("B")
        self.timeline.event("LEFTMOUSE", "PRESS", x, y)
        self.assertEqual(self.state.drag_bar_mode, "TRIM_OUT")
        for frame, hidden in ((57, False), (54, True), (55, False), (50, True)):
            self.timeline.move(self.timeline.x(frame), y)
            self.assertEqual(self.layers["B"].hide_viewport, hidden)
        self.timeline.event("LEFTMOUSE", "RELEASE", self.timeline.x(50), y)

    def test_marker_of_a_locked_layer(self) -> None:
        for name in "AB":
            self.props.ensure_object_ae_range(self.layers[name], self.scene)
            self.layers[name].ae_timeline.markers.add().frame = 100
        self.layers["B"].hide_select = True
        menus = []
        self.timeline.operator._open_marker_menu = lambda _context, *marker: menus.append(marker)
        for name, marker in (("A", ("A", 0, 100)), ("B", None)):
            place = self.timeline.x(100), self.timeline.row(name)
            self.timeline.event("LEFTMOUSE", "PRESS", *place)
            self.assertEqual(self.state.drag_marker, marker)
            self.timeline.event("LEFTMOUSE", "RELEASE", *place)
            self.timeline.event("RIGHTMOUSE", "PRESS", *place)
        self.assertEqual(menus, [("A", 0)])

    def test_keyframes_of_layers_that_the_search_leaves_out(self) -> None:
        self.animate(self.obj, 10, 20)
        self.animate(self.layers["B"], 10)
        self.select("AB")
        self.state.selected_keyframes = {("A", "Position", 10), ("A", "Position", 20), ("B", "Position", 10)}
        self.state.search_text = "b"
        self.timeline.operator._drop_unavailable_selection(self.scene)
        self.assertEqual(self.state.selected_keyframes, {("B", "Position", 10)})
        self.assertEqual(self.state.selected_layers, {"A", "B"})

    # ------------------------------------------------------------ selecting

    def test_shift_click_leaves_out_locked_layers(self) -> None:
        self.layers["B"].hide_select = True
        self.click("A")
        self.click("D", SHIFT)
        self.assertEqual(self.selected, "ACD")

    def test_ctrl_click_adds_or_takes_away_one_layer(self) -> None:
        def on_bar(name, modifiers=None):
            self.press(self.timeline.x(120), self.timeline.row(name), modifiers)

        for click in (self.click, on_bar):
            with self.subTest(click.__name__):
                click("A")
                click("C", CTRL)
                self.assertEqual(self.selected, "AC")
                click("D", SHIFT)  # everything from the last one
                self.assertEqual(self.selected, "CD")
                click("A", CTRL)
                click("C", CTRL)
                self.assertEqual(self.selected, "AD")
                self.assertEqual((self.state.layer_drag_anchor, self.state.drag_bar_layer), (None, None))
                click("A", CTRL)
                click("D", CTRL)
                self.assertEqual(self.selected, "")

    def test_a_group_picked_with_ctrl_moves_together(self) -> None:
        self.click("A")
        x, y = self.timeline.x(120), self.timeline.row("C")
        self.timeline.event("LEFTMOUSE", "PRESS", x, y, **CTRL)
        self.timeline.move(x + 50.0, y)
        self.timeline.event("LEFTMOUSE", "RELEASE", x + 50.0, y)
        self.assertEqual([obj.ae_timeline.frame_in for obj in self.layers.values()], [11, 1, 11, 1])
        self.assertEqual(self.selected, "AC")

    def test_taking_away_the_layer_that_is_edited(self) -> None:
        self.click("A")
        bpy.ops.object.mode_set(mode="EDIT")
        self.click("B", CTRL)
        self.assertEqual((self.selected, self.obj.mode), ("AB", "OBJECT"))
        self.click("A")
        bpy.ops.object.mode_set(mode="EDIT")
        self.click("A", CTRL)
        self.assertEqual((self.selected, self.obj.mode), ("", "OBJECT"))

    def test_a_click_without_dragging_selects_only_this_layer(self) -> None:
        for x in (self.timeline.layout.col2_x + 60.0, self.timeline.x(120)):  # on the name, on the bar
            self.select("ABC")
            self.timeline.event("LEFTMOUSE", "PRESS", x, self.timeline.row("B"))
            self.assertEqual(self.selected, "ABC")  # they can be dragged together
            self.timeline.event("LEFTMOUSE", "RELEASE", x, self.timeline.row("B"))
            self.assertEqual(self.selected, "B")

    def test_the_layer_above_or_below(self) -> None:
        self.layers["C"].hide_select = True
        for start, keys, expected in (
            ("B", [("DOWN_ARROW", CTRL)], "D"), ("B", [("UP_ARROW", CTRL)], "A"), ("AB", [("DOWN_ARROW", CTRL)], "D"),
            ("B", [("DOWN_ARROW", CTRL_SHIFT)], "BD"), ("B", [("DOWN_ARROW", CTRL_SHIFT), ("UP_ARROW", CTRL_SHIFT)], "ABD"),
            ("", [("DOWN_ARROW", CTRL)], "A"), ("", [("UP_ARROW", CTRL_SHIFT)], "D"),
        ):
            with self.subTest(start=start, keys=keys):
                self.select(start)
                for kind, modifiers in keys:
                    self.key(kind, modifiers)
                self.assertEqual(self.selected, expected)
        for name, kind in (("A", "UP_ARROW"), ("D", "DOWN_ARROW")):  # there is no other one
            self.select(name)
            self.timeline.undo_steps.clear()
            for modifiers in (CTRL, CTRL_SHIFT):
                self.key(kind, modifiers)
            self.assertEqual((self.selected, self.timeline.undo_steps), (name, []))

    def test_the_list_scrolls_along(self) -> None:
        for number in range(80):
            self.add(f"N{number:02}")
        settings, body = self.timeline.settings, self.timeline.layout.layer_body

        def is_in_sight(name) -> bool:
            y = self.timeline.row(name) + settings.scroll_y
            return body.y + 11.0 - 1e-3 <= y <= body.top - 11.0 + 1e-3

        first = self.order[0]
        self.select(first if len(first) == 1 else "")
        for kind, modifiers, steps in (("DOWN_ARROW", CTRL, 70), ("UP_ARROW", CTRL, 60), ("DOWN_ARROW", CTRL_ALT, 65), ("UP_ARROW", ALL_THREE, 1)):
            for _ in range(steps):
                self.key(kind, modifiers)
            name, = self.state.selected_layers
            self.assertTrue(is_in_sight(name), (kind, name, settings.scroll_y))
        self.assertEqual((self.order[0], settings.scroll_y), (name, 0.0))

    def test_only_what_was_selected_last_counts(self) -> None:
        """A click on a layer, then Delete: it is the layer that goes, not keyframes selected before, maybe out of sight."""
        def in_the_viewport(name):
            for obj in self.scene.objects:
                obj.select_set(obj.name == name)
            self.timeline.move(*self.place)

        def with_a_box(name):
            x, y = self.timeline.layout.number_x, self.timeline.row(name)
            self.drag_box((x + 4.0, y + 8.0), (x + 14.0, y - 8.0))

        for how, name in ((self.click, "B"), (in_the_viewport, "C"), (with_a_box, "D")):
            with self.subTest(how.__name__):
                self.animate(self.obj, 10, 30)
                self.show(self.obj, "Position")
                self.press(self.timeline.x(30), self.timeline.row("A", "Position"))
                self.assertEqual(self.state.selected_keyframes, {("A", "Position", 30)})
                how(name)
                self.assertEqual((self.state.selected_keyframes, self.selected), (set(), name))
                self.key("DEL")
                self.assertEqual((self.frames(self.obj), name in self.scene.objects), ([10, 30], False))

    def test_every_selection_is_an_undo_step(self) -> None:
        """Else undoing the next edit would bring back what was selected before."""
        self.animate(self.obj, 10, 30)
        self.animate(self.obj, 10, 30, prop="Scale")
        self.show(self.obj, "Position", "Scale")
        x, y, steps = self.timeline.x, self.timeline.row("A", "Position"), self.timeline.undo_steps
        select = "AE Timeline: Select"
        name_x = self.timeline.layout.col2_x + 60.0
        for what, clicks, expected in (
            ("a keyframe", lambda: self.press(x(30), y), [select]),
            ("the same one", lambda: self.press(x(30), y), []),
            ("with Shift", lambda: self.press(x(10), y, SHIFT), [select]),
            ("with Shift, taken away", lambda: self.press(x(10), y, SHIFT), [select]),
            ("a box", lambda: self.drag_box((x(5), y + 8.0), (x(40), y - 28.0)), [select]),
            ("a property", lambda: self.press(name_x, y), [select]),
            ("nothing", lambda: self.press(x(100), y), [select]),
            ("a dragged keyframe", lambda: self.drag_box((x(30), y), (x(40), y)), [select, "AE Timeline: Move Keyframes"]),
        ):
            with self.subTest(what):
                steps.clear()
                clicks()
                self.assertEqual(steps, expected)

    def test_adding_a_second_property_to_selected_keyframes(self) -> None:
        self.animate(self.obj, 10, 30)
        self.animate(self.obj, 10, 30, prop="Scale")
        self.show(self.obj, "Position", "Scale")
        position, scale = self.timeline.row("A", "Position"), self.timeline.row("A", "Scale")
        name_x, x = self.timeline.layout.col2_x + 60.0, self.timeline.x

        def chosen() -> set:
            return {key[1:] for key in self.timeline.operator._chosen_keyframes(self.scene)}

        all_scales = {("Scale", 10), ("Scale", 30)}
        for modifiers in (SHIFT, CTRL):  # one keyframe, then the name of another property
            self.press(x(30), position)
            self.press(name_x, scale, modifiers)
            self.assertEqual(chosen(), {("Position", 30)} | all_scales)
            self.press(name_x, scale, modifiers)
            self.assertEqual(chosen(), {("Position", 30)})
        self.press(name_x, scale)  # the other way round
        self.press(x(30), position, SHIFT)
        self.assertEqual(chosen(), {("Position", 30)} | all_scales)
        self.press(x(10), scale, SHIFT)  # one of its own is taken away
        self.assertEqual(chosen(), {("Position", 30), ("Scale", 30)})
        self.press(name_x, scale)
        self.drag_box((x(25), position + 8.0), (x(40), position - 8.0), SHIFT)
        self.assertEqual(chosen(), {("Position", 30)} | all_scales)

    def test_deleting_keyframes_that_were_moved_in_blender(self) -> None:
        self.animate(self.obj, 10, 30)
        self.show(self.obj, "Position")
        self.select("A")
        self.press(self.timeline.x(30), self.timeline.row("A", "Position"))
        km.shift_keyframes(self.obj, 5)
        self.key("DEL")
        self.assertEqual((self.frames(self.obj), self.timeline.messages[-1]), ([15, 35], "These keyframes are gone"))
        self.assertIn("A", self.scene.objects)

    # ------------------------------------------------------------ names

    def test_renaming_a_layer_anywhere_keeps_it_open_and_selected(self) -> None:
        from addon_ae_timeline.ui.editor import after_undo, place_new_layers, remember_layers

        self.show(self.obj, "Position")
        self.select("A")
        self.state.selected_keyframes = {("A", "Position", 5)}
        remember_layers()
        self.obj.name = "Hero"
        self.assertEqual(place_new_layers(self.scene), [])
        self.assertEqual((self.state.selected_layers, self.state.expanded_layers), ({"Hero"}, {"Hero"}))
        self.assertEqual((self.state.visible_props, self.state.selected_keyframes), ({"Hero": ("Position",)}, {("Hero", "Position", 5)}))
        self.obj.name, self.layers["B"].name = "x", "Hero"
        self.obj.name = "B"  # they swapped their names in one go
        place_new_layers(self.scene)
        self.assertEqual((self.state.selected_layers, self.state.expanded_layers), ({"B"}, {"B"}))
        # Undo gives the old names back
        self.state.names_before_undo = {uid: name for names in self.state.known_layers.values() for uid, name in names.items()}
        self.state.known_layers.clear()
        self.layers["B"].name = "y"
        self.obj.name, self.layers["B"].name = "A", "B"
        after_undo()
        self.assertEqual((self.state.selected_layers, self.state.expanded_layers), ({"A"}, {"A"}))
        self.assertEqual(place_new_layers(self.scene), [])

    # ------------------------------------------------------------ switches and places

    def test_eye_and_lock_of_all_selected_layers(self) -> None:
        self.scene.ae_timeline.is_active = True
        self.trim("B", 1, 250)
        self.layers["B"].ae_timeline.enabled = False
        self.select("AB")
        eyes = [obj.ae_timeline for obj in self.layers.values()]
        for expected in ([False, False, True, True], [True, True, True, True]):  # as the first one says
            self.key("V", ALL_THREE)
            self.assertEqual([eye.enabled for eye in eyes], expected)
            self.assertEqual([obj.hide_viewport for obj in self.layers.values()], [not eye for eye in expected])
            self.assertEqual(self.state.selected_layers, {"A", "B"})
        self.key("L", CTRL)
        self.assertEqual([obj.hide_select for obj in self.layers.values()], [True, True, False, False])
        self.key("L", CTRL_SHIFT)
        self.assertFalse(any(obj.hide_select for obj in self.layers.values()))

    def test_arranging_with_the_arrows(self) -> None:
        for selected, kind, modifiers, expected in (
            ("C", "UP_ARROW", CTRL_ALT, "ACBD"), ("C", "DOWN_ARROW", CTRL_ALT, "ABCD"),
            ("BD", "UP_ARROW", ALL_THREE, "BDAC"), ("BD", "DOWN_ARROW", ALL_THREE, "ACBD"),
        ):
            self.select(selected)
            self.key(kind, modifiers)
            self.assertEqual("".join(self.order), expected)
        steps = len(self.timeline.undo_steps)
        self.key("DOWN_ARROW", ALL_THREE)  # they are there already
        self.assertEqual(len(self.timeline.undo_steps), steps)

    def test_to_the_start_and_the_end_of_the_scene(self) -> None:
        self.trim("A", 20, 60)
        self.trim("B", 100, 120)
        self.animate(self.obj, 30, 50)
        self.scene.frame_set(77)
        self.select("ABC")

        def places() -> list:
            return [(self.layers[n].ae_timeline.frame_in, self.layers[n].ae_timeline.frame_out) for n in "ABC"]

        self.key("HOME", ALT)
        self.assertEqual((places(), self.frames(self.obj)), ([(1, 41), (1, 21), (1, 250)], [11, 31]))
        self.key("END", ALT)
        self.assertEqual((places(), self.frames(self.obj)), ([(210, 250), (230, 250), (1, 250)], [220, 240]))
        self.assertEqual((self.scene.frame_current, self.timeline.undo_steps[-2:]), (77, ["AE Timeline: Move Layer"] * 2))
        steps = len(self.timeline.undo_steps)
        self.key("END", ALT)
        self.assertEqual(len(self.timeline.undo_steps), steps)

    def test_going_from_one_end_of_a_layer_to_the_next(self) -> None:
        self.trim("A", 20, 60)
        self.trim("B", 100, 120)
        for obj in (self.layers["C"], self.layers["D"]):
            bpy.data.objects.remove(obj)
        seen = []
        for kind in ["RIGHT_ARROW"] * 5 + ["LEFT_ARROW"] * 2:
            self.key(kind, ALL_THREE)
            seen.append(self.scene.frame_current)
        self.assertEqual(seen, [20, 60, 100, 120, 120, 100, 60])

    def test_work_area_around_the_selected_layers_or_everything(self) -> None:
        self.trim("A", 20, 60)
        self.select("A")
        self.key("B", CTRL_ALT)
        self.assertEqual((self.scene.use_preview_range, self.scene.frame_preview_start, self.scene.frame_preview_end), (True, 20, 60))
        self.select("")
        self.key("B", CTRL_ALT)
        self.assertFalse(self.scene.use_preview_range)

    def test_a_marker_with_its_settings(self) -> None:
        self.select("BC")
        self.scene.frame_set(40)
        self.layers["B"].ae_timeline.markers.add().frame = 10
        for kind, modifiers in (("EIGHT", CTRL), ("NUMPAD_ASTERIX", None)):
            self.key(kind, modifiers)
        self.assertEqual([[m.frame for m in self.layers[n].ae_timeline.markers] for n in "ABC"], [[], [10, 40], [40]])
        self.assertEqual(self.timeline.popups, [])
        for number, (kind, modifiers) in enumerate((("EIGHT", CTRL_ALT), ("NUMPAD_ASTERIX", ALT)), start=1):  # it is there already
            self.key(kind, modifiers)
            self.assertEqual(len(self.timeline.popups), number)
        self.assertEqual(len(self.layers["B"].ae_timeline.markers), 2)

    # ------------------------------------------------------------ opening

    def test_opening_and_closing_with_everything_inside(self) -> None:
        light = self.add("Lamp", bpy.data.lights.new("Lamp", "POINT"))

        def headings_and_rows(obj) -> tuple[int, int]:
            layer = next(layer for layer in listed_layers(self.timeline.context) if layer.obj == obj)
            return len(layer.groups), len(layer.properties) - len(layer.groups)

        self.timeline.operator._select_layers(self.timeline.context, [self.obj, light])
        self.show(self.obj, "Position")
        self.key("ACCENT_GRAVE", CTRL)
        self.assertEqual((headings_and_rows(self.obj), headings_and_rows(light)), ((2, 7), (2, 8)))
        self.key("ACCENT_GRAVE", CTRL)
        self.assertEqual((self.state.expanded_layers, self.state.open_groups, self.state.visible_props), (set(), {}, {}))
        self.state.toggle_layer("A")  # with closed headings: first open all of them
        self.key("ACCENT_GRAVE", CTRL)
        self.assertEqual((headings_and_rows(self.obj), headings_and_rows(light)), ((2, 7), (2, 8)))
        self.key("P")
        self.assertEqual(self.state.visible_props["A"], ("Position",))

    # ------------------------------------------------------------ anchor point

    def test_the_anchor_point_goes_to_the_middle(self) -> None:
        from mathutils import Vector

        mesh = self.obj.data  # a cube of 4 metres
        for vertex in mesh.vertices:
            vertex.co += Vector((5.0, 1.0, -2.0))
        twin = self.add("Twin", mesh)
        twin.location = (9.0, 0.0, 0.0)
        self.obj.scale, self.obj.rotation_euler.z = (2.0, 1.0, 1.0), 0.5
        self.animate(self.obj, 10, 30)
        self.scene.frame_set(20)
        hidden = self.add("Hidden", mesh.copy())
        hidden.hide_viewport = True
        bpy.context.view_layer.update()

        def corners(obj) -> list:
            bpy.context.view_layer.update()
            return [tuple(round(part, 3) for part in obj.matrix_world @ vertex.co) for vertex in obj.data.vertices]

        before = [corners(obj) for obj in (self.obj, twin)]
        self.timeline.operator._select_layers(self.timeline.context, [twin, self.obj, hidden])
        self.key("HOME", CTRL_ALT)
        self.assertEqual([corners(obj) for obj in (self.obj, twin)], before)
        for obj in (self.obj, twin, hidden):
            self.assertEqual([round(part, 3) for part in obj.ae_timeline.anchor_point], [5.0, 1.0, -2.0], obj.name)
            middle = [sum(vertex.co[axis] for vertex in obj.data.vertices) / 8.0 for axis in range(3)]
            self.assertTrue(all(abs(part) < 1e-4 for part in middle), (obj.name, middle))
        self.assertTrue(hidden.hide_viewport)
        self.scene.frame_set(10)
        self.assertEqual(self.frames(self.obj), [10, 30])
        steps = self.timeline.undo_steps.copy()
        self.assertEqual(steps[-1], "AE Timeline: Center Anchor Point")
        self.key("HOME", CTRL_ALT)
        self.assertEqual((self.timeline.undo_steps, self.timeline.messages[-1]), (steps, "The anchor point is in the middle already"))

    def test_the_anchor_point_counts_what_modifiers_add(self) -> None:
        for name in "BC":  # C is hidden: Blender does not calculate its modifiers
            obj = self.layers[name]
            obj.data.from_pydata([(0, 0, 0), (2, 0, 0), (2, 2, 0)], [], [(0, 1, 2)])
            row = obj.modifiers.new("Array", "ARRAY")
            row.count, row.use_relative_offset, row.use_constant_offset, row.constant_offset_displace = 3, False, True, (4, 0, 0)
        self.layers["C"].hide_viewport = True
        self.timeline.operator._select_layers(self.timeline.context, [self.layers["B"], self.layers["C"]])
        self.key("HOME", CTRL_ALT)
        self.assertEqual([tuple(self.layers[name].ae_timeline.anchor_point) for name in "BC"], [(5.0, 1.0, 0.0)] * 2)

    def test_the_anchor_point_of_other_layers(self) -> None:
        text = self.add("Text", bpy.data.curves.new("Text", "FONT"))
        text.data.body = "Anchor"
        bpy.context.view_layer.update()
        self.timeline.operator._select_layers(self.timeline.context, [text])
        self.key("HOME", CTRL_ALT)
        bpy.context.view_layer.update()
        self.assertGreater(text.ae_timeline.anchor_point[0], 0.5)
        self.assertAlmostEqual(sum(corner[0] for corner in text.bound_box), 0.0, places=3)
        self.assertEqual(self.timeline.undo_steps[-1:], ["AE Timeline: Center Anchor Point"])
        for obj in (self.add("Null", None), self.add("Camera", bpy.data.cameras.new("Camera"))):
            self.timeline.operator._select_layers(self.timeline.context, [obj])
            self.key("HOME", CTRL_ALT)
            self.assertEqual(self.timeline.messages[-1], "This layer has no anchor point")

    # ------------------------------------------------------------ new layers

    def test_new_layers(self) -> None:
        from addon_ae_timeline.ui.editor import place_new_layers, remember_layers

        remember_layers()
        self.scene.cursor.location = (1.0, 2.0, 3.0)
        self.click("B")
        bpy.ops.object.mode_set(mode="EDIT")
        for kind, expected in (("Y", "EMPTY"), ("L", "LIGHT"), ("C", "CAMERA"), ("T", "FONT")):
            with self.subTest(expected):
                self.key(kind, ALL_THREE)
                new = bpy.context.view_layer.objects.active
                self.assertEqual((new.type, tuple(new.location)), (expected, (1.0, 2.0, 3.0)))
                self.assertEqual((self.order[0], self.state.selected_layers), (new.name, {new.name}))
                self.assertEqual(new.ae_timeline.stack_order, 1)
        self.assertEqual(self.timeline.undo_steps[-4:], [f"AE Timeline: New {name}" for name in ("Null Object", "Light", "Camera", "Text")])
        self.assertEqual(place_new_layers(self.scene), [])
        self.assertEqual(self.scene.camera.type, "CAMERA")

    def test_a_new_layer_while_a_hidden_rig_is_posed(self) -> None:
        rig = self.add("Rig", bpy.data.armatures.new("Rig"))
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="POSE")
        rig.hide_viewport = True
        self.key("L", ALL_THREE)
        self.assertEqual(bpy.context.view_layer.objects.active.type, "LIGHT")
        rig.hide_viewport = False
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="OBJECT")

    # ------------------------------------------------------------ copying

    def test_a_copied_picture_is_shared(self) -> None:
        """An empty can show one as a reference. Copying it would double the size of the file."""
        from addon_ae_timeline.core.layer_actions import duplicate_layers

        picture = bpy.data.images.new("Reference", 4, 4)
        empty = bpy.data.objects.new("Reference", None)
        empty.empty_display_type = "IMAGE"
        empty.data = picture
        self.scene.collection.objects.link(empty)
        copy, = duplicate_layers(self.scene, [empty])
        self.assertEqual(copy.data, picture)
        bpy.data.images.remove(picture)

    def test_copied_layers_are_pasted_above_the_selected_one(self) -> None:
        self.animate(self.layers["B"], 10, 30)
        self.trim("B", 5, 250)
        self.layers["B"].ae_timeline.label = 3
        self.layers["B"].parent = self.obj
        self.select("BD")
        self.key("C", CTRL)
        self.assertEqual(self.timeline.messages[-1], "Copied 2 layers")
        self.key("V", CTRL)
        self.assertEqual(self.order, ["A", "B.001", "D.001", "B", "C", "D"])
        self.assertEqual((self.state.selected_layers, self.timeline.messages[-1]), ({"B.001", "D.001"}, "Pasted 2 layers"))
        copy = self.scene.objects["B.001"]
        self.assertEqual((copy.parent, copy.ae_timeline.frame_in, copy.ae_timeline.label), (self.obj, 5, 3))
        km.shift_keyframes(copy, 5)
        self.assertEqual((self.frames(copy), self.frames(self.layers["B"])), ([15, 35], [10, 30]))
        self.select("A")
        self.key("V", CTRL)
        self.assertEqual(self.order[:3], ["B.002", "D.002", "A"])
        self.select("")
        bpy.data.objects.remove(self.layers["B"])  # the other one is still there
        self.key("V", CTRL)
        self.assertEqual(self.order[:2], ["D.003", "B.002"])
        bpy.data.objects.remove(self.layers["D"])
        count, steps = len(self.order), len(self.timeline.undo_steps)
        self.key("V", CTRL)
        self.assertEqual((len(self.order), len(self.timeline.undo_steps)), (count, steps))
        self.assertEqual(self.timeline.messages[-1], "The copied layers are gone")

    def test_a_layer_that_was_cut_comes_back_itself(self) -> None:
        room = bpy.data.collections.new("Room")
        self.scene.collection.children.link(room)
        lamp = self.add("Lamp", None, room)
        child, follower = self.layers["C"], self.layers["D"]
        child.parent, child.location = lamp, (0.0, 1.0, 0.0)
        lamp.location = (3.0, 0.0, 0.0)
        target = follower.constraints.new("COPY_ROTATION")
        target.target = lamp
        self.animate(lamp, 10, 30)
        self.scene.frame_set(10)
        self.show(lamp, "Position")
        bpy.context.view_layer.update()
        place = child.matrix_world.translation.copy()
        self.timeline.operator._select_layers(self.timeline.context, [lamp])
        self.key("X", CTRL)
        self.assertNotIn("Lamp", self.scene.objects)
        self.assertEqual((self.timeline.undo_steps[-1], self.timeline.messages[-1]), ("AE Timeline: Cut Layer", "Cut 1 layer"))
        bpy.context.view_layer.update()
        self.assertIsNone(child.parent)
        self.assertLess((child.matrix_world.translation - place).length, 1e-4)
        self.select("B")
        self.key("V", CTRL)
        self.assertEqual(self.order, ["A", "Lamp", "B", "C", "D"])
        self.assertEqual((self.scene.objects["Lamp"], tuple(lamp.users_collection), target.target), (lamp, (room,), lamp))
        self.assertEqual((self.frames(lamp), "Lamp" in self.state.expanded_layers), ([10, 30], True))
        self.key("V", CTRL)  # once more: a copy
        copy = self.scene.objects["Lamp.001"]
        self.assertEqual((tuple(copy.users_collection), self.frames(copy)), ((room,), [10, 30]))
        self.key("X", CTRL)
        bpy.data.collections.remove(room)  # where it was is gone
        self.key("V", CTRL)
        self.assertEqual(tuple(copy.users_collection), (self.scene.collection,))

    def test_cutting_the_camera(self) -> None:
        camera = self.add("Camera", bpy.data.cameras.new("Camera"))
        self.scene.camera = camera
        self.timeline.operator._select_layers(self.timeline.context, [camera])
        self.key("X", CTRL)
        self.assertIsNone(self.scene.camera)
        self.key("V", CTRL)
        self.assertEqual(self.scene.camera, camera)
        self.key("V", CTRL)
        self.assertEqual(self.scene.camera, camera)

    def test_pasted_layers_that_are_not_listed(self) -> None:
        self.select("B")
        self.key("C", CTRL)
        self.state.search_text = "A"
        self.key("V", CTRL)
        self.assertEqual((self.state.search_text, self.state.selected_layers), ("", {"B.001"}))
        self.layers["B"].ae_timeline.shy = self.scene.ae_timeline.hide_shy = True
        self.key("V", CTRL)
        self.assertIn("B.002", self.scene.objects)

    def test_a_cut_layer_does_not_hold_on_to_shared_keyframes(self) -> None:
        light = bpy.data.lights.new("Lamp", "POINT")
        first, second = self.add("First", light), self.add("Second", light)
        self.animate(first, 10, 30, prop="DATA|energy")
        for expected in ([10, 30], [15, 35]):  # shared at first, then the only one left uses them
            self.timeline.operator._select_layers(self.timeline.context, [first])
            for _ in range(5):
                self.key("PAGE_DOWN", ALT)
            self.assertEqual(self.frames(first, "DATA|energy"), expected)
            if expected[0] == 10:
                self.timeline.operator._select_layers(self.timeline.context, [second])
                self.key("X", CTRL)

    def test_copying_layers_into_another_scene(self) -> None:
        self.obj.location = (5.0, 0.0, 0.0)
        child = self.layers["B"]
        child.parent, child.location = self.obj, (0.0, 1.0, 0.0)
        bpy.context.view_layer.update()
        place = child.matrix_world.translation.copy()
        self.select("B")
        self.key("C", CTRL)
        other = bpy.data.scenes.new("Other")
        bpy.context.window.scene = other
        try:
            self.timeline.context.scene, self.timeline.context.view_layer = other, bpy.context.view_layer
            self.key("V", CTRL)
            copy, = other.objects
            bpy.context.view_layer.update()
            self.assertEqual((copy.name, copy.parent, tuple(copy.users_scene)), ("B.001", None, (other,)))
            self.assertLess((copy.matrix_world.translation - place).length, 1e-4)
            self.assertEqual((child.parent, tuple(child.users_scene)), (self.obj, (self.scene,)))
        finally:
            bpy.context.window.scene = self.scene
            bpy.data.scenes.remove(other)

    def test_what_was_copied_last_is_pasted(self) -> None:
        self.animate(self.obj, 10, 30)
        self.show(self.obj, "Position")
        self.select("B")
        self.key("C", CTRL)
        self.press(self.timeline.x(30), self.timeline.row("A", "Position"))
        self.key("C", CTRL)
        self.assertEqual(self.timeline.messages[-1], "Copied 1 keyframe")
        self.press(*self.place)
        for kind in ("C", "X"):  # with nothing selected: what was copied stays
            self.key(kind, CTRL)
        self.scene.frame_set(50)
        self.key("V", CTRL)
        self.assertEqual((self.frames(self.obj), len(self.order)), ([10, 30, 50], 4))
        self.press(self.timeline.layout.col2_x + 60.0, self.timeline.row("A", "Position"))
        self.key("X", CTRL)  # all of the property, not its layer
        self.assertEqual((self.frames(self.obj), "A" in self.scene.objects), ([], True))
        self.key("X", CTRL)
        self.assertEqual((self.timeline.messages[-1], "A" in self.scene.objects), ("The selected properties have no keyframes", True))
        self.key("V", CTRL)
        self.assertEqual(self.frames(self.obj), [50, 70, 90])
        self.select("B")
        self.key("C", CTRL)
        self.key("V", CTRL)
        self.assertEqual((self.frames(self.obj), len(self.order)), ([50, 70, 90], 5))


if __name__ == "__main__":
    unittest.main()
