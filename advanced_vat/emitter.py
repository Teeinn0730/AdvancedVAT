# SPDX-License-Identifier: GPL-3.0-or-later
"""Module based particle system, built on a Geometry Nodes simulation zone.

Every setting is an input of the modifier, so it can be keyframed. Curves live on nodes inside the
group, which is why each particle object gets its own copy of the tree.
"""

import math

import bpy
from bpy.app.handlers import persistent

from . import look, particles

GROUP = "AVAT Particles"
SPACES = [('WORLD', "World", "Particles stay behind when the emitter moves"),
          ('LOCAL', "Local", "Particles move along with the emitter")]
SHAPES = [('CONE', "Cone", "Disc that sprays along local Z, opening by Angle"),
          ('SPHERE', "Sphere", "Outwards from a ball"),
          ('HEMISPHERE', "Hemisphere", "Outwards from the upper half of a ball"),
          ('BOX', "Box", "Along local Z from anywhere inside a box"),
          ('MESH', "Mesh Surface", "Along the normals of another object")]
ARC_MODES = [('RANDOM', "Random", "Anywhere on the arc"),
             ('LOOP', "Loop", "Travel around the arc and start over"),
             ('PING_PONG', "Ping-Pong", "Travel to the end of the arc and back"),
             ('BURST_SPREAD', "Burst Spread", "Spread the particles born together evenly over the arc")]
ROUND = {'CONE', 'SPHERE', 'HEMISPHERE'}  # shapes with a radius and an arc
RENDERS = [('POINTS', "Points", "Fast preview, renders as spheres in Cycles"),
           ('MESH', "Mesh", "A copy of an object on every particle"),
           ('SURFACE', "Liquid Surface", "One mesh wrapped around all particles, for Fluid VAT")]
PATTERNS = [('DROPS', "Drops", "The liquid breaks up into clumps that shrink and vanish"),
            ('HOLES', "Holes", "Round holes open up and leave a web that tears")]
FOLLOWS = [('WATER', "Water", "The pattern moves along with the particles"),
           ('SPACE', "Fixed", "The pattern stands still and the particles pass through it")]
CURVES = {"Size over Lifetime": "Size Curve", "Speed over Lifetime": "Speed Curve", "Color over Lifetime": "Color Ramp"}

STATS = "avat_stats"  # particle count, lowest and highest speed, on the faces of a liquid
PASSING_NODE = "Passing Through"  # on while a replay only passes through a frame
APPROVED = "Approved Cost"  # the heaviest liquid the user has agreed to compute
F, I, B, VEC = 'Float', 'Int', 'Bool', 'Vector'
# module: (toggle or None, [(input, type, default, slider min, slider max)])
# The range only limits dragging. Typing accepts any number, because Blender treats the limits of a
# modifier input as soft. Measured: any one slider at either end, on an otherwise
# default fountain, stays under 0.1 s per frame. Several heavy ends at once multiply and can still stall.
MODULES = {
    "Main": (None, [
        ("Duration", F, 5.0, 0.1, 60.0), ("Looping", B, True, None, None),
        ("Lifetime Min", F, 1.5, 0.05, 10.0), ("Lifetime Max", F, 2.5, 0.05, 10.0),
        ("Speed Min", F, 4.0, -20.0, 50.0), ("Speed Max", F, 5.0, -20.0, 50.0),
        ("Size Min", F, 0.08, 0.01, 0.3), ("Size Max", F, 0.15, 0.01, 0.3),
        ("Gravity", F, 1.0, -5.0, 5.0), ("Drag", F, 0.0, 0.0, 10.0), ("Force", VEC, (0, 0, 0), -50.0, 50.0),
        ("Max Particles", I, 10000, 0, 20000), ("Seed", I, 0, 0, 10000), ("Space", I, 0, 0, 1)]),
    "Emission": ("Use Emission", [
        ("Rate", F, 200.0, 0.0, 2000.0), ("Burst Count", I, 0, 0, 10000), ("Burst Time", F, 0.0, 0.0, 60.0),
        ("Burst Cycles", I, 1, 1, 50), ("Burst Interval", F, 0.5, 0.05, 10.0)]),
    "Shape": (None, [
        ("Shape", I, 0, 0, 4), ("Angle", F, 15.0, 0.0, 90.0), ("Radius", F, 0.2, 0.0, 10.0),
        ("Radius Thickness", F, 1.0, 0.0, 1.0), ("Arc", F, 360.0, 0.0, 360.0), ("Arc Mode", I, 0, 0, 3),
        ("Arc Speed", F, 1.0, -10.0, 10.0), ("Arc Spread", F, 0.0, 0.0, 1.0), ("Box Size", VEC, (1, 1, 1), 0.0, 20.0), ("Shape Object", 'Object', None, None, None),
        ("Randomize Direction", F, 0.0, 0.0, 1.0)]),
    "Size over Lifetime": ("Use Size Curve", []),
    "Speed over Lifetime": ("Use Speed Curve", []),
    "Color over Lifetime": ("Use Color Ramp", []),
    "Noise": ("Use Noise", [
        ("Noise Strength", F, 5.0, 0.0, 50.0), ("Noise Frequency", F, 0.7, 0.01, 10.0),
        ("Noise Scroll", F, 0.3, -5.0, 5.0), ("Noise Octaves", F, 1.0, 0.0, 4.0)]),
    "Collision": ("Use Collision", [
        ("Colliders", 'Collection', None, None, None), ("Bounce", F, 0.4, 0.0, 1.0), ("Friction", F, 0.1, 0.0, 1.0),
        ("Radius Scale", F, 1.0, 0.0, 3.0), ("Kill on Hit", B, False, None, None)]),
    "Dissolve": ("Use Dissolve", [
        ("Dissolve Strength", F, 0.0, -1.0, 1.0), ("Dissolve by Age", F, 0.0, 0.0, 1.0),
        ("Dissolve Pattern", I, 0, 0, 1), ("Dissolve Follow", I, 0, 0, 1), ("Pattern Size", F, 0.5, 0.05, 5.0),
        ("Distortion", F, 0.3, 0.0, 2.0), ("Dissolve Edge", F, 0.5, 0.0, 1.0), ("Dissolve Softness", F, 0.2, 0.0, 0.5)]),
    "Render": (None, [
        ("Render As", I, 0, 0, 2), ("Mesh Object", 'Object', None, None, None), ("Random Rotation", B, True, None, None),
        ("Material", 'Material', None, None, None),
        ("Surface Radius", F, 2.0, 0.5, 3.0), ("Voxel Size", F, 0.07, 0.03, 1.0),
        ("Threshold", F, 0.1, 0.01, 1.0), ("Adaptivity", F, 0.0, 0.0, 1.0), ("Smooth Iterations", I, 3, 0, 20),
        # New inputs go last: identifiers count up, and trees of older versions get theirs in this order.
        (APPROVED, F, 0.0, None, None),
        ("Curvature Smooth", F, 0.0, 0.0, 1.0), ("Curvature Size", F, 0.4, 0.1, 2.0)]),
}
# Upper face count of each level, with the measured cost of a million estimated faces on one frame.
SECONDS, SECONDS_CURVATURE, GIGABYTES = 0.3, 1.6, 0.3
LEVELS = [(0.3e6, "Light"), (1e6, "Medium"), (3e6, "Heavy"), (math.inf, "Dangerous")]
LIMIT = LEVELS[2][0]
ON_BY_DEFAULT = {"Use Emission", "Use Size Curve"}

