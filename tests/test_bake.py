# SPDX-License-Identifier: GPL-3.0-or-later
"""blender -b --factory-startup -P tests/test_bake.py -- [output folder] [test names...]

Run the names in parallel processes to save time; NAMES below lists them.

Simulates, bakes, then compares the source animation with what the written files decode to.
"""
import json
import os
import shutil
import sys
import time
import tempfile

import bpy
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import advanced_vat
from advanced_vat import bake, encode, sampler

advanced_vat.register()
args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = os.path.abspath(args[0]) if args else tempfile.mkdtemp()
NAMES = args[1:] or ["particles", "particles_png", "particles_exr32", "particles_unreal", "particles_half", "particles_limit",
                     "packing", "slivers", "instances", "points", "mantaflow", "rigid", "soft", "bones", "armature", "errors"]
failures = []


def check(label, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {label} {detail}")
    if not ok:
        failures.append(label)


def reset(end):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if not hasattr(bpy.types.Scene, "advanced_vat"):
        advanced_vat.register()
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, end
    scene.advanced_vat.output_directory = OUT
    return scene


def select(*objects):
    bpy.ops.object.select_all(action='DESELECT')
    for o in objects:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]


def load(folder, name):
    """Read a texture back with Blender's own decoder; row 0 at the bottom."""
    img = bpy.data.images.load(os.path.join(folder, name))
    img.colorspace_settings.name = 'Non-Color'
    img.alpha_mode = 'CHANNEL_PACKED'
    px = np.empty(len(img.pixels), np.float32)
    img.pixels.foreach_get(px)
    px = px.reshape(img.size[1], img.size[0], 4)
    bpy.data.images.remove(img)
    return px


def run(name, **settings):
    s = bpy.context.scene.advanced_vat
    s.asset_name = name
    for k, v in settings.items():
        setattr(s, k, v)
    outcome = {}
    for _ in bake.bake(bpy.context, s, outcome):
        pass
    print("   ", name, {k: outcome["info"][k] for k in ("frames", "elements", "triangles", "width", "rows", "lutWidth", "lutRows")},
          outcome["warnings"])
    return outcome


def read_normals(info, folder, pos):
    """All normals in engine space, laid out like the position texture. Own decoder, not the add-on's."""
    if not info.get("packedNormal"):
        return load(folder, info["normalTexture"])[..., :3] * 2 - 1
    levels, scale, bias = info["packedNormal"]
    code = np.round(pos[..., 3].astype(np.float64) * scale + bias)
    x, y = (v / (levels - 1) * 2 - 1 for v in np.divmod(code, levels))
    z = 1 - abs(x) - abs(y)
    lower = z < 0
    x, y = (np.where(lower, (1 - abs(y)) * np.where(x < 0, -1, 1), x), np.where(lower, (1 - abs(x)) * np.where(y < 0, -1, 1), y))
    return sampler.normalize(np.stack([x, y, z], axis=-1).reshape(-1, 3)).reshape(*pos.shape[:2], 3)


def decode_fluid(outcome):
    """Independent numpy decode, back to Blender space. Returns corner positions and normals per frame."""
    i, folder = outcome["info"], outcome["folder"]
    pos, lut = load(folder, i["positionTexture"]), load(folder, i["lutTexture"])
    nrm = read_normals(i, folder, pos)
    lo, hi = np.array(i["posMin"]), np.array(i["posMax"])
    inv = np.linalg.inv(encode.ENGINES[i["engine"]])
    n = i["triangles"] * 3
    for f in range(i["frames"]):
        rgb = np.round(lut[f * i["lutRows"]:(f + 1) * i["lutRows"]].reshape(-1, 4)[:n, :3] * 255).astype(np.int64)
        idx = rgb @ np.array([1, 256, 65536])
        rows = slice(f * i["rows"], (f + 1) * i["rows"])
        p = pos[rows].reshape(-1, 4)[idx, :3] * (hi - lo) + lo
        yield p @ inv.T, sampler.normalize(nrm[rows].reshape(-1, 3)[idx] @ inv.T)


def write_truth(outcome, frames, normals=None):
    """Source positions, and normals of fluids, in engine space for tests/unity. {output index: (N,3) in Blender space}."""
    axis = encode.ENGINES[outcome["info"]["engine"]]
    with open(os.path.join(outcome["folder"], outcome["info"]["name"] + "_truth.bytes"), "wb") as f:
        f.write(np.int32(len(frames)).tobytes())
        for index, points in frames.items():
            f.write(np.array([index, len(points)], np.int32).tobytes())
            f.write((points @ axis.T).astype(np.float32).tobytes())
            turned = sampler.normalize(normals[index] @ axis.T) if normals else np.zeros((0, 3))
            f.write(np.int32(len(turned)).tobytes())
            f.write(turned.astype(np.float32).tobytes())


TRUTH_FRAMES = (0, 9, 17, 23)


