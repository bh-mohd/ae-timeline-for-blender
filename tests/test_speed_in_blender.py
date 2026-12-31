"""Tests that big scenes stay fast without showing anything old. They need a real Blender, see test_in_blender.py."""

from __future__ import annotations

import dataclasses
import math
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_in_blender as base

from addon_ae_timeline.core import layer_model as lm
from addon_ae_timeline.core.state import get_runtime_state

bpy = base.bpy
ch, km = base.ch, base.km


class TestSpeed(base.InBlender):
    def setUp(self) -> None:
        super().setUp()
        from addon_ae_timeline.ui import editor

        for module in (lm, self.props, editor):  # as if there was a window
            patch = mock.patch.object(module, "changes_are_counted", lambda: True)
            patch.start()
            self.addCleanup(patch.stop)
        self.others = [self.add(f"Other {number}") for number in range(30)]
        self.state = get_runtime_state()
        self.scene.ae_timeline.is_active = True
        self.update()
        self.props.sync_scene_layer_visibility(self.scene)

    def add(self, name: str):
        obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
        self.scene.collection.objects.link(obj)
        return obj

    @staticmethod
    def update() -> None:
        """What Blender does before it draws."""
        bpy.context.view_layer.update()

    @staticmethod
    def counted(owner, name: str):
        return mock.patch.object(owner, name, wraps=getattr(owner, name))

    def test_layers_are_not_read_until_someone_asks(self) -> None:
        for layer in lm.listed_layers(bpy.context):
            self.assertEqual(vars(layer).keys(), {"_stack", "index", "name", "obj"})

    def test_eye_of_a_layer_nobody_looked_at_yet(self) -> None:
        hidden = self.add("Hidden")
        hidden.hide_viewport = True
        layers = {layer.name: layer.visible for layer in lm.listed_layers(bpy.context)}
        self.assertEqual((layers["Hidden"], layers["Other 1"]), (False, True))

    def test_last_frame_is_looked_up_again_after_a_change(self) -> None:
        with self.counted(lm, "_find_range") as find:
            for _ in range(5):
                self.assertEqual(lm.timeline_range(self.scene), (1, 250))
            self.assertEqual(find.call_count, 1)
            self.obj.keyframe_insert("location", frame=400)
            self.update()
            self.assertEqual(lm.timeline_range(self.scene), (1, 400))
            self.scene.frame_end = 500
            self.assertEqual(lm.timeline_range(self.scene), (1, 500))
            self.assertEqual(find.call_count, 3)
            self.others[0].ae_timeline.frame_out = 600  # only one of its ends is trimmed
            self.others[0].ae_timeline.auto_out = False
            self.assertEqual(lm.timeline_range(self.scene), (1, 600))

    def test_undo_counts_as_a_change(self) -> None:
        from addon_ae_timeline.ui.editor import after_undo

        with self.counted(lm, "_find_range") as find:
            lm.timeline_range(self.scene)
            after_undo()
            lm.timeline_range(self.scene)
            self.assertEqual(find.call_count, 2)

    def test_open_layers_are_read_again_after_a_change(self) -> None:
        self.state.expanded_layers.add(self.obj.name)

        def material(only_looking: bool = True) -> str:
            layers = lm.listed_layers(bpy.context, only_looking)
            return next(layer for layer in layers if layer.obj == self.obj).groups["Material"].note

        with self.counted(lm, "layer_groups") as read:
            for _ in range(5):
                self.assertEqual(material(), "")
            self.assertEqual(read.call_count, 1)
            self.obj.data.materials.append(bpy.data.materials.new("Gold"))
            self.assertEqual(material(only_looking=False), "Gold")  # an action always sees what it did itself
            self.update()
            self.assertEqual(material(), "Gold")
            self.assertEqual(read.call_count, 3)

    def test_change_that_comes_with_a_new_frame(self) -> None:
        """Blender never reports it."""
        self.assertEqual(lm.timeline_range(self.scene), (1, 250))
        self.obj.keyframe_insert("location", frame=700)
        self.scene.frame_set(5)
        self.assertEqual(lm.timeline_range(self.scene), (1, 700))
        before = self.state.changes
        for frame in range(6, 20):
            self.scene.frame_set(frame)
        self.assertEqual(self.state.changes, before)

    def trim(self, obj, first: int, last: int) -> None:
        obj.ae_timeline.frame_in, obj.ae_timeline.frame_out = first, last
        obj.ae_timeline.auto_in, obj.ae_timeline.auto_out = first == 1, last == 250

    def test_new_frame_only_looks_at_layers_that_can_come_and_go(self) -> None:
        self.trim(self.obj, 10, 20)
        self.others[0].hide_viewport = True
        self.others[0].keyframe_insert("hide_viewport", frame=30)
        self.others[0].hide_viewport = False
        self.others[0].keyframe_insert("hide_viewport", frame=31)
        self.scene.frame_set(5)
        with self.counted(self.props, "apply_visibility") as looked_at:
            for frame, shown in ((9, False), (10, True), (20, True), (21, False), (15, True)):
                self.scene.frame_set(frame)
                self.assertEqual(self.obj.hide_viewport, not shown)
                self.assertTrue(self.others[0].hide_viewport)
            self.assertEqual(looked_at.call_count, 5 * 2)
        self.scene.frame_set(31)
        self.assertFalse(self.others[0].hide_viewport)
        self.assertTrue(self.others[0].ae_timeline.enabled)

    def test_layer_with_one_trimmed_end(self) -> None:
        self.trim(self.obj, 1, 20)
        self.trim(self.others[0], 30, 250)
        for frame in (5, 6, 20, 21, 30, 31, 20):
            self.scene.frame_set(frame)
            self.assertEqual((self.obj.hide_viewport, self.others[0].hide_viewport), (frame > 20, frame < 30))

    def test_new_frame_after_something_else_happened(self) -> None:
        def hide_in_the_outliner() -> None:
            self.others[1].hide_viewport = True

        def solo() -> None:
            self.others[3].ae_timeline.solo = True

        steps = {
            hide_in_the_outliner: lambda: not self.others[1].ae_timeline.enabled,
            # these are done by a script: Blender does not report them
            lambda: self.trim(self.others[2], 1, 30): lambda: self.others[2].hide_viewport,
            solo: lambda: self.others[4].hide_viewport,
        }
        frame = 40
        for change, is_noticed in steps.items():
            for _ in range(3):
                frame += 1
                self.scene.frame_set(frame)
            self.assertFalse(is_noticed())
            change()
            self.scene.frame_set(frame + 1)
            self.assertTrue(is_noticed())

    def test_click_in_the_list_notices_hidden_objects(self) -> None:
        timeline = base.Timeline(height=900)
        self.props.sync_scene_layer_visibility(self.scene)
        self.others[1].hide_viewport = True
        for value in ("PRESS", "RELEASE"):
            timeline.event("LEFTMOUSE", value, timeline.layout.col2_x + 60.0, timeline.row("Other 5"))
        self.assertFalse(self.others[1].ae_timeline.enabled)

    def test_same_frame_again_looks_at_all_layers(self) -> None:
        """That is how a change of the animation is shown."""
        self.scene.frame_set(5)
        with self.counted(self.props, "apply_visibility") as looked_at:
            self.scene.frame_set(5)
            self.assertEqual(looked_at.call_count, len(self.scene.objects))

    def test_selection_right_after_deleting(self) -> None:
        """Blender crashed when it was asked in the wrong way while the first object was gone."""
        for obj in self.scene.objects:
            obj.select_set(True)
        self.others[5].hide_viewport = True
        self.update()
        names = {obj.name for obj in self.scene.objects} - {self.obj.name, "Other 0", "Other 5"}
        bpy.data.objects.remove(self.obj)
        self.scene.collection.objects.unlink(self.others[0])
        self.assertEqual(lm.native_selection(bpy.context.view_layer), (names, {"Other 5"}))

    def test_many_objects_are_found_at_once(self) -> None:
        for names in (["Other 3", "gone", "Other 1"], ["gone", *(f"Other {number}" for number in range(20, 0, -1))]):
            found = lm.find_objects(self.scene, names)
            self.assertEqual([obj.name if obj is not None else "gone" for obj in found], names)

    def test_rows_on_screen(self) -> None:
        from addon_ae_timeline.ui.layout import Rect
        from addon_ae_timeline.ui.renderer import _rows_on_screen

        self.state.expanded_layers.update({"Other 2", "Other 9"})
        layers, body = lm.listed_layers(bpy.context), Rect(0.0, 40.0, 300.0, 200.0)
        for scroll in (0.0, 7.5, 22.0, 100.0, 333.3, 700.0, 5000.0):
            y, expected = body.top + scroll, []
            for index, layer in enumerate(layers):
                for row, height in ((None, 22.0), *((name, 20.0) for name in layer.properties)):
                    y -= height
                    if y + height >= body.y and y <= body.top:
                        expected.append((layer, index, row, y))
            with self.subTest(scroll=scroll):
                self.assertEqual(_rows_on_screen(layers, body, scroll), expected)