PRESETS = {
    'FOUNTAIN': ("Fountain", "Steady upward spray", {}),
    'BURST': ("Burst", "One explosion in all directions", {
        "Rate": 0.0, "Burst Count": 1000, "Looping": False, "Shape": 1, "Speed Min": 2.0, "Speed Max": 7.0, "Drag": 1.0}),
    'DRIFT': ("Drift", "Slow turbulent cloud", {
        "Rate": 150.0, "Lifetime Min": 3.0, "Lifetime Max": 5.0, "Speed Min": 0.3, "Speed Max": 0.8, "Gravity": -0.05,
        "Drag": 1.5, "Angle": 25.0, "Radius": 0.4, "Use Noise": True, "Noise Strength": 4.0}),
}


class _S:
    """A node socket with operators. Vector operands make vector math."""

    def __init__(self, build, socket, vector=False):
        self.b, self.socket, self.vector = build, socket, vector

    def _do(self, op, a, b):
        vector = any(isinstance(v, _S) and v.vector for v in (a, b))
        return self.b.vmath(op, a, b) if vector else self.b.math(op, a, b)

    def __add__(self, o): return self._do('ADD', self, o)
    def __sub__(self, o): return self._do('SUBTRACT', self, o)
    def __rsub__(self, o): return self._do('SUBTRACT', o, self)
    def __mul__(self, o): return self._do('MULTIPLY', self, o)
    def __truediv__(self, o): return self._do('DIVIDE', self, o)
    def __neg__(self): return self._do('MULTIPLY', self, -1.0)
    __radd__, __rmul__ = __add__, __mul__


