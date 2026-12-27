# SPDX-License-Identifier: GPL-3.0-or-later
"""Export the static VAT mesh."""

import os

import bpy

from .sampler import BakeError


def export_mesh(context, obj, folder, name, engine):
    view_layer = context.view_layer
    selected, active = list(context.selected_objects), view_layer.objects.active
    for o in selected:
        o.select_set(False)
    obj.select_set(True)
    view_layer.objects.active = obj
    flipped = False
    try:
        if engine == 'GLTF':
            filename = f"{name}.glb"
            _flip_uvs(obj.data)
            flipped = True
            bpy.ops.export_scene.gltf(
                filepath=os.path.join(folder, filename), export_format='GLB', use_selection=True,
                export_apply=False, export_yup=True, export_normals=True, export_texcoords=True,
                export_materials='PLACEHOLDER', export_animations=False, export_skins=False, export_morph=False)
        else:
            filename = f"{name}.fbx"
            # bake_space_transform puts the axis conversion in the vertices, so the engine object has no
            # rotation or scale and the shader can work in plain object space.
            bpy.ops.export_scene.fbx(
                filepath=os.path.join(folder, filename), use_selection=True, object_types={'MESH'},
                axis_forward='-Z', axis_up='Y', bake_space_transform=True, apply_unit_scale=True,
                use_mesh_modifiers=False, mesh_smooth_type='OFF', use_tspace=False,
                bake_anim=False, add_leaf_bones=False, path_mode='STRIP')
        return filename
    except AttributeError as ex:
        raise BakeError(f"Enable Blender's FBX / glTF add-on to export the mesh ({ex})")
    finally:
        if flipped:
            _flip_uvs(obj.data)
        obj.select_set(False)
        for o in selected:
            o.select_set(True)
        view_layer.objects.active = active


def _flip_uvs(mesh):
    """The glTF exporter writes 1 - v; VAT coordinates must arrive unchanged."""
    for layer in mesh.uv_layers[1:]:
        for item in layer.uv:
            item.vector.y = 1.0 - item.vector.y