class TestManyKeyframes(base.InBlender):
    """Motion capture and simulations have a keyframe on every frame. The time may only grow with their number."""

    COUNT = 1500

    def setUp(self) -> None:
        super().setUp()
        self.obj.keyframe_insert("location", frame=1)
        for axis, curve in enumerate(ch.block_fcurves(self.obj)):
            points = curve.keyframe_points
            points.add(self.COUNT - 1)
            places = [x for i in range(self.COUNT) for x in (i + 1, math.sin(i * 0.1 + axis))]
            points.foreach_set("co", places)
            points.foreach_set("interpolation", [2] * self.COUNT)
            curve.update()

    def limited(self, seconds: float, action):
        start = time.perf_counter()
        result = action()
        self.assertLess(time.perf_counter() - start, seconds)
        return result

    def test_speed_graph(self) -> None:
        from addon_ae_timeline.core.speed_graph import collect_speed_channels, key_velocities, set_key_velocities

        name, frames = self.obj.name, range(1, self.COUNT + 1)
        args = self.scene, [(name, "Position")], set(), 24.0, 1.0, self.COUNT, 1.0
        channel, = self.limited(0.6, lambda: collect_speed_channels(*args))  # took 1.6 seconds
        self.assertEqual(len({key.frame for key in channel.keys}), self.COUNT)
        found = self.limited(0.6, lambda: key_velocities(self.scene, name, "Position", frames, 24.0))  # 25 minutes
        self.assertEqual("".join(found[1]) + "".join(found[self.COUNT]) + "".join(found[700]), "RLLR")
        wanted = {
            frame: {side: dataclasses.replace(velocity, influence=0.5) for side, velocity in sides.items()}
            for frame, sides in found.items()
        }
        self.assertEqual(self.limited(1.5, lambda: set_key_velocities(self.scene, name, "Position", wanted, 24.0)), self.COUNT)
        after = key_velocities(self.scene, name, "Position", (700,), 24.0)[700]
        self.assertAlmostEqual(after["L"].influence, 0.5, places=3)
        self.assertAlmostEqual(after["R"].speeds[0], found[700]["R"].speeds[0], delta=0.01)

    def test_removing_the_parent(self) -> None:
        from addon_ae_timeline.core.parenting import set_layer_parents

        parent = bpy.data.objects.new("Parent", None)
        self.scene.collection.objects.link(parent)
        parent.rotation_euler = (0.3, 0.7, -0.4)
        self.obj.parent = parent
        self.limited(0.6, lambda: set_layer_parents(self.scene, [self.obj.name], None))
        self.assertEqual(len(km.find_fcurve(self.obj, "location", 0).keyframe_points), self.COUNT)


