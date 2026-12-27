# SPDX-License-Identifier: GPL-3.0-or-later
"""Floating playback panel in the viewport, laid out like the Particle Effect panel of Unity.

It is one gizmo, because gizmos receive clicks and drags in the viewport without a running modal operator.
"""

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from . import emitter, playback

WIDTH, ROW, PAD = 216, 20, 6  # at a UI scale of 1
FIELD_X = 104  # where values start
BACK, HEAD, BUTTON, HOVER, FIELD = (.1, .1, .1, .92), (.16, .16, .16, 1), (.35, .35, .35, 1), (.45, .45, .45, 1), (.2, .2, .2, 1)
TEXT, ACCENT = (.86, .86, .86, 1), (.45, .85, 1, 1)
CHECKS = (("resimulate", "Resimulate"), ("show_bounds", "Show Bounds"), ("only_selected", "Show Only Selected"))
DRAGGED = ("playback_speed", "playback_time")  # the label drags as well as the field, like in Unity
BLANK = "blank"  # catches clicks between the controls, so they do not select what is behind the panel


def layout(context):
    """{part: (x, y, width, height)} in pixels of the region, from the bottom left. 'panel' is the whole."""
    settings, scale = context.scene.advanced_vat, context.preferences.system.ui_scale
    region = context.region
    width = WIDTH * scale
    rows = 1 if settings.controls_closed else 6 + len(CHECKS)
    height = (rows * ROW + PAD * (0 if settings.controls_closed else 2)) * scale
    # The sidebar may lie on top of the viewport.
    covered = sum(r.width for r in context.area.regions if r.type == 'UI' and r.width > 1
                  and r.alignment == 'RIGHT') if context.preferences.system.use_region_overlap else 0
    right, bottom = (v * scale for v in settings.controls_offset)
    x = max(min(region.width - covered - width - right, region.width - covered - width), 0)
    y = max(min(bottom, region.height - height), 0)
    top = y + height

    def row(i, left=PAD, w=WIDTH - 2 * PAD):
        return (x + left * scale, top - ((i + 1) * ROW + (PAD if i else 0)) * scale, w * scale, ROW * scale)

    parts = {"panel": (x, y, width, height), "fold": row(0, 0, ROW + PAD), "header": row(0, 0, WIDTH)}
    if settings.controls_closed:
        return parts
    third = (WIDTH - 2 * PAD) / 3
    for i, name in enumerate(("play", "restart", "stop")):
        parts[name] = row(1, PAD + i * third, third - 1)
    parts["playback_speed"], parts["playback_time"] = (row(i) for i in (2, 3))
    parts["count"], parts["speeds"] = row(4), row(5)
    for i, (name, _) in enumerate(CHECKS):
        parts[name] = row(6 + i)
    return parts


def field(rect, scale):
    """The part of a row that holds the value."""
    left = (FIELD_X - PAD) * scale
    return rect[0] + left, rect[1], rect[2] - left, rect[3]


ORDER = ["fold", "header", "play", "restart", "stop", "playback_speed", "playback_time"] + [c[0] for c in CHECKS] + [BLANK]


def part_at(context, position):
    def inside(rect):
        return rect[0] <= position[0] < rect[0] + rect[2] and rect[1] <= position[1] < rect[1] + rect[3]

    parts = layout(context)
    if not inside(parts["panel"]):
        return None
    return next((name for name in ORDER if name in parts and inside(parts[name])), BLANK)


def _shapes(kind, points, color):
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    shader.uniform_float("color", color)
    batch_for_shader(shader, kind, {"pos": points}).draw(shader)


def _rect(rect, color, gap=0.0):
    x, y, w, h = rect[0], rect[1] + gap, rect[2], rect[3] - 2 * gap
    _shapes('TRIS', [(x, y), (x + w, y), (x + w, y + h), (x, y), (x + w, y + h), (x, y + h)], color)


def _text(rect, text, scale, center=False, color=TEXT):
    blf.size(0, 11 * scale)
    w = blf.dimensions(0, text)[0]
    blf.color(0, *color)
    blf.position(0, rect[0] + ((rect[2] - w) / 2 if center else 0), rect[1] + rect[3] / 2 - 4 * scale, 0)
    blf.draw(0, text)


