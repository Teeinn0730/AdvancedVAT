# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure numpy: turn sampled frames into textures plus the static mesh that reads them.

Element i of frame f lives at texel (i % width, f * rows + i // width), row 0 at the bottom.
The mesh carries integer texel coordinates (column, row inside the frame). Widths never exceed
2048 so those integers survive even when an engine squeezes UVs into 16-bit floats.
"""

import math

import numpy as np

from .ssdr import rotations
from .sampler import BakeError, normalize

MAX_WIDTH = 2048

# Blender object space -> the space vertices have inside the engine after importing our file.
ENGINES = {
    'UNITY': np.array([[-1, 0, 0], [0, 0, 1], [0, -1, 0]], np.float64),
    'UNREAL': np.array([[100, 0, 0], [0, -100, 0], [0, 0, 100]], np.float64),
    'GLTF': np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], np.float64),
}


def layout(count, frames, max_size, label):
    """Pick (width, rows per frame), as square as possible."""
    count = max(count, 1)
    options = {64, 128, 256, 512, 1024, 2048}
    if count <= MAX_WIDTH:
        options.add(count)
    best = None
    for width in options:
        if width > max_size:
            continue
        rows = math.ceil(count / width)
        size = (max(width, rows * frames), width * rows * frames)
        if rows * frames <= max_size and (best is None or size < best[0]):
            best = (size, width, rows)
    if best is None:
        raise BakeError(
            f"{label} texture would exceed {max_size}px ({count} elements x {frames} frames). "
            "Lower Max Triangles, raise Frame Step, or raise Max Texture Size")
    return best[1], best[2]


def coords(count, width):
    i = np.arange(count)
    return np.stack([i % width, i // width], axis=1).astype(np.float32)


def fill(frames, width, rows, channels, dtype=np.float32):
    tex = np.zeros((rows * len(frames), width, channels), dtype)
    for f, data in enumerate(frames):
        tex[f * rows:(f + 1) * rows].reshape(-1, channels)[:len(data)] = data
    return tex


def bounds(frames):
    frames = [f for f in frames if len(f)]
    lo = np.min([f.min(axis=0) for f in frames], axis=0)
    hi = np.max([f.max(axis=0) for f in frames], axis=0)
    return lo, hi


def remap(frames, lo, hi):
    span = np.where(hi - lo > 1e-9, hi - lo, 1.0)
    return [((f - lo) / span).astype(np.float32) for f in frames]


def encode_normals(frames):
    return [np.round((np.clip(n, -1, 1) * 0.5 + 0.5) * 255).astype(np.uint8) for n in frames]


# How a normal fits into the alpha channel of the position texture, for each precision: (levels, scale, bias).
# The direction is flattened onto a square (octahedral mapping) of levels x levels steps, and
# round(alpha * scale + bias) = step_x * levels + step_y. Odd levels keep the main axes exact.
# Half floats hold whole numbers exactly up to 2048, on both sides of zero.
PACKING = {'EXR16': (63, 1.0, 1984.0), 'PNG16': (255, 65535.0, 0.0), 'EXR32': (1023, 1.0, 0.0)}


def unfold(square):
    """Points on the square, -1 to 1, back to unit vectors."""
    x, y = square[..., 0], square[..., 1]
    z = 1 - np.abs(x) - np.abs(y)
    t = np.maximum(-z, 0)
    return normalize(np.stack([x + np.where(x >= 0, -t, t), y + np.where(y >= 0, -t, t), z], axis=-1))


def pack_normals(normals, packing):
    levels, scale, bias = packing
    n = normals / np.maximum(np.abs(normals).sum(axis=1, keepdims=True), 1e-12)
    side = np.where(n[:, :2] >= 0, 1.0, -1.0)
    square = np.where(n[:, 2:] >= 0, n[:, :2], (1 - np.abs(n[:, 1::-1])) * side)
    low = np.clip(np.floor((square * 0.5 + 0.5) * (levels - 1)), 0, levels - 2)
    # The nearest step on the square is not always the nearest direction: try all four around it.
    options = low[:, None] + np.array([[0, 0], [0, 1], [1, 0], [1, 1]])
    fit = np.einsum("nij,nj->ni", unfold(options / (levels - 1) * 2 - 1), normals)
    step = options[np.arange(len(n)), fit.argmax(axis=1)]
    return (step[:, 0] * levels + step[:, 1] - bias) / scale


def attach_normals(positions, normals, width, rows, use_normals, packing):
    """The position texture, and the normal texture unless normals travel in the alpha of the first."""
    if use_normals and packing:
        positions = [np.concatenate([p, pack_normals(n, packing)[:, None]], axis=1) if len(p) else np.zeros((0, 4))
                     for p, n in zip(positions, normals)]
        return {"position": fill(positions, width, rows, 4)}
    textures = {"position": fill(positions, width, rows, 3)}
    if use_normals:
        textures["normal"] = fill(encode_normals(normals), width, rows, 3, np.uint8)
    return textures


def _rotate(matrix, normals):
    """Directions through an axis matrix that may contain a uniform scale."""
    return normalize(normals @ matrix.T)


def scatter_triangles(count, lo, hi):
    """(count * 3, 3) rest positions: separate triangles laid out evenly in the box from lo to hi.

    Importers drop triangles whose corners coincide, and a real frame can contain some, which would leave
    holes on every other frame. Filling the box of the whole animation also gives the mesh its final bounds.
    """
    lo, hi = np.asarray(lo, np.float64), np.asarray(hi, np.float64)
    span = np.maximum(hi - lo, max((hi - lo).max(), 1e-3) * 1e-3)
    cell = (span.prod() / count) ** (1 / 3)
    cells = np.maximum(np.ceil(span / cell), 1).astype(np.int64)
    n = np.arange(count)
    corner = np.stack([n % cells[0], n // cells[0] % cells[1], n // (cells[0] * cells[1])], axis=1)
    points = corner[:, None] + np.array([[0.1, 0.1, 0.1], [0.9, 0.1, 0.5], [0.1, 0.9, 0.9]])
    low, high = points.min(axis=(0, 1)), points.max(axis=(0, 1))
    return ((points - low) / (high - low) * span + lo).reshape(-1, 3)


def encode_fluid(frames, engine, max_size, use_normals, packing=None):
    """Changing topology: LUT[corner] -> point index, position[point]."""
    axis = ENGINES[engine]
    count = len(frames)
    max_tris = max((len(f["tris"]) for f in frames if f), default=0)
    max_points = max((len(f["points"]) for f in frames if f), default=0)
    if not max_tris:
        raise BakeError("No faces found on any frame. Is the simulation baked and the object visible?")
    if max_points >= 1 << 24:
        raise BakeError("More than 16.7 million points in one frame")

    empty = np.zeros((0, 3))
    points = [f["points"] @ axis.T if f else empty for f in frames]
    lo, hi = bounds(points)
    width, rows = layout(max_points, count, max_size, "Position")
    lut_width, lut_rows = layout(max_tris * 3, count, max_size, "Lookup")

    # Unused corners keep index 0, so their triangles collapse to one point and never rasterize.
    lut = np.zeros((lut_rows * count, lut_width, 3), np.uint8)
    for f, geo in enumerate(frames):
        if geo:
            idx = geo["tris"].ravel().astype(np.uint32)
            rgb = np.stack([idx & 255, (idx >> 8) & 255, (idx >> 16) & 255], axis=1).astype(np.uint8)
            lut[f * lut_rows:(f + 1) * lut_rows].reshape(-1, 3)[:len(rgb)] = rgb

    peak = next(f for f in frames if f and len(f["tris"]) == max_tris)
    corner = peak["tris"].ravel()
    return {
        "textures": {
            **attach_normals(remap(points, lo, hi), [_rotate(axis, f["normals"]) if f else empty for f in frames],
                             width, rows, use_normals, packing),
            "lut": lut,
        },
        "mesh": {
            "points": scatter_triangles(max_tris, *bounds([f["points"] for f in frames if f])),
            "tris": np.arange(max_tris * 3).reshape(-1, 3),
            "corner_normals": peak["normals"][corner],
            "uv": np.zeros((max_tris * 3, 2), np.float32),
            "vat": [coords(max_tris * 3, lut_width)],
            "material": None,
        },
        "info": {"width": width, "rows": rows, "lutWidth": lut_width, "lutRows": lut_rows,
                 "elements": max_points, "triangles": max_tris,
                 "posMin": lo.tolist(), "posMax": hi.tolist(),
                 "boundsMin": lo.tolist(), "boundsMax": hi.tolist()},
    }


def soft_topology(geo):
    """Split vertices only where corner normals disagree (hard edges)."""
    vert = geo["tris"].ravel()
    key = np.concatenate([vert[:, None], np.round(geo["loop_normals"][geo["loops"]] * 512).astype(np.int64)], axis=1)
    _, first, inverse = np.unique(key, axis=0, return_index=True, return_inverse=True)
    return {"loop": geo["loops"][first], "vertex": vert[first], "tris": inverse.reshape(-1, 3)}


def encode_soft(frames, rest, topology, engine, max_size, use_normals, packing=None):
    """Fixed topology: offset from the first frame, per vertex."""
    axis = ENGINES[engine]
    count, elements = len(frames), len(topology["vertex"])
    rest_points = rest["points"][topology["vertex"]]
    absolute = [f["points"] @ axis.T for f in frames]
    offsets = [a - rest_points @ axis.T for a in absolute]
    lo, hi = bounds(offsets)
    blo, bhi = bounds(absolute)
    width, rows = layout(elements, count, max_size, "Position")
    return {
        "textures": attach_normals(remap(offsets, lo, hi), [_rotate(axis, f["normals"]) for f in frames],
                                   width, rows, use_normals, packing),
        "mesh": {
            "points": rest_points, "tris": topology["tris"], "corner_normals": rest["loop_normals"][rest["loops"]],
            "uv": rest["uv"], "vat": [coords(elements, width)], "material": rest["material"],
        },
        "info": {"width": width, "rows": rows, "elements": elements, "triangles": len(topology["tris"]),
                 "posMin": lo.tolist(), "posMax": hi.tolist(),
                 "boundsMin": blo.tolist(), "boundsMax": bhi.tolist()},
    }


def matrix_to_quaternion(m):
    """(...,3,3) rotation matrices -> (...,4) xyzw. Picks the best-conditioned branch per matrix."""
    m = np.asarray(m)
    xx, yy, zz = m[..., 0, 0], m[..., 1, 1], m[..., 2, 2]
    d = np.stack([1 + xx - yy - zz, 1 - xx + yy - zz, 1 - xx - yy + zz, 1 + xx + yy + zz], axis=-1)
    a, b, c = m[..., 2, 1] - m[..., 1, 2], m[..., 0, 2] - m[..., 2, 0], m[..., 1, 0] - m[..., 0, 1]
    p, q, r = m[..., 0, 1] + m[..., 1, 0], m[..., 0, 2] + m[..., 2, 0], m[..., 1, 2] + m[..., 2, 1]
    options = np.stack([
        np.stack([d[..., 0], p, q, a], -1), np.stack([p, d[..., 1], r, b], -1),
        np.stack([q, r, d[..., 2], c], -1), np.stack([a, b, c, d[..., 3]], -1)], axis=-2)
    best = np.argmax(d, axis=-1)
    quat = np.take_along_axis(options, best[..., None, None], axis=-2)[..., 0, :]
    return quat / np.linalg.norm(quat, axis=-1, keepdims=True)


def _quaternions(rotation):
    """(F, P, 4) from (F, P, 3, 3)."""
    quat = matrix_to_quaternion(rotation)
    # q and -q are the same rotation; keep neighbours in one hemisphere so shaders can lerp.
    for f in range(1, len(quat)):
        quat[f][np.einsum("pi,pi->p", quat[f], quat[f - 1]) < 0] *= -1
    return quat


def rigid_motion(matrices, rest_index, pivots):
    """matrices (F,P,4,4) -> pivot positions (F,P,3), quaternions xyzw (F,P,4), scale (F,P), worst skew."""
    pieces = np.arange(matrices.shape[1])
    delta = matrices @ np.linalg.inv(matrices[rest_index, pieces])
    linear = delta[..., :3, :3]
    position = np.einsum("fpij,pj->fpi", linear, pivots) + delta[..., :3, 3]
    scale = np.cbrt(np.abs(np.linalg.det(linear)))
    visible = scale > 1e-4
    rotation = np.where(visible[..., None, None], linear / np.maximum(scale, 1e-4)[..., None, None], np.eye(3))
    skew = np.abs(rotation @ rotation.swapaxes(-1, -2) - np.eye(3)).max()
    return position, _quaternions(rotation), np.where(visible, scale, 0.0), float(skew)


def encode_rigid(pieces, matrices, rest_index, engine, max_size):
    """pieces: read_mesh results in world space at each piece's rest frame."""
    axis = ENGINES[engine]
    unit = axis / np.cbrt(abs(np.linalg.det(axis)))
    count, n = matrices.shape[:2]
    pivots = np.array([(p["points"].min(axis=0) + p["points"].max(axis=0)) / 2 for p in pieces])
    position, quat, scale, skew = rigid_motion(matrices, rest_index, pivots)

    radius = np.array([np.linalg.norm(p["points"] - c, axis=1).max() for p, c in zip(pieces, pivots)])
    reach = (radius * scale)[..., None] * np.linalg.norm(axis[0])
    position = position @ axis.T
    lo, hi = bounds(list(position))
    # A handedness flip turns the rotation axis into a pseudo-vector.
    quat[..., :3] = quat[..., :3] @ unit.T * np.sign(np.linalg.det(axis))
    scale_max = max(float(scale.max()), 1e-6)
    width, rows = layout(n, count, max_size, "Position")

    data = [np.concatenate([p, s[:, None] / scale_max], axis=1)
            for p, s in zip(remap(list(position), lo, hi), scale)]
    points, uv, material = [np.concatenate([p[k] for p in pieces]) for k in ("points", "uv", "material")]
    corner_normals = np.concatenate([p["loop_normals"][p["loops"]] for p in pieces])
    starts = np.cumsum([0] + [len(p["points"]) for p in pieces[:-1]])
    owner = np.repeat(np.arange(n), [len(p["points"]) for p in pieces])
    pivot = (pivots @ axis.T)[owner]
    seed = np.random.default_rng(0).random(n)[owner]
    tris = np.concatenate([p["tris"] + s for p, s in zip(pieces, starts)])
    return {
        "textures": {
            "position": fill(data, width, rows, 4),
            "rotation": fill([q.astype(np.float32) for q in quat], width, rows, 4),
        },
        "mesh": {
            "points": points, "tris": tris, "corner_normals": corner_normals, "uv": uv,
            "vat": [coords(n, width)[owner], pivot[:, :2], np.stack([pivot[:, 2], seed], axis=1)],
            "material": material,
        },
        "info": {"width": width, "rows": rows, "elements": n, "triangles": len(tris), "scaleMax": scale_max,
                 "posMin": lo.tolist(), "posMax": hi.tolist(),
                 "boundsMin": (position - reach).min(axis=(0, 1)).tolist(),
                 "boundsMax": (position + reach).max(axis=(0, 1)).tolist()},
        "skew": skew,
    }


def bind_pose(points, corner_normals, tris, moves, index, weight):
    """Undo the skinning of one frame: what the bones `moves` (B, 4, 4) turn into these points and normals."""
    blend = np.einsum("vk,vkij->vij", weight, moves[index])
    blend[np.abs(np.linalg.det(blend[:, :3, :3])) < 1e-9] = np.eye(4)
    points = np.linalg.solve(blend, np.concatenate([points, np.ones((len(points), 1))], axis=1)[..., None])[:, :3, 0]
    turn = np.einsum("vk,vkij->vij", weight, rotations(moves[:, :3, :3])[index])
    turn[np.abs(np.linalg.det(turn)) < 1e-9] = np.eye(3)
    return points, normalize(np.linalg.solve(turn[tris.ravel()], corner_normals[..., None])[..., 0])


def encode_bones(rest, corner_normals, geo, frames, moves, index, weight, engine, max_size):
    """Bone Animation Texture: position, uniform scale and rotation of every bone, blended by up to four weights.

    rest (V, 3): positions that moves (F, B, 4, 4) turn into the animation. frames: the real positions, to measure the
    error. The block of rows after the last frame holds the pivots. Rotating around them keeps numbers small, and the
    path between two frames close to the real one.
    """
    axis = ENGINES[engine]
    unit = axis / np.cbrt(abs(np.linalg.det(axis)))
    used, index = np.unique(np.where(weight > 0, index, index[:, :1]), return_inverse=True)
    index, moves = index.reshape(weight.shape), moves[:, used]
    count, n = moves.shape[:2]

    total = np.bincount(index.ravel(), weight.ravel(), n)
    pivots = np.stack([np.bincount(index.ravel(), (weight * rest[:, k, None]).ravel(), n) for k in range(3)], axis=1)
    pivots /= np.maximum(total, 1e-9)[:, None]
    linear = moves[..., :3, :3]
    position = np.einsum("fpij,pj->fpi", linear, pivots) + moves[..., :3, 3]
    scale = np.cbrt(np.abs(np.linalg.det(linear)))
    rotation = rotations(linear)
    rotation[scale < 1e-4] = np.eye(3)
    scale[scale < 1e-4] = 0.0

    worst = average = 0.0
    arm = rest[:, None] - pivots[index]
    for f, real in enumerate(frames):
        shown = np.einsum("vkij,vkj->vki", rotation[f][index], arm) * scale[f][index][..., None] + position[f][index]
        off = np.linalg.norm((shown * weight[..., None]).sum(axis=1) - real, axis=1)
        worst, average = max(worst, float(off.max())), average + float(off.mean()) / count

    quat = _quaternions(rotation)
    # A handedness flip turns the rotation axis into a pseudo-vector.
    quat[..., :3] = quat[..., :3] @ unit.T * np.sign(np.linalg.det(axis))
    blocks = [*(position @ axis.T), pivots @ axis.T]
    lo, hi = bounds(blocks)
    scale_max = max(float(scale.max()), 1e-6)
    width, rows = layout(n, count + 1, max_size, "Position")
    data = [np.concatenate([p, s[:, None] / scale_max], axis=1)
            for p, s in zip(remap(blocks, lo, hi), [*scale, np.full(n, scale_max)])]
    blo, bhi = bounds([f @ axis.T for f in frames])
    slack = worst * np.linalg.norm(axis[0])
    return {
        "textures": {
            "position": fill(data, width, rows, 4),
            "rotation": fill([q.astype(np.float32) for q in quat], width, rows, 4),
        },
        "mesh": {
            "points": rest, "tris": geo["tris"], "corner_normals": corner_normals, "uv": geo["uv"],
            # Whole bone numbers and weights in layers of their own, so 16-bit UVs would do.
            "vat": [v.astype(np.float32) for v in (index[:, :2], index[:, 2:], weight[:, :2], weight[:, 2:])],
            "material": geo["material"],
        },
        "info": {"width": width, "rows": rows, "elements": n, "triangles": len(geo["tris"]), "scaleMax": scale_max,
                 "posMin": lo.tolist(), "posMax": hi.tolist(),
                 "boundsMin": (blo - slack).tolist(), "boundsMax": (bhi + slack).tolist(),
                 "errorAverage": average, "errorMax": worst},
    }
