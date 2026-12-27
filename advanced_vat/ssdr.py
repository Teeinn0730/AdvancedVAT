# SPDX-License-Identifier: GPL-3.0-or-later
"""Smooth Skinning Decomposition with Rigid Bones, after Le and Deng 2012. Pure numpy.

Finds bones that only move and rotate, and at most four weights per vertex, whose linear blend skinning
comes close to a given vertex animation. Weights and bones are improved in turns, each time exactly.

Both steps only need sums over all frames or all vertices, which are small matrices, so the cost hardly
depends on the amount of data. With h = (rest position, 1) and A = the transforms of all bones on all frames:
  weights: the error of a vertex is  w G w - 2 g w + constant,  G = h (A'A) h,  g = h (A'X)
  bones:   the best rotation and translation of one bone, others fixed, follow from  sum(w w h h')  and  sum(w x h')
Normals join in as extra directions, else neighbours could reach the same place with bones that shade differently.

Blender's numpy for Windows comes without BLAS, where np.einsum with this order of indices is several times faster
than the @ operator. Large products are therefore written as einsum and skip the zeros.
"""

from itertools import combinations

import numpy as np

INFLUENCES = 4
NORMALS = 0.03  # length of the normals in the fit, as a part of the object's size
SMOOTH = 2e-5  # pull of each vertex towards the weights of its neighbours
KEY_FRAMES = 48  # evenly spaced frames that decide the weights; bones are then fitted on every frame
MAX_SAMPLES = 4_000_000  # vertices x frames held at once in the last step
CHUNK = 2048
PAIRS = [(i, j) for i in range(4) for j in range(i, 4)]  # the 10 different products of h with itself
SETS = [np.array(c) for n in range(1, INFLUENCES + 1) for c in combinations(range(INFLUENCES), n)]


class _Data:
    """Rest pose and animation, centred and scaled to a size of about 1."""

    def __init__(self, rest, rest_normals, frames, normals):
        self.center = rest.mean(axis=0)
        self.size = max(float(np.linalg.norm(np.ptp(rest, axis=0))), 1e-9)
        self.h = np.concatenate([(rest - self.center) / self.size, np.ones((len(rest), 1))], axis=1)
        self.n = np.concatenate([rest_normals * NORMALS, np.zeros((len(rest), 1))], axis=1)
        self.square = np.stack([(self.h[:, i] * self.h[:, j] + self.n[:, i] * self.n[:, j]) * (1 if i == j else 2)
                                for i, j in PAIRS], axis=1)
        self.frames, self.normals = frames, normals

    def positions(self, indices):
        """(V, 3F) positions and normals of some frames."""
        x = np.concatenate([(self.frames[f] - self.center) / self.size for f in indices], axis=1)
        return x, np.concatenate([self.normals[f] * NORMALS for f in indices], axis=1)

    def match(self, a, x, xn):
        """g of every vertex and bone, (V, B)."""
        flat = np.ascontiguousarray(a.transpose(1, 0, 2).reshape(a.shape[1], -1))
        shape = (len(x), len(a), 4)
        return (np.einsum("vbk,vk->vb", np.einsum("vf,fb->vb", x, flat).reshape(shape), self.h)
                + np.einsum("vbk,vk->vb", np.einsum("vf,fb->vb", xn, flat).reshape(shape), self.n))


def rotations(m):
    """Rotations that come closest to (..., 3, 3) matrices."""
    u, _, vt = np.linalg.svd(m)
    u[..., :, 2] *= np.sign(np.linalg.det(u @ vt))[..., None]
    return u @ vt


