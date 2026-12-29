# SPDX-License-Identifier: GPL-3.0-or-later
"""Read evaluated geometry and transforms from the scene. Everything is in Blender space."""

import bpy
import numpy as np
from mathutils import Matrix


class BakeError(Exception):
    """A problem the user can fix; shown as an error report."""


def _get(coll, attr, n, dtype):
    out = np.empty(n, dtype)
    coll.foreach_get(attr, out)
    return out


def _linear_and_offset(matrix):
    m = np.array(matrix, dtype=np.float64)
    return m[:3, :3], m[:3, 3]


def normalize(v):
    length = np.linalg.norm(v, axis=-1, keepdims=True)
    return np.where(length > 1e-12, v / np.maximum(length, 1e-12), np.array([0.0, 0.0, 1.0]))


def read_mesh(mesh, matrix, corners=False):
    """Triangulated arrays of a mesh with `matrix` applied.

    points (P,3), normals (P,3), tris (T,3).
    With corners=True also loops (T*3) indexing loop_normals (L,3), uv (T*3,2), material (T).
    Quads may be split along the other diagonal on another frame, so anything compared across
    frames has to go through loop indices, never through triangle corners.
    """
    nv = len(mesh.vertices)
    mesh.calc_loop_triangles()
    nt = len(mesh.loop_triangles)
    lin, off = _linear_and_offset(matrix)
    nlin = np.linalg.inv(lin).T if abs(np.linalg.det(lin)) > 1e-18 else np.eye(3)
    points = _get(mesh.vertices, "co", nv * 3, np.float32).reshape(-1, 3) @ lin.T + off
    normals = normalize(_get(mesh.vertex_normals, "vector", nv * 3, np.float32).reshape(-1, 3) @ nlin.T)
    tris = _get(mesh.loop_triangles, "vertices", nt * 3, np.int32).reshape(-1, 3)
    flip = np.linalg.det(lin) < 0  # mirrored objects have inside-out winding
    out = {"points": points, "normals": normals, "tris": tris[:, ::-1] if flip else tris}
    if corners:
        loops = _get(mesh.loop_triangles, "loops", nt * 3, np.int32).reshape(-1, 3)
        if flip:
            loops = loops[:, ::-1]
        loops = loops.ravel()
        cn = _get(mesh.corner_normals, "vector", len(mesh.loops) * 3, np.float32).reshape(-1, 3)
        out["loops"] = loops
        out["loop_normals"] = normalize(cn @ nlin.T)
        layer = next((l for l in mesh.uv_layers if l.active_render), None)
        if layer:
            out["uv"] = _get(layer.uv, "vector", len(mesh.loops) * 2, np.float32).reshape(-1, 2)[loops]
        else:
            out["uv"] = np.zeros((len(loops), 2), np.float32)
        out["material"] = _get(mesh.loop_triangles, "material_index", nt, np.int32)
    return out


def is_empty_fluid_domain(obj, mesh):
    """Outside its cache a liquid domain evaluates to its own bounding cube. That is not liquid."""
    domain = any(m.type == 'FLUID' and m.fluid_type == 'DOMAIN' and m.show_viewport for m in obj.modifiers)
    return (domain and obj.type == 'MESH'
            and len(mesh.vertices) == len(obj.data.vertices)
            and len(mesh.polygons) == len(obj.data.polygons))


def merge_parts(parts):
    parts = [p for p in parts if len(p["tris"])]
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    out = {k: np.concatenate([p[k] for p in parts]) for k in parts[0] if k not in {"tris", "loops"}}
    starts = np.cumsum([0] + [len(p["points"]) for p in parts[:-1]])
    out["tris"] = np.concatenate([p["tris"] + s for p, s in zip(parts, starts)])
    if "loops" in parts[0]:
        starts = np.cumsum([0] + [len(p["loop_normals"]) for p in parts[:-1]])
        out["loops"] = np.concatenate([p["loops"] + s for p, s in zip(parts, starts)])
    return out


def _read_skin(source, mesh, bones):
    """Four strongest bones per vertex of a mesh that an armature deforms. New bones are appended to `bones`.

    A bone is (object, armature, bone name). Vertices without weights follow the object: (object, None, "").
    """
    armature = next((m.object for m in source.modifiers if m.type == 'ARMATURE' and m.show_viewport and m.object
                     and m.use_vertex_groups), None)
    if armature is None and source.parent and source.parent_type == 'ARMATURE':
        armature = source.parent

    def number(key):
        if key not in bones:
            bones.append(key)
        return bones.index(key)

    still = number((source, None, ""))
    of_group = {}
    if armature:
        for group in source.vertex_groups:
            bone = armature.data.bones.get(group.name)
            if bone and bone.use_deform:
                of_group[group.index] = number((source, armature, group.name))
    index = np.full((len(mesh.vertices), 4), still, np.int64)
    weight = np.zeros((len(mesh.vertices), 4))
    weight[:, 0] = 1.0
    for v in mesh.vertices:
        found = sorted(((g.weight, of_group[g.group]) for g in v.groups if g.group in of_group and g.weight > 0), reverse=True)[:4]
        total = sum(w for w, _ in found)
        if total > 1e-6:
            weight[v.index] = 0.0
            for k, (w, bone) in enumerate(found):
                index[v.index, k], weight[v.index, k] = bone, w / total
    return index, weight