class _Build:
    def __init__(self, tree):
        self.tree, self.count = tree, 0
        self.groups = {}

    def node(self, kind, _inputs=None, **props):
        n = self.tree.nodes.new(kind)
        n.location = (self.count // 6 * 220, -(self.count % 6) * 260)
        self.count += 1
        for k, v in props.items():
            setattr(n, k, v)
        for k, v in (_inputs or {}).items():
            self.set(n, k, v)
        return n

    def set(self, node, key, value):
        """Connect or assign one input. Names pick the enabled socket, as nodes keep one per data type."""
        socket = node.inputs[key] if isinstance(key, int) else next(
            s for s in node.inputs if s.name == key and s.enabled)
        if isinstance(value, _S):
            value = value.socket
        if isinstance(value, bpy.types.NodeSocket):
            self.tree.links.new(value, socket)
        else:
            socket.default_value = value

    @staticmethod
    def out(node, name=None):
        return next(s for s in node.outputs if s.enabled and (name is None or s.name == name))

    def f(self, node, name=None):
        return _S(self, self.out(node, name))

    def v(self, node, name=None):
        return _S(self, self.out(node, name), True)

    def math(self, op, *args):
        n = self.node('ShaderNodeMath', operation=op)
        for i, a in enumerate(args):
            self.set(n, i, a)
        return self.f(n)

    def vmath(self, op, *args):
        n = self.node('ShaderNodeVectorMath', operation=op)
        for i, a in enumerate(args):
            scalar = isinstance(a, (int, float))
            self.set(n, "Scale" if op == 'SCALE' and i else i, (a,) * 3 if scalar and op != 'SCALE' else a)
        return _S(self, self.out(n), op not in {'DOT_PRODUCT', 'LENGTH', 'DISTANCE'})

    def xyz(self, x, y, z):
        return self.v(self.node('ShaderNodeCombineXYZ', {0: x, 1: y, 2: z}))

    def less(self, a, b): return self.math('LESS_THAN', a, b)

    def switch(self, kind, condition, no, yes):
        n = self.node('GeometryNodeSwitch', {"Switch": condition}, input_type=kind)
        for key, value in (("False", no), ("True", yes)):
            if value is not None:
                self.set(n, key, value)
        return _S(self, self.out(n), kind == 'VECTOR')

    def choose(self, kind, index, values):
        n = self.node('GeometryNodeIndexSwitch', data_type=kind)
        while len(n.index_switch_items) < len(values):
            n.index_switch_items.new()
        self.set(n, "Index", index)
        for i, value in enumerate(values):
            self.set(n, i + 1, value)
        return _S(self, self.out(n), kind == 'VECTOR')

    def attribute(self, name, kind='FLOAT'):
        n = self.node('GeometryNodeInputNamedAttribute', {"Name": name}, data_type=kind)
        return _S(self, self.out(n, "Attribute"), kind == 'FLOAT_VECTOR')

    def store(self, geometry, name, value, kind='FLOAT', domain='POINT'):
        return self.out(self.node('GeometryNodeStoreNamedAttribute', {"Geometry": geometry, "Name": name, "Value": value},
                                  data_type=kind, domain=domain))

    def random(self, seed, index, low=0.0, high=1.0):
        """Per particle and constant over its life: the id attribute picks the value."""
        return self.f(self.node('FunctionNodeRandomValue', {"Min": low, "Max": high, "Seed": seed * 101 + index}, data_type='FLOAT'))

    def sample(self, geometry, value, index, kind, domain):
        n = self.node('GeometryNodeSampleIndex', {"Geometry": geometry, "Value": value, "Index": index}, data_type=kind, domain=domain)
        return _S(self, self.out(n), kind == 'FLOAT_VECTOR')

    def transform(self, geometry, matrix):
        return self.out(self.node('GeometryNodeTransform', {"Geometry": geometry, "Transform": matrix}, mode='MATRIX'))

    def point(self, vector, matrix):
        return self.v(self.node('FunctionNodeTransformPoint', {"Vector": vector, "Transform": matrix}))

    def direction(self, vector, matrix):
        return self.v(self.node('FunctionNodeTransformDirection', {"Direction": vector, "Transform": matrix}))


def _interface(tree):
    """Create the inputs, or add the ones an older tree lacks. Existing inputs keep their identifiers and keyframes."""
    face = tree.interface
    known = {(i.item_type, i.name): i for i in face.items_tree if i.item_type == 'PANEL' or i.in_out == 'INPUT'}
    if not known:
        face.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    for module, (toggle, inputs) in MODULES.items():
        panel = known.get(('PANEL', module)) or face.new_panel(module, default_closed=module != "Main")
        rows = ([(toggle, B, toggle in ON_BY_DEFAULT, None, None)] if toggle else []) + inputs
        for name, kind, value, low, high in rows:
            if ('SOCKET', name) in known:
                continue
            socket = face.new_socket(name, in_out='INPUT', socket_type='NodeSocket' + kind, parent=panel)
            if value is not None:
                socket.default_value = value
            if low is not None:
                socket.min_value, socket.max_value = low, high
            socket.hide_in_modifier = name == APPROVED


def _emitted_bursts(b, get, time):
    """Bursts fired before `time`, counting every loop of the system."""
    def within(t):
        fired = b.math('CEIL', (t - get("Burst Time")) / get("Burst Interval"))
        return b.math('MINIMUM', b.math('MAXIMUM', fired, 0.0), get("Burst Cycles"))
    duration = get("Duration")
    loops = b.math('FLOOR', time / duration)
    looped = loops * within(duration) + within(time - loops * duration)
    return b.switch('FLOAT', get("Looping"), within(b.math('MINIMUM', time, duration)), looped)


def _along_arc(b, get, when, order):
    """Angle around local Z at which a particle is born."""
    travel = when * get("Arc Speed")  # turns since the start
    part = b.choose('FLOAT', get("Arc Mode"), [
        b.random(get("Seed"), 1), b.math('FRACT', travel), b.math('PINGPONG', travel, 1.0), order])
    # Spread leaves only steps of that part of the arc. The small number keeps a step that is met exactly.
    gap = get("Arc Spread")
    part = b.switch('FLOAT', b.less(0.0, gap), part, b.math('FLOOR', part / gap + 1e-4) * gap)
    return part * b.math('RADIANS', get("Arc"))


def _shape(b, get, source_mesh, when, order):
    """Position and direction of a new particle in the emitter's own space.

    `when` is its time of birth in seconds, `order` its place from 0 to 1 among those born on the same frame.
    """
    seed = get("Seed")
    angle = _along_arc(b, get, when, order)
    cos, sin = b.math('COSINE', angle), b.math('SINE', angle)
    r1, r2 = b.random(seed, 2), b.random(seed, 3)
    radius, thickness = get("Radius"), get("Radius Thickness")

    # Ball: uniform direction, radius from the shell (Radius Thickness 0) to the whole ball (1).
    z = r1 * 2.0 - 1.0
    ring = b.math('SQRT', b.math('MAXIMUM', 1.0 - z * z, 0.0))
    ball = b.xyz(ring * cos, ring * sin, z)
    dome = b.xyz(ring * cos, ring * sin, b.math('ABSOLUTE', z))
    inner = b.math('POWER', 1.0 - thickness, 3.0)
    depth = b.math('POWER', inner + (1.0 - inner) * r2, 1 / 3) * radius
    # Cone: the outer particles lean out by the full angle.
    inner = b.math('POWER', 1.0 - thickness, 2.0)
    out = b.math('SQRT', inner + (1.0 - inner) * r2)
    lean = b.math('RADIANS', get("Angle")) * out
    spread = b.math('SINE', lean)
    cone = b.xyz(spread * cos, spread * sin, b.math('COSINE', lean))
    disc = b.xyz(cos * out * radius, sin * out * radius, 0.0)
    box = b.xyz(b.random(seed, 4, -0.5, 0.5), b.random(seed, 5, -0.5, 0.5), b.random(seed, 6, -0.5, 0.5)) * get("Box Size")

    # Mesh: lay the triangle areas end to end as a line, so a uniform pick along it is area weighted.
    tris = b.out(b.node('GeometryNodeTriangulate', {"Mesh": source_mesh}))
    area = b.node('GeometryNodeInputMeshFaceArea')
    total = b.node('GeometryNodeAccumulateField', {"Value": b.out(area)}, data_type='FLOAT', domain='FACE')
    faces = b.f(b.node('GeometryNodeAttributeDomainSize', {"Geometry": tris}, component='MESH'), "Face Count")
    index = b.f(b.node('GeometryNodeInputIndex'))
    upto = b.sample(tris, b.out(total, "Leading"), index - 1.0, 'FLOAT', 'FACE')
    line = b.out(b.node('GeometryNodeMeshLine', {"Count": faces + 1.0}))
    line = b.out(b.node('GeometryNodeSetPosition', {
        "Geometry": line, "Position": b.xyz(b.switch('FLOAT', b.less(index, 0.5), upto, 0.0), 0.0, 0.0)}))
    curve = b.out(b.node('GeometryNodeMeshToCurve', {"Mesh": line}))
    pick = b.node('GeometryNodeSampleCurve', {"Curves": curve, "Value": index, "Factor": b.random(seed, 7)},
                  data_type='FLOAT', mode='FACTOR', use_all_curves=True)
    face = b.math('MINIMUM', b.math('FLOOR', b.f(pick, "Value")), faces - 1.0)
    position = b.v(b.node('GeometryNodeInputPosition'))
    corner = [b.sample(tris, position, face * 3.0 + float(k), 'FLOAT_VECTOR', 'CORNER') for k in range(3)]
    root = b.math('SQRT', r1)
    on_mesh = corner[0] * (1.0 - root) + corner[1] * (root * (1.0 - r2)) + corner[2] * (root * r2)
    normal = b.sample(tris, b.v(b.node('GeometryNodeInputNormal')), face, 'FLOAT_VECTOR', 'FACE')

    shape, up = get("Shape"), (0.0, 0.0, 1.0)
    start = b.choose('VECTOR', shape, [disc, ball * depth, dome * depth, box, on_mesh])
    heading = b.choose('VECTOR', shape, [cone, ball, dome, up, normal])
    z = b.random(seed, 8, -1.0, 1.0)
    angle = b.random(seed, 9, 0.0, 6.2831853)
    ring = b.math('SQRT', b.math('MAXIMUM', 1.0 - z * z, 0.0))
    anywhere = b.xyz(ring * b.math('COSINE', angle), ring * b.math('SINE', angle), z)
    amount = get("Randomize Direction")
    return start, b.vmath('NORMALIZE', heading * (1.0 - amount) + anywhere * amount)


def _curl_noise(b, get, time):
    """Divergence-free turbulence, so particles swirl instead of clumping together."""
    step = 0.05
    where = b.v(b.node('GeometryNodeInputPosition')) * get("Noise Frequency")

    def field(offset):
        n = b.node('ShaderNodeTexNoise', {"Vector": where + offset, "W": time * get("Noise Scroll") + get("Seed") * 7.3,
                                          "Scale": 1.0, "Detail": get("Noise Octaves")}, noise_dimensions='4D')
        return b.v(n, "Color")

    base = field((0.0, 0.0, 0.0))
    parts = []
    for axis in range(3):
        slope = field(tuple(step if i == axis else 0.0 for i in range(3))) - base
        n = b.node('ShaderNodeSeparateXYZ', {0: slope})
        parts.append([_S(b, s) for s in n.outputs])
    dx, dy, dz = parts
    curl = b.xyz(dy[2] - dz[1], dz[0] - dx[2], dx[1] - dy[0])
    return curl * (get("Noise Strength") / step)


def _pattern_place(b, get, start, velocity, birth):
    """Where a new particle belongs in the dissolve pattern: a position, and a distance along the stream.

    Neighbours in the liquid must get neighbouring places. Those born together are told apart by where they
    head for, those born one after the other by how far the stream has moved on in the meantime. That distance
    uses the settings and not the speed of the particle, or small differences would add up over time.
    Measured on several presets: looking further ahead than a tenth of a second, or along the stream at
    full length, puts neighbours in different cells and turns the pattern into grain.
    """
    pace = b.math('MAXIMUM', b.math('ABSOLUTE', get("Speed Min") + get("Speed Max")) * 0.5, 1.0)
    return start + velocity * 0.1, birth * pace * 0.5


def _dissolve(b, get, points, life):
    """Shrink the particles by a cell pattern, so that the liquid really breaks up before it is wrapped."""
    scale = b.math('DIVIDE', 1.0, get("Pattern Size"))
    warp = get("Distortion")

    def cells(where, along, dimensions, content):
        """From 0 in the middle of a cell to 1 far from every middle, with all values about equally common."""
        where, along = where * scale, along * scale if along else None
        extra = {"W": along} if along else {}
        noise = b.node('ShaderNodeTexNoise', {"Vector": where, "Scale": 1.0, "Detail": 1.0, **extra}, noise_dimensions=dimensions)
        where = where + (b.v(noise, "Color") - (0.5, 0.5, 0.5)) * (warp * 2.0)
        cell = b.node('ShaderNodeTexVoronoi', {"Vector": where, "Scale": 1.0, **extra}, voronoi_dimensions=dimensions)
        # The chance that a ball of this radius holds none of the randomly placed middles is exp(-volume).
        volume = b.math('POWER', b.f(cell, "Distance"), float(dimensions[0])) * content
        return 1.0 - b.math('EXPONENT', -volume)

    moving = cells(b.attribute("pattern", 'FLOAT_VECTOR'), b.attribute("pattern_along"), '4D', math.pi ** 2 / 2)
    still = cells(b.v(b.node('GeometryNodeInputPosition')), None, '3D', math.pi * 4 / 3)
    cell = b.switch('FLOAT', get("Dissolve Follow"), moving, still)
    cell = b.switch('FLOAT', get("Dissolve Pattern"), 1.0 - cell, cell)
    amount = get("Dissolve Strength") - get("Dissolve by Age") * life * 2.0
    amount = b.math('MINIMUM', b.math('MAXIMUM', cell + amount, 0.0), 1.0)
    # Kept inside 0 to 1, so that strength 1 always leaves everything and -1 nothing.
    edge, soft = get("Dissolve Edge"), get("Dissolve Softness")
    low = b.math('MINIMUM', b.math('MAXIMUM', edge - soft, 0.0), 0.999)
    high = b.math('MAXIMUM', b.math('MINIMUM', edge + soft, 1.0), low + 0.001)
    keep = b.f(b.node('ShaderNodeMapRange', {"Value": amount, "From Min": low, "From Max": high},
                      interpolation_type='SMOOTHSTEP'))
    points = b.store(points, "dissolve", keep)
    points = b.out(b.node('GeometryNodeDeleteGeometry', {
        "Geometry": points, "Selection": b.less(b.attribute("dissolve"), 0.02)}, domain='POINT'))
    return b.store(points, "size", b.attribute("size") * b.attribute("dissolve"))


class _Numbers:
    """Plain number version of _Build.math, so that panel and nodes share one formula."""

    @staticmethod
    def math(op, a, b=0.0):
        if op == 'DIVIDE':
            return a / b if b else 0.0  # like the node
        return {'MINIMUM': min, 'MAXIMUM': max, 'FLOOR': lambda x, _: math.floor(x), 'CEIL': lambda x, _: math.ceil(x)}[op](a, b)


def _peak_particles(m, get):
    """Most particles alive at one time, for settings that do not change during the animation."""
    longest, duration, loop = get("Lifetime Max"), get("Duration"), get("Looping")
    average = (get("Lifetime Min") + longest) * 0.5
    steady = get("Rate") * (average * loop + m.math('MINIMUM', average, duration) * (1.0 - loop))
    interval = get("Burst Interval")
    per_loop = m.math('MINIMUM', get("Burst Cycles"), m.math('CEIL', m.math('DIVIDE', duration, interval)))
    together = m.math('MINIMUM', per_loop, m.math('FLOOR', m.math('DIVIDE', longest, interval)) + 1.0)
    loops = m.math('FLOOR', m.math('DIVIDE', longest, duration)) * loop + 1.0
    total = (steady + get("Burst Count") * together * loops) * get("Use Emission")
    return m.math('MAXIMUM', m.math('MINIMUM', total, get("Max Particles")), 0.0)


def _faces(m, get, count):
    """Faces of the liquid if no particles overlapped; overlap only lowers it.

    A sphere built from voxel sized quads has 6 pi r^2 of them, half more than its smooth area.
    """
    low, high = get("Size Min"), get("Size Max")
    square = (low * low + low * high + high * high) * (1 / 3)
    ratio = m.math('DIVIDE', get("Surface Radius") * 0.5, get("Voxel Size"))
    return count * square * ratio * ratio * (6 * math.pi)


def _too_heavy(b, get, points):
    """Whether to show points instead of the liquid."""
    # The formula misses keyframed settings, the real count sees them.
    alive = b.f(b.node('GeometryNodeAttributeDomainSize', {"Geometry": points}, component='POINTCLOUD'), "Point Count")
    faces = _faces(b, get, b.math('MAXIMUM', _peak_particles(b, get), alive))
    return b.less(b.math('MAXIMUM', get(APPROVED), LIMIT), faces)


def build_tree():
    tree = bpy.data.node_groups.new(GROUP, 'GeometryNodeTree')
    tree.is_modifier = True
    _fill(tree)
    return tree


def _fill(tree):
    """Create the inputs and nodes of the current version in an empty tree."""
    tree[VERSION_KEY] = VERSION
    _interface(tree)
    b = _Build(tree)
    source = b.node('NodeGroupInput')

    def get(name):
        s = source.outputs[name]
        return _S(b, s, s.type == 'VECTOR')

    # matrix: emitter space -> simulation space. Identity when simulating locally.
    this = b.out(b.node('GeometryNodeObjectInfo', {"Object": b.out(b.node('GeometryNodeSelfObject'))}), "Transform")
    identity = b.out(b.node('FunctionNodeCombineTransform'))
    matrix = b.switch('MATRIX', get("Space"), this, identity)
    inverse = b.out(b.node('FunctionNodeInvertMatrix', {"Matrix": matrix}), "Matrix")
    to_local = b.out(b.node('FunctionNodeInvertMatrix', {"Matrix": this}), "Matrix")
    origin = b.point((0.0, 0.0, 0.0), matrix)

    begin = b.node('GeometryNodeSimulationInput')
    end = b.node('GeometryNodeSimulationOutput')
    begin.pair_with_output(end)
    for kind, name in (('FLOAT', "Time"), ('FLOAT', "Carry"), ('INT', "Next ID"), ('VECTOR', "Origin")):
        end.state_items.new(kind, name)
    b.set(begin, "Origin", origin)
    dt, time = b.f(begin, "Delta Time"), b.f(begin, "Time")
    now = time + dt

    # --- Emission: whole particles from the rate, with the fraction carried to the next frame.
    duration = get("Duration")
    active = b.switch('FLOAT', get("Looping"),
                      b.math('MINIMUM', now, duration) - b.math('MINIMUM', time, duration), dt)
    due = get("Rate") * active + b.f(begin, "Carry")
    steady = b.math('FLOOR', due + 1e-4)
    bursts = (_emitted_bursts(b, get, now) - _emitted_bursts(b, get, time)) * get("Burst Count")
    old = b.out(begin, "Geometry")
    alive = b.f(b.node('GeometryNodeAttributeDomainSize', {"Geometry": old}, component='POINTCLOUD'), "Point Count")
    room = b.math('MAXIMUM', get("Max Particles") - alive, 0.0)
    count = b.math('MINIMUM', (steady + bursts) * get("Use Emission"), room)
    b.set(end, "Time", now)
    b.set(end, "Carry", (due - steady) * get("Use Emission"))
    b.set(end, "Next ID", b.f(begin, "Next ID") + count)
    b.set(end, "Origin", origin)

    # --- Birth. A particle born part way through the frame only moves for the rest of it ("step").
    new = b.out(b.node('GeometryNodePoints', {"Count": count}))
    new = b.out(b.node('GeometryNodeSetID', {"Geometry": new, "ID": b.f(begin, "Next ID") + b.f(b.node('GeometryNodeInputIndex'))}))
    shape_object = b.out(b.node('GeometryNodeObjectInfo', {"Object": get("Shape Object")}, transform_space='RELATIVE'), "Geometry")
    seed, born = get("Seed"), b.random(get("Seed"), 10)
    order = b.f(b.node('GeometryNodeInputIndex')) / count
    birth = now - born * dt
    start, heading = _shape(b, get, b.out(b.node('GeometryNodeRealizeInstances', {"Geometry": shape_object})), birth, order)
    speed = b.random(seed, 11, get("Speed Min"), get("Speed Max"))
    velocity = b.vmath('NORMALIZE', b.direction(heading, matrix)) * speed
    new = b.store(new, "velocity", velocity, 'FLOAT_VECTOR')
    new = b.store(new, "age", 0.0)
    new = b.store(new, "lifetime", b.random(seed, 12, get("Lifetime Min"), get("Lifetime Max")))
    new = b.store(new, "start_size", b.random(seed, 13, get("Size Min"), get("Size Max")))
    new = b.store(new, "step", born * dt)
    trail = (b.v(begin, "Origin") - origin) * born  # where a moving emitter was at that moment
    new = b.out(b.node('GeometryNodeSetPosition', {"Geometry": new, "Position": b.point(start, matrix) + trail}))
    place, along = _pattern_place(b, get, b.v(b.node('GeometryNodeInputPosition')), b.attribute("velocity", 'FLOAT_VECTOR'), birth)
    new = b.store(b.store(new, "pattern", place, 'FLOAT_VECTOR'), "pattern_along", along)
    join = b.node('GeometryNodeJoinGeometry')
    b.set(join, 0, new)
    b.set(join, 0, b.store(old, "step", dt))
    points = b.out(join)

    # --- Forces, then drag.
    step, life = b.attribute("step"), b.attribute("age") / b.attribute("lifetime")
    push = b.xyz(0.0, 0.0, get("Gravity") * -9.81) + get("Force")
    push = b.switch('VECTOR', get("Space"), push, b.direction(push, to_local))
    push = push + b.switch('VECTOR', get("Use Noise"), (0.0, 0.0, 0.0), _curl_noise(b, get, now))
    before = b.node('GeometryNodeCaptureAttribute', {"Geometry": points}, domain='POINT')
    before.capture_items.new('VECTOR', "Velocity")
    b.set(before, "Velocity", b.attribute("velocity", 'FLOAT_VECTOR'))
    points = b.out(before, "Geometry")
    velocity = (b.attribute("velocity", 'FLOAT_VECTOR') + push * step) * b.math('EXPONENT', -(get("Drag") * step))
    points = b.store(points, "velocity", velocity, 'FLOAT_VECTOR')

    # --- Motion and collision.
    curve = b.node('ShaderNodeFloatCurve', {"Value": life}, name="Speed Curve", label="Speed Curve")
    velocity = b.attribute("velocity", 'FLOAT_VECTOR')
    position = b.v(b.node('GeometryNodeInputPosition'))
    # Averaging the speeds before and after the step makes constant acceleration exact at any frame rate.
    move = (velocity + b.v(before, "Velocity")) * 0.5 * (step * b.switch('FLOAT', get("Use Speed Curve"), 1.0, b.f(curve)))
    collection = b.out(b.node('GeometryNodeCollectionInfo', {"Collection": get("Colliders")}, transform_space='RELATIVE'))
    walls = b.transform(b.out(b.node('GeometryNodeRealizeInstances', {"Geometry": collection})), matrix)
    walls = b.switch('GEOMETRY', get("Use Collision"), None, walls)
    radius = b.attribute("start_size") * 0.5 * get("Radius Scale")
    # Travel to the first contact, then spend the rest of the step along the deflected path. Stopping at
    # each contact is what keeps fast particles from sliding out through corners.
    slow = b.vmath('LENGTH', push) * dt * 2.0
    gain = velocity - b.v(before, "Velocity")  # speed the forces add during the part of the step still ahead
    hits, bounces = 0.0, 3
    for i in range(bounces):
        # Look a few radii past the step: a grazing path touches the surface long before its centre does.
        ray = b.node('GeometryNodeRaycast', {"Target Geometry": walls, "Source Position": position, "Ray Direction": move,
                                             "Ray Length": b.vmath('LENGTH', move) + radius * 4.0})
        normal = b.v(ray, "Hit Normal")
        normal = normal * -b.math('SIGN', b.vmath('DOT_PRODUCT', normal, move))
        near = b.vmath('DOT_PRODUCT', position - b.v(ray, "Hit Position"), normal)
        approach = -b.vmath('DOT_PRODUCT', move, normal)
        hit = b.f(ray, "Is Hit") * b.less(near - approach, radius)
        part = b.math('MINIMUM', b.math('MAXIMUM', (near - radius) / approach, 0.0), 1.0)
        contact = position + move * part + normal * b.math('MAXIMUM', radius - near, 0.0)
        after = gain * (1.0 - part)
        arriving = velocity - after
        into = b.vmath('DOT_PRODUCT', arriving, normal)
        # Below the speed gravity adds in two steps the particle is resting, and bouncing would jitter.
        rebound = get("Bounce") * b.less(slow, b.math('ABSOLUTE', into))
        rest = move * (1.0 - part)
        rest = rest + normal * (approach * (1.0 - part) * (rebound + 1.0)) if i < bounces - 1 else (0.0, 0.0, 0.0)
        bounced = (arriving - normal * into) * (1.0 - get("Friction")) - normal * (into * rebound) + after
        position = b.switch('VECTOR', hit, position + (move if i == bounces - 1 else (0.0, 0.0, 0.0)), contact)
        # Without a hit the untouched move is carried to the last round, which applies it.
        move = b.switch('VECTOR', hit, move, rest)
        velocity = b.switch('VECTOR', hit, velocity, bounced)
        gain = b.switch('VECTOR', hit, gain, after)
        hits = hit + hits
    capture = b.node('GeometryNodeCaptureAttribute', {"Geometry": points}, domain='POINT')
    for kind, name, value in (('VECTOR', "P", position), ('VECTOR', "V", velocity), ('FLOAT', "Hit", hits)):
        capture.capture_items.new(kind, name)
        b.set(capture, name, value)
    points = b.store(b.out(capture, "Geometry"), "velocity", b.v(capture, "V"), 'FLOAT_VECTOR')
    points = b.out(b.node('GeometryNodeSetPosition', {"Geometry": points, "Position": b.v(capture, "P")}))

    # --- Death.
    points = b.store(points, "age", b.attribute("age") + step)
    dead = b.less(b.attribute("lifetime"), b.attribute("age")) + b.f(capture, "Hit") * get("Kill on Hit")
    points = b.out(b.node('GeometryNodeDeleteGeometry', {"Geometry": points, "Selection": dead}, domain='POINT'))
    b.set(end, "Geometry", points)

    # --- Look: evaluated after the simulation, so these changes need no replay.
    points = b.out(end, "Geometry")
    curve = b.node('ShaderNodeFloatCurve', {"Value": life}, name="Size Curve", label="Size Curve")
    size = b.attribute("start_size") * b.switch('FLOAT', get("Use Size Curve"), 1.0, b.f(curve))
    points = b.store(points, "size", size)
    points = b.switch('GEOMETRY', get("Use Dissolve"), points, _dissolve(b, get, points, life)).socket
    ramp = b.node('ShaderNodeValToRGB', {"Fac": life}, name="Color Ramp", label="Color Ramp")
    color = b.switch('RGBA', get("Use Color Ramp"), (1.0, 1.0, 1.0, 1.0), b.out(ramp, "Color"))
    points = b.store(points, "color", color, 'FLOAT_COLOR')  # the name before 0.4.0, which Cycles reads as black
    points = b.store(points, look.COLOR, color, 'FLOAT_COLOR')
    size = b.attribute("size")
    dots = b.out(b.node('GeometryNodeSetPointRadius', {"Points": points, "Radius": size * 0.5}))
    turn = b.xyz(*(b.random(seed, k, 0.0, 6.2831853) for k in (14, 15, 16)))
    turn = b.switch('VECTOR', get("Random Rotation"), (0.0, 0.0, 0.0), turn)
    piece = b.out(b.node('GeometryNodeObjectInfo', {"Object": get("Mesh Object"), "As Instance": True}), "Geometry")
    copies = b.out(b.node('GeometryNodeInstanceOnPoints', {
        "Points": points, "Instance": piece, "Rotation": b.out(b.node('FunctionNodeEulerToRotation', {"Euler": turn})),
        "Scale": size}))
    surface = particles.wrap(tree, points, (size * (get("Surface Radius") * 0.5)).socket, source.outputs)
    # The liquid takes the color of the particle nearest to each of its vertices.
    nearest = b.f(b.node('GeometryNodeSampleNearest', {"Geometry": points}, domain='POINT'))
    color = b.sample(points, b.attribute(look.COLOR, 'FLOAT_COLOR'), nearest, 'FLOAT_COLOR', 'POINT')
    color = b.switch('RGBA', get("Use Color Ramp"), (1.0, 1.0, 1.0, 1.0), color)
    surface = b.store(surface, look.COLOR, color, 'FLOAT_COLOR')
    # What the playback panel reports, as the particles themselves are gone from a liquid.
    speeds = b.node('GeometryNodeAttributeStatistic', {
        "Geometry": points, "Attribute": b.vmath('LENGTH', b.attribute("velocity", 'FLOAT_VECTOR'))}, domain='POINT')
    alive = b.f(b.node('GeometryNodeAttributeDomainSize', {"Geometry": points}, component='POINTCLOUD'), "Point Count")
    surface = b.store(surface, STATS, b.xyz(alive, b.f(speeds, "Min"), b.f(speeds, "Max")), 'FLOAT_VECTOR', 'FACE')
    # A switch only computes the side it shows, so a blocked liquid costs nothing. Neither do the frames
    # that a replay only passes through.
    passing = b.f(b.node('FunctionNodeInputBool', name=PASSING_NODE, label=PASSING_NODE))
    surface = b.switch('GEOMETRY', b.math('MAXIMUM', _too_heavy(b, get, points), passing), surface, dots)
    shown = b.choose('GEOMETRY', get("Render As"), [dots, copies, surface])
    material = get("Material")
    shown = b.out(b.node('GeometryNodeSetMaterial', {"Geometry": shown, "Material": material}))
    # Mesh copies keep their own materials.
    shown = b.choose('GEOMETRY', get("Render As"), [shown, copies, shown])
    b.set(b.node('NodeGroupOutput'), 0, b.transform(shown, inverse))

    points = tree.nodes["Size Curve"].mapping.curves[0].points
    points[0].location, points[1].location = (0.0, 1.0), (1.0, 0.0)
    points.new(0.6, 0.9)
    tree.nodes["Size Curve"].mapping.update()
    points = tree.nodes["Speed Curve"].mapping.curves[0].points
    points[0].location, points[1].location = (0.0, 1.0), (1.0, 0.2)
    tree.nodes["Speed Curve"].mapping.update()
    ramp = tree.nodes["Color Ramp"].color_ramp.elements
    ramp[0].color, ramp[1].color = (0.6, 0.9, 1.0, 1.0), (0.05, 0.2, 0.7, 1.0)


def _read_curves(tree):
    out = {}
    for name in CURVES.values():
        node = tree.nodes[name]
        if node.type == 'VALTORGB':
            ramp = node.color_ramp
            out[name] = (ramp.color_mode, ramp.interpolation, ramp.hue_interpolation,
                         [(e.position, tuple(e.color)) for e in ramp.elements])
        else:
            out[name] = (node.mapping.extend, [(tuple(p.location), p.handle_type) for p in node.mapping.curves[0].points])
    return out


def _write_curves(tree, saved):
    for name, data in saved.items():
        node = tree.nodes[name]
        if node.type == 'VALTORGB':
            ramp = node.color_ramp
            ramp.color_mode, ramp.interpolation, ramp.hue_interpolation, wanted = data
            while len(ramp.elements) > 1:
                ramp.elements.remove(ramp.elements[0])
            ramp.elements[0].position, ramp.elements[0].color = wanted[0]
            for position, color in wanted[1:]:
                ramp.elements.new(position).color = color
        else:
            mapping, (mapping.extend, wanted) = node.mapping, data
            points = mapping.curves[0].points
            while len(points) > 2:
                points.remove(points[1])
            while len(points) < len(wanted):
                points.new(0.5, 0.5)
            for point, (location, handle) in zip(points, wanted):
                point.location, point.handle_type = location, handle
            mapping.update()


VERSION_KEY, VERSION = "avat_version", 9
REMOVED = {"Random Roll"}  # inputs that only 0.4.0 had
RENAMED = {"Volume": "Radius Thickness"}  # in 0.9.0
# Node and link counts of trees made by 0.2.x, 0.3.0, 0.4.0, 0.5.0 to 0.6.3, 0.7.0, 0.8.0 and 0.9.0 to 0.10.1. Anything else was edited by hand.
RELEASED = {(517, 857), (559, 929), (584, 967), (573, 950), (616, 1005), (692, 1149), (708, 1177)}

def _upgrade(tree):
    """Rebuild a tree of an older version in place. Inputs, keyframes and curves are kept."""
    if tree.get(VERSION_KEY, 0) >= VERSION or (len(tree.nodes), len(tree.links)) not in RELEASED:
        return
    curves = _read_curves(tree)
    known = {i.name for i in tree.interface.items_tree}
    tree.nodes.clear()
    for item in [i for i in tree.interface.items_tree if i.item_type == 'SOCKET' and i.name in REMOVED]:
        tree.interface.remove(item)
    _fill(tree)
    _write_curves(tree, curves)
    # Blender gives modifiers that already use the tree a zero for a new input, whatever its default.
    added = {i.name: (i.identifier, i.default_value) for i in tree.interface.items_tree
             if i.name in {"Curvature Smooth", "Curvature Size", "Arc", "Arc Speed",
                           "Pattern Size", "Distortion", "Dissolve Edge", "Dissolve Softness"} - known}
    for obj in bpy.data.objects:
        for mod in obj.modifiers:
            if mod.type == 'NODES' and mod.node_group == tree:
                for identifier, default in added.values():
                    mod[identifier] = default


def _leave_billboards():
    """0.4.0 could show billboards. Objects that do become points again."""
    for obj in bpy.data.objects:
        if modifier(obj) and value(obj, "Render As") > 2:
            set_inputs(obj, **{"Render As": 0})
            match_material(obj)
        if look.OLD_BILLBOARD in obj:
            del obj[look.OLD_BILLBOARD]
    view = bpy.data.objects.get(look.OLD_VIEW)
    if view and not view.users:
        bpy.data.objects.remove(view)


def upgrade_trees():
    """Give trees saved by older versions the current slider ranges and features. Values are left alone."""
    ranges = {name: (low, high) for _, inputs in MODULES.values() for name, _, _, low, high in inputs if low is not None}
    for tree in bpy.data.node_groups:
        if tree.library or not _is_ours(tree):
            continue
        for item in tree.interface.items_tree:
            if item.item_type == 'SOCKET' and item.name in RENAMED:
                item.name = RENAMED[item.name]
        _upgrade(tree)
        for item in tree.interface.items_tree:
            if item.item_type == 'SOCKET' and item.in_out == 'INPUT' and item.name in ranges:
                low, high = ranges[item.name]
                if abs(item.min_value - low) > 1e-5 or abs(item.max_value - high) > 1e-5:
                    item.min_value, item.max_value = low, high
    _leave_billboards()


@persistent
def _on_load(*_):
    upgrade_trees()


def _is_ours(tree):
    """The name alone is not enough: before 0.6.3 the preview of a bake called "Particles..." had such a name too."""
    return (tree.bl_idname == 'GeometryNodeTree' and tree.name.startswith(GROUP)
            and (VERSION_KEY in tree or "Render As" in tree.interface.items_tree))


def modifier(obj):
    """The particle modifier of an object, or None."""
    if obj is None or obj.type != 'MESH':
        return None
    return next((m for m in obj.modifiers if m.type == 'NODES' and m.node_group
                 and _is_ours(m.node_group)), None)


def identifiers(mod):
    return {i.name: i.identifier for i in mod.node_group.interface.items_tree
            if i.item_type == 'SOCKET' and i.in_out == 'INPUT'}


def set_inputs(obj, **values):
    mod = modifier(obj)
    ids = identifiers(mod)
    for name, value in values.items():
        mod[ids[name]] = value
    obj.update_tag()


def value(obj, name, missing=None):
    """`missing` stands in for an input that a tree lacks because it could not be upgraded."""
    mod = modifier(obj)
    ids = identifiers(mod)
    return mod[ids[name]] if missing is None or name in ids else missing


def liquid_cost(obj):
    """Estimated faces of the liquid at its fullest, without computing it."""
    mod = modifier(obj)
    ids = identifiers(mod)

    def get(name):
        return mod[ids[name]]

    return _faces(_Numbers, get, _peak_particles(_Numbers, get))


def seconds(obj, cost):
    """Estimated time of one frame. Most of it goes into the curvature step."""
    return cost / 1e6 * (SECONDS_CURVATURE if value(obj, "Curvature Smooth") > 0 else SECONDS)


def level(cost):
    return next(name for limit, name in LEVELS if cost <= limit)


def is_blocked(obj):
    """The liquid was asked for, but points are shown because it is too heavy."""
    return value(obj, "Render As") == 2 and liquid_cost(obj) > max(LIMIT, value(obj, APPROVED))


def shows_points(obj, depsgraph):
    return any(i.object.type == 'POINTCLOUD' and i.parent and i.parent.original == obj for i in depsgraph.object_instances)


def create(context, preset='FOUNTAIN'):
    label, _, values = PRESETS[preset]
    obj = bpy.data.objects.new(f"Particles {label}", bpy.data.meshes.new("Particles"))
    context.collection.objects.link(obj)
    obj.location = context.scene.cursor.location
    mod = obj.modifiers.new("Particles", 'NODES')
    mod.node_group = build_tree()
    set_inputs(obj, **values)
    match_material(obj)
    return obj


def match_material(obj):
    """Give the object a material that shows its particle colors, unless it has one of the user's."""
    set_inputs(obj, Material=look.suggest_material(obj, value(obj, "Material")))


def _choice(name, items):
    """An enum on the object that reads and writes an integer input of the modifier."""
    def read(obj):
        return value(obj, name) if modifier(obj) else 0

    def write(obj, index):
        if modifier(obj):
            set_inputs(obj, **{name: index})

    return bpy.props.EnumProperty(name=name, items=items, get=read, set=write, options={'SKIP_SAVE'})


CHOICES = {"Space": ("advanced_vat_space", SPACES), "Shape": ("advanced_vat_shape", SHAPES),
           "Arc Mode": ("advanced_vat_arc_mode", ARC_MODES),
           "Dissolve Pattern": ("advanced_vat_pattern", PATTERNS), "Dissolve Follow": ("advanced_vat_follow", FOLLOWS),
           "Render As": ("advanced_vat_render", RENDERS)}


def register():
    for name, (attr, items) in CHOICES.items():
        setattr(bpy.types.Object, attr, _choice(name, items))
    bpy.app.handlers.load_post.append(_on_load)
    # Files are not accessible while an add-on registers, so the open one is updated right after.
    bpy.app.timers.register(upgrade_trees, first_interval=0)


def unregister():
    bpy.app.handlers.load_post.remove(_on_load)
    if bpy.app.timers.is_registered(upgrade_trees):
        bpy.app.timers.unregister(upgrade_trees)
    for attr, _ in CHOICES.values():
        delattr(bpy.types.Object, attr)