def _fit_bones(a, moments, targets, sweeps, order):
    """Update a (B, 3F, 4) in place. moments (B, 4, B, 4) and targets (B, 3F, 4) are the sums over vertices."""
    count = a.shape[1] // 3
    for _ in range(sweeps):
        for b in order:
            own = moments[b, :, b, :]
            mass = own[3, 3]
            if mass < 1e-9:
                continue
            others = np.tensordot(moments[:, :, b, :], a, axes=([0, 1], [0, 2])).T - a[b] @ own
            goal = targets[b] - others
            # A trace of the present rotation decides where the vertices leave it open.
            pull = goal[:, :3] - np.outer(goal[:, 3], own[3, :3]) / mass + a[b][:, :3] * (1e-7 * mass)
            rotation = rotations(pull.reshape(count, 3, 3)).reshape(-1, 3)
            a[b][:, :3] = rotation
            a[b][:, 3] = (goal[:, 3] - rotation @ own[:3, 3]) / mass


def _sums(data, x, xn, index, weight, bones):
    """Inputs of _fit_bones for sparse weights: index and weight are (V, K)."""
    influences = index.shape[1]
    moments = np.zeros((bones * bones, 10))
    for i in range(influences):
        for j in range(influences):
            both = weight[:, i] * weight[:, j]
            pair = index[:, i] * bones + index[:, j]
            for k in range(10):
                moments[:, k] += np.bincount(pair, both * data.square[:, k], bones * bones)
    full = np.zeros((bones, 4, bones, 4))
    for k, (i, j) in enumerate(PAIRS):
        full[:, i, :, j] = full[:, j, :, i] = moments[:, k].reshape(bones, bones) * (1 if i == j else 0.5)
    targets = np.zeros((bones, x.shape[1], 4))
    for i in range(influences):
        order = np.argsort(index[:, i], kind="stable")
        order = order[weight[order, i] > 0]
        for part in np.split(order, np.flatnonzero(np.diff(index[order, i])) + 1):
            if len(part):
                w = weight[part, i, None]
                targets[index[part[0], i]] += (np.einsum("ni,nf->if", data.h[part] * w, x[part])
                                               + np.einsum("ni,nf->if", data.n[part] * w, xn[part])).T
    return full, targets


def _solve_sets(g2, g1):
    """Exact weights >= 0 with sum 1 for up to four bones: the best of all subsets. g2 (N, K, K), g1 (N, K)."""
    n, size = g1.shape
    best, cost = np.zeros((n, size)), np.full(n, np.inf)
    for chosen in SETS:
        if chosen[-1] >= size:
            continue
        k = len(chosen)
        sub, rhs = g2[:, chosen[:, None], chosen], g1[:, chosen]
        if k == 1:
            w = np.ones((n, 1))
        else:
            # The first weight follows from the others, which leaves a small system without the sum constraint.
            low = sub[:, 1:, 1:] - sub[:, 1:, :1] - sub[:, :1, 1:] + sub[:, :1, :1]
            low = low + np.eye(k - 1) * (1e-12 + 1e-9 * np.trace(low, axis1=1, axis2=2)[:, None, None])
            right = rhs[:, 1:] - rhs[:, :1] - sub[:, 1:, 0] + sub[:, :1, 0]
            rest = np.linalg.solve(low, right[..., None])[..., 0]
            w = np.concatenate([1 - rest.sum(axis=1, keepdims=True), rest], axis=1)
        value = np.einsum("ni,nij,nj->n", w, sub, w) - 2 * (w * rhs).sum(axis=1)
        value[(w < 0).any(axis=1)] = np.inf
        better = value < cost
        cost[better] = value[better]
        found = np.zeros((better.sum(), size))
        found[:, chosen] = w[better]
        best[better] = found
    return best


def _products(a):
    """A'A for every pair of bones, as (B, 10, B) in the order of PAIRS."""
    bones = len(a)
    flat = np.ascontiguousarray(a.transpose(1, 0, 2).reshape(a.shape[1], -1))
    full = np.einsum("fi,fj->ij", flat, flat).reshape(bones, 4, bones, 4)
    return np.stack([(full[:, i, :, j] + full[:, j, :, i]) / 2 for i, j in PAIRS], axis=1)