class TestBoxes(base.InBlender):
    """Boxes and lines that are drawn together."""

    COLOR, TOP = (0.1, 0.2, 0.3, 1.0), (0.5, 0.5, 0.5, 1.0)

    def boxes(self, backend: str = "VULKAN", size: float = 1.0, pixels: float = 1.0):
        from addon_ae_timeline.ui import gpu_primitives, scale

        gpu = mock.Mock()
        gpu.platform.backend_type_get.return_value = backend
        gpu.state.line_width_get.return_value = pixels
        with mock.patch.object(gpu_primitives, "gpu", gpu), mock.patch.multiple(scale, factor=size, line=size * 0.5):
            boxes = gpu_primitives.Boxes()
        gpu.state.line_width_set.assert_called_with(size * 0.5)
        return boxes

    def test_rectangles_in_order(self) -> None:
        boxes = self.boxes()
        boxes.rect(1.0, 2.0, 0.0, 5.0, self.COLOR)  # nothing to see
        boxes.rect(1.0, 2.0, 10.0, 5.0, self.COLOR)
        boxes.rect(3.0, 3.0, 1.0, 1.0, self.COLOR, self.TOP)
        self.assertEqual(boxes.verts[:4], [(1.0, 2.0), (11.0, 2.0), (11.0, 7.0), (1.0, 7.0)])
        self.assertEqual(boxes.cols, [self.COLOR] * 6 + [self.TOP] * 2)
        self.assertEqual(boxes.tris, [(0, 1, 2), (0, 2, 3), (4, 5, 6), (4, 6, 7)])

    def test_lines_are_as_wide_as_blender_draws_them(self) -> None:
        for backend, size, pixels, width in (
            ("VULKAN", 1.0, 1.0, 1.0), ("VULKAN", 1.5, 1.5, 1.0), ("VULKAN", 2.0, 2.0, 1.0), ("VULKAN", 2.0, 3.0, 1.5),
            ("OPENGL", 1.25, 1.25, 0.8), ("OPENGL", 1.5, 1.5, 4.0 / 3.0), ("OPENGL", 2.0, 2.0, 1.0),
        ):
            with self.subTest(backend=backend, size=size):
                boxes = self.boxes(backend, size, pixels)
                boxes.line(10.0, 30.0, 5.0, self.COLOR)
                (left, low), _, (right, high), _ = boxes.verts[:4]
                self.assertEqual((left, right), (10.0, 30.0))
                self.assertAlmostEqual(high - low, width)
                self.assertAlmostEqual(high + low, 10.0)


if __name__ == "__main__":
    unittest.main()