def preview_shading(obj):
    """Part of the corners whose shading normal points away from the face, which shows as black specks."""
    mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    corner, face = np.empty(len(mesh.loops) * 3, np.float32), np.empty(len(mesh.polygons) * 3, np.float32)
    mesh.corner_normals.foreach_get("vector", corner)
    mesh.polygons.foreach_get("normal", face)
    return float(((corner.reshape(-1, 3, 3) * face.reshape(-1, 1, 3)).sum(axis=2) < 0).mean())


def check_fluid(name, target, outcome, tolerance, preview_tolerance=0.0):
    """preview_tolerance, in metres: the preview welds its corners, which can swallow the tiniest droplets."""
    info = outcome["info"]
    scene = bpy.context.scene
    decoded = list(decode_fluid(outcome))
    extent = np.ptp([info["posMin"], info["posMax"]], axis=0).max() / np.linalg.norm(encode.ENGINES[info["engine"]][0])
    worst = worst_n = preview_worst = 0.0
    stale, counts, truth, truth_n, shading = 0, [], {}, {}, []
    for index in bake.play(bpy.context, scene.advanced_vat):
        if index is None:
            continue
        geo = sampler.sample_geometry(bpy.context, [target], True)
        n = len(geo["tris"]) if geo else 0
        counts.append(n)
        if index in TRUTH_FRAMES:
            truth[index] = geo["points"][geo["tris"].ravel()] if n else np.zeros((0, 3))
            truth_n[index] = geo["normals"][geo["tris"].ravel()] if n else np.zeros((0, 3))
        p, nor = decoded[index]
        if n:
            corner = geo["tris"].ravel()
            worst = max(worst, np.abs(p[:n * 3] - geo["points"][corner]).max())
            worst_n = max(worst_n, np.linalg.norm(nor[:n * 3] - geo["normals"][corner], axis=1).max())
        rest = p[n * 3:].reshape(-1, 3, 3)
        stale += int((np.abs(rest - rest[:, :1]) > 0).any(axis=(1, 2)).sum())
        shown = sampler.sample_geometry(bpy.context, [outcome["object"]], True)
        if n:
            a, b = geo["points"], shown["points"]
            shading.append(preview_shading(outcome["object"]))
            preview_worst = max(preview_worst, np.abs(a.min(0) - b.min(0)).max(), np.abs(a.max(0) - b.max(0)).max())
        elif shown is not None:
            preview_worst = max(preview_worst, np.ptp(shown["points"], axis=0).max())
    write_truth(outcome, truth, truth_n)
    print(f"    tris min {min(counts)} max {max(counts)}, extent {extent:.2f}")
    check(f"{name}: topology really changes", len(set(counts)) > 1)
    check(f"{name}: mesh holds the busiest frame", max(counts) == info["triangles"])
    mesh = outcome["object"].data
    rest = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get("co", rest)
    rest = rest.reshape(-1, 3, 3)
    shortest = min(np.linalg.norm(rest[:, i] - rest[:, i - 1], axis=1).min() for i in range(3))
    lo, hi = np.array(info["posMin"]), np.array(info["posMax"])
    turned = rest.reshape(-1, 3) @ encode.ENGINES[info["engine"]].T
    check(f"{name}: mesh has the bounds of the animation", np.abs(turned.min(0) - lo).max() < (hi - lo).max() * 1e-4
          and np.abs(turned.max(0) - hi).max() < (hi - lo).max() * 1e-4)
    check(f"{name}: no triangle an importer would drop", shortest > 0, f"shortest edge {shortest:.2g}")
    check(f"{name}: positions", worst <= extent * tolerance, f"max error {worst:.6f}")
    check(f"{name}: normals", worst_n < (0.047 if info.get("packedNormal") and info["packedNormal"][0] < 100 else 0.02), f"max error {worst_n:.4f}")
    check(f"{name}: unused triangles collapse", stale == 0, f"{stale} stale")
    check(f"{name}: preview is shaded by its own faces", max(shading) < 0.02, f"{max(shading):.3f} of the corners face away")
    check(f"{name}: preview matches", preview_worst <= max(extent * tolerance * 1.5, preview_tolerance), f"bounds error {preview_worst:.6f}")


