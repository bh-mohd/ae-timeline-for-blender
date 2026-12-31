"""Layer opacity that also shows in renders.

Blender has no object opacity: the alpha of the object colour only shows in the Solid view. A small node
group placed right before the output of the layer's materials reads that alpha, so every object fades on
its own even when several share a material. At 100% the material looks as it did without the group.
"""

from __future__ import annotations

from .materials import new_material

GROUP_NAME = "AE Opacity"
_GROUP_TAG = "ae_timeline_opacity"
_FADEABLE = frozenset({"MESH", "CURVE", "SURFACE", "META", "FONT", "CURVES", "POINTCLOUD"})


def can_fade(obj) -> bool:
    """Only objects with a surface material have an opacity (not lights, cameras, empties...)."""
    return getattr(obj, "type", None) in _FADEABLE


def connect_opacity(obj) -> bool:
    """Make the object's materials follow its opacity; False when one of them cannot be edited."""
    if not can_fade(obj):
        return False
    if not obj.ae_timeline.use_opacity:
        obj.ae_timeline.use_opacity = True
    if not obj.material_slots:
        if not _is_editable(obj.data):
            return False
        obj.data.materials.append(new_material())
    connected = True
    for slot in obj.material_slots:
        if slot.material is None:
            if slot.link == "DATA" and not _is_editable(obj.data):
                connected = False
                continue
            slot.material = new_material()
        connected = _connect_material(slot.material) and connected
    return connected


def unconnected(scene) -> frozenset[tuple[int, int, int]]:
    """What was assigned after the opacity was first used, and does not follow it yet: (object, slot, material).

    0 is for an empty slot or an object without any. Things that cannot be edited are left out.
    """
    found = set()
    for obj in _faded_objects(scene):
        has_room = _is_editable(obj.data)
        if not obj.material_slots and has_room:
            found.add((obj.session_uid, 0, 0))
        for index, slot in enumerate(obj.material_slots):
            material = slot.material
            if material is None:
                if slot.link == "OBJECT" or has_room:
                    found.add((obj.session_uid, index, 0))
            elif _is_editable(material) and _unfaded_outputs(material):
                found.add((obj.session_uid, index, material.session_uid))
    return frozenset(found)


def refresh_opacity(scene, left_alone: frozenset = frozenset()) -> bool:
    """Connect what is ``unconnected``. True when something was: this needs an undo step.

    Blender crashes when it goes back past new data that no step knows about. ``left_alone`` are the ones that an undo
    disconnected: connected again right away, there would be no way back past that step.
    """
    if unconnected(scene) <= left_alone:
        return False
    for obj in _faded_objects(scene):
        connect_opacity(obj)
    return True


def _faded_objects(scene) -> list:
    """Those whose opacity was used, without any linked from another file."""
    return [obj for obj in scene.objects if obj.ae_timeline.use_opacity and obj.is_editable and can_fade(obj)]


def _is_editable(datablock) -> bool:
    return datablock.library is None and datablock.override_library is None


def _unfaded_outputs(material) -> list:
    """The outputs of a material that do not follow the opacity yet. Without a surface there is nothing to fade."""
    def follows(output) -> bool:
        links = output.inputs["Surface"].links
        group = getattr(links[0].from_node, "node_tree", None) if links else None
        return not links or (group is not None and bool(group.get(_GROUP_TAG)))

    tree = material.node_tree
    return [node for node in tree.nodes if node.type == "OUTPUT_MATERIAL" and not follows(node)] if tree is not None else []


def _connect_material(material) -> bool:
    tree = material.node_tree
    outputs = _unfaded_outputs(material)
    if tree is None or (outputs and not _is_editable(material)):
        return False
    for output in outputs:
        surface = output.inputs["Surface"]
        source = surface.links[0].from_socket
        fade = tree.nodes.new("ShaderNodeGroup")
        fade.node_tree = _opacity_group()
        fade.name = fade.label = GROUP_NAME
        fade.location = output.location
        output.location.x += fade.width + 40.0
        tree.links.new(source, fade.inputs[0])
        tree.links.new(fade.outputs[0], surface)
    return True


def _opacity_group():
    import bpy

    for group in bpy.data.node_groups:
        if group.library is None and group.get(_GROUP_TAG):
            return group
    group = bpy.data.node_groups.new(GROUP_NAME, "ShaderNodeTree")
    group[_GROUP_TAG] = True
    group.interface.new_socket("Shader", in_out="INPUT", socket_type="NodeSocketShader")
    group.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    nodes, links = group.nodes, group.links
    names = ("NodeGroupInput", "ShaderNodeObjectInfo", "ShaderNodeBsdfTransparent", "ShaderNodeMixShader", "NodeGroupOutput")
    source, info, clear, mix, output = (nodes.new(name) for name in names)
    info.location, clear.location, source.location = (-220.0, 200.0), (-220.0, -40.0), (-220.0, -160.0)
    output.location = (220.0, 0.0)
    links.new(info.outputs["Alpha"], mix.inputs[0])
    links.new(clear.outputs[0], mix.inputs[1])
    links.new(source.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], output.inputs[0])
    return group
