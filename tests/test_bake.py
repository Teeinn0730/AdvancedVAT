# SPDX-License-Identifier: GPL-3.0-or-later
"""blender -b --factory-startup -P tests/test_bake.py -- [output folder] [test names...]

Run the names in parallel processes to save time: particles mantaflow rigid soft errors
    emission shapes motion collision emitter_vat emitter_speed sliders guard gizmo look playback old_file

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
from advanced_vat import bake, emitter, encode, sampler

advanced_vat.register()
args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = os.path.abspath(args[0]) if args else tempfile.mkdtemp()
NAMES = args[1:] or ["particles", "particles_png", "particles_exr32", "particles_unreal", "particles_half", "particles_limit", "packing", "slivers", "mantaflow", "rigid", "soft", "bones", "armature", "errors", "emission", "shapes", "motion", "collision",
                     "emitter_vat", "emitter_speed", "sliders", "guard", "gizmo", "look", "playback", "smooth", "dissolve", "names", "old_file"]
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


def particle_surface():
    """A liquid that starts late, so that the first frames are empty, and changes its topology on every frame."""
    scene, obj = new_emitter(40, **{"Rate": 0.0, "Burst Count": 60, "Burst Time": 0.12, "Burst Cycles": 20, "Burst Interval": 0.05,
                                    "Lifetime Min": 0.7, "Lifetime Max": 0.8, "Render As": 2, "Voxel Size": 0.05})
    select(obj)
    return scene, obj


def particle_bake(label, precision, tolerance, engine='UNITY', packed=None):
    """packed: None leaves the option as choosing the precision has set it."""
    scene, surface = particle_surface()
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
    _, surface = particle_surface()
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
    scene, surface = particle_surface()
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


def new_emitter(end=24, preset='FOUNTAIN', fps=24, **values):
    scene = reset(end)
    scene.render.fps = fps
    obj = emitter.create(bpy.context, preset)
    emitter.set_inputs(obj, **{k.replace("_", " "): v for k, v in values.items()})
    return scene, obj


# One unmoving-forces particle recipe: everything random is switched off.
PLAIN = {"Gravity": 0.0, "Speed Min": 2.0, "Speed Max": 2.0, "Lifetime Min": 100.0, "Lifetime Max": 100.0,
         "Size Min": 0.1, "Size Max": 0.1, "Radius": 0.0, "Angle": 0.0, "Use Size Curve": False}


def cloud(obj):
    """World positions and attributes of the points on the current frame."""
    for inst in bpy.context.evaluated_depsgraph_get().object_instances:
        if inst.object.type == 'POINTCLOUD' and inst.object.original == obj or (inst.parent and inst.parent.original == obj):
            data, m = inst.object.data, np.array(inst.matrix_world)
            n, out = len(data.points), {}
            for name in ("position", "velocity", "age", "lifetime", "start_size", "size", "id", "color"):
                a = data.attributes[name]
                field, width = {'FLOAT_VECTOR': ("vector", 3), 'FLOAT_COLOR': ("color", 4)}.get(a.data_type, ("value", 1))
                buf = np.empty(n * width, np.int32 if a.data_type == 'INT' else np.float32)
                a.data.foreach_get(field, buf)
                out[name] = buf.reshape(-1, width) if width > 1 else buf
            out["position"] = out["position"] @ m[:3, :3].T + m[:3, 3]
            return out
    return {"position": np.zeros((0, 3)), "id": np.zeros(0, int), "age": np.zeros(0)}


def simulate(scene, obj, end=None):
    frames = {}
    for frame in range(scene.frame_start, (end or scene.frame_end) + 1):
        scene.frame_set(frame)
        frames[frame] = cloud(obj)
    return frames


def test_emission():
    scene, obj = new_emitter(49, **{**PLAIN, "Rate": 100.0})
    runs = simulate(scene, obj)
    count = [len(runs[f]["id"]) for f in (1, 25, 49)]
    check("rate: 100 per second", count == [0, 100, 200], str(count))
    check("ids are unique", len(set(runs[49]["id"])) == 200)
    again = simulate(scene, obj)
    check("replay is identical", all(np.array_equal(runs[f]["position"], again[f]["position"]) for f in runs))
    emitter.set_inputs(obj, **{"Rate": 10.0, "Seed": 5})
    changed = simulate(scene, obj)
    check("changed settings apply on replay", len(changed[49]["id"]) == 20, str(len(changed[49]["id"])))
    emitter.set_inputs(obj, **{"Rate": 1000.0, "Max Particles": 150})
    check("max particles", len(simulate(scene, obj)[49]["id"]) == 150)

    scene, obj = new_emitter(73, **{**PLAIN, "Rate": 0.0, "Duration": 1.0, "Looping": False, "Burst Count": 10,
                                    "Burst Time": 0.25, "Burst Cycles": 3, "Burst Interval": 0.25})
    runs = simulate(scene, obj)
    count = [len(runs[f]["id"]) for f in (7, 8, 14, 20, 73)]
    check("bursts: 3 cycles, once", count == [0, 10, 20, 30, 30], str(count))
    emitter.set_inputs(obj, Looping=True)
    check("bursts: repeat when looping", len(simulate(scene, obj)[73]["id"]) == 90)
    emitter.set_inputs(obj, **{"Looping": False, "Rate": 100.0, "Burst Count": 0})
    check("rate stops after the duration", len(simulate(scene, obj)[73]["id"]) == 100)

    scene, obj = new_emitter(73, **{**PLAIN, "Rate": 100.0, "Lifetime Min": 0.5, "Lifetime Max": 1.0})
    last = simulate(scene, obj)[73]
    check("lifetime: particles die", 60 <= len(last["id"]) <= 90 and (last["age"] <= last["lifetime"]).all(), str(len(last["id"])))


def test_shapes():
    bpy_count = {"Rate": 0.0, "Burst Count": 4000, "Speed Min": 0.0, "Speed Max": 0.0}

    def born(**extra):
        scene, obj = new_emitter(2, **{**PLAIN, **bpy_count, **extra})
        return simulate(scene, obj)[2]["position"]

    r = np.linalg.norm(born(Shape=1, Radius=2.0, **{"Radius Thickness": 0.0}), axis=1)
    check("sphere shell", np.abs(r - 2).max() < 1e-3)
    p = born(Shape=1, Radius=2.0, **{"Radius Thickness": 1.0})
    r = np.linalg.norm(p, axis=1)
    check("sphere volume is even", r.max() < 2.001 and abs((r < 1).mean() - 0.125) < 0.02 and np.abs(p.mean(0)).max() < 0.08, f"{(r < 1).mean():.3f}")
    check("hemisphere", born(Shape=2, Radius=2.0)[:, 2].min() > -1e-4)
    p = born(Shape=3, **{"Box Size": (1.0, 2.0, 3.0)})
    check("box", np.allclose(np.ptp(p, axis=0), (1, 2, 3), atol=0.02), str(np.ptp(p, axis=0)))

    # Part of the way around. Angles are in turns of the whole circle.
    def turns(p):
        return np.arctan2(p[:, 1], p[:, 0]) / (2 * np.pi) % 1.0

    for shape in range(3):
        p = born(Shape=shape, Radius=1.0, Arc=90.0, **{"Radius Thickness": 0.5})
        t, r = turns(p), np.linalg.norm(p, axis=1)
        check(f"{emitter.SHAPES[shape][1]}: arc and thickness", t.max() < 0.2501 and np.histogram(t, 5, (0, 0.25))[0].min() > 700
              and 0.499 < r.min() < 0.52 and 0.98 < r.max() < 1.001, f"turns {t.min():.3f} to {t.max():.3f}, radius {r.min():.3f} to {r.max():.3f}")
    t = turns(born(Radius=1.0, **{"Arc Spread": 0.25}))
    check("arc spread: four places", np.allclose(np.unique(np.round(t, 4) % 1), (0, 0.25, 0.5, 0.75)), str(np.unique(np.round(t, 4) % 1)))
    t = np.sort(turns(born(Radius=1.0, Arc=180.0, **{"Arc Mode": 3})))
    check("burst spread: even", np.allclose(np.diff(t), 0.5 / 4000, atol=2e-5), f"{np.diff(t).min():.6f} to {np.diff(t).max():.6f}")
    for mode, speed in ((1, 0.8), (1, -0.8), (2, 0.8)):
        scene, obj = new_emitter(49, **{**PLAIN, "Rate": 100.0, "Speed Min": 0.0, "Speed Max": 0.0, "Radius": 1.0, "Arc": 180.0,
                                        "Arc Mode": mode, "Arc Speed": speed})
        c = simulate(scene, obj)[49]
        travel = (2.0 - c["age"]) * speed
        expected = travel % 1.0 if mode == 1 else 1.0 - np.abs(travel % 2.0 - 1.0)
        off = np.abs(turns(c["position"]) * 2 - expected)
        off = np.minimum(off, np.abs(off - 1) if mode == 1 else off)
        check(f"arc {emitter.ARC_MODES[mode][1]}, speed {speed}", len(off) > 150 and off.max() < 2e-3, f"off by {off.max():.5f} of the arc")

    scene, obj = new_emitter(2, **{**PLAIN, **bpy_count, "Radius": 0.5, "Angle": 30.0, "Speed Min": 2.0, "Speed Max": 2.0})
    v = simulate(scene, obj)[2]["velocity"]
    lean = np.degrees(np.arccos(np.clip(v[:, 2] / 2, -1, 1)))
    check("cone angle and speed", 29 < lean.max() < 30.1 and np.allclose(np.linalg.norm(v, axis=1), 2, atol=1e-3), f"{lean.max():.2f}")

    # Two quads, one three times larger, seen from a moved and rotated emitter.
    scene, obj = new_emitter(2, **{**PLAIN, **bpy_count, "Speed Min": 1.0, "Speed Max": 1.0})
    mesh = bpy.data.meshes.new("areas")
    mesh.from_pydata([(0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1), (2, 0, 1), (5, 0, 1), (5, 1, 1), (2, 1, 1)], [], [(0, 1, 2, 3), (4, 5, 6, 7)])
    area = bpy.data.objects.new("areas", mesh)
    scene.collection.objects.link(area)
    obj.location, obj.rotation_euler = (3, 2, 1), (0.4, 0.2, 1.0)
    emitter.set_inputs(obj, **{"Shape": 4, "Shape Object": area})
    c = simulate(scene, obj)[2]
    p = c["position"]
    on = (p[:, 2] > 0.999) & (p[:, 2] < 1.05) & (((p[:, 0] >= -1e-3) & (p[:, 0] < 1.001)) | ((p[:, 0] > 1.999) & (p[:, 0] < 5.001)))
    share = (p[:, 0] > 1.5).mean()
    check("mesh: on the surface, by area", on.all() and abs(share - 0.75) < 0.03, f"{on.mean():.3f} on, share {share:.3f}")
    check("mesh: along the normals", np.allclose(c["velocity"], (0, 0, 1), atol=1e-3), str(c["velocity"][0]))


def test_motion():
    burst = {"Rate": 0.0, "Burst Count": 50}
    scene, obj = new_emitter(49, **{**PLAIN, **burst, "Gravity": 1.0, "Speed Min": 10.0, "Speed Max": 10.0})
    c = simulate(scene, obj)[49]
    exact = 10 * c["age"] - 0.5 * 9.81 * c["age"] ** 2
    error = np.abs(c["position"][:, 2] - exact).max()
    check("gravity follows the parabola", error < 0.01, f"max error {error:.3f} m after 2 s")
    check("gravity: speed", np.allclose(c["velocity"][:, 2], 10 - 9.81 * c["age"], atol=1e-2))
    emitter.set_inputs(obj, Gravity=0.0, Drag=1.5)
    c = simulate(scene, obj)[49]
    check("drag decays exponentially", np.allclose(c["velocity"][:, 2], 10 * np.exp(-1.5 * c["age"]), rtol=1e-3))
    emitter.set_inputs(obj, Drag=0.0, Force=(3.0, 0.0, 0.0))
    c = simulate(scene, obj)[49]
    check("constant force", np.allclose(c["velocity"][:, 0], 3 * c["age"], atol=1e-2))

    scene, obj = new_emitter(49, 'BURST', **{"Use Noise": True})
    a = simulate(scene, obj)[49]["position"]
    emitter.set_inputs(obj, **{"Use Noise": False})
    b = simulate(scene, obj)[49]["position"]
    moved = np.linalg.norm(a - b, axis=1)
    check("noise pushes particles around", 0.05 < moved.mean() < 5 and np.isfinite(a).all(), f"mean {moved.mean():.2f} m")

    scene, obj = new_emitter(25, **{**PLAIN, **burst, "Lifetime Min": 2.0, "Lifetime Max": 2.0, "Use Size Curve": True, "Use Color Ramp": True})
    curve = obj.modifiers[0].node_group.nodes["Size Curve"].mapping
    while len(curve.curves[0].points) > 2:
        curve.curves[0].points.remove(curve.curves[0].points[1])
    curve.curves[0].points[0].location, curve.curves[0].points[1].location = (0, 1), (1, 0)
    curve.update()
    c = simulate(scene, obj)[25]
    check("size curve", np.allclose(c["size"], 0.1 * (1 - c["age"] / 2), atol=2e-3))
    check("color ramp", np.ptp(c["color"][:, 0]) < 0.05 and 0.1 < c["color"][0, 0] < 0.55, str(c["color"][0]))
    emitter.set_inputs(obj, **{"Use Speed Curve": True})
    slow = simulate(scene, obj)[25]["position"][:, 2].mean()
    check("speed curve", slow < c["position"][:, 2].mean() * 0.95)

    # A moving emitter: world particles stay behind, local ones follow.
    for space, spread in ((0, 4.0), (1, 0.0)):
        scene, obj = new_emitter(25, **{**PLAIN, "Rate": 240.0, "Speed Min": 0.0, "Speed Max": 0.0, "Space": space})
        for frame, x in ((1, 0.0), (25, 4.0)):
            obj.location.x = x
            obj.keyframe_insert("location", frame=frame)
        for curve in obj.animation_data.action.fcurves:
            for k in curve.keyframe_points:
                k.interpolation = 'LINEAR'
        x = np.sort(simulate(scene, obj)[25]["position"][:, 0])
        check(f"space {emitter.SPACES[space][1]}", abs(np.ptp(x) - spread) < 0.05 and x.max() < 4.01, f"x {x.min():.2f} to {x.max():.2f}")
        if space == 0:
            check("moving emitter leaves no gaps", np.diff(x).max() < 0.12, f"largest gap {np.diff(x).max():.3f}")


def test_collision():
    values = {**PLAIN, "Rate": 0.0, "Burst Count": 300, "Gravity": 1.0, "Shape": 3, "Box Size": (1.5, 1.5, 0.0), "Speed Min": 0.0,
              "Speed Max": 0.0, "Use Collision": True, "Bounce": 0.5, "Friction": 0.2}
    scene, obj = new_emitter(97, **values)
    obj.location.z = 2
    walls = bpy.data.collections.new("walls")
    scene.collection.children.link(walls)
    bpy.ops.mesh.primitive_plane_add(size=4)
    plane = bpy.context.object
    scene.collection.objects.unlink(plane)
    walls.objects.link(plane)
    emitter.set_inputs(obj, Colliders=walls)
    runs = simulate(scene, obj)
    low = min(r["position"][:, 2].min() for r in runs.values() if len(r["id"]))
    check("floor: nothing gets through", low > 0.05 - 1e-3, f"lowest centre {low:.4f}, radius 0.05")
    after = max(runs[f]["position"][:, 2].max() for f in range(22, 34))
    check("floor: bounces back to about a quarter of the height", abs(after - 0.54) < 0.08, f"{after:.2f}, ideal 0.54")
    still = np.abs(runs[97]["position"] - runs[90]["position"]).max()
    check("floor: comes to rest", still < 1e-3, f"moved {still:.5f}")

    plane.rotation_euler.y = 0.5
    normal = np.array([np.sin(0.5), 0, np.cos(0.5)])
    runs = simulate(scene, obj, 60)
    last = runs[60]["position"]
    height = min((p[np.abs(p[:, 0]) < 1.6] @ normal).min(initial=9) for p in (r["position"] for r in runs.values()))
    check("slope: slides down without sinking in", height > 0.045 and last[:, 0].mean() > 1, f"clearance {height:.4f}, x {last[:, 0].mean():.2f}")

    plane.rotation_euler.y = 0
    emitter.set_inputs(obj, **{"Kill on Hit": True})
    check("kill on hit", len(simulate(scene, obj, 30)[30]["id"]) == 0)

    # Fast particles inside a closed box, from a transformed emitter.
    bpy.ops.mesh.primitive_cube_add(size=4)
    box = bpy.context.object
    scene.collection.objects.unlink(box)
    walls.objects.link(box)
    walls.objects.unlink(plane)
    obj.location, obj.rotation_euler = (0.5, 0.2, 0), (0.3, 0.8, 0)
    emitter.set_inputs(obj, **{"Kill on Hit": False, "Shape": 1, "Radius": 0.1, "Speed Min": 20.0, "Speed Max": 40.0, "Bounce": 0.9})
    runs = simulate(scene, obj, 60)
    out = np.abs(runs[60]["position"]).max(1) > 2.001
    check("closed box holds fast particles", out.mean() <= 0.01, f"{out.sum()} of {len(out)} escaped")


def test_emitter_vat():
    scene, obj = new_emitter(24, **{"Rate": 300.0, "Render As": 0})
    select(obj)
    try:
        run("Bad", mode='FLUID')
        check("points are refused with advice", False)
    except bake.BakeError as ex:
        check("points are refused with advice", "Render As" in str(ex), str(ex))
    emitter.set_inputs(obj, **{"Render As": 2, "Curvature Smooth": 1.0})
    check("operator: set up VAT", bpy.ops.advanced_vat.particles_to_vat() == {'FINISHED'} and scene.advanced_vat.asset_name == obj.name)
    scene.frame_set(15)  # baking has to start over wherever the timeline is
    check_fluid("EmitterFluid", obj, run("EmitterFluid", precision='EXR16', engine='UNITY'), 1 / 3500)
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, location=(5, 0, 0))
    piece = bpy.context.object
    emitter.set_inputs(obj, **{"Render As": 1, "Mesh Object": piece, "Rate": 60.0})
    select(obj)
    out = run("EmitterMesh", precision='EXR16', engine='UNITY')
    check_fluid("EmitterMesh", obj, out, 1 / 3500)


def slider(mod, name):
    ui = mod.id_properties_ui(emitter.identifiers(mod)[name]).as_dict()
    return ui["soft_min"], ui["soft_max"], ui["min"], ui["max"]


def test_sliders():
    scene, obj = new_emitter(5, **{"Render As": 2})
    mod = emitter.modifier(obj)
    wrong = [n for _, inputs in emitter.MODULES.values() for n, kind, _, low, high in inputs
             if low is not None and not np.allclose(slider(mod, n)[:2], (low, high))]
    check("sliders: dragging is limited", not wrong, str(wrong))
    typed = [n for _, inputs in emitter.MODULES.values() for n, kind, _, low, high in inputs
             if low is not None and not (slider(mod, n)[2] < -1e6 and slider(mod, n)[3] > 1e6)]
    check("sliders: typing is not", not typed, str(typed))
    outside = [n for k, (_, _, values) in emitter.PRESETS.items() for n, v in values.items()
               for _, inputs in emitter.MODULES.values() for m, _, _, low, high in inputs
               if m == n and low is not None and not low <= v <= high]
    check("sliders: presets lie inside", not outside, str(outside))
    emitter.set_inputs(obj, **{"Voxel Size": 0.025})
    scene.frame_set(1)
    scene.frame_set(3)
    check("typed value is kept", abs(emitter.value(obj, "Voxel Size") - 0.025) < 1e-6)

    # A file saved by 0.2.0, with its wide sliders.
    for item in mod.node_group.interface.items_tree:
        if item.item_type == 'SOCKET' and item.name == "Voxel Size":
            item.min_value, item.max_value = 0.001, 10.0
    path, name = os.path.join(OUT, "old.blend"), obj.name
    check("old file: starts wide", np.isclose(slider(mod, "Voxel Size")[0], 0.001))
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    obj = bpy.data.objects[name]
    check("old file: limited on load", np.isclose(slider(emitter.modifier(obj), "Voxel Size")[0], 0.03))
    check("old file: values kept", abs(emitter.value(obj, "Voxel Size") - 0.025) < 1e-6)


def test_guard():
    def shown(obj):
        depsgraph = bpy.context.evaluated_depsgraph_get()
        return "points" if emitter.shows_points(obj, depsgraph) else "liquid" if len(obj.evaluated_get(depsgraph).data.polygons) else "nothing"

    def play(scene, last=12):
        for frame in range(1, last + 1):
            scene.frame_set(frame)

    # The estimate against real peaks: never far below, and the count itself close.
    for label, preset, values, last in (("fountain", 'FOUNTAIN', {}, 72), ("burst", 'BURST', {}, 30),
                                        ("cycles", 'BURST', {"Burst Count": 100, "Burst Cycles": 4, "Burst Interval": 0.25}, 30),
                                        ("looping bursts", 'BURST', {"Burst Count": 50, "Looping": True, "Duration": 0.5}, 96)):
        scene, obj = new_emitter(last, preset, **values)
        ids = emitter.identifiers(emitter.modifier(obj))
        guess = emitter._peak_particles(emitter._Numbers, lambda n: emitter.modifier(obj)[ids[n]])
        real = max(len(c["id"]) for c in simulate(scene, obj).values())
        check(f"estimate {label}: particle count", 0.93 * real <= guess <= 1.8 * real, f"{guess:.0f} for {real}")
    scene, obj = new_emitter(72, **{"Render As": 2, "Voxel Size": 0.02, "Use Size Curve": False})
    play(scene, 72)
    real = len(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.polygons)
    guess = emitter.liquid_cost(obj)
    check("estimate: faces", 0.9 * real < guess < 2 * real, f"{guess:.0f} for {real}")

    import time
    scene, obj = new_emitter(24, **{"Render As": 2})
    play(scene)
    check("normal liquid is computed", shown(obj) == "liquid" and emitter.level(emitter.liquid_cost(obj)) == "Light")
    t = time.perf_counter()
    emitter.set_inputs(obj, **{"Voxel Size": 0.001})
    bpy.context.view_layer.update()
    check("dangerous: points, at once", shown(obj) == "points" and time.perf_counter() - t < 1 and emitter.is_blocked(obj), f"{time.perf_counter() - t:.2f} s")
    check("dangerous: level", emitter.level(emitter.liquid_cost(obj)) == "Dangerous", f"{emitter.liquid_cost(obj) / 1e6:.0f} M faces")
    check("curvature is off by default", emitter.value(obj, "Curvature Smooth") == 0.0)
    emitter.set_inputs(obj, **{"Curvature Smooth": 1.0})
    slow = emitter.seconds(obj, 1e6)
    emitter.set_inputs(obj, **{"Curvature Smooth": 0.0})
    check("estimate: curvature takes longer", slow > emitter.seconds(obj, 1e6) > 0)
    emitter.set_inputs(obj, **{"Curvature Smooth": 1.0})
    select(obj)
    try:
        run("Bad", mode='FLUID')
        check("dangerous: bake refuses", False)
    except bake.BakeError as ex:
        check("dangerous: bake refuses", "Compute Anyway" in str(ex))

    # Just past the limit, light enough to really compute here because only a few frames have passed.
    emitter.set_inputs(obj, **{"Voxel Size": 0.0055})
    bpy.context.view_layer.update()
    check("past the limit: blocked", shown(obj) == "points", f"{emitter.liquid_cost(obj) / 1e6:.2f} M")
    check("compute anyway", bpy.ops.advanced_vat.compute_anyway() == {'FINISHED'})
    bpy.context.view_layer.update()
    check("compute anyway: liquid", shown(obj) == "liquid" and not emitter.is_blocked(obj))
    emitter.set_inputs(obj, **{"Voxel Size": 0.004})
    bpy.context.view_layer.update()
    check("heavier than approved: blocked again", shown(obj) == "points" and emitter.is_blocked(obj))
    emitter.set_inputs(obj, **{"Voxel Size": 0.0055})
    bpy.ops.advanced_vat.protect_again()
    bpy.context.view_layer.update()
    check("protect again", shown(obj) == "points")

    # Panel and nodes have to agree right around the limit.
    agree = True
    for voxel in np.linspace(0.0055, 0.0061, 9):
        emitter.set_inputs(obj, **{"Voxel Size": float(voxel)})
        bpy.context.view_layer.update()
        agree &= (shown(obj) == "points") == emitter.is_blocked(obj)
    check("panel and nodes agree", agree)

    # Keyframes can make it heavy half way through.
    emitter.set_inputs(obj, **{"Voxel Size": 0.07})
    mod = emitter.modifier(obj)
    path = f'["{emitter.identifiers(mod)["Voxel Size"]}"]'
    for frame, voxel in ((1, 0.07), (10, 0.07), (12, 0.001)):
        emitter.set_inputs(obj, **{"Voxel Size": voxel})
        mod.keyframe_insert(path, frame=frame)
    scene.frame_set(1)
    try:
        run("Bad", mode='FLUID')
        check("keyframed danger: bake refuses", False)
    except bake.BakeError as ex:
        check("keyframed danger: bake refuses", "Compute Anyway" in str(ex))


def test_gizmo():
    from advanced_vat import gizmo
    placed = {"Rate": 0.0, "Burst Count": 4000, "Speed Min": 0.0, "Speed Max": 0.0}
    for index, extra in ((0, {"Radius": 0.7}), (1, {"Radius": 1.3}), (2, {"Radius": 0.9}), (0, {"Radius": 0.7, "Arc": 70.0}),
                         (1, {"Radius": 1.3, "Arc": 200.0, "Radius Thickness": 0.4}), (2, {"Radius": 0.9, "Arc": 120.0}), (3, {"Box Size": (1.0, 2.0, 3.0)})):
        name = emitter.SHAPES[index][1]
        scene, obj = new_emitter(2, **{**PLAIN, **placed, "Shape": index, **extra})
        obj.location, obj.rotation_euler = (1, 2, 3), (0.3, 0.5, 0.9)
        born = simulate(scene, obj)[2]["position"]
        lines = np.array(gizmo.world_lines(obj, bpy.context.evaluated_depsgraph_get()))
        inverse = np.linalg.inv(np.array(obj.matrix_world))
        born, lines = (p @ inverse[:3, :3].T + inverse[:3, 3] for p in (born, lines))
        if index == 0:
            lines = lines[np.abs(lines[:, 2]) < 1e-4]  # particles start on the lower disc
        if index == 3:
            lines = lines[np.abs(lines[:, 2]) < 1.5001]  # without the arrow
        error = max(np.abs(born.min(0) - lines.min(0)).max(), np.abs(born.max(0) - lines.max(0)).max())
        check(f"outline {name}, arc {extra.get('Arc', 360.0):.0f}: encloses the particles exactly", error < 0.06, f"off by {error:.3f}")
    # The side lines of the cone are the paths of its outermost particles.
    scene, obj = new_emitter(2, **{**PLAIN, "Rate": 0.0, "Burst Count": 4000, "Radius": 0.5, "Angle": 30.0, "Radius Thickness": 0.0})
    v = simulate(scene, obj)[2]["velocity"][0]
    lines = np.array(gizmo.shape_lines('CONE', 0.5, 30.0, 0.0, (1, 1, 1)))
    side = next(b - a for a, b in lines.reshape(-1, 2, 3) if abs(a[2] - b[2]) > 0.1)
    check("outline Cone: angle", abs(side[2] / np.linalg.norm(side) - v[2] / np.linalg.norm(v)) < 1e-3)
    bpy.ops.mesh.primitive_monkey_add(location=(4, 0, 0))
    source = bpy.context.object
    emitter.set_inputs(obj, **{"Shape": 4, "Shape Object": source})
    lines = np.array(gizmo.world_lines(obj, bpy.context.evaluated_depsgraph_get()))
    check("outline Mesh Surface: around the source", abs(lines[:, 0].mean() - 4) < 0.5, f"{len(lines) // 2} edges")
    emitter.set_inputs(obj, **{"Shape Object": None})
    check("outline Mesh Surface: nothing chosen", gizmo.world_lines(obj, bpy.context.evaluated_depsgraph_get()) == [])


def test_look():
    from advanced_vat import look
    from mathutils import Euler

    def rendered(scene, name):
        scene.render.engine, scene.cycles.samples, scene.cycles.use_denoising = 'CYCLES', 16, False
        scene.cycles.transparent_max_bounces = 64  # the default 8 turns piles of transparent particles black
        scene.render.resolution_x, scene.render.resolution_y, scene.render.film_transparent = 160, 120, True
        scene.render.filepath = os.path.join(OUT, name + ".png")
        scene.render.image_settings.color_mode = 'RGBA'
        bpy.ops.render.render(write_still=True)
        return load(OUT, name + ".png")

    # Color and alpha reach the picture, for every kind of particle.
    for kind in ('POINTS', 'SURFACE'):
        scene, obj = new_emitter(12, 'BURST', **{"Burst Count": 60, "Size Min": 0.5, "Size Max": 0.5, "Speed Min": 1.0, "Speed Max": 2.0,
                                                 "Use Color Ramp": True, "Use Size Curve": False})
        obj.advanced_vat_render = kind
        camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
        camera.location, camera.rotation_euler = (0, -8, 0), (np.pi / 2, 0, 0)
        light = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", 'SUN'))
        light.rotation_euler, light.data.energy = (0.9, 0, 0), 4
        for o in (camera, light):
            scene.collection.objects.link(o)
        scene.camera = camera
        for frame in range(1, 13):
            scene.frame_set(frame)
        ramp = emitter.modifier(obj).node_group.nodes["Color Ramp"].color_ramp.elements
        cover = {}
        for alpha in (1.0, 0.4, 0.0):
            for e in ramp:
                e.color = (1.0, 0.05, 0.05, alpha)
            image = rendered(scene, f"look_{kind}_{alpha}")
            cover[alpha] = image[..., 3].sum()
            if alpha == 1.0:
                seen = image[image[..., 3] > 0.5]
                check(f"{kind}: color shows", len(seen) > 50 and seen[:, 0].mean() > seen[:, 1].mean() * 2, str(seen.mean(0).round(2)))
        check(f"{kind}: alpha fades", cover[0.0] < 1 < cover[0.4] < cover[1.0] * 0.9, str({k: round(float(v)) for k, v in cover.items()}))

    # The user's material is never replaced.
    scene, obj = new_emitter(3)
    mine = bpy.data.materials.new("Mine")
    emitter.set_inputs(obj, Material=mine)
    emitter.match_material(obj)
    check("own material is kept", emitter.value(obj, "Material") == mine)


def test_playback():
    from advanced_vat import playback
    state = playback._state

    def settle(limit=60):
        """Let the clock run until nothing is left to replay. Returns the number of replays started."""
        started, original = [], playback.replay
        playback.replay = lambda scene: (started.append(1), original(scene))
        try:
            for _ in range(limit):
                bpy.context.view_layer.update()
                playback.tick()
                if state.changed is None and not playback.is_replaying():
                    bpy.context.view_layer.update()
                    if not state.dirty:
                        break
                time.sleep(0.01)
        finally:
            playback.replay = original
        return len(started)

    def look(obj):
        return playback.stats(bpy.context, obj)

    def cloud(obj):
        for i in bpy.context.evaluated_depsgraph_get().object_instances:
            if i.object.type == 'POINTCLOUD' and i.parent and i.parent.original == obj:
                p = np.empty(len(i.object.data.points) * 3, np.float32)
                i.object.data.points.foreach_get("co", p)
                matrix = np.array(i.matrix_world)
                return p.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]

    def from_start(scene, frame):
        for f in range(1, frame + 1):
            scene.frame_set(f)

    def fresh(**values):
        scene, obj = new_emitter(60, **values)
        playback._on_load()
        from_start(scene, 40)
        settle()
        return scene, obj

    # Resimulate: the same particles as playing from the start, on the same frame.
    scene, obj = fresh()
    before = cloud(obj)
    emitter.set_inputs(obj, **{"Speed Min": 9.0, "Speed Max": 9.0, "Rate": 90.0})
    count = settle()
    after = cloud(obj)
    from_start(scene, 40)
    check("resimulate: equals playing from the start", count == 1 and scene.frame_current == 40 and len(after) != len(before)
          and np.array_equal(after, cloud(obj)), f"{count} replays, {len(before)} -> {len(after)} particles")
    points = emitter.modifier(obj).node_group.nodes["Speed Curve"].mapping
    emitter.set_inputs(obj, **{"Use Speed Curve": True})
    settle()
    before = cloud(obj)
    points.curves[0].points[1].location = (1.0, 0.9)
    points.update()
    emitter.modifier(obj).node_group.update_tag()
    check("resimulate: speed curve", settle() == 1 and not np.allclose(before, cloud(obj)))
    obj.location.x = 3
    check("resimulate: moved emitter", settle() == 1 and cloud(obj)[:, 0].mean() > 2)
    emitter.set_inputs(obj, **{"Voxel Size": 0.2, "Use Color Ramp": True, "Use Size Curve": False})
    check("resimulate: looks need no replay", settle() == 0)
    scene.advanced_vat.resimulate = False
    settle()
    emitter.set_inputs(obj, Gravity=-1.0)
    off = settle()
    scene.advanced_vat.resimulate = True
    check("resimulate: off waits, on catches up", off == 0 and settle() == 1)

    # Animated values change on every frame. That must not start replays, new keyframes must.
    scene, obj = new_emitter(60)
    mod = emitter.modifier(obj)
    path = f'["{emitter.identifiers(mod)["Rate"]}"]'
    for frame, rate in ((1, 10.0), (60, 200.0)):
        mod[emitter.identifiers(mod)["Rate"]] = rate
        mod.keyframe_insert(path, frame=frame)
        obj.location.x = frame / 20
        obj.keyframe_insert("location", frame=frame)
    playback._on_load()
    from_start(scene, 20)
    settle()
    replays = 0
    for frame in range(21, 41):
        scene.frame_set(frame)
        state.dirty = True
        replays += settle()
    check("resimulate: animation does not trigger it", replays == 0, f"{replays} replays")
    obj.animation_data.action.fcurves[0].keyframe_points[1].co.y += 50
    state.dirty = True
    check("resimulate: an edited keyframe does", settle() == 1)

    # Liquids: only the last frame is wrapped, with the same result.
    scene, obj = fresh(**{"Render As": 2, "Voxel Size": 0.04})
    start = time.perf_counter()
    from_start(scene, 40)
    emitter.set_inputs(obj, Seed=5)
    settle()
    vertices = evaluated_points(obj)
    numbers = look(obj)
    start = time.perf_counter()
    emitter.set_inputs(obj, Seed=6)
    settle()
    fast = time.perf_counter() - start
    emitter.set_inputs(obj, Seed=5)
    settle()
    scene.advanced_vat.resimulate = False
    scene.frame_set(1)
    emitter.set_inputs(obj, Seed=6)
    start = time.perf_counter()
    from_start(scene, 40)
    slow = time.perf_counter() - start
    emitter.set_inputs(obj, Seed=5)
    from_start(scene, 40)
    check("liquid: same surface as playing", len(vertices) > 1000 and vertices.shape == evaluated_points(obj).shape
          and np.allclose(vertices, evaluated_points(obj)), f"{len(vertices)} vertices, replay {fast:.2f} s, playing {slow:.2f} s")
    obj.advanced_vat_render = 'POINTS'
    bpy.context.view_layer.update()
    dots = look(obj)
    check("stats: liquid and points agree", numbers.count == dots.count > 100 and abs(numbers.fastest - dots.fastest) < 1e-3, str(dots[:3]))
    obj.advanced_vat_render = 'MESH'
    emitter.set_inputs(obj, **{"Mesh Object": bpy.data.objects.new("Bit", bpy.data.meshes.new_from_object(cube_object()))})
    bpy.context.view_layer.update()
    check("stats: mesh copies are counted", look(obj).count == dots.count, str(look(obj)[:3]))
    scene.advanced_vat.show_bounds = True
    spans = []
    for kind in ('POINTS', 'SURFACE', 'MESH'):
        obj.advanced_vat_render = kind
        bpy.context.view_layer.update()
        spans.append(np.ptp(look(obj).bounds, axis=0))
    check("bounds: all three kinds agree", np.ptp(spans, axis=0).max() < 0.35, str(np.round(spans, 2).tolist()))

    # Transport.
    scene, obj = fresh()
    settings = scene.advanced_vat
    settings.playback_time = 20 / 24
    there = cloud(obj)
    from_start(scene, 21)
    check("seek back", scene.frame_current == 21 and np.array_equal(there, cloud(obj)))
    playback.stop(scene)
    settings.playback_time = 50 / 24
    there = cloud(obj)
    from_start(scene, 51)
    check("seek ahead", scene.frame_current == 51 and np.array_equal(there, cloud(obj)) and abs(settings.playback_time - 50 / 24) < 1e-4)
    # Dragging the time shows stored frames, and never outdated ones.
    def truth(frames):
        """The particles on these frames when everything is computed again from the start."""
        emitter.modifier(obj).node_group.update_tag()
        emitter.set_inputs(obj, Seed=emitter.value(obj, "Seed"))
        bpy.context.view_layer.update()
        scene.frame_set(1)
        out = {}
        for f in range(1, max(frames) + 1):
            scene.frame_set(f)
            if f in frames:
                out[f] = cloud(obj)
        return out

    def matches(label, prepare, visits=(48, 30, 12, 40, 5, 55), quick=False):
        prepare()
        got, stepped = {}, []
        count = lambda s, d=None: stepped.append(s.frame_current)
        bpy.app.handlers.frame_change_post.append(count)
        for f in visits:
            settings.playback_time = (f - 1) / 24
            while playback.is_replaying():
                playback.tick()
            got[f] = cloud(obj)
        bpy.app.handlers.frame_change_post.remove(count)
        good = truth(visits)
        ok = all(np.array_equal(got[f], good[f]) for f in visits)
        check(f"drag time, {label}", ok and (not quick or len(stepped) == len(visits)),
              f"{len(stepped)} frames set for {len(visits)} visits")
        playback._on_load()
        playback.stop(scene)

    def play_to(frame):
        playback.stop(scene)
        settings.playback_time = (frame - 1) / 24
        while playback.is_replaying():  # in slices, when the computer is busy
            playback.tick()

    collider = cube_object()
    collider.scale, collider.location = (4, 4, 0.2), (0, 0, -0.5)
    walls = bpy.data.collections.new("Walls")
    walls.objects.link(collider)
    emitter.set_inputs(obj, **{"Use Collision": True, "Colliders": walls})
    settle()

    def deform():
        for v in collider.data.vertices:
            v.co.z += 2.0
        collider.data.update()
        bpy.context.view_layer.update()

    def parent():
        obj.parent = holder = bpy.data.objects.new("Holder", None)
        scene.collection.objects.link(holder)
        play_to(58)
        settle()
        holder.location.x = 2
        bpy.context.view_layer.update()

    def off(then):
        settings.resimulate = False
        play_to(58)
        settle()
        then()

    def preview():
        scene.use_preview_range, scene.frame_preview_start, scene.frame_preview_end = True, 5, 58
        play_to(58)

    matches("played before", lambda: play_to(58), quick=True)
    matches("nothing played", lambda: None)
    matches("timeline jumped ahead", lambda: (play_to(20), scene.frame_set(45)))
    matches("jumped, then played on", lambda: (play_to(20), scene.frame_set(45), scene.frame_set(46), scene.frame_set(47)))
    matches("jumped, then looped", lambda: (play_to(20), scene.frame_set(45), from_start(scene, 50)))
    matches("back to the first frame", lambda: (play_to(58), emitter.set_inputs(obj, **{"Voxel Size": 0.3}), scene.frame_set(1)))
    matches("setting changed just now", lambda: (play_to(58), emitter.set_inputs(obj, **{"Speed Max": 8.0})))
    matches("resimulate off", lambda: off(lambda: emitter.set_inputs(obj, **{"Speed Max": 6.0})))
    matches("collider mesh edited", lambda: off(deform))
    matches("collider moved", lambda: off(lambda: setattr(collider, "location", (0, 0, -1.5))))
    matches("parent moved", lambda: parent())
    settings.resimulate = True
    matches("render in between", lambda: (play_to(30), rendered_frame(scene, 40)))
    matches("preview range", preview)
    scene.use_preview_range = False
    play_to(30)
    settle()
    deform()
    check("resimulate: edited collider", settle() == 1)
    play_to(50)
    obj.advanced_vat_render = 'SURFACE'
    settings.playback_time = 1.0
    seen = evaluated_points(obj)
    truth([25])
    check("drag time, liquid", len(seen) > 100 and np.array_equal(seen, evaluated_points(obj)))
    obj.advanced_vat_render = 'POINTS'

    for speed in (0.5, 2.0):
        settings.playback_speed = speed
        playback.restart(scene)
        begin, frames = time.perf_counter(), 0
        last = scene.frame_current
        while time.perf_counter() - begin < 1.0:
            time.sleep(min(playback.tick(), 0.05))
            frames += (scene.frame_current - last) % 60
            last = scene.frame_current
        check(f"speed {speed}: frames per second", abs(frames - 24 * speed) < 3 + speed, str(frames))
    playback.stop(scene)
    check("stop: first frame", scene.frame_current == 1 and not playback.is_playing())

    # Show Only Selected gives back what it hid, and leaves alone what the user hid.
    scene, first = fresh()
    others = [emitter.create(bpy.context) for _ in range(2)]
    others[1].hide_set(True)
    select(first)
    scene.advanced_vat.only_selected = True
    settle()
    hidden = [o.hide_get() for o in (first, *others)]
    first.select_set(False)
    bpy.context.view_layer.objects.active = others[0]
    settle()
    swapped = [o.hide_get() for o in (first, *others)]
    scene.advanced_vat.only_selected = False
    settle()
    check("only selected", hidden == [False, True, True] and swapped == [True, False, True]
          and [o.hide_get() for o in (first, *others)] == [False, False, True], f"{hidden} {swapped}")
    check("shown again: simulated", len(cloud(first)) == len(cloud(others[0])) > 100)

    # The clock keeps out of a bake.
    scene.frame_set(30)
    bpy.context.window_manager.advanced_vat_progress = 0.5
    emitter.set_inputs(first, Seed=9)
    playback.play()
    settled = settle(5)
    check("idle while baking", settled == 0 and scene.frame_current == 30)
    bpy.context.window_manager.advanced_vat_progress = -1.0


def rendered_frame(scene, frame):
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(camera)
    scene.camera, scene.render.engine, scene.cycles.samples = camera, 'CYCLES', 1
    scene.render.resolution_x = scene.render.resolution_y = 16
    scene.render.filepath, scene.frame_end = os.path.join(OUT, "between_"), frame
    begin, scene.frame_start = scene.frame_start, frame - 1
    bpy.ops.render.render(animation=True)
    scene.frame_start, scene.frame_end = begin, 60


def cube_object():
    bpy.ops.mesh.primitive_cube_add(size=1)
    return bpy.context.object


def evaluated_points(obj):
    mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    out = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get("co", out)
    return out.reshape(-1, 3)


def test_smooth():
    """The curvature step takes away thin tips and leaves the rest of the liquid alone."""
    from mathutils.bvhtree import BVHTree

    def shape(**values):
        emitter.set_inputs(obj, **values)
        bpy.context.view_layer.update()
        geo = sampler.sample_geometry(bpy.context, [obj], True)
        points, tris = geo["points"], geo["tris"]
        corners = points[tris]
        cross = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        area = np.linalg.norm(cross, axis=1) / 2
        volume = np.einsum("ij,ij->", corners[:, 0], np.cross(corners[:, 1], corners[:, 2])) / 6
        tree = BVHTree.FromPolygons(points.tolist(), tris.tolist())
        needles = 0.0  # area of the surface where the liquid is thinner than a third of a voxel
        for middle, inward, a in zip(corners.mean(1), -sampler.normalize(cross), area):
            if a > 1e-9 and tree.ray_cast(middle + inward * 1e-4, inward, voxel / 3)[0] is not None:
                needles += a
        mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
        return volume, needles / area.sum(), points, [tuple(p.vertices) for p in mesh.polygons]

    voxel = 0.05
    for preset, radius, adaptivity in (('FOUNTAIN', 1.0, 0.0), ('FOUNTAIN', 3.0, 0.95), ('DRIFT', 1.0, 0.5), ('DRIFT', 1.25, 0.95), ('DRIFT', 1.5, 0.95)):
        scene, obj = new_emitter(24, preset, **{"Render As": 2, "Voxel Size": voxel, "Threshold": 0.26, "Surface Radius": radius,
                                                "Adaptivity": adaptivity, "Smooth Iterations": 12})
        for frame in range(1, 21):
            scene.frame_set(frame)
        plain = shape(**{"Curvature Smooth": 0.0})
        usual = shape(**{"Curvature Smooth": 1.0})
        full = shape(**{"Curvature Size": 1.0})
        label = f"curvature {preset} radius {radius}, adaptivity {adaptivity}"
        if (preset, radius) != ('FOUNTAIN', 1.0):  # droplets smaller than a voxel are thin, but round
            # Webs that are thin all over are left alone on purpose. Radius 1 has loose tips and shards.
            most = 0.75 if (preset, radius) == ('DRIFT', 1.0) else 1.0
            check(f"{label}: fewer needles", full[1] <= max(plain[1] * most, 0.01), f"{plain[1]:.1%} of the surface before, {full[1]:.1%} after")
        check(f"{label}: nothing comes apart", plain[3] == full[3], f"{len(full[3])} faces")
        check(f"{label}: volume", full[0] > 0.7 * plain[0] and usual[0] > 0.75 * plain[0],
              f"{usual[0] / plain[0]:.0%}, size 1: {full[0] / plain[0]:.0%}")
        check(f"{label}: finite", bool(np.isfinite(full[2]).all()))


def test_dissolve():
    """The pattern takes particles away before they are wrapped."""
    from advanced_vat import playback

    def left(**values):
        emitter.set_inputs(obj, **values)
        bpy.context.view_layer.update()
        c = cloud(obj)
        return dict(zip(c["id"].tolist(), c["size"].tolist())) if len(c["id"]) else {}

    def liquid():
        bpy.context.view_layer.update()
        geo = sampler.sample_geometry(bpy.context, [obj], True)
        if geo is None or not len(geo["tris"]):
            return 0.0
        a, b, c = geo["points"][geo["tris"]].transpose(1, 0, 2)
        return float(np.einsum("ij,ij->", a, np.cross(b, c)) / 6)

    scene, obj = new_emitter(60, **{"Rate": 1000.0, "Speed Min": 3.0})
    for frame in range(1, 41):
        scene.frame_set(frame)
    whole = left()
    for pattern in (0, 1):
        for follow in (0, 1):
            label = f"dissolve {emitter.PATTERNS[pattern][1]}, {emitter.FOLLOWS[follow][1]}"
            values = {"Use Dissolve": True, "Dissolve Pattern": pattern, "Dissolve Follow": follow, "Dissolve by Age": 0.0}
            ends = True
            for edge, soft in ((0.5, 0.2), (0.0, 0.0), (1.0, 0.0), (0.0, 0.5), (1.0, 0.5), (0.3, 0.0)):
                values.update({"Dissolve Edge": edge, "Dissolve Softness": soft})
                ends &= left(**values, **{"Dissolve Strength": 1.0}) == whole and not left(**{"Dissolve Strength": -1.0})
            check(f"{label}: 1 keeps all, -1 nothing", ends)
            values.update({"Dissolve Edge": 0.5, "Dissolve Softness": 0.2})
            steps = [left(**values, **{"Dissolve Strength": float(s)}) for s in np.linspace(-1, 1, 21)]
            check(f"{label}: only grows with strength", all(k in b and b[k] >= v - 1e-6 for a, b in zip(steps, steps[1:]) for k, v in a.items()))
            total = np.array([sum(s.values()) for s in steps]) / sum(whole.values())
            check(f"{label}: gradual", np.diff(total).max() < 0.25 and 0.25 < total[10] < 0.75, f"half way {total[10]:.0%} left")
    hard = left(**{"Dissolve Follow": 0, "Dissolve Pattern": 0, "Dissolve Strength": 0.0, "Dissolve Softness": 0.0})
    partly = sum(abs(v - whole[k]) > 1e-6 for k, v in hard.items())
    check("dissolve: hard edge", partly <= len(hard) * 0.005 and 0 < len(hard) < len(whole), f"{partly} of {len(hard)} in between")
    old = left(**{"Dissolve by Age": 1.0, "Dissolve Strength": 1.0})
    emitter.set_inputs(obj, **{"Use Dissolve": False})
    bpy.context.view_layer.update()
    c = cloud(obj)
    part = dict(zip(c["id"].tolist(), (c["age"] / c["lifetime"]).tolist()))
    check("dissolve by age: young stay, old go", all(k in old for k, v in part.items() if v < 0.2) and not any(part[k] > 0.8 for k in old))

    # On the water the pattern has to stick: whoever is left stays until its life ends, and nobody comes back.
    emitter.set_inputs(obj, **{"Use Dissolve": True, "Dissolve by Age": 0.0, "Dissolve Strength": 0.0, "Dissolve Softness": 0.0})
    frames = []
    for frame in range(1, 41):
        scene.frame_set(frame)
        frames.append(set(cloud(obj)["id"].tolist()))
    seen, back, newest = set(), 0, -1
    for a, b in zip(frames, frames[1:]):
        seen, newest = seen | a, max(a | {newest})
        back += len({i for i in b - a if i <= newest})
    check("dissolve: the pattern sticks to the water", back == 0 and len(seen) > 100, f"{back} of {len(seen)} came back")

    # The liquid itself fades without jumps, however small the particles get.
    emitter.set_inputs(obj, **{"Render As": 2, "Dissolve Softness": 0.2})
    amounts = []
    for s in np.linspace(1, -1, 41):
        emitter.set_inputs(obj, **{"Dissolve Strength": float(s)})
        amounts.append(liquid())
    amounts = np.array(amounts) / amounts[0]
    check("dissolve: the liquid fades", amounts[-1] == 0 and np.diff(amounts).max() < 0.02 and -np.diff(amounts).min() < 0.15,
          " ".join(f"{v:.2f}" for v in amounts[::4]))
    check("dissolve: changes need no replay", {"Use Dissolve", "Dissolve Strength", "Pattern Size"} <= playback.LOOK)

    # Baked with a keyframed strength, down to empty frames at the end.
    scene, obj = new_emitter(24, **{"Render As": 2, "Use Dissolve": True})
    mod = emitter.modifier(obj)
    path = f'["{emitter.identifiers(mod)["Dissolve Strength"]}"]'
    for frame, strength in ((12, 1.0), (22, -1.0)):
        emitter.set_inputs(obj, **{"Dissolve Strength": strength})
        mod.keyframe_insert(path, frame=frame)
    select(obj)
    outcome = run("FluidDissolve", mode='FLUID', engine='UNITY', precision='PNG16')
    check_fluid("FluidDissolve", obj, outcome, 1 / 60000, preview_tolerance=5e-4)


def test_names():
    """A bake called like the particles must not be taken for a particle system."""
    from advanced_vat import playback
    scene, obj = new_emitter(12, **{"Render As": 2})
    select(obj)
    preview = run("Particles_Drift", mode='FLUID', engine='UNITY', precision='PNG16')["object"]
    tree = next(m.node_group for m in preview.modifiers if m.type == 'NODES')
    check("names: new previews have a name of their own", not tree.name.startswith(emitter.GROUP), tree.name)
    tree.name = "AVAT Particles_Drift"  # what 0.6.2 and earlier made
    path = os.path.join(OUT, "names.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    scene, layer = bpy.context.scene, bpy.context.view_layer
    preview = next(o for o in bpy.data.objects if o.get("advanced_vat_preview"))
    check("names: only the emitter counts", emitter.modifier(preview) is None and len(playback.systems(scene)) == 1)
    emitter.upgrade_trees()
    for active in (preview, playback.systems(scene)[0]):
        layer.objects.active = active
        active.update_tag()
        layer.update()
        playback._turn()
    playback.restart(scene)
    end = time.time() + 5
    while scene.frame_current < 5 and time.time() < end:
        playback.tick()
        time.sleep(0.01)
    check("names: restart plays", scene.frame_current >= 5, f"frame {scene.frame_current}")
    playback.pause()

    original, playback._turn = playback._turn, lambda: 1 / 0
    try:
        wait = playback.tick()
    finally:
        playback._turn = original
    check("names: an error does not stop the clock", wait is not None and playback.tick() is not None)


def test_old_file():
    """AVAT_OLD: a file saved with 0.2.0 or 0.2.1 holding a liquid particle object with a keyframe."""
    path = os.environ.get("AVAT_OLD")
    if not path:
        print("    skipped, AVAT_OLD is not set")
        return
    bpy.ops.wm.open_mainfile(filepath=path)
    obj = next(o for o in bpy.data.objects if emitter.modifier(o))
    check("old file: values and keyframes survive", abs(emitter.value(obj, "Rate") - 300) < 1e-3 and obj.animation_data is not None
          and any(emitter.identifiers(emitter.modifier(obj))["Gravity"] in c.data_path for c in obj.animation_data.action.fcurves))
    ramp = [(round(e.position, 2), tuple(np.round(e.color, 2))) for e in emitter.modifier(obj).node_group.nodes["Color Ramp"].color_ramp.elements]
    curve = [tuple(np.round(p.location, 2)) for p in emitter.modifier(obj).node_group.nodes["Size Curve"].mapping.curves[0].points]
    check("old file: curves survive", ramp == [(0.0, (0.6, 0.9, 1.0, 1.0)), (0.3, (0.0, 0.0, 1.0, 0.0)), (0.7, (1.0, 0.0, 0.0, 0.5))]
          and curve == [(0.0, 1.0), (0.3, 0.25), (0.6, 0.9), (1.0, 0.0)], str(curve))
    check("old file: billboards are gone", emitter.value(obj, "Render As") <= 2 and "Random Roll" not in emitter.identifiers(emitter.modifier(obj))
          and "AVAT View" not in bpy.data.objects and (emitter.value(obj, "Material") is None
          or emitter.value(obj, "Material").get("avat_particles") == 'SURFACE'))
    check("old file: gets the guard", emitter.APPROVED in emitter.identifiers(emitter.modifier(obj)))
    check("old file: gets the curvature step, turned off", emitter.value(obj, "Curvature Smooth") == 0.0 and abs(emitter.value(obj, "Curvature Size") - 0.4) < 1e-6)
    check("old file: dissolve is off, with useful settings", not emitter.value(obj, "Use Dissolve") and all(
        abs(emitter.value(obj, n) - d) < 1e-6 for n, _, d, *_ in emitter.MODULES["Dissolve"][1]))
    nodes = len(emitter.modifier(obj).node_group.nodes)
    emitter.upgrade_trees()
    check("old file: upgraded once", nodes == len(emitter.modifier(obj).node_group.nodes))
    emitter.set_inputs(obj, **{"Render As": 2})
    for frame in range(1, 8):
        bpy.context.scene.frame_set(frame)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    check("old file: liquid still works", len(obj.evaluated_get(depsgraph).data.polygons) > 100)
    emitter.set_inputs(obj, **{"Voxel Size": 0.001})
    bpy.context.view_layer.update()
    check("old file: danger is blocked", emitter.shows_points(obj, bpy.context.evaluated_depsgraph_get()))


def test_emitter_speed():
    import time
    for amount in (10000, 100000):
        scene, obj = new_emitter(20, 'DRIFT', **{"Rate": 0.0, "Burst Count": amount, "Max Particles": amount})
        scene.frame_set(1)
        scene.frame_set(2)
        t = time.perf_counter()
        for frame in range(3, 21):
            scene.frame_set(frame)
        ms = (time.perf_counter() - t) / 18 * 1000
        check(f"speed: {amount:,} particles with noise", ms < (100 if amount == 10000 else 500), f"{ms:.1f} ms per frame")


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