def sample_bones(context, bones, start, world_space):
    """(B, 4, 4) movement of the bones of _read_skin since the start. `start` maps objects to their first matrix."""
    depsgraph = context.evaluated_depsgraph_get()
    out = np.empty((len(bones), 4, 4))
    for i, (source, armature, name) in enumerate(bones):
        now = np.array(source.evaluated_get(depsgraph).matrix_world)
        first = start.setdefault(source, now)
        move = np.eye(4)
        if armature:
            rig = armature.evaluated_get(depsgraph)
            place, bone = np.array(rig.matrix_world), rig.pose.bones[name]
            if rig.data.pose_position == 'POSE':
                move = place @ np.array(bone.matrix) @ np.linalg.inv(np.array(bone.bone.matrix_local)) @ np.linalg.inv(place)
        out[i] = move @ now @ np.linalg.inv(first) if world_space else np.linalg.inv(now) @ move @ now
    return out


def shown_as_points(context, targets):
    """Name of a target that consists of loose points and has no faces on this frame, or None."""
    points, solid = set(), set()
    wanted = {o.name_full for o in targets}
    for inst in context.evaluated_depsgraph_get().object_instances:
        source = inst.parent if inst.is_instance else inst.object
        if source is None or source.original.name_full not in wanted:
            continue
        if inst.object.type == 'POINTCLOUD':
            if len(inst.object.data.points):
                points.add(source.original.name)
        elif inst.object.type != 'MESH' or len(inst.object.data.polygons):
            solid.add(source.original.name)
    return min(points - solid, default=None)


def sample_geometry(context, targets, world_space, corners=False, materials=None, bones=None):
    """Merge the evaluated geometry of `targets`, including the instances they generate.

    With a list as `bones`, also read the armature weights as "bone" and "weight" and list the bones there."""
    depsgraph = context.evaluated_depsgraph_get()
    wanted = {o.name_full for o in targets}
    order = {o.name_full: i for i, o in enumerate(targets)}
    parts = []
    for inst in depsgraph.object_instances:
        source = inst.parent if inst.is_instance else inst.object
        if source is None or source.original.name_full not in wanted:
            continue
        ob = inst.object
        # Non-instanced copies of an emitter/instancer that is itself hidden never reach this point.
        try:
            mesh = ob.to_mesh()
        except RuntimeError:
            continue
        if mesh is None:
            continue
        try:
            if len(mesh.polygons) == 0 or is_empty_fluid_domain(ob.original, mesh):
                continue
            matrix = inst.matrix_world.copy()
            if not world_space:
                matrix = source.matrix_world.inverted_safe() @ matrix
            part = read_mesh(mesh, matrix, corners)
            if corners and materials is not None:
                slots = []
                for slot in ob.material_slots:
                    mat = slot.material.original if slot.material else None
                    if mat not in materials:
                        materials.append(mat)
                    slots.append(materials.index(mat))
                if not slots:
                    if None not in materials:
                        materials.append(None)
                    slots = [materials.index(None)]
                part["material"] = np.array(slots, np.int32)[np.clip(part["material"], 0, len(slots) - 1)]
            if bones is not None:
                part["bone"], part["weight"] = _read_skin(source.original, mesh, bones)
            key = (order[source.original.name_full], tuple(inst.persistent_id) if inst.is_instance else ())
            parts.append((key, part))
        finally:
            ob.to_mesh_clear()
    parts.sort(key=lambda p: p[0])  # stable order between frames
    return merge_parts([p for _, p in parts])


def build_mesh(name, points, tris):
    mesh = bpy.data.meshes.new(name)
    n = len(tris)
    mesh.vertices.add(len(points))
    mesh.vertices.foreach_set("co", np.asarray(points, np.float32).ravel())
    mesh.loops.add(n * 3)
    mesh.loops.foreach_set("vertex_index", np.asarray(tris, np.int32).ravel())
    mesh.polygons.add(n)
    mesh.polygons.foreach_set("loop_start", np.arange(n, dtype=np.int32) * 3)
    mesh.polygons.foreach_set("use_smooth", np.ones(n, bool))
    mesh.update(calc_edges=True)
    return mesh


def decimate(context, geo, max_tris):
    """Reduce one frame to at most max_tris with Blender's collapse decimator (best effort)."""
    mesh = build_mesh("avat_decimate", geo["points"], geo["tris"])
    obj = bpy.data.objects.new("avat_decimate", mesh)
    context.scene.collection.objects.link(obj)
    try:
        mod = obj.modifiers.new("Decimate", 'DECIMATE')
        ratio = max_tris / len(geo["tris"])
        result = geo
        for _ in range(4):
            mod.ratio = ratio
            ob_eval = obj.evaluated_get(context.evaluated_depsgraph_get())
            result = read_mesh(ob_eval.to_mesh(), Matrix.Identity(4))
            ob_eval.to_mesh_clear()
            if len(result["tris"]) <= max_tris:
                break
            ratio *= 0.98 * max_tris / len(result["tris"])
        return result
    finally:
        bpy.data.objects.remove(obj)
        bpy.data.meshes.remove(mesh)


def sample_matrices(context, objects):
    depsgraph = context.evaluated_depsgraph_get()
    return np.array([o.evaluated_get(depsgraph).matrix_world for o in objects], np.float64)
