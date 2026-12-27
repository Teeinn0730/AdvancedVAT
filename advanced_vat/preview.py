# SPDX-License-Identifier: GPL-3.0-or-later
"""Decode the written files with geometry nodes, so the preview shows what the engine will show."""

import os

import bpy
import numpy as np

from . import encode
from .sampler import build_mesh

TAG = "advanced_vat_preview"
COLLECTION = "AdvancedVAT Preview"
UV_NAMES = ("VAT_Coord", "VAT_PivotXY", "VAT_PivotZ_Seed")
BONE_UV_NAMES = ("VAT_Bone12", "VAT_Bone34", "VAT_Weight12", "VAT_Weight34")


def _image(folder, filename):
    path = os.path.join(folder, filename)
    # A re-bake may change the size, so drop the old datablock instead of reloading it.
    for img in list(bpy.data.images):
        if img.filepath and os.path.normcase(bpy.path.abspath(img.filepath)) == os.path.normcase(path):
            bpy.data.images.remove(img)
    img = bpy.data.images.load(path)
    img.colorspace_settings.name = 'Non-Color'
    img.alpha_mode = 'CHANNEL_PACKED'
    return img


class _Builder:
    """Tiny expression layer over geometry nodes."""

    def __init__(self, tree):
        self.tree = tree
        self.count = 0

    def node(self, kind, **props):
        n = self.tree.nodes.new(kind)
        n.location = (self.count % 12 * 180, -(self.count // 12) * 260)
        self.count += 1
        for k, v in props.items():
            setattr(n, k, v)
        return n

    def feed(self, socket, value):
        if isinstance(value, bpy.types.NodeSocket):
            self.tree.links.new(value, socket)
        else:
            socket.default_value = value

    def math(self, op, *args):
        n = self.node('ShaderNodeMath', operation=op)
        for s, v in zip(n.inputs, args):
            self.feed(s, v)
        return n.outputs[0]

    def vec(self, op, *args):
        n = self.node('ShaderNodeVectorMath', operation=op)
        for s, v in zip(n.inputs, args):
            self.feed(s, v)
        return n.outputs["Value" if op in {'DOT_PRODUCT', 'LENGTH'} else "Vector"]

    def scale(self, v, s):
        n = self.node('ShaderNodeVectorMath', operation='SCALE')
        self.feed(n.inputs[0], v)
        self.feed(n.inputs["Scale"], s)
        return n.outputs[0]

    def split(self, v):
        n = self.node('ShaderNodeSeparateXYZ')
        self.feed(n.inputs[0], v)
        return n.outputs[0], n.outputs[1], n.outputs[2]

    def join(self, x, y, z=0.0):
        n = self.node('ShaderNodeCombineXYZ')
        for s, v in zip(n.inputs, (x, y, z)):
            self.feed(s, v)
        return n.outputs[0]

    def attribute(self, name):
        n = self.node('GeometryNodeInputNamedAttribute', data_type='FLOAT_VECTOR')
        n.inputs["Name"].default_value = name
        return n.outputs["Attribute"]

    def load(self, image, x, y):
        """Fetch one texel by integer coordinate."""
        w, h = image.size
        uv = self.join(self.math('DIVIDE', self.math('ADD', x, 0.5), w),
                       self.math('DIVIDE', self.math('ADD', y, 0.5), h))
        n = self.node('GeometryNodeImageTexture', interpolation='Closest', extension='EXTEND')
        n.inputs["Image"].default_value = image
        self.feed(n.inputs["Vector"], uv)
        return n.outputs["Color"], n.outputs["Alpha"]

    def transform(self, v, matrix):
        """v @ matrix.T, for a constant 3x3."""
        return self.join(*[self.vec('DOT_PRODUCT', v, tuple(map(float, row))) for row in matrix])


def _rotate(b, q, w, v):
    inner = b.vec('ADD', b.vec('CROSS_PRODUCT', q, v), b.scale(v, w))
    return b.vec('ADD', v, b.scale(b.vec('CROSS_PRODUCT', q, inner), 2.0))


def _rotation(b, info, image, x, y):
    q, w = b.load(image, x, y)
    if not info["signedRotation"]:
        q = b.vec('SUBTRACT', b.scale(q, 2.0), (1.0, 1.0, 1.0))
        w = b.math('SUBTRACT', b.math('MULTIPLY', w, 2.0), 1.0)
    return q, w


def _skinned(b, info, folder, frame, span, lo, axis):
    """Blend of up to four bones, in engine space."""
    position, rotation = _image(folder, info["positionTexture"]), _image(folder, info["rotationTexture"])
    width, rows = float(info["width"]), float(info["rows"])
    rest = b.transform(b.node('GeometryNodeInputPosition').outputs[0], axis)
    layers = [b.split(b.attribute(name)) for name in BONE_UV_NAMES]
    total = (0.0, 0.0, 0.0)
    for k in range(4):
        bone, weight = b.math('ROUND', layers[k // 2][k % 2]), layers[2 + k // 2][k % 2]
        x = b.math('FLOORED_MODULO', bone, width)
        y = b.math('ROUND', b.math('DIVIDE', b.math('SUBTRACT', bone, x), width))
        row = b.math('ADD', y, b.math('MULTIPLY', frame, rows))
        (place, scale), (pivot, _) = b.load(position, x, row), b.load(position, x, b.math('ADD', y, info["frames"] * rows))
        place, pivot = (b.vec('ADD', b.vec('MULTIPLY', v, span), lo) for v in (place, pivot))
        turned = _rotate(b, *_rotation(b, info, rotation, x, row), b.vec('SUBTRACT', rest, pivot))
        moved = b.vec('ADD', place, b.scale(turned, b.math('MULTIPLY', scale, float(info["scaleMax"]))))
        total = b.vec('ADD', total, b.scale(moved, weight))
    return total


def _decoder(name, info, folder, timing):
    tree = bpy.data.node_groups.new(f"AVAT Preview {name}", 'GeometryNodeTree')
    tree.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    tree.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    b = _Builder(tree)
    source, sink = b.node('NodeGroupInput'), b.node('NodeGroupOutput')

    start, step = timing
    frame = b.math('FLOOR', b.math('DIVIDE', b.math('SUBTRACT', b.node('GeometryNodeInputSceneTime').outputs["Frame"],
                                                    float(start)), float(step)))
    frame = b.math('MAXIMUM', b.math('MINIMUM', frame, info["frames"] - 1.0), 0.0)
    lo, hi = np.array(info["posMin"]), np.array(info["posMax"])
    span = np.where(hi - lo > 1e-9, hi - lo, 1.0)
    axis = encode.ENGINES[info["engine"]]
    inverse = np.linalg.inv(axis)
    if info["mode"] == 'BONE':
        place = b.node('GeometryNodeSetPosition')
        tree.links.new(source.outputs[0], place.inputs["Geometry"])
        shown = _skinned(b, info, folder, frame, tuple(map(float, span)), tuple(map(float, lo)), axis)
        b.feed(place.inputs["Position"], b.transform(shown, inverse))
        tree.links.new(place.outputs[0], sink.inputs[0])
        return tree
    x, y, _ = b.split(b.attribute(UV_NAMES[0]))
    x, y = b.math('ROUND', x), b.math('ROUND', y)
    if info["mode"] == 'FLUID':
        color, _ = b.load(_image(folder, info["lutTexture"]), x,
                          b.math('ADD', y, b.math('MULTIPLY', frame, float(info["lutRows"]))))
        index = b.math('ROUND', b.vec('DOT_PRODUCT', color, (255.0, 255.0 * 256, 255.0 * 65536)))
        x = b.math('FLOORED_MODULO', index, float(info["width"]))
        y = b.math('ROUND', b.math('DIVIDE', b.math('SUBTRACT', index, x), float(info["width"])))
    row = b.math('ADD', y, b.math('MULTIPLY', frame, float(info["rows"])))

    color, alpha = b.load(_image(folder, info["positionTexture"]), x, row)
    value = b.vec('ADD', b.vec('MULTIPLY', color, tuple(map(float, span))), tuple(map(float, lo)))

    if info["mode"] == 'RIGID':
        px, py, _ = b.split(b.attribute(UV_NAMES[1]))
        pz, _, _ = b.split(b.attribute(UV_NAMES[2]))
        local = b.vec('SUBTRACT', b.transform(b.node('GeometryNodeInputPosition').outputs[0], axis),
                      b.join(px, py, pz))
        rotated = _rotate(b, *_rotation(b, info, _image(folder, info["rotationTexture"]), x, row), local)
        value = b.vec('ADD', value, b.scale(rotated, b.math('MULTIPLY', alpha, float(info["scaleMax"]))))

    place = b.node('GeometryNodeSetPosition')
    tree.links.new(source.outputs[0], place.inputs["Geometry"])
    b.feed(place.inputs["Offset" if info["mode"] == 'SOFT' else "Position"], b.transform(value, inverse))
    geometry = place.outputs[0]
    if info["mode"] == 'FLUID':
        # Preview only: weld the loose triangles so the viewport shades them smoothly.
        weld = b.node('GeometryNodeMergeByDistance')
        weld.inputs["Distance"].default_value = 1e-5
        smooth = b.node('GeometryNodeSetShadeSmooth')
        tree.links.new(geometry, weld.inputs["Geometry"])
        tree.links.new(weld.outputs[0], smooth.inputs["Geometry"])
        geometry = smooth.outputs[0]
    tree.links.new(geometry, sink.inputs[0])
    return tree


def forget_normals(context, obj):
    """Shade a fluid preview by its own faces. The normals of the exported mesh belong to its scattered rest
    triangles and would show as black and white specks. Call after the export, which needs them."""
    with context.temp_override(object=obj, active_object=obj, selected_objects=[obj], selected_editable_objects=[obj]):
        bpy.ops.mesh.customdata_custom_splitnormals_clear()


def create(context, name, data, materials, info, folder, timing):
    collection = bpy.data.collections.get(COLLECTION) or bpy.data.collections.new(COLLECTION)
    if collection.name not in context.scene.collection.children:
        context.scene.collection.children.link(collection)
    for old in [o for o in collection.objects if o.get(TAG) == name]:
        mesh = old.data
        groups = [m.node_group for m in old.modifiers if m.type == 'NODES' and m.node_group]
        bpy.data.objects.remove(old)
        for block, owner in [(mesh, bpy.data.meshes)] + [(g, bpy.data.node_groups) for g in groups]:
            if block.users == 0:
                owner.remove(block)

    mesh = build_mesh(f"{name}_VAT", data["points"], data["tris"])
    corner = np.asarray(data["tris"]).ravel()
    names = BONE_UV_NAMES if info["mode"] == 'BONE' else UV_NAMES
    # Layer 0 stays free for artwork, VAT data starts at the second channel.
    for layer_name, values in [("UVMap", data["uv"])] + [(n, v[corner]) for n, v in zip(names, data["vat"])]:
        layer = mesh.uv_layers.new(name=layer_name, do_init=False)
        layer.uv.foreach_set("vector", np.asarray(values, np.float32).ravel())
    mesh.uv_layers.active_index = 0
    mesh.uv_layers[0].active_render = True
    for mat in materials:
        mesh.materials.append(mat)
    if data["material"] is not None:
        mesh.polygons.foreach_set("material_index", np.asarray(data["material"], np.int32))
    mesh.normals_split_custom_set(np.asarray(data["corner_normals"], np.float32))
    mesh.update()

    obj = bpy.data.objects.new(f"{name}_VAT", mesh)
    obj[TAG] = name
    collection.objects.link(obj)
    mod = obj.modifiers.new("VAT Decoder", 'NODES')
    mod.node_group = _decoder(name, info, folder, timing)
    return obj