def _rows(square, products, chosen):
    """Row `chosen` (N) of the matrix G of every vertex, (N, B)."""
    out = np.empty((len(square), len(products)))
    order = np.argsort(chosen, kind="stable")
    for part in np.split(order, np.flatnonzero(np.diff(chosen[order])) + 1):
        out[part] = np.einsum("vq,qb->vb", square[part], products[chosen[part[0]]])
    return out


def _fit_weights(data, a, x, xn, prior, smooth):
    """Best four bones and their weights per vertex. prior (V, B): weights of the surroundings."""
    bones, vertices = len(a), len(data.h)
    products = _products(a)
    g1 = data.match(a, x, xn) + smooth * prior
    own = np.einsum("vq,qb->vb", data.square, np.ascontiguousarray(np.einsum("bqb->qb", products))) + smooth
    everyone = np.arange(vertices)

    def row(bone):
        out = _rows(data.square, products, bone)
        out[everyone, bone] += smooth
        return out

    size = min(INFLUENCES, bones)
    chosen = np.argmin(own - 2 * g1, axis=1)[:, None]
    rows = [row(chosen[:, 0])]
    w = np.ones((vertices, 1))
    for _ in range(1, size):
        # Add the bone that helps most when blended with the present result.
        now = sum(w[:, k, None] * r for k, r in enumerate(rows))
        energy = (w * np.take_along_axis(now, chosen, 1)).sum(axis=1, keepdims=True)
        level = (w * np.take_along_axis(g1, chosen, 1)).sum(axis=1, keepdims=True)
        slope = energy - now + g1 - level
        bend = np.maximum(energy - 2 * now + own, 1e-15)
        t = np.clip(slope / bend, 0, 1)
        gain = 2 * t * slope - t * t * bend
        np.put_along_axis(gain, chosen, -np.inf, 1)
        best = np.argmax(gain, axis=1)
        chosen = np.concatenate([chosen, best[:, None]], axis=1)
        rows.append(row(best))
        g2 = np.stack([np.take_along_axis(r, chosen, 1) for r in rows], axis=1)
        w = _solve_sets(g2, np.take_along_axis(g1, chosen, 1))
    index, weight = np.zeros((vertices, INFLUENCES), np.int64), np.zeros((vertices, INFLUENCES))
    index[:, :size], weight[:, :size] = chosen, w
    return index, weight


