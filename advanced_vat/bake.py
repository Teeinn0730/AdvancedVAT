# SPDX-License-Identifier: GPL-3.0-or-later
"""Bake pipeline. bake() is a generator so the UI can show progress and cancel between frames."""

import json
import os
import re

import bpy
import numpy as np

from . import emitter, encode, export, image_io, preview, sampler, ssdr
from .sampler import BakeError

TOO_HEAVY = ("{} is too heavy and shows points instead of liquid. "
             "Raise Voxel Size, or press Compute Anyway in the Particle System panel")
MODE_FLUID, MODE_RIGID, MODE_SOFT, MODE_BONE = 'FLUID', 'RIGID', 'SOFT', 'BONE'


def find_targets(context, settings):
    if settings.target == 'COLLECTION':
        if settings.collection is None:
            raise BakeError("Choose a target collection")
        objects = list(settings.collection.all_objects)
    elif settings.mode == MODE_RIGID:
        objects = list(context.selected_objects)
    else:
        objects = [context.active_object] if context.active_object else []
    objects = [o for o in objects if not o.get(preview.TAG)]
    if settings.mode == MODE_RIGID:
        objects = [o for o in objects if o.type == 'MESH' and len(o.data.polygons)]
    objects = [o for o in objects if o.visible_get()]
    for obj in objects:
        if settings.mode != MODE_RIGID and emitter.modifier(obj) and emitter.value(obj, "Render As") == 0:
            raise BakeError(f"{obj.name} shows points, which have no surface. "
                            "Set Render As to Liquid Surface or Mesh in its Render module")
        if settings.mode != MODE_RIGID and emitter.modifier(obj) and emitter.is_blocked(obj):
            raise BakeError(TOO_HEAVY.format(obj.name))
    if not objects:
        raise BakeError("No visible target. Select the pieces, or choose a collection"
                        if settings.mode == MODE_RIGID else "No visible target object")
    return sorted(objects, key=lambda o: o.name_full)


def frame_list(scene, settings):
    return list(range(scene.frame_start, scene.frame_end + 1, settings.frame_step))


def preroll_frames(scene):
    """Simulations only advance one frame at a time from their first frame."""
    starts = [scene.frame_start]
    if scene.rigidbody_world and scene.rigidbody_world.enabled:
        starts.append(scene.rigidbody_world.point_cache.frame_start)
    for obj in scene.objects:
        for mod in obj.modifiers:
            if mod.type == 'PARTICLE_SYSTEM':
                starts.append(int(mod.particle_system.point_cache.frame_start))
            elif mod.type in {'CLOTH', 'SOFT_BODY'}:
                starts.append(mod.point_cache.frame_start)
    return range(min(starts), scene.frame_start)


def play(context, settings):
    """Step the scene; yields the 0-based output index on frames to sample, None otherwise."""
    scene = context.scene
    for frame in preroll_frames(scene):
        scene.frame_set(frame)
        yield None
    wanted = {f: i for i, f in enumerate(frame_list(scene, settings))}
    for frame in range(scene.frame_start, max(wanted) + 1):
        scene.frame_set(frame)
        yield wanted.get(frame)


def total_steps(context, settings):
    solving = settings.bone_iterations + 3 if settings.mode == MODE_BONE and settings.bone_source == 'AUTO' else 0
    return len(preroll_frames(context.scene)) + frame_list(context.scene, settings)[-1] - context.scene.frame_start + 1 + solving


def clean_name(name):
    return re.sub(r'[<>:"/\\|?*\s.]+', "_", name).strip("_") or "VAT"


def _packing(settings):
    """How normals are packed into the position texture, or None when they get a texture of their own."""
    wanted = settings.bake_normals and settings.pack_normals and settings.mode in {MODE_FLUID, MODE_SOFT}
    return encode.PACKING[settings.precision] if wanted else None


def _leftovers(folder, name, files):
    """Textures of an earlier bake with other settings, which this one did not replace."""
    names = [f"{name}_{kind}.{ext}" for kind in ("position", "normal", "rotation", "lut") for ext in ("png", "exr")]
    return [n for n in names if n not in files.values() and os.path.exists(os.path.join(folder, n))]


