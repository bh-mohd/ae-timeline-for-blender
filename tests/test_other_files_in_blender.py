"""Layers that come from another file: linked ones, and those with a library override (see test_in_blender.py)."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_in_blender as base

bpy = base.bpy
ch, km = base.ch, base.km


class TestOtherFiles(base.InBlender):
    """The other file has a collection "Hero" with a Body that moves, a Hat on it, and a Cube like the one here.

    Its Cube was trimmed and soloed there.
    """

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.folder = tempfile.TemporaryDirectory()
        cls.library = str(Path(cls.folder.name) / "hero.blend")
        for obj in list(bpy.data.objects):  # their names are needed
            bpy.data.objects.remove(obj)
        collection = bpy.data.collections.new("Hero")
        for name in ("Body", "Hat", "Cube"):
            collection.objects.link(bpy.data.objects.new(name, bpy.data.meshes.new(name)))
        body, hat, cube = (collection.objects[name] for name in ("Body", "Hat", "Cube"))
        ae = cube.ae_timeline
        ae.initialized = ae.captured = ae.solo = ae.auto_out = True
        ae.frame_in, ae.frame_out, ae.auto_in = 30, 250, False
        hat.parent = body
        body.ae_timeline.markers.add().frame = 5
        for frame in (1, 20):
            body.location.x = frame
            body.keyframe_insert("location", frame=frame)
        bpy.data.libraries.write(cls.library, {collection})
        for obj in list(collection.objects):
            bpy.data.objects.remove(obj)
        bpy.data.collections.remove(collection)

    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        cls.folder.cleanup()

    def tearDown(self) -> None:
        bpy.ops.wm.read_homefile()

    def link(self, override: bool = False, editable: bool = True) -> dict:
        """Put the collection of the other file into the scene. Returns its objects by their name there."""
        with bpy.data.libraries.load(self.library, link=True) as (_there, here):
            here.collections = ["Hero"]
        linked, = here.collections
        self.scene.collection.children.link(linked)
        bpy.context.view_layer.update()
        if override:
            linked.override_hierarchy_create(self.scene, bpy.context.view_layer, do_fully_editable=editable)
            self.scene.collection.children.unlink(linked)
        self.timeline = base.Timeline(height=900)
        self.scene.ae_timeline.is_active = True
        hero = next(child for child in self.scene.collection.children if child.name.startswith("Hero"))
        return {obj.name.partition(".")[0]: obj for obj in hero.objects}

    def reopen(self) -> None:
        path = str(Path(self.folder.name) / "shot.blend")
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        self.scene = bpy.context.scene

    def names(self) -> list[str]:
        from addon_ae_timeline.core.layer_model import listed_layers

        return [layer.name for layer in listed_layers(self.timeline.context)]

    def press(self, kind: str, *layers, **keys) -> None:
        """A shortcut with only these layers selected."""
        self.timeline.state.selected_layers = {obj.name_full for obj in layers}
        for obj in self.scene.objects:
            obj.select_set(obj in layers)
        self.timeline.key(kind, 900.0, 20.0, **keys)

    def test_a_linked_layer_with_the_same_name_is_another_one(self) -> None:
        linked = self.link()["Cube"]
        self.assertEqual((linked.name, self.obj.name), ("Cube", "Cube"))
        self.assertEqual(sorted(self.names()), ["Body [hero.blend]", "Cube", "Cube [hero.blend]", "Hat [hero.blend]"])
        last = bpy.data.collections.new("Last")
        self.scene.collection.children.link(last)
        for collection in self.obj.users_collection:
            collection.objects.unlink(self.obj)
        last.objects.link(self.obj)
        self.assertEqual(self.scene.objects.get("Cube"), linked)  # the first one is not always the right one
        for obj in (self.obj, linked):
            self.assertEqual(ch.find_object(self.scene, obj.name_full), obj)
        self.assertIsNone(ch.find_object(self.scene, "Cube [gone.blend]"))
        x, y = self.timeline.layout.col2_x + 60.0, self.timeline.row("Cube")
        for value in ("PRESS", "RELEASE"):
            self.timeline.event("LEFTMOUSE", value, x, y)
        self.assertEqual((self.obj.select_get(), linked.select_get()), (True, False))
        self.scene.frame_set(50)
        self.timeline.key("LEFT_BRACKET", 900.0, 20.0, alt=True)
        self.assertEqual((self.obj.ae_timeline.frame_in, linked.ae_timeline.frame_in), (50, 30))
        self.timeline.key("DEL", 900.0, 20.0)
        self.assertEqual(sorted(self.names()), ["Body [hero.blend]", "Cube [hero.blend]", "Hat [hero.blend]"])

    def test_linked_layers_are_below_the_others(self) -> None:
        """Always, because no other order could be saved."""
        from addon_ae_timeline.core.layer_model import apply_stack_order

        linked = list(self.link().values())
        other = bpy.data.objects.new("Other", None)
        self.scene.collection.objects.link(other)
        for order in (["Cube [hero.blend]", "Cube", "Body [hero.blend]", "Other"], ["Other", "Hat [hero.blend]", "Cube"]):
            apply_stack_order(self.scene, order)
            self.assertEqual(self.names()[:2], [name for name in order if "[" not in name])
            self.assertEqual([obj.ae_timeline.stack_order for obj in linked], [0, 0, 0])
        x = self.timeline.layout.col2_x + 60.0
        self.timeline.event("LEFTMOUSE", "PRESS", x, self.timeline.row("Other"))
        self.timeline.move(x, self.timeline.row("Hat [hero.blend]"))
        self.timeline.event("LEFTMOUSE", "RELEASE", x, self.timeline.row("Hat [hero.blend]"))
        self.assertEqual(self.names()[:2], ["Cube", "Other"])

    def test_nothing_is_written_on_linked_objects(self) -> None:
        """Also not when they come and go: that would get in the way of an override that is made from them later."""
        linked = self.link()
        properties = [name for name in type(self.obj.ae_timeline).bl_rna.properties.keys() if name not in {"rna_type", "markers"}]
        looks = lambda: [tuple(str(getattr(obj.ae_timeline, name)) for name in properties) for obj in linked.values()]
        shown = lambda: {name: not obj.hide_viewport and not obj.hide_render for name, obj in linked.items()}
        before = looks()
        self.names()
        self.scene.frame_set(1)
        self.props.sync_scene_layer_visibility(self.scene)
        self.assertEqual(shown(), {"Body": True, "Hat": True, "Cube": False})  # it was trimmed in its own file
        self.assertFalse(self.obj.hide_viewport)  # and soloed there: that does not count here
        self.scene.frame_set(40)
        self.assertEqual(shown(), {"Body": True, "Hat": True, "Cube": True})
        self.obj.ae_timeline.solo = True
        self.props.sync_scene_layer_visibility(self.scene)
        self.assertEqual(shown(), {"Body": False, "Hat": False, "Cube": False})
        from addon_ae_timeline.core.layer_model import listed_layers

        layers = {layer.name: layer for layer in listed_layers(self.timeline.context)}
        self.assertTrue(layers["Body [hero.blend]"].visible and layers["Body [hero.blend]"].soloed_out)
        ranges = {name.partition(" ")[0]: (layer.frame_in, layer.frame_out) for name, layer in layers.items() if layer.is_linked}
        self.assertEqual(ranges, {"Body": (1, 250), "Hat": (1, 250), "Cube": (30, 250)})
        self.obj.ae_timeline.solo = False
        self.props.sync_scene_layer_visibility(self.scene)
        self.assertEqual(shown(), {"Body": True, "Hat": True, "Cube": True})
        self.scene.frame_set(1)
        self.props.restore_scene_layer_visibility(self.scene)  # the timeline is closed
        self.assertEqual(shown(), {"Body": True, "Hat": True, "Cube": True})
        self.assertEqual(looks(), before)

    def test_a_linked_layer_can_only_be_looked_at(self) -> None:
        """Blender would not save what is changed on it, so nothing is."""
        body = self.link()["Body"]
        self.scene.frame_set(10)
        before = self.names(), body.ae_timeline.frame_in, [key.frame for key in km.get_property_keyframes(body, "Position")]
        for kind, keys in (
            ("D", {"ctrl": True}), ("D", {"ctrl": True, "shift": True}), ("X", {"ctrl": True}), ("DEL", {}), ("RET", {}),
            ("LEFT_BRACKET", {"alt": True}), ("LEFT_BRACKET", {}), ("PAGE_DOWN", {"alt": True}), ("L", {"ctrl": True}),
            ("P", {"alt": True, "shift": True}), ("EIGHT", {"ctrl": True}), ("RIGHT_BRACKET", {"ctrl": True}),
            ("V", {"ctrl": True, "alt": True, "shift": True}), ("HOME", {"ctrl": True, "alt": True}),
        ):
            with self.subTest(kind, **keys):
                self.press(kind, body, **keys)
                after = self.names(), body.ae_timeline.frame_in, [
                    key.frame for key in km.get_property_keyframes(body, "Position")
                ]
                self.assertEqual(after, before)
                self.assertEqual((body.hide_viewport, body.hide_select, len(body.ae_timeline.markers)), (False, False, 1))
        self.assertEqual(self.timeline.undo_steps, [])
        self.assertIn("linked from another file", self.timeline.messages[-1])
        self.assertEqual(bpy.ops.ae_timeline.rename_layer(layer_name=body.name_full, new_name="Other"), {"CANCELLED"})

    def test_what_a_click_on_a_linked_layer_does(self) -> None:
        body, timeline = self.link()["Body"], self.timeline
        y = timeline.row(body.name_full)
        parts = {}
        for x in range(0, int(timeline.layout.layer_body.w), 3):
            timeline.move(float(x), y)
            if timeline.state.hovered is not None:
                parts.setdefault(timeline.state.hovered[2], float(x))
        self.assertEqual(list(parts), ["ARROW"])  # nothing else lights up
        for x in (timeline.layout.switch_x["EYE"], timeline.layout.col2_x + 60.0, timeline.x(100)):
            timeline.messages.clear()
            timeline.event("LEFTMOUSE", "PRESS", x, y)
            timeline.event("LEFTMOUSE", "RELEASE", x, y)
            self.assertIn("linked from another file", "".join(timeline.messages))
        self.assertTrue(body.ae_timeline.enabled)
        timeline.event("LEFTMOUSE", "PRESS", parts["ARROW"], y)
        self.assertIn(body.name_full, timeline.state.expanded_layers)

    def test_a_linked_layer_can_be_a_parent(self) -> None:
        from addon_ae_timeline.core.parenting import set_layer_parents

        linked = self.link()["Cube"]
        self.assertEqual(set_layer_parents(self.scene, ["Cube"], linked.name_full), ["Cube"])
        self.assertEqual(self.obj.parent, linked)

    def test_an_override_of_a_layer_that_was_shown_before(self) -> None:
        self.link()
        self.names()
        self.props.sync_scene_layer_visibility(self.scene)
        hero = next(child for child in self.scene.collection.children if child.library is not None)
        hero.override_hierarchy_create(self.scene, bpy.context.view_layer, do_fully_editable=True)
        self.scene.collection.children.unlink(hero)
        self.scene.frame_set(60)
        hat = next(obj for obj in self.scene.objects if obj.name == "Hat")
        self.press("LEFT_BRACKET", hat, alt=True)
        self.press("V", hat, ctrl=True, alt=True, shift=True)
        self.assertEqual((hat.ae_timeline.frame_in, hat.ae_timeline.enabled), (60, False))
        self.reopen()
        self.scene.frame_set(70)
        hat = self.scene.objects["Hat"]
        self.assertEqual((hat.ae_timeline.frame_in, hat.ae_timeline.enabled, hat.hide_viewport), (60, False, True))

    def test_settings_of_an_override_are_saved(self) -> None:
        """Also when its own file has none, because no timeline was ever open there."""
        self.link(override=True)
        self.scene.ae_timeline.is_active = False
        for name in ("Hat", "Body"):
            obj = self.scene.objects[name]
            ae = obj.ae_timeline
            ae.initialized = ae.captured = True
            ae.frame_in, ae.frame_out, ae.auto_in, ae.auto_out = 30, 60, False, False
            ae.label, ae.shy, ae.comment, ae.stack_order, ae.enabled = 3, True, "note", 7, False
            marker = ae.markers.add()
            marker.frame, marker.comment = 40, "hit"
        for _time in range(2):  # and saved once more
            self.reopen()
            for name, count in (("Hat", 1), ("Body", 2)):
                with self.subTest(name):
                    obj = self.scene.objects[name]
                    ae = obj.ae_timeline
                    self.assertIsNotNone(obj.override_library)
                    self.assertEqual((ae.frame_in, ae.frame_out, ae.auto_in, ae.auto_out), (30, 60, False, False))
                    self.assertEqual((ae.label, ae.shy, ae.comment, ae.stack_order, ae.enabled), (3, True, "note", 7, False))
                    self.assertEqual((ae.markers[-1].frame, ae.markers[-1].comment, len(ae.markers)), (40, "hit", count))

    def test_an_override_is_a_layer_like_any_other(self) -> None:
        hat = self.link(override=True)["Hat"]
        self.scene.frame_set(10)
        self.press("P", hat, alt=True, shift=True)
        self.assertEqual([key.frame for key in km.get_property_keyframes(hat, "Position")], [10])
        self.press("LEFT_BRACKET", hat, alt=True)
        self.press("EIGHT", hat, ctrl=True)
        self.assertEqual((hat.ae_timeline.frame_in, [marker.frame for marker in hat.ae_timeline.markers]), (10, [10]))
        self.press("L", hat, ctrl=True)
        self.assertTrue(hat.hide_select)

    def test_copies_of_an_override_belong_to_this_file(self) -> None:
        body = self.link(override=True)["Body"]
        self.scene.frame_set(10)
        self.press("D", body, ctrl=True)
        self.press("D", body, ctrl=True, shift=True)
        copies = [obj for obj in self.scene.objects if obj.name.startswith("Body") and obj != body]
        self.assertEqual([(obj.override_library, obj.library) for obj in copies], [(None, None)] * 2)
        self.assertEqual([obj.users_collection for obj in copies], [(self.scene.collection,)] * 2)
        self.assertEqual(body.ae_timeline.frame_out, 9)
        for copy in copies:  # their keyframes are their own too
            km.shift_keyframes(copy, 5)
            self.assertEqual([key.frame for key in km.get_property_keyframes(copy, "Position")], [6, 25])
        self.assertEqual([key.frame for key in km.get_property_keyframes(body, "Position")], [1, 20])
        self.reopen()
        self.assertEqual(sum(obj.name.startswith("Body") for obj in self.scene.objects), 3)

    def test_a_layer_in_a_collection_of_another_file_stays(self) -> None:
        """Blender would bring it back when the file is opened again."""
        body = self.link(override=True)["Body"]
        for kind, keys in (("DEL", {}), ("X", {"ctrl": True})):
            with self.subTest(kind):
                self.press(kind, body, **keys)
                self.assertIn("Body", self.names())
                self.assertIn("another file", self.timeline.messages[-1])
        self.press("DEL", self.obj)
        self.assertNotIn("Cube", self.names())

    def test_markers_of_the_other_file_cannot_be_removed(self) -> None:
        body = self.link(override=True)["Body"]
        self.scene.frame_set(30)
        self.press("EIGHT", body, ctrl=True)
        timeline, y = self.timeline, self.timeline.row("Body") - 6.0
        for frame, left in ((5, [5, 30]), (30, [5])):
            timeline.event("LEFTMOUSE", "PRESS", timeline.x(frame), y, ctrl=True)
            timeline.event("LEFTMOUSE", "RELEASE", timeline.x(frame), y)
            self.assertEqual([marker.frame for marker in body.ae_timeline.markers], left)
        self.press("EIGHT", body, ctrl=True)
        bpy.ops.ae_timeline.delete_marker(layer_name="Body", index=-1)
        self.assertEqual([marker.frame for marker in body.ae_timeline.markers], [5])

    def test_overrides_that_blender_made_along_are_like_linked_ones(self) -> None:
        from addon_ae_timeline.core.layer_model import is_locked

        body = self.link(override=True, editable=False)["Body"]
        self.assertTrue(body.override_library.is_system_override)
        self.assertTrue(is_locked(body))
        self.assertFalse(km.insert_property_keyframe(body, "Scale", 5))

    def test_an_override_in_another_file_is_linked_too(self) -> None:
        """Files can link files that link files."""
        from addon_ae_timeline.core.layer_model import is_locked, listed_layers

        hero = self.link(override=True)["Hat"].users_collection[0]
        self.scene.ae_timeline.is_active = False
        second = str(Path(self.folder.name) / "set.blend")
        bpy.data.libraries.write(second, {hero})
        name = hero.name
        bpy.ops.wm.read_homefile()
        self.scene = bpy.context.scene
        with bpy.data.libraries.load(second, link=True) as (_there, here):
            here.collections = [name]
        self.scene.collection.children.link(here.collections[0])
        bpy.context.view_layer.update()
        hat = next(obj for obj in self.scene.objects if obj.name == "Hat")
        self.assertTrue(hat.library is not None and hat.override_library is not None)
        self.assertTrue(is_locked(hat))
        layer = next(layer for layer in listed_layers(bpy.context) if layer.obj == hat)
        self.assertTrue(layer.is_linked)
        self.assertFalse(km.insert_property_keyframe(hat, "Position", 5))

    def test_keyframes_of_another_file_stay(self) -> None:
        """An object of this file can move with the keyframes of another one."""
        body, timeline = self.link(override=True)["Body"], self.timeline
        self.assertFalse(body.animation_data.action.is_editable)
        frames = lambda: [key.frame for key in km.get_property_keyframes(body, "Position")]
        self.assertFalse(km.insert_property_keyframe(body, "Position", 9))
        self.assertFalse(km.delete_property_keyframes(body, "Position"))
        for kind, keys in (("RIGHT_ARROW", {"alt": True}), ("F9", {}), ("DEL", {})):
            timeline.state.selected_keyframes = {("Body", "Position", 20)}
            timeline.key(kind, 900.0, 20.0, **keys)
            self.assertIn("linked from another file", timeline.messages[-1])
            self.assertEqual((frames(), timeline.state.selected_keyframes), ([1, 20], {("Body", "Position", 20)}))
        self.press("ESC", body)
        timeline.state.selected_keyframes = {("Body", "Position", 20)}
        timeline.key("PAGE_DOWN", 900.0, 20.0, alt=True)
        self.assertEqual((body.ae_timeline.frame_in, frames()), (2, [1, 20]))
        self.assertEqual(timeline.state.selected_keyframes, {("Body", "Position", 20)})
        timeline.state.selected_keyframes = {("Body", "Position", 20)}  # they can still be copied
        timeline.key("C", 900.0, 20.0, ctrl=True)
        self.scene.frame_set(40)
        timeline.state.selected_keyframes.clear()
        self.press("V", self.obj, ctrl=True)
        timeline.state.paste_to_selection = True
        self.press("V", self.obj, ctrl=True)
        self.assertEqual([key.frame for key in km.get_property_keyframes(self.obj, "Position")], [40])


if __name__ == "__main__":
    base.unittest.main()
