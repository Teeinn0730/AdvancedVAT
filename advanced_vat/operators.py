# SPDX-License-Identifier: GPL-3.0-or-later
import bpy

from . import bake, encode
from .sampler import BakeError


class _Stepped:
    """Runs a generator to completion from scripts, or one frame per timer tick from the UI."""

    _timer = None

    def execute(self, context):
        outcome = {}
        try:
            for _ in self.job(context, outcome):
                pass
        except BakeError as ex:
            self.report({'ERROR'}, str(ex))
            return {'CANCELLED'}
        self.done(context, outcome)
        return {'FINISHED'}

    def invoke(self, context, event):
        self._outcome = {}
        self._job = self.job(context, self._outcome)
        self._step, self._total = 0, max(bake.total_steps(context, context.scene.advanced_vat), 1)
        self._timer = context.window_manager.event_timer_add(0.001, window=context.window)
        context.window_manager.advanced_vat_progress = 0.0
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type == 'ESC':
            self._job.close()  # runs the generator's cleanup, which restores the frame
            self._finish(context)
            self.report({'WARNING'}, "Cancelled, nothing was written")
            return {'CANCELLED'}
        if event.type != 'TIMER':
            return {'RUNNING_MODAL'}
        try:
            next(self._job)
        except StopIteration:
            self._finish(context)
            self.done(context, self._outcome)
            return {'FINISHED'}
        except BakeError as ex:
            self._finish(context)
            self.report({'ERROR'}, str(ex))
            return {'CANCELLED'}
        except Exception:
            self._finish(context)
            raise
        self._step += 1
        context.window_manager.advanced_vat_progress = min(self._step / self._total, 1.0)
        self._redraw(context)
        return {'RUNNING_MODAL'}

    def _finish(self, context):
        context.window_manager.event_timer_remove(self._timer)
        context.window_manager.advanced_vat_progress = -1.0
        self._redraw(context)

    @staticmethod
    def _redraw(context):
        for area in context.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


class AVAT_OT_bake(_Stepped, bpy.types.Operator):
    bl_idname = "advanced_vat.bake"
    bl_label = "Bake VAT"
    bl_description = "Play the frame range and write textures, mesh and JSON. Esc cancels"

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and context.window_manager.advanced_vat_progress < 0

    def job(self, context, outcome):
        return bake.bake(context, context.scene.advanced_vat, outcome)

    def done(self, context, outcome):
        info = outcome["info"]
        text = f"{info['triangles']:,} tris, {info['frames']} frames, position {info['width']}x{info['rows'] * (info['frames'] + (info['mode'] == 'BONE'))}"
        if info["lutWidth"]:
            text += f", lookup {info['lutWidth']}x{info['lutRows'] * info['frames']}"
        if info["mode"] == 'BONE':
            text += f", {info['elements']} bones, average error {info['errorAverage']:.2g} m, largest {info['errorMax']:.2g} m"
        context.scene.advanced_vat.report = text
        for warning in outcome["warnings"]:
            self.report({'WARNING'}, warning)
        self.report({'INFO'}, f"VAT written to {outcome['folder']}: {text}")


class AVAT_OT_analyze(_Stepped, bpy.types.Operator):
    bl_idname = "advanced_vat.analyze"
    bl_label = "Analyze Triangles"
    bl_description = "Play the range without writing anything and report the busiest frame"

    poll = AVAT_OT_bake.poll

    def job(self, context, outcome):
        context.scene.advanced_vat.analysis = ""  # a failed run must not leave an old result behind
        return bake.analyze(context, context.scene.advanced_vat, outcome)

    def done(self, context, outcome):
        scene, settings = context.scene, context.scene.advanced_vat
        tris = outcome["triangles"]
        peak = max(tris)
        frames = bake.frame_list(scene, settings)
        try:
            w, r = encode.layout(peak * 3, len(tris), int(settings.max_texture_size), "Lookup")
            lookup = f"{w} x {r * len(tris)}"
        except BakeError:
            lookup = "Too big for Max Texture Size"
        rows = [("Target", outcome["target"]), ("Frames", f"{frames[0]} - {frames[-1]}"), ("Peak", f"{peak:,} tris"),
                ("Peak Frame", str(frames[tris.index(peak)])), ("Average", f"{sum(tris) // len(tris):,} tris"),
                ("Lookup Texture", lookup)]
        settings.analysis = "\n".join(f"{name}\t{value}" for name, value in rows)
        self.report({'INFO'}, ", ".join(f"{name}: {value}" for name, value in rows[2:]))


class AVAT_OT_open_folder(bpy.types.Operator):
    bl_idname = "advanced_vat.open_folder"
    bl_label = "Open Output Folder"

    def execute(self, context):
        bpy.ops.wm.path_open(filepath=bpy.path.abspath(context.scene.advanced_vat.output_directory))
        return {'FINISHED'}


classes = (AVAT_OT_bake, AVAT_OT_analyze, AVAT_OT_open_folder)