def spray(end=40, show='SURFACE'):
    """Drops thrown up from 0.12 s on, made with Geometry Nodes: no faces on the first frames, and a new topology on
    every later one. `show`: SURFACE wraps them in a liquid, MESH puts a sphere on each, POINTS leaves them bare."""
    scene = reset(end)
    obj = bpy.data.objects.new("Spray", bpy.data.meshes.new("Spray"))
    scene.collection.objects.link(obj)
    select(obj)
    tree = bpy.data.node_groups.new("Spray", 'GeometryNodeTree')
    tree.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    tree.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')

    def node(kind, *inputs, **props):
        n = tree.nodes.new(kind)
        for k, v in props.items():
            setattr(n, k, v)
        for socket, v in zip([i for i in n.inputs if i.enabled], inputs):
            if isinstance(v, bpy.types.NodeSocket):
                tree.links.new(v, socket)
            elif v is not None:
                socket.default_value = v
        return next(o for o in n.outputs if o.enabled)

    def math(operation, a, b):
        return node('ShaderNodeMath', a, b, operation=operation)

    index = node('GeometryNodeInputIndex')
    now = node('GeometryNodeInputSceneTime')
    birth = math('ADD', math('MULTIPLY', index, 0.001), 0.12)
    age = math('SUBTRACT', now, birth)
    speed = node('FunctionNodeRandomValue', (-1.0, -1.0, 2.0), (1.0, 1.0, 4.0), index, 3, data_type='FLOAT_VECTOR')
    place = node('ShaderNodeVectorMath', speed, None, None, operation='SCALE')
    tree.links.new(age, place.node.inputs["Scale"])
    fall = node('ShaderNodeCombineXYZ', 0.0, 0.0, math('MULTIPLY', math('MULTIPLY', age, age), -4.9))
    points = node('GeometryNodePoints', 1200, node('ShaderNodeVectorMath', place, fall, operation='ADD'), 0.12)
    gone = node('FunctionNodeBooleanMath', math('LESS_THAN', age, 0.0), math('GREATER_THAN', age, 0.75), operation='OR')
    result = node('GeometryNodeDeleteGeometry', points, gone)
    if show == 'MESH':
        ball = node('GeometryNodeMeshIcoSphere', 0.1, 1)
        n = tree.nodes.new('GeometryNodeInstanceOnPoints')
        tree.links.new(result, n.inputs["Points"])
        tree.links.new(ball, n.inputs["Instance"])
        result = n.outputs[0]
    elif show == 'SURFACE':
        volume = tree.nodes.new('GeometryNodePointsToVolume')
        volume.resolution_mode = 'VOXEL_SIZE'
        volume.inputs["Voxel Size"].default_value, volume.inputs["Radius"].default_value = 0.05, 0.12
        tree.links.new(result, volume.inputs["Points"])
        mesh = tree.nodes.new('GeometryNodeVolumeToMesh')
        tree.links.new(volume.outputs[0], mesh.inputs["Volume"])
        smooth = tree.nodes.new('GeometryNodeSetShadeSmooth')
        tree.links.new(mesh.outputs[0], smooth.inputs["Geometry"])
        result = smooth.outputs[0]
    tree.links.new(result, tree.nodes.new('NodeGroupOutput').inputs[0])
    obj.modifiers.new("Spray", 'NODES').node_group = tree
    return scene, obj


def particle_bake(label, precision, tolerance, engine='UNITY', packed=None):
    """packed: None leaves the option as choosing the precision has set it."""
    scene, surface = spray()
    select(surface)
    new = hasattr(scene.advanced_vat, "pack_normals")
    out = run(label, mode='FLUID', precision=precision, engine=engine, **({} if packed is None or not new else {"pack_normals": packed}))
    check_fluid(label, surface, out, tolerance)
    if new:
        expected = precision != 'EXR16' if packed is None else packed
        files = sorted(f for f in os.listdir(out["folder"]) if f.endswith((".png", ".exr")) and f in out["info"].values())
        check(f"{label}: {2 if expected else 3} textures", len(files) == (2 if expected else 3)
              and bool(out["info"]["packedNormal"]) == expected, str(files))
    return out


# Separate, as each takes a while and they can run side by side.
def test_particles(): particle_bake("FluidParticles", 'EXR16', 1 / 3500)
def test_particles_png(): particle_bake("FluidPNG16", 'PNG16', 1 / 60000)
def test_particles_exr32(): particle_bake("FluidEXR32", 'EXR32', 1e-6)
def test_particles_unreal(): particle_bake("FluidUnreal", 'EXR32', 1e-6, 'UNREAL', False)
def test_particles_half(): particle_bake("FluidPackedEXR16", 'EXR16', 1 / 3500, packed=True)


