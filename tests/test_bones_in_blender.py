"""Tests of the bones of a rig: one row for each bone with keyframes. They need a real Blender, see test_in_blender.py."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_in_blender as base

from addon_ae_timeline.core import channels as ch
from addon_ae_timeline.core import easing
from addon_ae_timeline.core import graph_model as gm
from addon_ae_timeline.core import groups as gr
from addon_ae_timeline.core import key_clipboard as kc
from addon_ae_timeline.core import key_drag as kd
from addon_ae_timeline.core import keyframe_model as km
from addon_ae_timeline.core import values as vl
from addon_ae_timeline.core.layer_model import listed_layers, move_layer_bars, moved_selection
from addon_ae_timeline.core.state import get_runtime_state

bpy = base.bpy
BONES = {"Root": None, "Spine": "Root", "Hand.L": "Spine", "Hand.R": "Spine", "Head": "Spine"}


class TestBones(base.InBlender):
    def setUp(self) -> None:
        super().setUp()
        for blocks in (bpy.data.actions, bpy.data.armatures):
            for block in list(blocks):
                blocks.remove(block)
        self.rig = self.add_rig("Rig")

    def add_rig(self, name: str, bones=None):
        """A rig with these bones: {name: its parent}."""
        armature = bpy.data.armatures.new(name)
        rig = bpy.data.objects.new(name, armature)
        self.scene.collection.objects.link(rig)
        self.mode(rig, "EDIT")
        for place, (bone, parent) in enumerate((bones or BONES).items()):
            new = armature.edit_bones.new(bone)
            new.head, new.tail = (place, 0.0, 0.0), (place, 0.0, 1.0)
            new.parent = armature.edit_bones[parent] if parent else None
        self.mode(rig, "OBJECT")
        return rig

    @staticmethod
    def mode(obj, mode: str) -> None:
        active = bpy.context.view_layer.objects.active
        if active is not None and active != obj and active.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for other in bpy.context.view_layer.objects:
            other.select_set(other == obj)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode=mode)

    @staticmethod
    def row(bone: str) -> str:
        return f'OBJECT|pose.bones["{bone}"]'

    def animate(self, bone: str, *frames: int, paths=("location", "rotation_quaternion"), rig=None) -> None:
        pose_bone = (rig or self.rig).pose.bones[bone]
        for frame in frames:
            pose_bone.location.x = frame
            for path in paths:
                pose_bone.keyframe_insert(path, frame=frame)

    def lines(self, rig=None) -> list[str]:
        """The names of the bones that have a row."""
        rig = rig or self.rig
        rows = next((group.rows for group in gr.layer_groups(rig) if group.title == gr.BONES), ())
        return [ch.row_label(rig, row) for row in rows]

    def frames(self, bone: str, rig=None) -> list[int]:
        return [key.frame for key in km.get_property_keyframes(rig or self.rig, self.row(bone))]

    def curves(self, bone: str, rig=None) -> dict[tuple[str, int], object]:
        return {(fc.data_path, fc.array_index): fc for fc in km.property_fcurves(rig or self.rig, self.row(bone))}

    # ------------------------------------------------------------ what is shown

    def test_one_row_for_each_bone_with_keyframes(self) -> None:
        self.assertEqual([group.title for group in gr.layer_groups(self.rig)], [gr.TRANSFORM])  # no heading without any
        self.rig.keyframe_insert("location", frame=1)
        self.assertEqual([group.title for group in gr.layer_groups(self.rig)], [gr.TRANSFORM])
        for bone in ("Hand.R", "Root", "Hand.L"):
            self.animate(bone, 10, 20)
        self.assertEqual([group.title for group in gr.layer_groups(self.rig)], [gr.TRANSFORM, gr.BONES])
        self.assertEqual(self.lines(), ["Root", "Hand.L", "Hand.R"])  # parents first, whatever got its keys first
        self.assertEqual(self.frames("Hand.L"), [10, 20])
        self.assertEqual(self.frames("Head"), [])
        self.assertEqual(gr.animated_properties(self.rig), ("Position", *(self.row(name) for name in self.lines())))

    def test_everything_on_a_bone_is_in_its_row(self) -> None:
        hand = self.rig.pose.bones["Hand.L"]
        hand["grip"], hand["on"] = 0.5, True
        hand.constraints.new("COPY_ROTATION").name = "Copy"
        for path, frame in (("location", 1), ('["grip"]', 5), ('["on"]', 7), ("rotation_mode", 11)):
            hand.keyframe_insert(path, frame=frame)
        hand.constraints["Copy"].keyframe_insert("influence", frame=9)
        self.assertEqual([group.title for group in gr.layer_groups(self.rig)], [gr.TRANSFORM, gr.BONES])  # nothing under Other
        self.assertEqual(self.lines(), ["Hand.L"])
        self.assertEqual(self.frames("Hand.L"), [1, 5, 7, 9, 11])

    def test_bones_can_have_any_name(self) -> None:
        names = ['a"]b', "back\\slash", "pipe|", "Knochen \u00e4\u00f6", "pose.bones[", "tab\tbed", "Transform", "'", "x.y.z"]
        rig = self.add_rig("Strange", dict.fromkeys(names))
        for name in names:
            rig.pose.bones[name]["own"] = 1.0
            rig.pose.bones[name].keyframe_insert("location", frame=3)
            rig.pose.bones[name].keyframe_insert('["own"]', frame=4)
        self.assertEqual(self.lines(rig), names)
        for row, name in zip(gr.layer_groups(rig)[1].rows, names):
            with self.subTest(name=name):
                self.assertTrue(ch.is_bone(row))
                self.assertEqual(ch.find_bone(rig, row).name, name)
                self.assertEqual([key.frame for key in km.get_property_keyframes(rig, row)], [3, 4])
                self.assertEqual(len(km.property_fcurves(rig, row)), 4)
                self.assertTrue(km.insert_property_keyframe(rig, row, 9))
                self.assertEqual({len(fc.keyframe_points) for fc in km.property_fcurves(rig, row)}, {2})

    def test_a_rig_that_blender_has_not_updated_yet(self) -> None:
        rig = bpy.data.objects.new("New", self.rig.data)
        self.assertIsNone(rig.pose)
        rig.keyframe_insert("location", frame=1)
        self.assertEqual([group.title for group in gr.layer_groups(rig)], [gr.TRANSFORM])
        self.assertIsNone(ch.row_spec(rig, self.row("Root")))

    def test_only_whole_bones_are_rows_of_bones(self) -> None:
        for row in ('OBJECT|pose.bones["A"].location', 'OBJECT|pose.bones["A"]["own"]', 'DATA|bones["A"].hide', "Position", "Bones", ""):
            self.assertFalse(ch.is_bone(row), row)
        self.assertTrue(ch.is_bone(self.row("A")))
        self.assertIsNone(ch.row_spec(self.rig, self.row("Nobody")))
        self.assertIsNone(ch.row_spec(self.obj, self.row("Root")))
        self.assertEqual(ch.row_label(self.rig, self.row("Nobody")), "")

    def test_keyframes_of_bones_that_are_gone_have_no_row(self) -> None:
        self.animate("Head", 5)
        self.animate("Root", 5)
        self.mode(self.rig, "EDIT")
        self.rig.data.edit_bones.remove(self.rig.data.edit_bones["Head"])
        self.mode(self.rig, "OBJECT")
        self.assertEqual(self.lines(), ["Root"])
        self.assertEqual([group.title for group in gr.layer_groups(self.rig)], [gr.TRANSFORM, gr.BONES])
        self.rig.data.bones["Root"].name = "Base"  # Blender renames the curves too
        self.assertEqual(self.lines(), ["Base"])

    def test_a_bone_has_no_value_and_no_graph_of_its_own(self) -> None:
        self.animate("Root", 5, 10)
        row = self.row("Root")
        self.assertIsNone(vl.get_property_values(self.rig, row))
        self.assertFalse(vl.set_property_value(self.rig, row, 0, 1.0))
        self.assertEqual(gm.collect_graph_channels(self.scene, [("Rig", row)], set(), 0, 20, 5.0), [])
        self.assertEqual([part.is_array for part in ch.single_channels(self.rig, row)], [True] * 7)

    def test_the_icon_shows_what_is_not_linear_in_any_value(self) -> None:
        self.animate("Root", 10, 20, 30)
        curves = list(self.curves("Root").values())
        shapes = lambda: [key.interpolation for key in km.get_property_keyframes(self.rig, self.row("Root"))]
        for curve in curves:
            for key in curve.keyframe_points:
                key.interpolation = "LINEAR"
        self.assertEqual(shapes(), ["LINEAR"] * 3)
        curves[3].keyframe_points[1].interpolation = "BEZIER"
        self.assertEqual(shapes(), ["LINEAR", "BEZIER", "BEZIER"])
        curves[0].keyframe_points[1].interpolation = "CONSTANT"
        self.assertEqual(shapes(), ["LINEAR", "BEZIER", "BEZIER"])
        for curve in curves:
            curve.keyframe_points[1].interpolation = "CONSTANT"
        self.assertEqual(shapes(), ["LINEAR", "CONSTANT", "LINEAR"])

    # ------------------------------------------------------------ keyframes

    def test_a_new_key_is_for_what_is_animated(self) -> None:
        hand = self.rig.pose.bones["Hand.L"]
        hand["grip"] = 0.25
        hand.keyframe_insert('["grip"]', frame=1)
        self.animate("Hand.L", 1, 21, paths=("location",))
        hand.location, hand.rotation_quaternion, hand["grip"] = (7.0, 8.0, 9.0), (0.0, 1.0, 0.0, 0.0), 0.75
        self.assertTrue(km.insert_property_keyframe(self.rig, self.row("Hand.L"), 11))
        curves = self.curves("Hand.L")
        self.assertEqual(len(curves), 4)  # no rotation: it had no keys before
        self.assertEqual([curves['pose.bones["Hand.L"].location', i].evaluate(11) for i in range(3)], [7.0, 8.0, 9.0])
        self.assertEqual(curves['pose.bones["Hand.L"]["grip"]', 0].evaluate(11), 0.75)
        self.assertEqual({fc.group.name for (path, _i), fc in curves.items() if "location" in path}, {"Hand.L"})
        self.assertFalse(km.insert_property_keyframe(self.rig, self.row("Head"), 11))  # nothing is
        del hand["grip"]  # its keyframes stay behind
        self.assertTrue(km.insert_property_keyframe(self.rig, self.row("Hand.L"), 15))
        self.assertEqual({len(fc.keyframe_points) for fc in self.curves("Hand.L").values()}, {4, 2})

    def test_deleting_keys(self) -> None:
        hand = self.rig.pose.bones["Hand.L"]
        hand["old"] = 1.0
        hand.keyframe_insert('["old"]', frame=10)
        del hand["old"]  # its keyframes stay behind
        self.animate("Hand.L", 10, 20, 30)
        self.animate("Hand.R", 10, 20, 30)
        self.assertTrue(km.delete_property_keyframes(self.rig, self.row("Hand.L"), {20}))
        self.assertEqual((self.frames("Hand.L"), self.frames("Hand.R")), ([10, 30], [10, 20, 30]))
        self.assertFalse(km.delete_property_keyframes(self.rig, self.row("Hand.L"), {20}))
        self.assertTrue(km.delete_property_keyframes(self.rig, self.row("Hand.L")))
        self.assertEqual(self.curves("Hand.L"), {})
        self.assertEqual(self.lines(), ["Hand.R"])
        self.assertEqual(len(self.curves("Hand.R")), 7)

    def test_locked_curves_keep_their_keys(self) -> None:
        self.animate("Root", 10, 20)
        self.curves("Root")['pose.bones["Root"].location', 1].lock = True
        km.delete_property_keyframes(self.rig, self.row("Root"))
        self.assertEqual(list(self.curves("Root")), [('pose.bones["Root"].location', 1)])
        self.curves("Root")['pose.bones["Root"].location', 1].group.lock = True
        self.assertFalse(km.delete_property_keyframes(self.rig, self.row("Root"), {10}))

    def test_dragged_and_eased_keys_stay_together(self) -> None:
        self.animate("Hand.L", 10, 20, 30)
        self.animate("Hand.R", 10, 20, 30)
        row = self.row("Hand.L")
        snaps = kd.snapshot_curves(self.scene, {("Rig", row, 20)})
        self.assertEqual(len(snaps), 7)
        for step, expected in ((5, [10, 25, 30]), (10, [10, 30]), (15, [10, 30, 35]), (3, [10, 23, 30]), (0, [10, 20, 30])):
            with self.subTest(step=step):
                self.assertEqual(kd.apply_drag(self.scene, snaps, step), {20: 20 + step})
                self.assertEqual(self.frames("Hand.L"), expected)
                self.assertEqual(self.frames("Hand.R"), [10, 20, 30])
        self.assertEqual(self.curves("Hand.L")['pose.bones["Hand.L"].location', 0].evaluate(20), 20.0)
        kd.apply_drag(self.scene, snaps, 0, 50.0)  # up and down in the graph means nothing for so many values
        self.assertEqual(self.curves("Hand.L")['pose.bones["Hand.L"].location', 0].evaluate(20), 20.0)
        self.assertEqual(easing.set_interpolation(self.rig, row, {20}, "EASE"), 1)
        self.assertEqual({fc.keyframe_points[1].handle_left_type for fc in self.curves("Hand.L").values()}, {"ALIGNED"})
        self.assertNotIn("ALIGNED", {fc.keyframe_points[1].handle_left_type for fc in self.curves("Hand.R").values()})

    def test_bones_move_with_the_bar_of_their_layer(self) -> None:
        self.animate("Hand.L", 10, 20)
        selected = {("Rig", self.row("Hand.L"), 20), (self.obj.name, "Position", 20)}
        moved = move_layer_bars(self.scene, {"Rig": (1, 250)}, 5, 5)
        self.assertEqual(self.frames("Hand.L"), [15, 25])
        curve = self.curves("Hand.L")['pose.bones["Hand.L"].location', 0]
        self.assertAlmostEqual(curve.keyframe_points[0].handle_right.x - curve.keyframe_points[0].co.x, 10 / 3, places=4)
        self.assertEqual(
            moved_selection(self.scene, selected, moved, 5), {("Rig", self.row("Hand.L"), 25), (self.obj.name, "Position", 20)}
        )

    # ------------------------------------------------------------ copy and paste

    def test_pasting_goes_to_the_same_bone(self) -> None:
        twin = self.add_rig("Twin")
        self.animate("Hand.L", 10, 20)
        self.animate("Root", 10)
        clip = kc.copy_keys(self.scene, {("Rig", self.row(bone), 10) for bone in ("Hand.L", "Root")}, ["Rig", "Twin"])
        pasted, skipped = kc.paste_keys(self.scene, clip, [("Rig", "Twin")], 40)
        self.assertEqual((pasted, skipped), ({("Twin", self.row(bone), 40) for bone in ("Hand.L", "Root")}, False))
        self.assertEqual((self.lines(twin), self.frames("Hand.L", twin)), (["Root", "Hand.L"], [40]))
        self.assertEqual({fc.group.name for fc in self.curves("Hand.L", twin).values()}, {"Hand.L"})
        pasted, _skipped = kc.paste_keys(self.scene, clip, [("Rig", self.obj.name)], 40)
        self.assertEqual(pasted, set())  # a mesh has no bones
        # several bones never go to another one
        chosen = {("Twin", self.row("Head"))}
        kc.paste_keys(self.scene, clip, [("Rig", "Twin")], 60, chosen)
        self.assertEqual((self.frames("Head", twin), self.frames("Hand.L", twin)), ([], [40, 60]))

    def test_the_keys_of_one_bone_go_to_the_selected_ones(self) -> None:
        self.animate("Hand.L", 10, 20)
        source = {("Rig", self.row("Hand.L"), frame) for frame in (10, 20)}
        clip = kc.copy_keys(self.scene, source, ["Rig"])
        chosen = {("Rig", self.row("Hand.R")), ("Rig", self.row("Head")), ("Twin", self.row("Root"))}
        pasted, skipped = kc.paste_keys(self.scene, clip, [("Rig", "Rig")], 50, chosen)
        self.assertFalse(skipped)
        self.assertEqual(pasted, {("Rig", self.row(bone), frame) for bone in ("Hand.R", "Head") for frame in (50, 60)})
        self.assertEqual((self.frames("Hand.L"), self.frames("Hand.R"), self.frames("Root")), ([10, 20], [50, 60], []))
        self.assertEqual(self.curves("Head")['pose.bones["Head"].location', 0].evaluate(60), 20.0)

    def test_keys_that_do_not_fit_another_bone_are_left_out(self) -> None:
        hand = self.rig.pose.bones["Hand.L"]
        hand["grip"] = 0.5
        hand.keyframe_insert('["grip"]', frame=10)
        self.animate("Hand.L", 10)
        clip = kc.copy_keys(self.scene, {("Rig", self.row("Hand.L"), 10)}, ["Rig"])
        self.rig.pose.bones["Head"].rotation_mode = "XYZ"
        pasted, skipped = kc.paste_keys(self.scene, clip, [("Rig", "Rig")], 30, {("Rig", self.row("Head"))})
        self.assertEqual((pasted, skipped), ({("Rig", self.row("Head"), 30)}, True))
        self.assertEqual({path for path, _index in self.curves("Head")}, {'pose.bones["Head"].location'})
        # on the bone itself they always fit, also a rotation that its mode does not use
        hand.rotation_mode = "XYZ"
        _pasted, skipped = kc.paste_keys(self.scene, clip, [("Rig", "Rig")], 30)
        self.assertFalse(skipped)
        self.assertEqual({len(fc.keyframe_points) for fc in self.curves("Hand.L").values()}, {2})

    # ------------------------------------------------------------ selection

    def timeline(self) -> base.Timeline:
        """With the rig open. Bones come after the layer, its two headings and each other."""
        for bone in ("Root", "Hand.L", "Hand.R"):
            self.animate(bone, 10, 20)
        timeline = base.Timeline()
        timeline.state.expanded_layers.add("Rig")
        timeline.state.open_groups["Rig"] = {gr.BONES}
        return timeline

    def selected(self) -> tuple[list[str], list[str]]:
        """The bones selected in Blender, and in the timeline."""
        rows = [row for layer, row in get_runtime_state().selected_props if layer == "Rig" and ch.is_bone(row)]
        in_blender = [bone.name for bone in self.rig.pose.bones if bone.select]
        return sorted(in_blender), sorted(ch.find_bone(self.rig, row).name for row in rows)

    def pick(self, *bones: str) -> None:
        """What a click in the viewport does."""
        for bone in self.rig.pose.bones:
            bone.select = bone.name in bones

    def click(self, timeline, bone: str | None, x: float | None = None, **keys) -> None:
        row = self.row(bone) if bone is not None else None
        timeline.key("LEFTMOUSE", timeline.layout.col2_x + 60.0 if x is None else x, timeline.row("Rig", row), **keys)

    def test_a_click_on_a_row_selects_the_bone(self) -> None:
        for mode in ("POSE", "OBJECT"):
            with self.subTest(mode=mode):
                timeline = self.timeline()
                self.pick()
                self.mode(self.rig, mode)
                self.click(timeline, "Hand.L")
                self.assertEqual(self.selected(), (["Hand.L"], ["Hand.L"]))
                self.assertEqual(self.rig.data.bones.active.name, "Hand.L")
                self.assertEqual(timeline.undo_steps[-1:], ["AE Timeline: Select"])
                self.click(timeline, "Root", shift=True)
                self.assertEqual(self.selected(), (["Hand.L", "Root"], ["Hand.L", "Root"]))
                self.click(timeline, "Hand.L", shift=True)
                self.assertEqual(self.selected(), (["Root"], ["Root"]))
                timeline.key("LEFTMOUSE", timeline.layout.col2_x + 60.0, timeline.row("Rig", gr.BONES))
                self.assertEqual(self.selected(), (["Hand.L", "Hand.R", "Root"],) * 2)
                self.click(timeline, None)  # the layer itself
                self.assertEqual(self.selected()[1], [])
                self.assertEqual(self.selected()[0], [] if mode == "POSE" else ["Hand.L", "Hand.R", "Root"])
                self.assertEqual(self.rig.mode, mode)

    def test_a_bone_picked_in_blender_is_selected_in_the_timeline(self) -> None:
        timeline = self.timeline()
        nowhere = 700.0, 20.0
        self.pick("Hand.R")
        timeline.move(*nowhere)
        self.assertEqual(self.selected()[1], [])  # not in Object Mode: nobody can see which bones are selected
        self.mode(self.rig, "POSE")
        timeline.move(*nowhere)
        self.assertEqual(self.selected(), (["Hand.R"], ["Hand.R"]))
        timeline.state.selected_keyframes = {("Rig", self.row("Hand.R"), 10)}
        self.pick("Head", "Root")  # one of them without a row
        timeline.move(*nowhere)
        self.assertEqual(self.selected(), (["Head", "Root"], ["Head", "Root"]))
        self.assertEqual(timeline.state.selected_keyframes, set())
        self.pick()
        timeline.move(*nowhere)
        self.assertEqual(self.selected(), ([], []))
        self.assertEqual(timeline.undo_steps, [])  # Blender makes its own

    def test_a_picked_bone_comes_into_sight(self) -> None:
        names = [f"Bone.{number:02d}" for number in range(60)]
        self.rig = self.add_rig("Long", dict.fromkeys(names))
        for name in names:
            self.rig.pose.bones[name].keyframe_insert("location", frame=1)
        timeline = base.Timeline()
        timeline.state.expanded_layers.add("Long")
        timeline.state.open_groups["Long"] = {gr.BONES}
        self.mode(self.rig, "POSE")

        def height(name: str) -> float:
            """Of the row, from the bottom of the list."""
            body = timeline.layout.layer_body
            return timeline.row("Long", self.row(name)) + timeline.settings.scroll_y - body.y

        def pick(*bones: str) -> float:
            self.pick(*bones)
            timeline.move(700.0, 20.0)
            return timeline.settings.scroll_y

        room = timeline.layout.layer_body.h
        self.assertEqual(pick("Bone.03"), 0.0)  # in sight already
        self.assertGreater(pick("Bone.40"), 0.0)
        self.assertAlmostEqual(height("Bone.40"), room * 0.5, delta=1.0)
        stays = pick("Bone.42")
        self.assertEqual(pick("Bone.01", "Bone.43", "Bone.59"), stays)  # one of them is in sight
        self.assertEqual(pick(), stays)
        self.assertGreater(pick("Bone.59"), stays)
        self.assertTrue(10.0 <= height("Bone.59") <= room)
        self.assertEqual(pick("Bone.00"), 0.0)
        timeline.settings.scroll_y = 200.0
        timeline.move(700.0, 30.0)
        self.assertEqual(timeline.settings.scroll_y, 200.0)  # only once, then it can be scrolled away again
        timeline.state.open_groups["Long"].clear()
        self.assertEqual(pick("Bone.59"), 200.0)  # closed: there is nothing to scroll to

    def test_a_hidden_bone_can_be_selected_by_its_row(self) -> None:
        timeline = self.timeline()
        self.mode(self.rig, "POSE")
        self.rig.pose.bones["Hand.L"].hide = True
        self.click(timeline, "Hand.L")
        timeline.move(700.0, 20.0)
        self.assertEqual(self.selected()[1], ["Hand.L"])
        self.pick("Root")
        timeline.move(700.0, 20.0)
        self.assertEqual(self.selected()[1], ["Root"])

    def test_a_selected_keyframe_selects_its_bone(self) -> None:
        timeline = self.timeline()
        self.mode(self.rig, "POSE")
        self.pick("Head")
        self.click(timeline, "Hand.L", timeline.x(20))
        self.assertEqual(timeline.state.selected_keyframes, {("Rig", self.row("Hand.L"), 20)})
        self.assertEqual(self.selected(), (["Hand.L"], ["Hand.L"]))
        timeline.key("DEL", 700.0, 20.0)
        self.assertEqual(self.frames("Hand.L"), [10])
        self.assertEqual(self.selected(), (["Hand.L"], ["Hand.L"]))  # to go on posing

    def test_selecting_does_not_lose_a_pose(self) -> None:
        timeline = self.timeline()
        self.mode(self.rig, "POSE")
        self.scene.frame_set(15)
        self.rig.pose.bones["Hand.L"].location.x = 99.0
        self.click(timeline, "Hand.L")
        bpy.context.view_layer.update()
        self.assertEqual(self.rig.pose.bones["Hand.L"].location.x, 99.0)
        self.click(timeline, "Hand.L", timeline.layout.navigator_x)  # the button between the arrows
        self.assertEqual(self.frames("Hand.L"), [10, 15, 20])
        self.assertEqual(self.curves("Hand.L")['pose.bones["Hand.L"].location', 0].evaluate(15), 99.0)

    def test_delete_takes_the_keys_of_a_picked_bone_not_the_character(self) -> None:
        timeline = self.timeline()
        self.mode(self.rig, "POSE")
        self.pick("Hand.L")
        timeline.key("DEL", 700.0, 20.0)
        self.assertEqual(self.lines(), ["Root", "Hand.R"])
        self.assertEqual(timeline.messages[-1:], ["Deleted 2 keyframes of Hand.L"])
        timeline.key("DEL", 700.0, 20.0)
        self.pick("Head")
        timeline.key("DEL", 700.0, 20.0)
        self.assertEqual(self.lines(), ["Root", "Hand.R"])
        self.assertIn("Rig", bpy.data.objects)
        self.pick("Root")
        for curve in self.curves("Root").values():
            curve.lock = True
        steps = len(timeline.undo_steps)
        timeline.key("DEL", 700.0, 20.0)
        self.assertEqual((self.frames("Root"), len(timeline.undo_steps)), ([10, 20], steps))
        self.assertIn("locked", timeline.messages[-1])

    def test_copying_from_one_bone_to_another(self) -> None:
        timeline = self.timeline()
        self.mode(self.rig, "POSE")
        self.click(timeline, "Hand.L")
        timeline.key("C", 700.0, 20.0, ctrl=True)
        self.scene.frame_set(50)
        timeline.key("V", 700.0, 20.0, ctrl=True)  # nothing else selected: to the same bone
        self.assertEqual((self.frames("Hand.L"), self.frames("Head")), ([10, 20, 50, 60], []))
        self.pick("Head")
        timeline.key("V", 700.0, 20.0, ctrl=True)
        self.assertEqual((self.frames("Hand.L"), self.frames("Head")), ([10, 20, 50, 60], [50, 60]))
        self.assertEqual(self.selected(), (["Head"], ["Head"]))

    def test_several_rigs_in_pose_mode(self) -> None:
        twin = self.add_rig("Twin")
        self.animate("Head", 5, rig=twin)
        timeline = self.timeline()
        self.mode(self.rig, "OBJECT")
        twin.select_set(True)
        bpy.ops.object.mode_set(mode="POSE")
        self.assertEqual((self.rig.mode, twin.mode), ("POSE", "POSE"))
        timeline.state.expanded_layers.add("Twin")
        timeline.state.open_groups["Twin"] = {gr.BONES}
        self.click(timeline, "Hand.L")
        timeline.key("LEFTMOUSE", timeline.layout.col2_x + 60.0, timeline.row("Twin", self.row("Head")))
        self.assertEqual((self.rig.mode, twin.mode), ("POSE", "POSE"))
        self.assertEqual(self.selected(), ([], []))
        self.assertEqual([bone.name for bone in twin.pose.bones if bone.select], ["Head"])
        self.assertEqual(bpy.context.view_layer.objects.active, twin)

    def test_picking_bones_while_painting_weights(self) -> None:
        self.obj.modifiers.new("Rig", "ARMATURE").object = self.rig
        timeline = self.timeline()
        self.mode(self.rig, "POSE")
        self.obj.select_set(True)
        bpy.context.view_layer.objects.active = self.obj
        bpy.ops.object.mode_set(mode="WEIGHT_PAINT")
        self.assertEqual((self.obj.mode, self.rig.mode), ("WEIGHT_PAINT", "POSE"))
        self.pick("Hand.R")
        timeline.move(700.0, 20.0)
        self.assertEqual(self.selected()[1], ["Hand.R"])
        self.click(timeline, "Hand.L")
        self.assertEqual(self.selected(), (["Hand.L"], ["Hand.L"]))
        self.assertEqual(bpy.context.view_layer.objects.active, self.obj)
        self.assertEqual((self.obj.mode, self.rig.mode), ("WEIGHT_PAINT", "POSE"))

    def test_a_locked_rig_is_left_alone(self) -> None:
        timeline = self.timeline()
        self.mode(self.rig, "POSE")
        self.pick("Hand.L")
        self.rig.hide_select = True
        timeline.move(700.0, 20.0)
        self.assertEqual(self.selected(), (["Hand.L"], []))
        self.click(timeline, "Root")
        self.assertEqual(self.selected(), (["Hand.L"], []))
        twin = self.add_rig("Twin")
        self.animate("Head", 5, rig=twin)
        self.mode(twin, "OBJECT")
        for rig in (self.rig, twin):  # both posed, one of them locked
            rig.hide_select = False
            rig.select_set(True)
        bpy.ops.object.mode_set(mode="POSE")
        self.pick("Hand.L")
        self.rig.hide_select = True
        timeline.state.expanded_layers.add("Twin")
        timeline.state.open_groups["Twin"] = {gr.BONES}
        timeline.key("LEFTMOUSE", timeline.layout.col2_x + 60.0, timeline.row("Twin", self.row("Head")))
        self.assertEqual([bone.name for bone in twin.pose.bones if bone.select], ["Head"])
        self.assertEqual(self.selected()[0], ["Hand.L"])

    def test_a_rig_with_many_keys_is_listed_without_reading_them(self) -> None:
        from unittest import mock

        self.timeline()
        with mock.patch.object(km, "_timing", wraps=km._timing) as read:
            layer = next(layer for layer in listed_layers(bpy.context) if layer.name == "Rig")
            self.assertEqual(read.call_count, 0)
            self.assertEqual(layer.properties[:2], (gr.TRANSFORM, gr.BONES))
            self.assertEqual([key.frame for key in layer.keyframes.get(self.row("Root"))], [10, 20])
            self.assertEqual(read.call_count, 7)


if __name__ == "__main__":
    unittest.main()