def _errors(data, a, x, xn, index, weight):
    """Squared error of every vertex, averaged over the frames."""
    total = np.zeros(len(x))
    flat = a.transpose(0, 2, 1)  # (B, 4, 3F)
    for start in range(0, len(x), CHUNK):
        part = slice(start, start + CHUNK)
        for source, wanted in ((data.h, x), (data.n, xn)):
            shown = np.zeros_like(wanted[part])
            for i in range(index.shape[1]):
                for k in range(4):
                    shown += flat[index[part, i], k] * (weight[part, i] * source[part, k])[:, None]
            total[part] += ((shown - wanted[part]) ** 2).sum(axis=1)
    return total / (x.shape[1] // 3)


def _clusters(data, x, xn, bones):
    """Start: every vertex on one bone. Clusters are split where they fit worst until there are enough."""
    vertices = len(data.h)
    owner = np.zeros(vertices, np.int64)
    a = np.tile(np.eye(3, 4), (1, x.shape[1] // 3, 1))
    one = np.ones((vertices, 1))
    points = data.h[:, :3]
    while True:
        for _ in range(4):
            moments, targets = _sums(data, x, xn, owner[:, None], one, len(a))
            _fit_bones(a, moments, targets, 1, range(len(a)))
            own = np.einsum("bqb->qb", _products(a))
            owner = np.argmin(np.einsum("vq,qb->vb", data.square, np.ascontiguousarray(own)) - 2 * data.match(a, x, xn), axis=1)
            used, owner = np.unique(owner, return_inverse=True)  # drop bones nobody follows
            owner = owner.reshape(-1)
            a = a[used]
        if len(a) >= bones:
            return a, owner
        error = _errors(data, a, x, xn, owner[:, None], one)
        total = np.bincount(owner, error, len(a))
        members = np.bincount(owner, minlength=len(a))
        added = 0
        for b in np.argsort(-total)[:max(min(len(a), bones - len(a)), 1)]:
            if members[b] < 8 or total[b] < 1e-12 or total[b] < total.mean() * 0.25:
                continue
            mine = np.flatnonzero(owner == b)
            middle = points[mine].mean(axis=0)
            away = np.linalg.norm(points[mine] - middle, axis=1)
            seed = points[mine[np.argmax(error[mine] * away)]]
            moved = mine[np.linalg.norm(points[mine] - seed, axis=1) < away]
            if 0 < len(moved) < len(mine):
                owner[moved] = len(a) + added
                added += 1
        if not added:
            return a, owner
        a = np.concatenate([a, np.tile(np.eye(3, 4), (added, x.shape[1] // 3, 1))])


def _surroundings(tris, vertices, index, weight, bones):
    """Average weights around every vertex."""
    dense = np.zeros((vertices, bones))
    np.add.at(dense, (np.arange(vertices)[:, None], index), weight)
    edges = np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]])
    edges = np.unique(np.sort(edges, axis=1), axis=0)
    out = np.zeros_like(dense)
    for from_, to in (edges.T, edges.T[::-1]):
        order = np.argsort(to, kind="stable")
        ends, first = np.unique(to[order], return_index=True)
        out[ends] += np.add.reduceat(dense[from_[order]], first, axis=0)
    count = np.bincount(edges.ravel(), minlength=vertices)[:, None]
    return np.where(count > 0, out / np.maximum(count, 1), dense)


def solve(rest, rest_normals, tris, frames, normals, bones, iterations):
    """Generator, one step per iteration. Returns transforms (F, B, 4, 4) from the rest pose, index and weight (V, 4).

    rest, rest_normals: (V, 3); frames, normals: lists of the same per frame.
    """
    data = _Data(rest, rest_normals, frames, normals)
    vertices = len(rest)
    used = np.unique(np.linspace(0, len(frames) - 1, min(KEY_FRAMES, len(frames))).round().astype(int))
    x, xn = data.positions(used)
    a, owner = _clusters(data, x, xn, min(bones, vertices))
    yield
    index, weight = np.zeros((vertices, INFLUENCES), np.int64), np.zeros((vertices, INFLUENCES))
    index[:, 0], weight[:, 0] = owner, 1.0
    smooth = SMOOTH * len(used)
    last = np.inf
    for _ in range(iterations):
        prior = _surroundings(tris, vertices, index, weight, len(a))
        index, weight = _fit_weights(data, a, x, xn, prior, smooth)
        moments, targets = _sums(data, x, xn, index, weight, len(a))
        _fit_bones(a, moments, targets, 4, range(len(a)))
        yield
        error = _errors(data, a, x, xn, index, weight).mean()
        if error > last * 0.995:
            break
        last = error

    present, index = np.unique(np.where(weight > 0, index, index[:, :1]), return_inverse=True)
    index = index.reshape(vertices, INFLUENCES)
    a = a[present]
    out = np.tile(np.eye(4), (len(frames), len(present), 1, 1))
    nearest = np.abs(np.arange(len(frames))[:, None] - used).argmin(axis=1)
    step = max(MAX_SAMPLES // vertices, 1)
    for start in range(0, len(frames), step):
        wanted = np.arange(start, min(start + step, len(frames)))
        rows = (nearest[wanted][:, None] * 3 + np.arange(3)).ravel()
        part = a[:, rows].copy()
        px, pn = data.positions(wanted)
        moments, targets = _sums(data, px, pn, index, weight, len(present))
        _fit_bones(part, moments, targets, 10, range(len(present)))
        out[wanted, :, :3] = part.reshape(len(present), len(wanted), 3, 4).transpose(1, 0, 2, 3)
        yield
    # Back to real units: x = R (p - center) + T size + center
    out[..., :3, 3] = out[..., :3, 3] * data.size + data.center - out[..., :3, :3] @ data.center
    return out, index, weight