def test_slivers():
    """Fluids contain triangles with coinciding corners; they must survive the engine's importer."""
    points = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 1, 0], [2, 0, 0]], float)
    tris = np.array([[0, 1, 2], [0, 2, 3], [0, 1, 4]])  # fine, two equal corners, all on one line
    full = {"points": points, "tris": tris, "normals": np.tile([0.0, 0, 1], (5, 1))}
    result = encode.encode_fluid([full, None], 'UNITY', 4096, True)
    rest = result["mesh"]["points"]
    check("slivers: mesh fills the bounds of the animation", np.allclose(rest.min(0)[:2], 0) and np.allclose(rest.max(0)[:2], [2, 1]))
    for count, size in ((1, (1, 1, 1)), (2, (3, 1, 2)), (7, (5, 0, 0)), (1000, (4, 2, 0)), (300001, (0.2, 9, 1))):
        lo = np.array([-3.0, 5, 100])
        rest = encode.scatter_triangles(count, lo, lo + size).astype(np.float32).reshape(-1, 3, 3)
        edges = np.linalg.norm(rest - np.roll(rest, 1, axis=1), axis=2)
        area = np.linalg.norm(np.cross(rest[:, 1] - rest[:, 0], rest[:, 2] - rest[:, 0]), axis=1)
        check(f"slivers: {count} triangles in {size} are solid", len(rest) == count and (area > 0.01 * edges.max(axis=1) * edges.min()).all()
              and edges.min() > 1e-4, f"shortest edge {edges.min():.2g}")
        check(f"slivers: {count} triangles stay in the box", np.allclose(rest.min((0, 1)), lo, atol=1e-4)
              and np.allclose(rest.max((0, 1)), lo + size, atol=max(size) * 0.0011))
    check("slivers: the baked frame is untouched", result["textures"]["lut"][0, :9, 0].tolist() == tris.ravel().tolist())


def test_packing():
    """Every direction survives, for each precision and through the number format of its file."""
    rng = np.random.default_rng(1)
    n = sampler.normalize(np.concatenate([rng.normal(size=(200000, 3)), np.eye(3), -np.eye(3),
                                          sampler.normalize(rng.normal(size=(5000, 3)) * (1, 1, 1e-4))]))
    for precision in ("EXR16", "PNG16", "EXR32"):
        packing = encode.PACKING[precision]
        # On the middle of a face the steps form a triangular lattice, whose farthest point is this far off.
        limit = np.degrees(np.sqrt(2) * 2 / (packing[0] - 1)) * 1.01
        alpha = encode.pack_normals(n, packing)
        stored = {"EXR16": lambda a: a.astype(np.float16).astype(float), "EXR32": lambda a: a.astype(np.float32).astype(float),
                  "PNG16": lambda a: np.round(np.clip(a, 0, 1) * 65535) / 65535}[precision](alpha)
        pos = np.zeros((1, len(n), 4))
        pos[0, :, 3] = stored
        back = read_normals({"packedNormal": packing}, "", pos)[0]
        angle = np.degrees(2 * np.arcsin(np.clip(np.linalg.norm(back - n, axis=1) / 2, 0, 1)))
        check(f"packing {precision}: worst angle", angle.max() < limit, f"{angle.max():.2f} of at most {limit:.2f} degrees, average {angle.mean():.2f}")
        check(f"packing {precision}: axes are exact", np.allclose(back[200000:200006], n[200000:200006], atol=1e-6))
    old = np.round((n * 0.5 + 0.5) * 255) / 255 * 2 - 1
    angle = np.degrees(2 * np.arcsin(np.linalg.norm(sampler.normalize(old) - n, axis=1) / 2))
    print(f"RESULT separate texture, for comparison: worst {angle.max():.2f} degrees, average {angle.mean():.2f}")

    # Baking again with other settings names the files that are left over.
    _, surface = spray()
    bpy.context.scene.frame_end = 8
    select(surface)
    shutil.rmtree(os.path.join(OUT, "Switch"), ignore_errors=True)
    first = run("Switch", mode='FLUID', engine='UNITY', precision='EXR16', pack_normals=False)
    second = run("Switch", precision='EXR16', pack_normals=True)
    check("leftover textures are named", not any("safe to delete" in w for w in first["warnings"])
          and any("Switch_normal.png" in w for w in second["warnings"]), str(second["warnings"]))
    third = run("Switch", bake_normals=False)
    check("no normals: nothing is packed", third["info"]["packedNormal"] == [] and third["info"]["normalTexture"] == "")


