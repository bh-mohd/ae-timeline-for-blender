"""The material of a layer: the shader that makes up its look, and a first material for objects without one."""

from __future__ import annotations

# Inputs of the shader that the timeline offers; a simpler shader calls them differently
SHADER_INPUTS: tuple[tuple[str, ...], ...] = (
    ("Base Color", "Color"), ("Metallic",), ("Roughness",), ("Emission Strength", "Strength"),
)


def new_material():
    import bpy

    material = bpy.data.materials.new("Material")
    if material.node_tree is None:
        material.use_nodes = True
    return material


def add_material(obj) -> bool:
    """Give an object a new material in its chosen slot, or its first one; False when it is linked from another file."""
    slot = obj.material_slots[obj.active_material_index] if len(obj.material_slots) else None
    holder = obj.data if slot is None or slot.link == "DATA" else obj
    if not holder.is_editable:
        return False
    obj.active_material = new_material()
    return True


def shader_inputs(material) -> list:
    """Color, Metallic, Roughness and Emission of a material, as far as its shader has them."""
    shader = _shader(material)
    if shader is None:
        return []
    found = (next((shader.inputs[name] for name in names if name in shader.inputs), None) for names in SHADER_INPUTS)
    return [socket for socket in found if socket is not None and socket.enabled]


def _shader(material):
    """The first node with a color on the way back from the output of a material."""
    tree = material.node_tree
    output = tree.get_output_node("ALL") if tree is not None else None
    waiting, seen = [output.inputs["Surface"]] if output is not None else [], set()
    while waiting:
        socket = waiting.pop(0)
        node = socket.links[0].from_node if socket.is_linked else None
        if node is None or node in seen:
            continue
        seen.add(node)
        if any(name in node.inputs for name in SHADER_INPUTS[0]):
            return node
        # Mixed shaders, reroutes, and the group that fades a layer
        waiting += [other for other in node.inputs if other.type == "SHADER"]
    return None
