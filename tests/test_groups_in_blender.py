"""Tests of what each type of layer shows when it is open. They need a real Blender, see test_in_blender.py."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_in_blender as base

from addon_ae_timeline.core import channels as ch
from addon_ae_timeline.core import graph_model as gm
from addon_ae_timeline.core import groups as gr
from addon_ae_timeline.core import key_clipboard as kc
from addon_ae_timeline.core import key_drag as kd
from addon_ae_timeline.core import keyframe_model as km
from addon_ae_timeline.core import values as vl

bpy = base.bpy
SHADER = ["Color", "Metallic", "Roughness", "Emission"]


class TestGroups(base.InBlender):
    def setUp(self) -> None:
        super().setUp()
        for blocks in (bpy.data.materials, bpy.data.lights, bpy.data.actions):  # new ones get exactly the name they are given
            for block in list(blocks):
                blocks.remove(block)

    def add(self, kind: str, **settings):
        """A new object of a type, with these settings of its data."""
        operators = {
            "CAMERA": bpy.ops.object.camera_add, "TEXT": bpy.ops.object.text_add, "SPEAKER": bpy.ops.object.speaker_add,
            "CURVE": bpy.ops.curve.primitive_bezier_curve_add, "EMPTY": bpy.ops.object.empty_add,
            "ARMATURE": bpy.ops.object.armature_add, "MESH": bpy.ops.mesh.primitive_cube_add,
        }
        if kind == "STROKE":
            bpy.ops.object.grease_pencil_add(type="STROKE")
        elif kind in operators:
            operators[kind]()
        else:
            bpy.ops.object.light_add(type=kind)
        obj = bpy.context.object
        for name, value in settings.items():
            setattr(obj.data, name, value)
        return obj

    @staticmethod
    def new_material(obj, name: str):
        material = bpy.data.materials.new(name)
        if material.node_tree is None:
            material.use_nodes = True
        obj.data.materials.append(material)
        return material

    @staticmethod
    def shader(material):
        return next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")

    def group(self, obj, title: str) -> gr.Group | None:
        return next((group for group in gr.layer_groups(obj) if group.title == title), None)

    def names(self, obj, title: str) -> list[str] | None:
        """The properties in a group, None without this group."""
        group = self.group(obj, title)
        return [ch.row_label(obj, row, title == gr.OTHER) for row in group.rows] if group is not None else None

    def row(self, obj, title: str, name: str) -> str:
        rows = self.group(obj, title).rows
        return rows[self.names(obj, title).index(name)]

    def everything(self):
        """(object, group, property) for one layer of every type."""
        mesh = self.obj
        self.new_material(mesh, "Plastic")
        mesh.shape_key_add(name="Basis")
        mesh.shape_key_add(name="Smile")
        objects = [
            mesh, self.add("POINT"), self.add("SUN"), self.add("SPOT"), self.add("AREA", shape="RECTANGLE", use_temperature=True),
            self.add("CAMERA"), self.add("CAMERA", type="ORTHO"), self.add("TEXT"), self.add("CURVE", bevel_depth=0.1),
            self.add("SPEAKER"), self.add("STROKE"),
        ]
        for camera in objects[5:7]:
            camera.data.dof.use_dof = True
        for obj in objects:
            for group in gr.layer_groups(obj)[1:]:
                for row in group.rows:
                    yield obj, group.title, row

    # ------------------------------------------------------------ what is shown

    def test_what_each_type_shows(self) -> None:
        def shown(obj):
            groups = gr.layer_groups(obj)
            self.assertEqual(groups[0].title, gr.TRANSFORM)
            return {group.title: self.names(obj, group.title) for group in groups[1:]}

        self.assertEqual(shown(self.obj), {gr.MATERIAL: []})
        self.assertEqual(shown(self.add("POINT")), {gr.LIGHT: ["Power", "Color", "Radius"]})
        self.assertEqual(shown(self.add("SUN")), {gr.LIGHT: ["Strength", "Color", "Angle"]})
        self.assertEqual(shown(self.add("SPOT")), {gr.LIGHT: ["Power", "Color", "Radius", "Beam Angle", "Blend"]})
        self.assertEqual(shown(self.add("AREA")), {gr.LIGHT: ["Power", "Color", "Size"]})
        self.assertEqual(shown(self.add("CAMERA")), {gr.CAMERA: ["Focal Length", "Depth of Field"]})
        self.assertEqual(shown(self.add("TEXT")), {
            gr.TEXT: ["Size", "Character Spacing", "Line Spacing", "Extrude", "Bevel Depth"], gr.MATERIAL: [],
        })
        self.assertEqual(shown(self.add("CURVE")), {gr.PATH: ["Thickness"], gr.MATERIAL: []})
        self.assertEqual(shown(self.add("SPEAKER")), {gr.AUDIO: ["Volume", "Pitch"]})
        self.assertEqual(shown(self.add("STROKE")), {gr.LAYERS: ["Lines", "Color"]})  # the one in front first
        for kind in ("EMPTY", "ARMATURE"):
            self.assertEqual(shown(self.add(kind)), {})

    def test_the_properties_follow_the_settings_in_blender(self) -> None:
        light = self.add("POINT")
        light.data.type = "SPOT"
        self.assertEqual(self.group(light, gr.LIGHT).choice, "Spot")
        self.assertIn("Beam Angle", self.names(light, gr.LIGHT))
        light.data.type = "AREA"
        light.data.shape, light.data.use_temperature = "ELLIPSE", True
        self.assertEqual(self.names(light, gr.LIGHT), ["Power", "Color", "Temperature", "Size", "Size Y"])

        camera = self.add("CAMERA")
        camera.data.dof.use_dof = True
        self.assertEqual(self.names(camera, gr.CAMERA), ["Focal Length", "Depth of Field", "Focus Distance", "F-Stop"])
        camera.data.dof.focus_object, camera.data.type = light, "ORTHO"
        self.assertEqual(self.names(camera, gr.CAMERA), ["Orthographic Scale", "Depth of Field", "F-Stop"])

        curve = self.add("CURVE")
        for setting, value, expected in (
            ("bevel_depth", 0.1, ["Start", "End", "Thickness"]), ("bevel_depth", 0.0, ["Thickness"]),
            ("extrude", 0.1, ["Start", "End", "Thickness"]), ("extrude", 0.0, ["Thickness"]), ("bevel_mode", "OBJECT", []),
            ("bevel_object", self.add("CURVE"), ["Start", "End"]),
        ):
            setattr(curve.data, setting, value)
            self.assertEqual(self.names(curve, gr.PATH), expected, setting)

        self.obj.shape_key_add(name="Basis")
        self.assertIsNone(self.names(self.obj, gr.SHAPE_KEYS))
        self.obj.shape_key_add(name='Say "O"')
        self.assertEqual(self.names(self.obj, gr.SHAPE_KEYS), ['Say "O"'])

        stroke = self.add("STROKE")
        stroke.data.layers.new("Ink")
        self.assertEqual(self.names(stroke, gr.LAYERS)[0], "Ink")

    def test_the_chosen_material(self) -> None:
        self.assertEqual(self.group(self.obj, gr.MATERIAL).button, "New")
        plastic = self.new_material(self.obj, "Plastic")
        group = self.group(self.obj, gr.MATERIAL)
        self.assertEqual((group.note, group.choice, group.button), ("Plastic", "", ""))  # nothing to choose from
        self.assertEqual(self.names(self.obj, gr.MATERIAL), SHADER)
        gold = self.new_material(self.obj, "Gold")
        self.shader(gold).inputs["Metallic"].default_value = 1.0
        self.assertEqual(self.group(self.obj, gr.MATERIAL).choice, "Plastic")
        self.obj.active_material_index = 1  # in Blender's Material tab
        self.assertEqual(self.group(self.obj, gr.MATERIAL).choice, "Gold")
        self.assertEqual(vl.get_property_values(self.obj, self.row(self.obj, gr.MATERIAL, "Metallic")), (1.0,))

        # What comes from another node does nothing; a mix, or the fading of a layer, is only on the way
        tree, shader = gold.node_tree, self.shader(gold)
        tree.links.new(tree.nodes.new("ShaderNodeTexNoise").outputs[0], shader.inputs["Roughness"])
        self.assertEqual(self.names(self.obj, gr.MATERIAL), ["Color", "Metallic", "Emission"])
        mix = tree.nodes.new("ShaderNodeMixShader")
        tree.links.new(shader.outputs[0], mix.inputs[2])
        tree.links.new(mix.outputs[0], tree.get_output_node("ALL").inputs["Surface"])
        vl.set_property_value(self.obj, "Opacity", 0, 50.0)
        self.assertEqual(self.names(self.obj, gr.MATERIAL), ["Color", "Metallic", "Emission"])
        glow = plastic.node_tree.nodes.new("ShaderNodeEmission")
        plastic.node_tree.links.new(glow.outputs[0], plastic.node_tree.get_output_node("ALL").inputs["Surface"])
        self.obj.active_material_index = 0
        self.assertEqual(self.names(self.obj, gr.MATERIAL), ["Color", "Strength"])
        self.obj.material_slots[0].material = None
        self.assertEqual((self.group(self.obj, gr.MATERIAL).choice, self.names(self.obj, gr.MATERIAL)), ("Empty Slot", []))

    def test_whatever_has_keyframes_is_shown(self) -> None:
        obj = self.obj
        obj.modifiers.new("Bevel", "BEVEL")
        obj.constraints.new("FOLLOW_PATH")
        obj["speed"] = 2.0
        for path in ('modifiers["Bevel"].width', 'constraints["Follow Path"].offset_factor', '["speed"]', "hide_render", "delta_location"):
            obj.keyframe_insert(path, frame=5)
        for name in ("location", "rotation_euler", "scale"):
            obj.keyframe_insert(name, frame=5)
        obj.keyframe_insert("color", index=3, frame=5)  # the opacity
        self.assertEqual(sorted(self.names(obj, gr.OTHER)), [
            "Bevel: Width", "Delta Location", "Disable in Renders", "Follow Path: Offset Factor", "speed",
        ])
        row = self.row(obj, gr.OTHER, "Bevel: Width")
        self.assertEqual([key.frame for key in km.get_property_keyframes(obj, row)], [5])
        self.assertTrue(vl.change_property(bpy.context, obj, row, {0: 0.5}))
        self.assertAlmostEqual(obj.modifiers["Bevel"].width, 0.5)
        obj.modifiers.remove(obj.modifiers["Bevel"])  # its keyframes stay in the action, but move nothing
        self.assertNotIn("Bevel: Width", self.names(obj, gr.OTHER))
        self.assertIsNone(vl.get_property_values(obj, row))
        self.assertEqual(km.get_property_keyframes(obj, row), ())

    def test_curves_that_lead_nowhere(self) -> None:
        """What they moved was removed, or somebody typed another path for them in Blender."""
        self.obj.modifiers.new("Bevel", "BEVEL")
        self.obj.keyframe_insert("pass_index", frame=1)
        curve = next(fc for fc in ch.block_fcurves(self.obj) if fc.data_path == "pass_index")
        for path in (
            "rigid_body.kinematic", "field.strength", "active_shape_key.value", "parent.location", "location.x", "pose.bones",
            "hide_viewport.x", 'modifiers["Bevel"]', 'modifiers["Gone"].width', '["gone"]', "constraints[0].influence", "x.", "[", "",
        ):
            with self.subTest(path):
                curve.data_path = path
                self.assertIsNone(self.names(self.obj, gr.OTHER))
                self.assertIsNone(ch.row_spec(self.obj, f"OBJECT|{path}"))
                self.assertIn(ch.row_label(self.obj, f"OBJECT|{path}"), {"", "gone"})
        curve.data_path = 'modifiers["Bevel"].width'
        self.assertEqual(self.names(self.obj, gr.OTHER), ["Bevel: Width"])

    def test_a_custom_property_that_is_no_number_any_more(self) -> None:
        self.obj["note"] = 1.0
        self.obj.keyframe_insert('["note"]', frame=1)
        row = 'OBJECT|["note"]'
        for value, count in ((2, 1), (0.5, 1), (True, 1), ([1.0, 2.0], 2), ([1, 2, 3], 3)):
            self.obj["note"] = value
            self.assertEqual(len(vl.get_property_values(self.obj, row)), count, value)
        for value in ("text", b"raw", [], {"a": 1.0}, [{"a": 1.0}], self.obj):
            del self.obj["note"]
            self.obj["note"] = value
            self.assertIsNone(ch.row_spec(self.obj, row), value)
            self.assertNotIn(row, gr.animated_properties(self.obj))

    def test_inputs_of_geometry_nodes(self) -> None:
        tree = bpy.data.node_groups.new("Grow", "GeometryNodeTree")
        tree.is_modifier = True
        socket = tree.interface.new_socket("Radius", in_out="INPUT", socket_type="NodeSocketFloat")
        modifier = self.obj.modifiers.new("Grow", "NODES")
        modifier.node_group = tree
        places = (f'["{socket.identifier}"]', f".properties.inputs.{socket.identifier}.value")  # Blender 5.1, 5.3
        for path in places:
            try:
                self.obj.keyframe_insert('modifiers["Grow"]' + path, frame=3)
                break
            except (TypeError, RuntimeError):
                continue
        self.assertEqual(self.names(self.obj, gr.OTHER), ["Grow: Radius"])
        row = self.group(self.obj, gr.OTHER).rows[0]
        vl.change_property(bpy.context, self.obj, row, {0: 1.5})
        self.assertEqual(vl.get_property_values(self.obj, row), (1.5,))

    def test_other_materials_and_values(self) -> None:
        self.new_material(self.obj, "Plastic")
        gold = self.new_material(self.obj, "Gold")
        self.shader(gold).inputs["Base Color"].keyframe_insert("default_value", frame=8)
        self.shader(gold).inputs["IOR"].keyframe_insert("default_value", frame=8)
        self.assertEqual(self.names(self.obj, gr.OTHER), ["Gold: Color", "Gold: IOR"])
        self.obj.active_material_index = 1
        self.assertEqual(self.names(self.obj, gr.OTHER), ["Principled BSDF: IOR"])
        self.assertEqual([k.frame for k in km.get_property_keyframes(self.obj, self.row(self.obj, gr.MATERIAL, "Color"))], [8])
        light = self.add("POINT")
        light.data.keyframe_insert("use_shadow", frame=1)
        self.assertEqual(self.names(light, gr.OTHER), ["Cast Shadow"])

    def test_a_long_row_of_values_only_shows_its_keyframes(self) -> None:
        bpy.ops.rigidbody.object_add()
        self.obj.rigid_body.keyframe_insert("collision_collections", frame=7)
        row = self.row(self.obj, gr.OTHER, "Rigid Body Object: Collision Collections")
        self.assertEqual(self.frames(self.obj, row), [7])
        self.assertIsNone(vl.get_property_values(self.obj, row))
        self.assertEqual(len(km.property_fcurves(self.obj, row)), 20)

    def test_a_value_that_does_nothing_stays_while_it_has_keyframes(self) -> None:
        camera = self.add("CAMERA")
        camera.data.dof.keyframe_insert("focus_distance", frame=5)
        self.assertEqual(self.names(camera, gr.CAMERA), ["Focal Length", "Depth of Field", "Focus Distance"])
        self.assertIsNone(self.names(camera, gr.OTHER))
        light = self.add("SPOT")
        light.data.keyframe_insert("spot_size", frame=5)
        light.data.type = "POINT"  # it has no such value
        self.assertEqual(self.names(light, gr.LIGHT), ["Power", "Color", "Radius"])
        self.assertIsNone(self.names(light, gr.OTHER))
        light.data.type = "SPOT"
        self.assertEqual([k.frame for k in km.get_property_keyframes(light, "DATA|spot_size")], [5])

    # ------------------------------------------------------------ values and keyframes

    def test_every_value_goes_both_ways(self) -> None:
        count = 0
        for obj, title, row in self.everything():
            block, spec = ch.find_row(obj, row)
            with self.subTest(layer=obj.name, title=title, row=row):
                count += 1
                before = vl.get_property_values(obj, row)
                wanted = {"COLOR": (0.25, 0.5, 0.75), "SWITCH": (0.0,)}.get(spec.kind) or tuple(value * 0.5 + 0.25 for value in before)
                self.assertTrue(vl.change_property(bpy.context, obj, row, dict(enumerate(wanted))))
                raw = block.path_resolve(row.split("|", 1)[1])  # what Blender has now
                raw = tuple(raw)[:len(wanted)] if spec.is_array else (float(raw),)
                for value, expected in zip(raw, wanted):
                    self.assertAlmostEqual(value * spec.scale, expected, places=3)
                self.assertEqual(km.get_property_keyframes(obj, row), ())  # its stopwatch is off
                # And changed in Blender
                holder, name, _is_custom = ch.holder_of(block, row.split("|", 1)[1])
                new = {"COLOR": (0.5, 0.25, 0.125, 1.0)[:len(spec.indices)], "SWITCH": True}.get(spec.kind, raw[0] * 0.5)
                setattr(holder, name, new)
                shown = vl.get_property_values(obj, row)
                self.assertAlmostEqual(shown[0], (new[0] if spec.kind == "COLOR" else float(new)) * spec.scale, places=3)
        self.assertGreater(count, 35)

    def test_keyframes_of_every_property(self) -> None:
        for obj, title, row in self.everything():
            block, spec = ch.find_row(obj, row)
            with self.subTest(layer=obj.name, title=title, row=row):
                for frame in (10, 30):
                    self.assertTrue(km.insert_property_keyframe(obj, row, frame))
                curves = km.property_fcurves(obj, row)
                self.assertEqual(len(curves), len(spec.indices))
                self.assertTrue(all(curve in ch.block_fcurves(block) for curve in curves))
                self.assertIn(row, ch.animated_rows(obj))
                self.assertIn(row, gr.animated_properties(obj))
                mapping = kd.apply_drag(self.scene, kd.snapshot_curves(self.scene, {(obj.name, row, 30)}), 5)
                self.assertEqual(mapping, {30: 35})
                self.assertEqual([key.frame for key in km.get_property_keyframes(obj, row)], [10, 35])
                self.scene.frame_set(20)
                values = vl.get_property_values(obj, row)
                vl.change_property(bpy.context, obj, row, {0: 1.0 - values[0] if spec.kind == "SWITCH" else values[0] * 0.5})
                self.assertEqual([key.frame for key in km.get_property_keyframes(obj, row)], [10, 20, 35])
                km.delete_property_keyframes(obj, row, {20})
                self.assertEqual([key.frame for key in km.get_property_keyframes(obj, row)], [10, 35])
                km.delete_property_keyframes(obj, row)
                self.assertNotIn(row, ch.animated_rows(obj))

    def test_the_range_includes_keyframes_of_the_data(self) -> None:
        from addon_ae_timeline.core.layer_model import timeline_range

        light = self.add("POINT")
        km.insert_property_keyframe(light, "DATA|energy", 400)
        self.assertEqual(timeline_range(self.scene), (1, 400))

    def test_switches_and_lists_hold_their_value(self) -> None:
        camera = self.add("CAMERA")
        for frame, on in ((1, 0.0), (20, 1.0)):
            self.scene.frame_set(frame)
            vl.set_property_value(camera, "DATA|dof.use_dof", 0, on)
            km.insert_property_keyframe(camera, "DATA|dof.use_dof", frame)
        self.assertEqual([key.interpolation for key in km.get_property_keyframes(camera, "DATA|dof.use_dof")], ["CONSTANT"] * 2)
        self.scene.frame_set(1)
        self.assertIn("Focus Distance", self.names(camera, gr.CAMERA))  # it is switched on later

    def test_the_scale_of_a_shape_key_is_limited_like_in_blender(self) -> None:
        self.obj.shape_key_add(name="Basis")
        key = self.obj.shape_key_add(name="Smile")
        row = self.row(self.obj, gr.SHAPE_KEYS, "Smile")
        for typed, expected in ((250.0, 1.0), (-50.0, 0.0), (40.0, 0.4)):
            vl.change_property(bpy.context, self.obj, row, {0: typed})
            self.assertAlmostEqual(key.value, expected)
        key.slider_max = 3.0
        vl.change_property(bpy.context, self.obj, row, {0: 250.0})
        self.assertAlmostEqual(key.value, 2.5)

    def test_roughness_is_limited(self) -> None:
        shader = self.shader(self.new_material(self.obj, "Plastic"))
        vl.change_property(bpy.context, self.obj, self.row(self.obj, gr.MATERIAL, "Roughness"), {0: 7.0})
        self.assertEqual(shader.inputs["Roughness"].default_value, 1.0)

    def test_the_units_follow_the_scene(self) -> None:
        light = self.add("POINT", shadow_soft_size=0.25)
        units = self.scene.unit_settings
        for system, scale, expected in (("METRIC", 1.0, "0.250 m"), ("NONE", 1.0, "0.250"), ("METRIC", 0.01, "0.250")):
            units.system, units.scale_length = system, scale
            spec = ch.row_spec(light, "DATA|shadow_soft_size")
            self.assertEqual(vl.value_texts(spec, vl.get_property_values(light, "DATA|shadow_soft_size")), [expected])
        units.system, units.scale_length = "METRIC", 1.0

    # ------------------------------------------------------------ whole layers

    def frames(self, obj, row: str) -> list[int]:
        return [key.frame for key in km.get_property_keyframes(obj, row)]

    def test_a_moved_layer_takes_the_keyframes_of_its_data_along(self) -> None:
        from addon_ae_timeline.core.layer_model import move_layer_bars, moved_selection

        light, material = self.add("POINT"), self.new_material(self.obj, "Plastic")
        color = self.row(self.obj, gr.MATERIAL, "Color")
        km.insert_property_keyframe(light, "DATA|energy", 10)
        km.insert_property_keyframe(light, "Position", 10)
        km.insert_property_keyframe(self.obj, color, 10)
        moved = move_layer_bars(self.scene, {light.name: (1, 250), self.obj.name: (1, 250)}, 5, 5)
        self.assertEqual([self.frames(light, "DATA|energy"), self.frames(light, "Position"), self.frames(self.obj, color)], [[15]] * 3)
        selected = {(light.name, "DATA|energy", 10), (self.obj.name, color, 10)}
        self.assertEqual(moved_selection(self.scene, selected, moved, 5), {(name, row, 15) for name, row, _frame in selected})

        # A material or light that another layer uses too has only one animation for both
        other, twin = self.add("MESH"), bpy.data.objects.new("Twin", light.data)
        self.scene.collection.objects.link(twin)
        other.data.materials.append(material)
        moved = move_layer_bars(self.scene, {light.name: (6, 255), self.obj.name: (6, 255)}, 5, 5)
        self.assertEqual([self.frames(light, "DATA|energy"), self.frames(light, "Position"), self.frames(self.obj, color)], [[15], [20], [15]])
        self.assertEqual(moved_selection(self.scene, {(light.name, "DATA|energy", 15)}, moved, 5), {(light.name, "DATA|energy", 15)})
        everyone = {obj.name: (1, 250) for obj in (light, twin, self.obj, other)}
        move_layer_bars(self.scene, everyone, 5, 5)  # all of them: once, not once for each
        self.assertEqual([self.frames(light, "DATA|energy"), self.frames(self.obj, color)], [[20], [20]])

    def test_layers_with_one_action_for_all_move_once(self) -> None:
        from addon_ae_timeline.core.layer_model import move_layer_bars, moved_selection

        twin = self.add("MESH")
        km.insert_property_keyframe(self.obj, "Position", 10)
        twin.animation_data_create().action = self.obj.animation_data.action
        twin.animation_data.action_slot = self.obj.animation_data.action_slot
        moved = move_layer_bars(self.scene, {obj.name: (1, 250) for obj in (self.obj, twin)}, 5, 5)
        self.assertEqual([self.frames(obj, "Position") for obj in (self.obj, twin)], [[15], [15]])
        selected = {(self.obj.name, "Position", 10), (twin.name, "Position", 10)}
        self.assertEqual({key[2] for key in moved_selection(self.scene, selected, moved, 5)}, {15})

    def test_copies_have_their_own_keyframes(self) -> None:
        from addon_ae_timeline.core.layer_actions import duplicate_layers, split_layers

        mesh, light, text = self.obj, self.add("SPOT"), self.add("TEXT")
        for obj in (mesh, light, text):
            self.props.ensure_object_ae_range(obj, self.scene)
        mesh.shape_key_add(name="Basis")
        mesh.shape_key_add(name="Smile")
        self.new_material(mesh, "Moving")
        self.new_material(mesh, "Still")
        rows = [
            (light, "Position"), (light, "DATA|energy"), (text, "DATA|size"),
            (mesh, self.row(mesh, gr.SHAPE_KEYS, "Smile")), (mesh, self.row(mesh, gr.MATERIAL, "Color")),
        ]
        for obj, row in rows:
            km.insert_property_keyframe(obj, row, 10)
        for copy_layers in (lambda objects: duplicate_layers(self.scene, objects), lambda objects: split_layers(self.scene, objects, 100)):
            copies = dict(zip((mesh, light, text), copy_layers([mesh, light, text])))
            for obj, row in rows:
                copy = copies[obj]
                own = self.row(copy, gr.MATERIAL, "Color") if row.startswith("NODES") else row
                self.assertEqual(self.frames(copy, own), [10], row)
                km.delete_property_keyframes(copy, own)
                self.assertEqual((self.frames(copy, own), self.frames(obj, row)), ([], [10]), row)
            copies[light].data.energy = 5.0
            self.assertNotEqual(light.data.energy, 5.0)
            slots = [(slot.material.name, slot.material == old.material) for slot, old in zip(copies[mesh].material_slots, mesh.material_slots)]
            self.assertEqual([is_same for _name, is_same in slots], [False, True])  # only the animated one is copied

    def test_splitting_a_mesh_still_shares_it(self) -> None:
        from addon_ae_timeline.core.layer_actions import split_layers

        self.new_material(self.obj, "Moving")
        color = self.row(self.obj, gr.MATERIAL, "Color")
        km.insert_property_keyframe(self.obj, color, 10)
        self.props.ensure_object_ae_range(self.obj, self.scene)
        rig = self.add("ARMATURE")
        self.props.ensure_object_ae_range(rig, self.scene)
        part, other = split_layers(self.scene, [self.obj, rig], 100)
        self.assertEqual((part.data, other.data), (self.obj.data, rig.data))
        self.assertNotEqual(part.active_material, self.obj.active_material)
        self.assertEqual(self.obj.active_material.name, "Moving")
        self.assertEqual((self.frames(self.obj, color), self.frames(part, self.row(part, gr.MATERIAL, "Color"))), ([10], [10]))

    def test_reset(self) -> None:
        obj = self.obj
        obj.location, obj.rotation_euler, obj.scale = (1.0, 2.0, 3.0), (0.5, 0.0, 0.0), (2.0, 2.0, 1.0)
        vl.set_property_value(obj, "Anchor Point", 0, 1.0)
        km.insert_property_keyframe(obj, "Scale", 1)
        self.scene.frame_set(20)
        vl.reset_transform(bpy.context, obj)
        self.assertEqual((tuple(obj.location), tuple(obj.rotation_euler), tuple(obj.scale)), ((0,) * 3, (0,) * 3, (1,) * 3))
        self.assertEqual(vl.get_property_values(obj, "Anchor Point"), (0.0, 0.0, 0.0))
        self.assertEqual((self.frames(obj, "Scale"), self.frames(obj, "Position")), ([1, 20], []))
        self.assertFalse(obj.ae_timeline.use_opacity)  # nobody faded it: its materials stay as they are
        obj.rotation_mode = "QUATERNION"
        obj.rotation_quaternion = (0.7071, 0.7071, 0.0, 0.0)
        obj.ae_timeline.separate_position, obj.location.y = True, 4.0
        vl.reset_transform(bpy.context, obj)
        self.assertAlmostEqual(abs(obj.rotation_quaternion.w), 1.0, places=5)
        self.assertEqual(obj.location.y, 0.0)

    def test_lists(self) -> None:
        light = self.add("POINT")
        self.assertEqual(gr.choices(light, gr.LIGHT), ([("Point", "POINT"), ("Sun", "SUN"), ("Spot", "SPOT"), ("Area", "AREA")], "POINT"))
        self.assertTrue(vl.choose(bpy.context, light, gr.LIGHT, "SUN"))
        self.assertFalse(vl.choose(bpy.context, light, gr.LIGHT, "SUN"))  # nothing to undo
        self.assertEqual((light.data.type, self.frames(light, "DATA|energy")), ("SUN", []))
        self.assertEqual(gr.choices(self.obj, gr.LIGHT), ([], None))
        for name in ("Plastic", "Gold"):
            self.new_material(self.obj, name)
        self.assertEqual(gr.choices(self.obj, gr.MATERIAL), ([("Plastic", 0), ("Gold", 1)], 0))
        vl.choose(bpy.context, self.obj, gr.MATERIAL, 1)
        self.assertEqual(self.obj.active_material.name, "Gold")
        self.obj.keyframe_insert("rotation_mode", frame=1)
        row = self.row(self.obj, gr.OTHER, "Rotation Mode")
        self.assertEqual(vl.get_property_values(self.obj, row), ("XYZ Euler",))
        self.scene.frame_set(9)
        vl.choose(bpy.context, self.obj, row, "ZYX")
        self.assertEqual((self.obj.rotation_mode, self.frames(self.obj, row)), ("ZYX", [1, 9]))

    def test_a_new_material(self) -> None:
        from addon_ae_timeline.core.materials import add_material

        self.assertTrue(add_material(self.obj))
        self.assertEqual((len(self.obj.material_slots), self.names(self.obj, gr.MATERIAL)), (1, SHADER))
        text = self.add("TEXT")
        text.data.materials.append(None)
        self.assertEqual(self.group(text, gr.MATERIAL).button, "New")
        self.assertTrue(add_material(text))
        self.assertEqual((len(text.material_slots), text.active_material is not None), (1, True))

    # ------------------------------------------------------------ copy and paste

    def test_keyframes_fit_the_same_property_of_another_layer(self) -> None:
        one, two, camera = self.add("POINT"), self.add("SPOT"), self.add("CAMERA")
        for frame, power in ((10, 100.0), (20, 300.0)):
            one.data.energy = power
            km.insert_property_keyframe(one, "DATA|energy", frame)
        clip = kc.copy_keys(self.scene, {(one.name, "DATA|energy", 10), (one.name, "DATA|energy", 20)}, [one.name])
        pasted, skipped = kc.paste_keys(self.scene, clip, [(one.name, two.name)], 50)
        self.assertEqual((pasted, skipped), ({(two.name, "DATA|energy", 50), (two.name, "DATA|energy", 60)}, False))
        self.assertEqual([key.co.y for key in km.property_fcurves(two, "DATA|energy")[0].keyframe_points], [100.0, 300.0])
        self.assertEqual(kc.paste_keys(self.scene, clip, [(one.name, camera.name)], 50), (set(), True))
        self.assertIsNone(camera.data.animation_data)

    def test_keyframes_fit_a_material_with_another_name(self) -> None:
        self.new_material(self.obj, "Plastic")
        other = self.add("TEXT")
        self.new_material(other, "Gold")
        source, target = self.row(self.obj, gr.MATERIAL, "Color"), self.row(other, gr.MATERIAL, "Color")
        vl.set_property_value(self.obj, source, 0, 0.125)
        km.insert_property_keyframe(self.obj, source, 10)
        clip = kc.copy_keys(self.scene, {(self.obj.name, source, 10)}, [self.obj.name])
        pasted, skipped = kc.paste_keys(self.scene, clip, [(self.obj.name, other.name)], 30)
        self.assertEqual((pasted, skipped), ({(other.name, target, 30)}, False))
        self.assertEqual(km.property_fcurves(other, target)[0].keyframe_points[0].co.y, 0.125)
        self.assertEqual(len(km.property_fcurves(other, target)), 4)
        self.assertEqual(self.frames(self.obj, source), [10])

    # ------------------------------------------------------------ graph

    def test_curves_of_a_light(self) -> None:
        from addon_ae_timeline.core.speed_graph import collect_speed_channels, key_velocities

        light = self.add("POINT")
        for frame, power, red in ((1, 100.0, 0.0), (25, 300.0, 1.0)):
            light.data.energy, light.data.color = power, (red, 0.5, 0.5)
            for row in ("DATA|energy", "DATA|color"):
                km.insert_property_keyframe(light, row, frame)
        shown = [(light.name, "DATA|energy"), (light.name, "DATA|color")]
        channels = gm.collect_graph_channels(self.scene, shown, {(light.name, "DATA|energy", 25)})
        self.assertEqual([(c.prop, c.comp, c.ndims) for c in channels], [("DATA|energy", 0, 1), *(("DATA|color", i, 3) for i in range(3))])
        kd.apply_drag(self.scene, kd.snapshot_curves(self.scene, {(light.name, "DATA|energy", 25)}), 0, 50.0)
        self.assertEqual(km.property_fcurves(light, "DATA|energy")[0].keyframe_points[1].co.y, 350.0)
        gm.set_key_handle(self.scene, channels[0], 0, "R", 9.0, 100.0)
        self.assertEqual(tuple(km.property_fcurves(light, "DATA|energy")[0].keyframe_points[0].handle_right), (9.0, 100.0))
        self.assertTrue(gm.insert_key_on_curve(self.scene, light.name, "DATA|color", 13))
        self.assertEqual(self.frames(light, "DATA|color"), [1, 13, 25])
        speeds = collect_speed_channels(self.scene, shown, set(), 24.0, 1.0, 25.0, 5.0)
        self.assertEqual(len(speeds), 4)
        velocity = key_velocities(self.scene, light.name, "DATA|color", (25,), 24.0)[25]
        self.assertAlmostEqual(velocity["L"].speeds[0], 1.0, places=2)

    def test_the_alpha_of_a_color_is_left_alone(self) -> None:
        self.new_material(self.obj, "Plastic")
        color = self.row(self.obj, gr.MATERIAL, "Color")
        for frame in (1, 20):
            km.insert_property_keyframe(self.obj, color, frame)
        channels = gm.collect_graph_channels(self.scene, [(self.obj.name, color)], set())
        self.assertEqual([c.index for c in channels], [0, 1, 2])
        alpha = [key.co.y for key in km.property_fcurves(self.obj, color)[3].keyframe_points]
        kd.apply_drag(self.scene, kd.snapshot_curves(self.scene, {(self.obj.name, color, 20)}), 3, 0.5)
        curves = km.property_fcurves(self.obj, color)
        self.assertEqual([key.co.y for key in curves[3].keyframe_points], alpha)
        self.assertEqual([round(key.co.x) for key in curves[3].keyframe_points], [1, 23])
        self.assertAlmostEqual(curves[0].keyframe_points[1].co.y, curves[0].keyframe_points[0].co.y + 0.5, places=5)

    # ------------------------------------------------------------ linked files

    def test_what_is_linked_can_only_be_looked_at(self) -> None:
        from addon_ae_timeline.ui import row_parts
        from addon_ae_timeline.ui.layout import compute_layout

        with tempfile.TemporaryDirectory() as folder:
            source = self.add("POINT")
            source.data.name = "Shared Lamp"
            km.insert_property_keyframe(source, "DATA|energy", 10)
            path = str(Path(folder) / "library.blend")
            bpy.data.libraries.write(path, {source.data})
            bpy.data.objects.remove(source)
            bpy.data.lights.remove(bpy.data.lights["Shared Lamp"])
            with bpy.data.libraries.load(path, link=True) as (_there, here):
                here.lights = ["Shared Lamp"]
            light = bpy.data.objects.new("Lamp", here.lights[0])
            self.scene.collection.objects.link(light)
            row = "DATA|energy"
            self.assertEqual(self.names(light, gr.LIGHT), ["Power", "Color", "Radius"])
            self.assertFalse(ch.is_editable(light, row))
            self.assertTrue(ch.is_editable(light, "Position"))
            self.assertFalse(km.insert_property_keyframe(light, row, 20))
            self.assertFalse(km.delete_property_keyframes(light, row))
            self.assertEqual(self.frames(light, row), [10])
            layout = compute_layout(1600.0, 400.0, 0.4)
            layer = base.TestInBlender._layer(light, row)
            parts = {row_parts.part_at(layout, layer, row, x) for x in range(0, int(layout.layer_body.w))}
            self.assertEqual(parts, {None, "PREVIOUS", "NEXT"})
            layer = base.TestInBlender._layer(light)
            parts = {row_parts.part_at(layout, layer, gr.LIGHT, x) for x in range(0, int(layout.layer_body.w))}
            self.assertEqual(parts, {None, "ARROW"})
            bpy.data.objects.remove(light)
            bpy.data.libraries.remove(bpy.data.libraries[0])

    # ------------------------------------------------------------ clicks and keys

    def test_switch_that_hides_the_object(self) -> None:
        """The eye follows at once, when hiding has keyframes and their row is clicked."""
        self.scene.ae_timeline.is_active = True
        self.obj.hide_viewport = False
        self.obj.keyframe_insert("hide_viewport", frame=1)
        timeline = base.Timeline(height=900)
        timeline.state.expanded_layers.add(self.obj.name)
        timeline.state.open_groups[self.obj.name] = {gr.OTHER}
        self.props.sync_scene_layer_visibility(self.scene)
        click = self.clicker(timeline)
        for hidden in (True, False):
            click(self.obj, "OBJECT|hide_viewport", "SWITCH")
            self.assertEqual((self.obj.hide_viewport, self.obj.ae_timeline.enabled), (hidden, not hidden))

    def clicker(self, timeline):
        """click(layer, row, button or number, keys held)"""
        from addon_ae_timeline.core.layer_model import listed_layers
        from addon_ae_timeline.ui import row_parts

        def click(obj, row, part, **keys) -> None:
            layer = next(layer for layer in listed_layers(timeline.context) if layer.name == obj.name)
            layout = timeline.layout
            if row is None:
                x = layout.switch_x[part]
            elif part == "TITLE":
                x = layout.col2_x + 60.0
            else:
                places = range(0, int(layout.layer_body.w))
                x = next(x for x in places if row_parts.part_at(layout, layer, row, x) == part) + 2.0
            y = timeline.row(obj.name, row)
            timeline.move(x, y)
            self.assertEqual(timeline.state.hovered is not None, part != "TITLE")
            timeline.event("LEFTMOUSE", "PRESS", x, y, **keys)
            timeline.event("LEFTMOUSE", "RELEASE", x, y, **keys)

        return click

    def test_arrows_buttons_and_lists(self) -> None:
        light = self.add("SPOT")
        for name in ("Plastic", "Gold"):
            self.new_material(self.obj, name)
        timeline = base.Timeline(height=900)
        click, state = self.clicker(timeline), timeline.state

        def rows(obj):
            return list(base.TestInBlender._layer(obj).properties)

        click(light, None, "ARROW")
        self.assertEqual(rows(light), [gr.TRANSFORM, gr.LIGHT])
        click(light, gr.LIGHT, "ARROW")
        self.assertEqual(rows(light)[2:4], ["DATA|energy", "DATA|color"])
        click(light, None, "ARROW")
        click(light, None, "ARROW")
        self.assertEqual(len(rows(light)), 7)  # it remembers what was open
        click(light, None, "ARROW", ctrl=True)
        click(light, None, "ARROW", ctrl=True)  # opens everything
        self.assertEqual(len(rows(light)), 7 + 5)
        click(light, gr.LIGHT, "LIST")
        self.assertEqual((state.menu_kind, state.menu_layer, state.menu_row), ("LIST", light.name, gr.LIGHT))
        state.close_menu()

        click(self.obj, None, "ARROW")
        click(self.obj, gr.MATERIAL, "LIST")
        entries, menu = self.open_menu(timeline)
        self.assertEqual([entry[0] for entry in entries], ["Plastic", "Gold"])
        item = menu.items[1]
        timeline.move(item.x + 20.0, item.y + 10.0)
        timeline.event("LEFTMOUSE", "PRESS", item.x + 20.0, item.y + 10.0)
        self.assertEqual((self.obj.active_material_index, state.menu_layer), (1, None))

        self.obj.location.x = 4.0
        click(self.obj, gr.TRANSFORM, "BUTTON")
        self.assertEqual(self.obj.location.x, 0.0)
        self.assertEqual(timeline.undo_steps[-1], "AE Timeline: Reset Transform")
        self.obj.hide_select = True
        self.obj.location.x = 4.0
        with self.assertRaises(StopIteration):  # a locked layer has no buttons
            click(self.obj, gr.TRANSFORM, "BUTTON")
        self.assertIsNone(timeline.drag)

    @staticmethod
    def open_menu(timeline):
        from addon_ae_timeline.ui.renderer import open_menu

        return open_menu(timeline.context, timeline.context.region.width, timeline.context.region.height)

    def test_new_material_with_a_click(self) -> None:
        timeline = base.Timeline(height=900)
        click = self.clicker(timeline)
        click(self.obj, None, "ARROW")
        click(self.obj, gr.MATERIAL, "BUTTON")
        self.assertIsNotNone(self.obj.active_material)
        self.assertEqual(len(base.TestInBlender._layer(self.obj).properties), 2 + len(SHADER))

    def test_values_with_a_click(self) -> None:
        camera, light = self.add("CAMERA"), self.add("POINT")
        timeline = base.Timeline(height=900)
        click, state = self.clicker(timeline), timeline.state
        for obj, title in ((camera, gr.CAMERA), (light, gr.LIGHT)):
            click(obj, None, "ARROW")
            click(obj, title, "ARROW")
        click(camera, "DATA|dof.use_dof", "SWITCH")
        self.assertTrue(camera.data.dof.use_dof)
        click(camera, "DATA|dof.use_dof", "SWITCH")
        self.assertFalse(camera.data.dof.use_dof)
        click(light, "DATA|energy", "STOPWATCH")
        self.assertEqual(self.frames(light, "DATA|energy"), [1])
        self.scene.frame_set(12)
        click(light, "DATA|energy", 0)
        self.assertEqual(state.editing_value, (light.name, "DATA|energy", 0))
        state.edit_text = "250"
        timeline.operator._commit_value_edit(timeline.context)
        self.assertEqual((light.data.energy, self.frames(light, "DATA|energy")), (250.0, [1, 12]))
        click(light, "DATA|energy", "KEY")
        self.assertEqual(self.frames(light, "DATA|energy"), [1])

        click(light, "DATA|color", "SWATCH")
        self.assertEqual(state.color_target, (light.name, "DATA|color"))
        self.assertEqual([opener.idname_py() for opener in timeline.popups], ["wm.call_panel"])
        settings = self.scene.ae_timeline
        light.data.color = (0.5, 0.25, 0.125)
        self.assertEqual(tuple(settings.picked_color), (0.5, 0.25, 0.125))
        km.insert_property_keyframe(light, "DATA|color", 1)
        settings.picked_color = (1.0, 0.5, 0.0)
        self.assertEqual((tuple(light.data.color), self.frames(light, "DATA|color")), ((1.0, 0.5, 0.0), [1, 12]))
        state.color_target = ("gone", "DATA|color")
        settings.picked_color = (0.0, 0.0, 0.0)
        self.assertEqual(tuple(light.data.color), (1.0, 0.5, 0.0))

    def test_a_click_on_a_heading_selects_its_properties(self) -> None:
        light = self.add("POINT")
        timeline = base.Timeline(height=900)
        click, state = self.clicker(timeline), timeline.state
        click(light, None, "ARROW")
        rows = {(light.name, row) for row in self.group(light, gr.LIGHT).rows}
        click(light, gr.LIGHT, "TITLE")
        self.assertEqual((state.selected_props, light.select_get()), (rows, True))
        click(light, gr.TRANSFORM, "TITLE", shift=True)
        self.assertEqual(len(state.selected_props), len(rows) + 5)
        click(light, gr.LIGHT, "TITLE", shift=True)
        self.assertEqual(len(state.selected_props), 5)

    def test_shortcuts(self) -> None:
        light = self.add("POINT")
        self.new_material(self.obj, "Plastic")
        color = self.row(self.obj, gr.MATERIAL, "Color")
        timeline = base.Timeline(height=900)
        state, place = timeline.state, (timeline.x(100), 300.0)

        def rows(obj):
            from addon_ae_timeline.core.layer_model import listed_layers

            return next(layer.properties for layer in listed_layers(timeline.context) if layer.name == obj.name)

        def select(*objects):
            timeline.operator._select_layers(timeline.context, list(objects))

        select(light, self.obj)
        timeline.key("T", *place)  # the power of a light, as in After Effects
        self.assertEqual((rows(light), rows(self.obj)), ((gr.LIGHT, "DATA|energy"), ("Opacity",)))
        timeline.key("P", *place, shift=True)
        self.assertEqual((rows(light), rows(self.obj)), (("Position", gr.LIGHT, "DATA|energy"), ("Position", "Opacity")))
        timeline.key("P", *place, shift=True)
        self.assertEqual(rows(self.obj), ("Opacity",))
        timeline.key("T", *place, alt=True, shift=True)
        self.assertEqual((self.frames(light, "DATA|energy"), self.frames(self.obj, "Opacity")), ([1], [1]))
        km.insert_property_keyframe(self.obj, color, 5)
        timeline.key("U", *place)
        self.assertEqual((rows(light), rows(self.obj)), ((gr.LIGHT, "DATA|energy"), ("Opacity", gr.MATERIAL, color)))

        # The arrow of such a heading closes it, then opens all of it
        click = self.clicker(timeline)
        click(light, gr.LIGHT, "ARROW")
        self.assertEqual(rows(light), (gr.LIGHT,))
        click(light, gr.LIGHT, "ARROW")
        self.assertEqual(rows(light), (gr.LIGHT, "DATA|energy", "DATA|color", "DATA|shadow_soft_size"))
        timeline.key("P", *place)
        timeline.key("P", *place)  # again: closed
        self.assertEqual(rows(light), ())
        state.toggle_layer(light.name)
        self.assertEqual(rows(light)[0], gr.TRANSFORM)

    def test_easing_and_deleting_keyframes_of_a_light(self) -> None:
        light = self.add("POINT")
        for frame in (10, 30):
            km.insert_property_keyframe(light, "DATA|energy", frame)
        timeline = base.Timeline(height=900)
        timeline.state.expanded_layers.add(light.name)
        timeline.state.visible_props[light.name] = ("DATA|energy",)
        x, y = timeline.x(30), timeline.row(light.name, "DATA|energy")
        timeline.event("LEFTMOUSE", "PRESS", x, y)
        timeline.event("LEFTMOUSE", "RELEASE", x, y)
        self.assertEqual(timeline.state.selected_keyframes, {(light.name, "DATA|energy", 30)})
        timeline.key("F9", x, y)
        self.assertEqual([key.interpolation for key in km.get_property_keyframes(light, "DATA|energy")], ["LINEAR", "BEZIER"])
        timeline.key("DEL", x, y)
        self.assertEqual(self.frames(light, "DATA|energy"), [10])

    def test_a_selected_property_stands_for_its_keyframes(self) -> None:
        light = self.add("POINT")
        for frame in (10, 30):
            km.insert_property_keyframe(light, "DATA|energy", frame)
            km.insert_property_keyframe(light, "Position", frame)
        timeline = base.Timeline(height=900)
        click, state, place = self.clicker(timeline), timeline.state, (timeline.x(100), 300.0)
        click(light, None, "ARROW")
        click(light, gr.LIGHT, "TITLE")
        timeline.key("RIGHT_ARROW", *place, alt=True)
        self.assertEqual((self.frames(light, "DATA|energy"), self.frames(light, "Position")), ([11, 31], [10, 30]))
        timeline.key("C", *place, ctrl=True)
        self.assertEqual({marker[1:] for marker in state.key_clipboard.markers}, {("DATA|energy", 11), ("DATA|energy", 31)})
        timeline.key("DEL", *place)  # not the light itself, although it is selected too
        self.assertIn(light.name, self.scene.objects)
        self.assertEqual((self.frames(light, "DATA|energy"), self.frames(light, "Position")), ([], [10, 30]))
        steps = len(timeline.undo_steps)
        timeline.key("DEL", *place)  # nothing left to delete
        self.assertEqual((light.name in self.scene.objects, len(timeline.undo_steps)), (True, steps))
        timeline.operator._select_layers(timeline.context, [light])
        timeline.key("DEL", *place)
        self.assertEqual(len(self.scene.objects), 1)

    def test_materials_with_awkward_names(self) -> None:
        for name in ("A", "A|b", 'B "x"|nodes'):
            self.new_material(self.obj, name)
        for index in range(3):
            self.obj.active_material_index = index
            row = self.row(self.obj, gr.MATERIAL, "Roughness")
            vl.change_property(bpy.context, self.obj, row, {0: 0.1 * (index + 1)})
            km.insert_property_keyframe(self.obj, row, 10 + index)
        rough = [round(self.shader(slot.material).inputs["Roughness"].default_value, 3) for slot in self.obj.material_slots]
        self.assertEqual(rough, [0.1, 0.2, 0.3])
        self.assertEqual(self.names(self.obj, gr.OTHER), ["A: Roughness", "A\u00a6b: Roughness"])

    def test_the_selection_forgets_what_is_gone(self) -> None:
        self.obj.modifiers.new("Bevel", "BEVEL")
        self.obj.keyframe_insert('modifiers["Bevel"].width', frame=5)
        row = self.row(self.obj, gr.OTHER, "Bevel: Width")
        timeline = base.Timeline()
        state = timeline.state
        state.selected_props = {(self.obj.name, row), (self.obj.name, "Position")}
        state.selected_keyframes = {(self.obj.name, row, 5)}
        self.obj.modifiers.clear()
        timeline.event("F13", "PRESS", timeline.x(50), 100.0)
        self.assertEqual((state.selected_props, state.selected_keyframes), ({(self.obj.name, "Position")}, set()))


if __name__ == "__main__":
    unittest.main()