def test_particles_limit():
    scene, surface = spray()
    select(surface)
    bpy.ops.advanced_vat.analyze()
    found = dict(line.split("\t") for line in scene.advanced_vat.analysis.split("\n"))
    peak = int(found["Peak"].split()[0].replace(",", ""))
    scene.frame_set(1)
    counts = []
    for frame in range(1, scene.frame_end + 1):
        scene.frame_set(frame)
        mesh = surface.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
        mesh.calc_loop_triangles()
        counts.append(len(mesh.loop_triangles))
    check("analysis: matches the meshes", peak == max(counts) and int(found["Peak Frame"]) == counts.index(max(counts)) + 1
          and found["Target"] == surface.name, str(found))
    scene.advanced_vat.mode = 'RIGID'
    bpy.context.view_layer.objects.active = None
    surface.select_set(False)
    scene.advanced_vat.mode = 'FLUID'
    try:
        bpy.ops.advanced_vat.analyze()
    except RuntimeError:
        pass
    check("analysis: a failed run leaves no old result", scene.advanced_vat.analysis == "")
    select(surface)
    scene.advanced_vat.mode = 'FLUID'
    out = run("FluidLimited", engine='GLTF', precision='EXR16', limit_triangles=True, max_triangles=peak // 3)
    check("limit: respected", out["info"]["triangles"] <= peak // 3, f"{out['info']['triangles']} <= {peak // 3}")
    scene.advanced_vat.limit_triangles = False
    check("operator: analyze", bpy.ops.advanced_vat.analyze() == {'FINISHED'}, scene.advanced_vat.analysis)
    check("operator: bake", bpy.ops.advanced_vat.bake() == {'FINISHED'}, scene.advanced_vat.report)
    count = len([o for o in bpy.data.objects if o.get("advanced_vat_preview") == "FluidLimited"])
    check("re-bake replaces the preview", count == 1)


def test_instances():
    """Spheres on points are instances; every one ends up in the bake."""
    scene, obj = spray(24, 'MESH')
    out = run("FluidInstances", mode='FLUID', precision='EXR16', engine='UNITY')
    check("instances: every sphere is there", out["info"]["triangles"] % 20 == 0 and out["info"]["triangles"] > 2000, str(out["info"]["triangles"]))
    check_fluid("FluidInstances", obj, out, 1 / 3500)


def test_points():
    """Points have no surface: refused alone, reported next to a mesh."""
    scene, obj = spray(12, 'POINTS')
    for job in (lambda: run("Bad", mode='FLUID'), lambda: list(bake.analyze(bpy.context, scene.advanced_vat, {}))):
        try:
            job()
            check("points are refused", False)
        except bake.BakeError as ex:
            check("points are refused", "Spray shows points" in str(ex), str(ex))
    both = bpy.data.collections.new("Both")
    scene.collection.children.link(both)
    both.objects.link(obj)
    bpy.ops.mesh.primitive_cube_add()
    both.objects.link(bpy.context.object)
    out = run("PointsAndCube", mode='FLUID', target='COLLECTION', collection=both)
    check("points next to a mesh are reported", sum("Spray shows points" in w for w in out["warnings"]) == 1, str(out["warnings"]))


def test_mantaflow():
    scene = reset(24)
    bpy.ops.mesh.primitive_cube_add(size=4, location=(0, 0, 2))
    domain = bpy.context.object
    d = domain.modifiers.new("Fluid", 'FLUID')
    d.fluid_type = 'DOMAIN'
    ds = d.domain_settings
    ds.domain_type, ds.use_mesh, ds.resolution_max = 'LIQUID', True, 32
    ds.cache_directory, ds.cache_type = tempfile.mkdtemp(), 'ALL'
    ds.cache_frame_start, ds.cache_frame_end = 1, 20  # shorter than the scene: 21-24 have no liquid
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.7, location=(0, 0, 2.8))
    flow = bpy.context.object
    f = flow.modifiers.new("Fluid", 'FLUID')
    f.fluid_type = 'FLOW'
    f.flow_settings.flow_type, f.flow_settings.flow_behavior = 'LIQUID', 'GEOMETRY'
    flow.hide_render = True
    select(domain)
    bpy.ops.fluid.bake_all()
    out = run("FluidMantaflow", mode='FLUID', precision='EXR16', engine='UNITY')
    check_fluid("FluidMantaflow", domain, out, 1 / 3500)


def test_rigid():
    scene = reset(60)
    bpy.ops.mesh.primitive_plane_add(size=20)
    ground = bpy.context.object
    bpy.ops.rigidbody.object_add(type='PASSIVE')
    pieces = []
    rng = np.random.default_rng(3)
    for i in range(48):
        bpy.ops.mesh.primitive_cube_add(size=0.5, location=(i % 4 * 0.55 - 0.8, i // 4 % 4 * 0.55 - 0.8, 1 + i // 16 * 0.6),
                                        rotation=rng.uniform(-0.6, 0.6, 3))
        o = bpy.context.object
        o.scale = rng.uniform(0.5, 1.0, 3)  # non-uniform but constant: still a rigid motion
        bpy.ops.rigidbody.object_add(type='ACTIVE')
        pieces.append(o)
    # A keyframed piece with animated uniform scale that starts invisible, and a mirrored one.
    bpy.ops.mesh.primitive_monkey_add(location=(3, 0, 2))
    monkey = bpy.context.object
    for frame, size in ((1, 0.0), (10, 0.0), (30, 1.5)):
        monkey.scale = (size,) * 3
        monkey.rotation_euler = (frame * 0.05, 0, frame * 0.1)
        monkey.keyframe_insert("scale", frame=frame)
        monkey.keyframe_insert("rotation_euler", frame=frame)
    bpy.ops.mesh.primitive_monkey_add(location=(-3, 0, 1))
    mirrored = bpy.context.object
    mirrored.scale.x = -1
    pieces += [monkey, mirrored]
    for engine, precision, tolerance in (('UNITY', 'EXR16', 1 / 1500), ('UNREAL', 'PNG16', 1 / 15000), ('GLTF', 'EXR32', 1e-5)):
        select(*pieces)
        out = run(f"Rigid{engine.title()}", mode='RIGID', engine=engine, precision=precision)
        ordered = sorted(pieces, key=lambda o: o.name_full)
        extent = np.ptp([out["info"]["posMin"], out["info"]["posMax"]], axis=0).max() / np.linalg.norm(encode.ENGINES[engine][0])
        worst = moved = 0.0
        first, truth = None, {}
        for index in bake.play(bpy.context, scene.advanced_vat):
            if index is None:
                continue
            real = []
            for o in ordered:
                m = np.array(o.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world)
                co = np.empty(len(o.data.vertices) * 3, np.float32)
                o.data.vertices.foreach_get("co", co)
                real.append(co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3])
            real = np.concatenate(real)
            if index in TRUTH_FRAMES:
                truth[index] = real
            e = out["object"].evaluated_get(bpy.context.evaluated_depsgraph_get()).data
            co = np.empty(len(e.vertices) * 3, np.float32)
            e.vertices.foreach_get("co", co)
            shown = co.reshape(-1, 3)
            worst = max(worst, np.abs(shown - real).max())
            first = real if first is None else first
            moved = max(moved, np.abs(real - first).max())
        write_truth(out, truth)
        check(f"Rigid {engine}: pieces move", moved > 0.5, f"{moved:.2f}")
        check(f"Rigid {engine}: preview matches every vertex", worst < extent * tolerance, f"max error {worst:.6f}, extent {extent:.2f}")


def test_soft():
    scene = reset(30)
    bpy.ops.mesh.primitive_cylinder_add(vertices=24)  # hard edges at the caps
    obj = bpy.context.object
    for p in obj.data.polygons:
        p.use_smooth = len(p.vertices) == 4
    obj.data.set_sharp_from_angle(angle=0.6)
    obj.location, obj.rotation_euler = (1, 2, 0.5), (0.3, 0.2, 0)
    obj.shape_key_add(name="Basis")
    key = obj.shape_key_add(name="Bend")
    for v in key.data:
        v.co.x += v.co.z ** 2
    for frame, value in ((1, 0), (30, 1)):
        key.value = value
        key.keyframe_insert("value", frame=frame)
    for space, precision in (('WORLD', 'EXR16'), ('LOCAL', 'PNG16')):
        select(obj)
        out = run(f"Soft{space.title()}", mode='SOFT', engine='UNITY', precision=precision, space=space)
        check(f"Soft {space}: hard edges split", out["info"]["elements"] > len(obj.data.vertices),
              f"{len(obj.data.vertices)} -> {out['info']['elements']}")
        worst, truth = 0.0, {}
        for index in bake.play(bpy.context, scene.advanced_vat):
            if index is None:
                continue
            real = sampler.sample_geometry(bpy.context, [obj], space == 'WORLD')["points"]
            if index in TRUTH_FRAMES:
                truth[index] = real
            shown = sampler.sample_geometry(bpy.context, [out["object"]], True)["points"]
            d = np.linalg.norm(shown[:, None] - real[None], axis=2)
            worst = max(worst, d.min(axis=1).max(), d.min(axis=0).max())
        write_truth(out, truth)
        check(f"Soft {space}: preview matches", worst < 1e-3, f"max error {worst:.6f}")


def decode_bones(outcome):
    """Independent numpy skinning from the written files. Yields corner positions and normals in Blender space."""
    i, folder, mesh = outcome["info"], outcome["folder"], outcome["object"].data
    pos, rot = load(folder, i["positionTexture"]), load(folder, i["rotationTexture"])
    if not i["signedRotation"]:
        rot = rot * 2 - 1
    lo, hi = np.array(i["posMin"]), np.array(i["posMax"])
    axis = encode.ENGINES[i["engine"]]
    inv, unit = np.linalg.inv(axis), axis / np.linalg.norm(axis[0])
    n = len(mesh.loops)

    def read(collection, attribute, width):
        out = np.empty(len(collection) * width, np.float32)
        collection.foreach_get(attribute, out)
        return out.reshape(-1, width).astype(np.float64)

    corner = np.empty(n, np.int32)
    mesh.loops.foreach_get("vertex_index", corner)
    rest, normal = read(mesh.vertices, "co", 3)[corner] @ axis.T, read(mesh.corner_normals, "vector", 3) @ unit.T
    uv = [read(layer.uv, "vector", 2) for layer in mesh.uv_layers][1:]
    bone, weight = np.round(np.concatenate(uv[:2], axis=1)).astype(int), np.concatenate(uv[2:4], axis=1)
    check(f"{i['name']}: weights", np.allclose(weight.sum(axis=1), 1, atol=1e-4) and weight.min() >= 0 and bone.max() < i["elements"])

    def rows(tex, f):
        return tex[f * i["rows"]:(f + 1) * i["rows"]].reshape(-1, 4).astype(np.float64)[bone]

    pivot = rows(pos, i["frames"])[..., :3] * (hi - lo) + lo
    for f in range(i["frames"]):
        p, q = rows(pos, f), rows(rot, f)
        q /= np.linalg.norm(q, axis=-1, keepdims=True)

        def turn(v):
            c = 2 * np.cross(q[..., :3], v)
            return v + q[..., 3:] * c + np.cross(q[..., :3], c)

        moved = p[..., :3] * (hi - lo) + lo + turn(rest[:, None] - pivot) * p[..., 3:] * i["scaleMax"]
        yield ((moved * weight[..., None]).sum(axis=1) @ inv.T,
               sampler.normalize((turn(np.repeat(normal[:, None], 4, axis=1)) * weight[..., None]).sum(axis=1) @ inv.T))


def check_bones(out, targets, position, degrees):
    """Files, preview and source against each other. `position` is the largest error allowed, in metres."""
    info, name = out["info"], out["info"]["name"]
    world = bpy.context.scene.advanced_vat.space == 'WORLD'
    decoded, truth = list(decode_bones(out)), {}
    corner = np.empty(len(out["object"].data.loops), np.int32)
    out["object"].data.loops.foreach_get("vertex_index", corner)
    worst = average = shown_off = angle = 0.0
    for index in bake.play(bpy.context, bpy.context.scene.advanced_vat):
        if index is None:
            continue
        real = sampler.sample_geometry(bpy.context, targets, world, True, [])
        shown = sampler.sample_geometry(bpy.context, [out["object"]], True)["points"]
        p, n = decoded[index]
        off = np.linalg.norm(p - real["points"][corner], axis=1)
        worst, average = max(worst, off.max()), average + off.mean() / info["frames"]
        shown_off = max(shown_off, np.abs(shown[corner] - p).max())
        cos = (n * real["loop_normals"][real["loops"]]).sum(axis=1)
        angle = max(angle, np.degrees(np.arccos(np.clip(cos, -1, 1))).mean())
        if index in TRUTH_FRAMES:
            truth[index] = shown
    write_truth(out, truth)
    extent = np.ptp([info["boundsMin"], info["boundsMax"]], axis=0).max() / np.linalg.norm(encode.ENGINES[info["engine"]][0])
    check(f"{name}: preview shows what the files hold", shown_off < extent / 5000, f"{shown_off:.6f}")
    check(f"{name}: close to the source", worst < position, f"largest {worst:.5f}, average {average:.5f} m")
    check(f"{name}: normals", angle < degrees, f"average on the worst frame {angle:.2f} degrees")
    check(f"{name}: reported error is right", abs(info["errorMax"] - worst) < extent / 1000, f"{info['errorMax']:.5f}")


def test_bones():
    reset(30)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=40, y_subdivisions=40, size=2)
    cloth = bpy.context.object
    for p in cloth.data.polygons:
        p.use_smooth = True
    wave = cloth.modifiers.new("Wave", 'WAVE')
    wave.height, wave.width, wave.narrowness, wave.speed, wave.time_offset = 0.25, 0.6, 2.5, 0.08, -40
    for frame, x in ((1, 0.0), (30, 2.0)):
        cloth.location.x, cloth.rotation_euler.z = x, x * 0.6
        cloth.keyframe_insert("location", frame=frame)
        cloth.keyframe_insert("rotation_euler", frame=frame)
    select(cloth)
    soft = run("BoneSoftTwin", mode='SOFT', engine='UNITY', precision='EXR16', space='WORLD')
    shutil.rmtree(soft["folder"])
    for name, engine, precision, space in (("BoneCloth", 'UNITY', 'EXR16', 'WORLD'), ("BoneLocal", 'UNITY', 'PNG16', 'LOCAL'),
                                           ("BoneUnreal", 'UNREAL', 'EXR32', 'WORLD')):
        select(cloth)
        out = run(name, mode='BONE', engine=engine, precision=precision, space=space, bone_source='AUTO', bone_count=48)
        check_bones(out, [cloth], 0.03, 5.0)
    texels = [o["info"]["width"] * o["info"]["rows"] * o["info"]["frames"] for o in (soft, out)]
    check("bones: fewer texels than Soft", texels[1] * 20 < texels[0], f"{texels[0]:,} -> {texels[1]:,}")

    # A still object and a tiny one have hardly anything to split.
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.object
    cube.rotation_euler.x = 0.5
    cube.keyframe_insert("rotation_euler", frame=1)
    cube.rotation_euler.x = 2.0
    cube.keyframe_insert("rotation_euler", frame=30)
    out = run("BoneCube", mode='BONE', engine='UNITY', precision='EXR32', space='WORLD', bone_count=64)
    check_bones(out, [cube], 1e-4, 0.1)
    check("bones: one is enough for a rigid object", out["info"]["elements"] == 1, str(out["info"]["elements"]))