def _capture_fluid(context, settings, targets, warnings):
    frames, reduced = [], 0
    liquids = [t for t in targets if emitter.modifier(t) and emitter.value(t, "Render As") == 2]
    for index in play(context, settings):
        if index is not None:
            for liquid in liquids:  # keyframed settings can become too heavy on the way
                if emitter.shows_points(liquid, context.evaluated_depsgraph_get()):
                    raise BakeError(TOO_HEAVY.format(liquid.name))
            geo = sampler.sample_geometry(context, targets, settings.space == 'WORLD')
            if geo and settings.limit_triangles and len(geo["tris"]) > settings.max_triangles:
                geo = sampler.decimate(context, geo, settings.max_triangles)
                reduced += 1
            frames.append(geo)
        yield
    if reduced:
        warnings.append(f"{reduced} frame(s) were decimated to the triangle limit")
        peak = max(len(g["tris"]) for g in frames if g)
        if peak > settings.max_triangles:
            warnings.append(f"decimation could only reach {peak} triangles")
    if all(f is not None and len(f["points"]) == len(frames[0]["points"])
           and np.array_equal(f["tris"], frames[0]["tris"]) for f in frames):
        warnings.append("topology never changes; Soft Body mode would be smaller and interpolates")
    return encode.encode_fluid(frames, settings.engine, int(settings.max_texture_size), settings.bake_normals, _packing(settings))


def _capture_soft(context, settings, targets, materials):
    frames, rest, topology = [], None, None
    for index in play(context, settings):
        if index is not None:
            geo = sampler.sample_geometry(context, targets, settings.space == 'WORLD', True, materials)
            if geo is None:
                raise BakeError(f"No geometry on frame {context.scene.frame_current}")
            if rest is None:
                rest, topology = geo, encode.soft_topology(geo)
            elif (len(geo["points"]), len(geo["loop_normals"])) != (len(rest["points"]), len(rest["loop_normals"])):
                raise BakeError(f"Topology changes on frame {context.scene.frame_current}. Use Fluid mode")
            frames.append({"points": geo["points"][topology["vertex"]],
                           "normals": geo["loop_normals"][topology["loop"]]})
        yield
    return encode.encode_soft(frames, rest, topology, settings.engine,
                              int(settings.max_texture_size), settings.bake_normals, _packing(settings))


def _capture_bones(context, settings, targets, materials, warnings):
    rigged, world = settings.bone_source == 'ARMATURE', settings.space == 'WORLD'
    frames, normals, moves, bones, start, rest = [], [], [], [], {}, None
    for index in play(context, settings):
        if index is not None:
            read = bones if rigged and rest is None else None
            geo = sampler.sample_geometry(context, targets, world, True, materials, read)
            if geo is None:
                raise BakeError(f"No geometry on frame {context.scene.frame_current}")
            if rest is None:
                rest = geo
                if rigged and not any(armature for _, armature, _ in bones):
                    raise BakeError("No target is deformed by an armature with vertex groups. Set Bones to Automatic")
            elif len(geo["points"]) != len(rest["points"]) or len(geo["tris"]) != len(rest["tris"]):
                raise BakeError(f"Topology changes on frame {context.scene.frame_current}. Use Fluid mode")
            frames.append(geo["points"])
            if rigged:
                moves.append(sampler.sample_bones(context, bones, start, world))
            else:
                normals.append(geo["normals"])
        yield
    points, corner_normals = rest["points"], rest["loop_normals"][rest["loops"]]
    if rigged:
        moves, index, weight = np.array(moves), rest["bone"], rest["weight"]
        # Bones that always move alike, such as those of clothes on the same rig, are stored once.
        _, first, same = np.unique(np.round(moves.transpose(1, 0, 2, 3).reshape(len(bones), -1), 6), axis=0,
                                   return_index=True, return_inverse=True)
        moves, index = moves[:, first], same.reshape(-1)[index]
        points, corner_normals = encode.bind_pose(points, corner_normals, rest["tris"], moves[0], index, weight)
    else:
        moves, index, weight = yield from ssdr.solve(points, rest["normals"], rest["tris"], frames, normals,
                                                     settings.bone_count, settings.bone_iterations)
    result = encode.encode_bones(points, corner_normals, rest, frames, moves, index, weight,
                                 settings.engine, int(settings.max_texture_size))
    size = np.linalg.norm(np.ptp(frames[0], axis=0))
    if result["info"]["errorMax"] > size * 0.02:
        warnings.append(f"some vertices are up to {result['info']['errorMax']:.3g} away from the original. "
                        + ("Only movement by bones is stored; for other deformation set Bones to Automatic, or use Soft mode"
                           if rigged else "Raise Max Bones, or use Soft mode"))
    return result


def _capture_rigid(context, settings, targets, materials, warnings):
    matrices = []
    pieces = [None] * len(targets)
    rest_index = np.zeros(len(targets), int)
    for index in play(context, settings):
        if index is not None:
            current = sampler.sample_matrices(context, targets)
            matrices.append(current)
            for i, target in enumerate(targets):
                # Rest pose = first frame where the piece has a size (it may be scaled in later).
                if pieces[i] is None and abs(np.linalg.det(current[i][:3, :3])) > 1e-12:
                    geo = sampler.sample_geometry(context, [target], True, True, materials)
                    if geo:
                        pieces[i], rest_index[i] = geo, index
        yield
    keep = [i for i, p in enumerate(pieces) if p]
    if not keep:
        raise BakeError("The selected pieces have no visible geometry")
    result = encode.encode_rigid([pieces[i] for i in keep], np.array(matrices)[:, keep], rest_index[keep],
                                 settings.engine, int(settings.max_texture_size))
    if result["skew"] > 0.01:
        warnings.append("some pieces use non-uniform scale animation, which rigid mode cannot store")
    return result