class AVAT_GT_playback(bpy.types.Gizmo):
    bl_idname = "AVAT_GT_playback"

    def setup(self):
        self.part, self.moved = None, False

    def test_select(self, context, location):
        part = part_at(context, location)
        if part != self.part:
            if (part in DRAGGED) != (self.part in DRAGGED):
                context.window.cursor_set('MOVE_X' if part in DRAGGED else 'DEFAULT')
            self.part = part
            context.area.tag_redraw()
        return -1 if part is None else ORDER.index(part)

    def draw(self, context):
        obj, settings, scale = context.active_object, context.scene.advanced_vat, context.preferences.system.ui_scale
        parts, gap = layout(context), scale
        hover = self.part if self.is_highlight or self.is_modal else None
        gpu.state.blend_set('ALPHA')
        gpu.state.depth_test_set('NONE')
        _rect(parts["panel"], BACK)
        _rect(parts["header"], HEAD)
        x, y, w, h = parts["fold"]
        cx, cy, r = x + w / 2, y + h / 2, 4 * scale
        _shapes('TRIS', [(cx - r, cy + r), (cx - r, cy - r), (cx + r, cy)] if settings.controls_closed
                else [(cx - r, cy + r / 2), (cx + r, cy + r / 2), (cx, cy - r)], TEXT)
        x, y, w, h = parts["header"]
        indent = parts["fold"][2]
        _text((x + indent, y, w - indent, h), "Resimulating..." if playback.is_replaying() else "Particles", scale)
        if not settings.controls_closed:
            for name, label in (("play", "Pause" if playback.is_playing() else "Play"), ("restart", "Restart"), ("stop", "Stop")):
                _rect(parts[name], HOVER if hover == name else BUTTON, gap)
                _text(parts[name], label, scale, center=True)
            for name, label in (("playback_speed", "Playback Speed"), ("playback_time", "Playback Time")):
                _text(parts[name], label, scale)
                x, y, w, h = field(parts[name], scale)
                _rect((x, y, w, h), BUTTON if hover == name else FIELD, gap)
                _text((x + 5 * scale, y, w, h), f"{getattr(settings, name):.2f}", scale)
            stats = playback.stats(context, obj)
            speeds = "-" if stats.slowest is None else f"{stats.slowest:.1f} - {stats.fastest:.1f}"
            for name, label, text in (("count", "Particles", f"{stats.count:,}"), ("speeds", "Speed Range", speeds)):
                x, y, w, h = parts[name]
                _text(parts[name], label, scale)
                _text((x + (FIELD_X - PAD + 5) * scale, y, w, h), text, scale)
            for name, label in CHECKS:
                x, y, w, h = parts[name]
                side = 12 * scale
                box = (x, y + (h - side) / 2, side, side)
                _rect(box, BUTTON if hover == name else FIELD)
                if getattr(settings, name):
                    gpu.state.line_width_set(2 * scale)
                    _shapes('LINE_STRIP', [(x + side * a, box[1] + side * b) for a, b in ((.2, .5), (.42, .25), (.82, .78))], ACCENT)
                    gpu.state.line_width_set(1)
                _text((x + 18 * scale, y, w, h), label, scale)
        gpu.state.blend_set('NONE')

    def invoke(self, context, event):
        scene, settings = context.scene, context.scene.advanced_vat
        self.part = part = part_at(context, (event.mouse_region_x, event.mouse_region_y))
        self.moved, self.start = False, (event.mouse_region_x, event.mouse_region_y)
        self.before = tuple(settings.controls_offset) if part == "header" else getattr(settings, part, None)
        if part == "fold":
            settings.controls_closed = not settings.controls_closed
        elif part == "play":
            playback.pause() if playback.is_playing() else playback.play()
        elif part == "restart":
            playback.restart(scene)
        elif part == "stop":
            playback.stop(scene)
        elif part in dict(CHECKS):
            setattr(settings, part, not getattr(settings, part))
        context.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def modal(self, context, event, tweak):
        settings, scale = context.scene.advanced_vat, context.preferences.system.ui_scale
        dx, dy = event.mouse_region_x - self.start[0], event.mouse_region_y - self.start[1]
        self.moved = self.moved or abs(dx) + abs(dy) > 3 * scale
        if event.type == 'MOUSEMOVE' and self.moved:
            if self.part == "header":
                settings.controls_offset = (round(self.before[0] - dx / scale), round(self.before[1] + dy / scale))
            elif self.part == "playback_speed":
                settings.playback_speed = round(min(max(self.before + dx / scale * 0.01, 0.05), 5.0), 2)
            elif self.part == "playback_time":
                playback.pause()
                settings.playback_time = max(self.before + dx / scale * 0.02, 0.0)
            context.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def exit(self, context, cancel):
        settings = context.scene.advanced_vat
        if self.part == "header":  # keep what is visible, so dragging back out of a corner starts at once
            scale, parts = context.preferences.system.ui_scale, layout(context)
            settings.controls_offset[1] = round(parts["panel"][1] / scale)
        if self.part in DRAGGED:
            if cancel:
                setattr(settings, self.part, self.before)
            elif not self.moved and self.start[0] >= field(layout(context)[self.part], context.preferences.system.ui_scale)[0]:
                bpy.ops.advanced_vat.playback_value('INVOKE_DEFAULT', name=self.part)


class AVAT_GGT_playback(bpy.types.GizmoGroup):
    bl_idname = "AVAT_GGT_playback"
    bl_label = "Particle Playback"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'PERSISTENT', 'SCALE', 'SHOW_MODAL_ALL'}

    @classmethod
    def poll(cls, context):
        return context.scene.advanced_vat.show_controls and emitter.modifier(context.active_object) is not None

    def setup(self, context):
        gizmo = self.gizmos.new(AVAT_GT_playback.bl_idname)
        gizmo.use_draw_modal = True


classes = (AVAT_GT_playback, AVAT_GGT_playback)