def test_armature():
    reset(30)
    bpy.ops.object.armature_add(location=(1, 0, 0), rotation=(0, 0, 0.5))
    rig = bpy.context.object
    bpy.ops.object.mode_set(mode='EDIT')
    edit = rig.data.edit_bones
    edit[0].name, edit[0].head, edit[0].tail = "B0", (0, 0, 0), (0, 0, 1)
    for k in (1, 2):
        new = edit.new(f"B{k}")
        new.head, new.tail, new.parent = (0, 0, k), (0, 0, k + 1), edit[f"B{k - 1}"]
    bpy.ops.object.mode_set(mode='OBJECT')
    bodies = []
    for name, radius in (("Body", 0.3), ("Coat", 0.4)):
        bpy.ops.mesh.primitive_cylinder_add(vertices=20, radius=radius, depth=3, location=(1, 0, 1.5), rotation=(0, 0, 0.5))
        obj = bpy.context.object
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.mesh.subdivide(number_cuts=6)
        bpy.ops.object.mode_set(mode='OBJECT')
        for p in obj.data.polygons:
            p.use_smooth = True
        obj.data.set_sharp_from_angle(angle=0.6)
        for k in range(3):
            group = obj.vertex_groups.new(name=f"B{k}")
            for v in obj.data.vertices:
                w = max(0.0, 1 - abs(v.co.z + 1 - k))
                if w:
                    group.add([v.index], w * 0.7, 'REPLACE')  # not normalized
        obj.modifiers.new("Armature", 'ARMATURE').object = rig
        obj.name = name
        bodies.append(obj)
    bpy.ops.mesh.primitive_cube_add(size=0.3)  # held by a bone, not skinned
    hat = bpy.context.object
    hat.parent, hat.parent_type, hat.parent_bone = rig, 'BONE', "B2"
    # Posed on the first frame already, so the bake has to recover the bind pose.
    for frame, turn in ((1, 0.4), (15, -0.7), (30, 0.6)):
        for k in range(3):
            bone = rig.pose.bones[f"B{k}"]
            bone.rotation_mode = 'XYZ'
            bone.rotation_euler = (turn * k / 2, turn * 0.6, 0.2 * k)
            bone.keyframe_insert("rotation_euler", frame=frame)
        rig.location.x = 1 + turn
        rig.keyframe_insert("location", frame=frame)
        rig.pose.bones["B2"].scale = (1 + turn * 0.4,) * 3
        rig.pose.bones["B2"].keyframe_insert("scale", frame=frame)
    group = bpy.data.collections.new("Character")
    bpy.context.scene.collection.children.link(group)
    for o in (*bodies, hat):
        group.objects.link(o)
    targets = sorted((*bodies, hat), key=lambda o: o.name_full)
    settings = {"mode": 'BONE', "bone_source": 'ARMATURE', "target": 'COLLECTION', "collection": group}
    out = run("BoneArmature", engine='UNITY', precision='EXR16', space='WORLD', **settings)
    # Blender rebuilds normals from the bent faces. Skinned normals, here and in every engine, are only close to that.
    check_bones(out, targets, 0.004, 8.0)
    check("armature: shared bones are stored once", out["info"]["elements"] <= 4, str(out["info"]["elements"]))
    out = run("BoneArmaturePNG", engine='UNITY', precision='PNG16', space='WORLD', **settings)
    check_bones(out, targets, 0.0005, 8.0)
    select(bodies[0])
    out = run("BoneArmatureLocal", engine='GLTF', precision='EXR32', space='LOCAL', **{**settings, "target": 'SELECTION'})
    check_bones(out, [bodies[0]], 0.0001, 8.0)
    select(hat)
    try:
        run("BoneNone", mode='BONE', bone_source='ARMATURE', target='SELECTION')
        check("armature: asks for a rig", False)
    except bake.BakeError as ex:
        check("armature: asks for a rig", "Automatic" in str(ex), str(ex))


def test_errors():
    reset(5)
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.object
    mod = cube.modifiers.new("Subsurf", 'SUBSURF')
    for frame, level in ((1, 1), (3, 2)):
        mod.levels = level
        mod.keyframe_insert("levels", frame=frame)
    try:
        run("Bad", mode='SOFT')
        check("soft mode rejects changing topology", False)
    except bake.BakeError as ex:
        check("soft mode rejects changing topology", "Fluid" in str(ex), str(ex))
    try:
        encode.layout(3_000_000, 200, 8192, "Lookup")
        check("oversized textures are refused", False)
    except bake.BakeError as ex:
        check("oversized textures are refused", True, str(ex))


try:
    for test in NAMES:
        print("==", test)
        globals()["test_" + test]()
except Exception:
    import traceback
    traceback.print_exc()
    failures.append("exception")
print("RESULT", "FAILED: " + ", ".join(failures) if failures else "ALL PASSED", OUT)
sys.exit(bool(failures))