def write_textures(result, settings, folder, name):
    files = {}
    for kind, tex in result["textures"].items():
        if tex.dtype == np.uint8:
            ext = "png"
            image_io.write_png(os.path.join(folder, f"{name}_{kind}.png"), tex)
        elif settings.precision == 'PNG16':
            ext = "png"
            # Rotations are signed; positions and scale are already 0-1.
            data = tex * 0.5 + 0.5 if kind == "rotation" else tex
            image_io.write_png(os.path.join(folder, f"{name}_{kind}.png"),
                               np.round(np.clip(data, 0, 1) * 65535).astype(np.uint16))
        else:
            ext = "exr"
            image_io.write_exr(os.path.join(folder, f"{name}_{kind}.exr"), tex, settings.precision == 'EXR16')
        files[kind] = f"{name}_{kind}.{ext}"
    return files


def bake(context, settings, outcome):
    """Generator, one step per scene frame. Fills `outcome` with info / folder / warnings / object."""
    scene = context.scene
    if not settings.output_directory:
        raise BakeError("Set an output directory first")
    if settings.output_directory.startswith("//") and not bpy.data.filepath:
        raise BakeError("Save the .blend file first, or use an absolute output directory")
    if context.mode != 'OBJECT':
        raise BakeError("Switch to Object Mode first")
    targets = find_targets(context, settings)
    name = clean_name(settings.asset_name or
                      (settings.collection.name if settings.target == 'COLLECTION' else targets[0].name))
    warnings, materials = [], []
    original_frame = scene.frame_current
    try:
        if settings.mode == MODE_FLUID:
            result = yield from _capture_fluid(context, settings, targets, warnings)
        elif settings.mode == MODE_SOFT:
            result = yield from _capture_soft(context, settings, targets, materials)
        elif settings.mode == MODE_BONE:
            result = yield from _capture_bones(context, settings, targets, materials, warnings)
        else:
            result = yield from _capture_rigid(context, settings, targets, materials, warnings)
    finally:
        scene.frame_set(original_frame)

    folder = os.path.join(bpy.path.abspath(settings.output_directory), name)
    os.makedirs(folder, exist_ok=True)
    files = write_textures(result, settings, folder, name)
    unused = _leftovers(folder, name, files)
    if unused:
        warnings.append(f"No longer used, safe to delete: {', '.join(unused)}")
    info = {
        "generator": "AdvancedVAT", "version": 1, "name": name, "mode": settings.mode,
        "engine": settings.engine, "frames": len(frame_list(scene, settings)),
        "fps": scene.render.fps / scene.render.fps_base / settings.frame_step,
        "signedRotation": settings.precision != 'PNG16', "scaleMax": 1.0,
        "lutWidth": 0, "lutRows": 0, **result["info"],
        "positionTexture": files["position"], "normalTexture": files.get("normal", ""),
        "rotationTexture": files.get("rotation", ""), "lutTexture": files.get("lut", ""),
        "packedNormal": list(_packing(settings) or ()), "mesh": "",
    }
    obj = preview.create(context, name, result["mesh"], materials, info, folder,
                         (scene.frame_start, settings.frame_step))
    if settings.export_mesh:
        info["mesh"] = export.export_mesh(context, obj, folder, name, settings.engine)
    if settings.mode == MODE_FLUID:
        preview.forget_normals(context, obj)
    # Written last: its presence tells importers that the set is complete.
    with open(os.path.join(folder, f"{name}_avat.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2)
    outcome.update(info=info, folder=folder, warnings=warnings, object=obj)


def analyze(context, settings, outcome):
    """Fluid dry run: per-frame triangle counts, to help choosing a budget."""
    targets = find_targets(context, settings)
    original_frame = context.scene.frame_current
    tris, points = [], []
    try:
        for index in play(context, settings):
            if index is not None:
                geo = sampler.sample_geometry(context, targets, True)
                tris.append(len(geo["tris"]) if geo else 0)
                points.append(len(geo["points"]) if geo else 0)
            yield
    finally:
        context.scene.frame_set(original_frame)
    name = targets[0].name if len(targets) == 1 else f"{len(targets)} objects"
    outcome.update(triangles=tris, points=points, target=name)
