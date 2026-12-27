# SPDX-License-Identifier: GPL-3.0-or-later
import bpy

from . import bake, emitter, encode, playback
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


class AVAT_OT_add_particles(bpy.types.Operator):
    bl_idname = "advanced_vat.add_particles"
    bl_label = "Add Particle System"
    bl_description = "Add a particle object at the 3D cursor"
    bl_options = {'REGISTER', 'UNDO'}

    preset: bpy.props.EnumProperty(name="Preset", items=[(k, v[0], v[1]) for k, v in emitter.PRESETS.items()])

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def execute(self, context):
        obj = emitter.create(context, self.preset)
        for o in context.selected_objects:
            o.select_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        return {'FINISHED'}


class _OnParticles:
    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and emitter.modifier(context.active_object) is not None


class AVAT_OT_restart(_OnParticles, bpy.types.Operator):
    bl_idname = "advanced_vat.restart"
    bl_label = "Restart"
    bl_description = "Jump to the first frame and play, which applies changed settings to the whole simulation"

    def execute(self, context):
        playback.restart(context.scene)
        return {'FINISHED'}


class AVAT_OT_playback_value(bpy.types.Operator):
    bl_idname = "advanced_vat.playback_value"
    bl_label = "Type a Value"
    bl_options = {'INTERNAL'}

    name: bpy.props.StringProperty(options={'SKIP_SAVE'})

    def invoke(self, context, event):
        self.before = getattr(context.scene.advanced_vat, self.name)
        return context.window_manager.invoke_props_dialog(self, width=240)

    def cancel(self, context):
        setattr(context.scene.advanced_vat, self.name, self.before)

    def draw(self, context):
        row = self.layout.row()
        row.activate_init = True
        row.prop(context.scene.advanced_vat, self.name)

    def execute(self, context):
        return {'FINISHED'}


class AVAT_OT_particle_material(_OnParticles, bpy.types.Operator):
    bl_idname = "advanced_vat.particle_material"
    bl_label = "Add Color Material"
    bl_description = "Particles have no material, so Color and Alpha are not visible. Add one that shows them"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        emitter.match_material(context.active_object)
        return {'FINISHED'}


class AVAT_OT_compute_anyway(_OnParticles, bpy.types.Operator):
    bl_idname = "advanced_vat.compute_anyway"
    bl_label = "Compute Anyway"
    bl_description = ("Compute the liquid although it may freeze Blender. Save your file first. "
                      "Making it heavier than it is now brings the protection back")
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        obj = context.active_object
        # A little headroom for rounding between Python and the nodes.
        emitter.set_inputs(obj, **{emitter.APPROVED: emitter.liquid_cost(obj) * 1.01})
        return {'FINISHED'}


class AVAT_OT_protect_again(_OnParticles, bpy.types.Operator):
    bl_idname = "advanced_vat.protect_again"
    bl_label = "Protect Again"
    bl_description = "Withdraw Compute Anyway: show points whenever the liquid is dangerously heavy"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        emitter.set_inputs(context.active_object, **{emitter.APPROVED: 0.0})
        return {'FINISHED'}


class AVAT_OT_unique_particles(_OnParticles, bpy.types.Operator):
    bl_idname = "advanced_vat.unique_particles"
    bl_label = "Make Curves Unique"
    bl_description = "This object shares its curves with a duplicate. Give it a copy of its own"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        mod = emitter.modifier(context.active_object)
        mod.node_group = mod.node_group.copy()
        return {'FINISHED'}


class AVAT_OT_particles_to_vat(_OnParticles, bpy.types.Operator):
    bl_idname = "advanced_vat.particles_to_vat"
    bl_label = "Set Up Fluid VAT"
    bl_description = "Point the VAT panels at this particle object. Then choose a directory and press Bake VAT"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        obj, s = context.active_object, context.scene.advanced_vat
        obj.select_set(True)
        s.mode, s.target, s.asset_name = 'FLUID', 'SELECTION', obj.name
        self.report({'INFO'}, "Fluid VAT is set up. Press Bake VAT below")
        return {'FINISHED'}


class AVAT_OT_open_folder(bpy.types.Operator):
    bl_idname = "advanced_vat.open_folder"
    bl_label = "Open Output Folder"

    def execute(self, context):
        bpy.ops.wm.path_open(filepath=bpy.path.abspath(context.scene.advanced_vat.output_directory))
        return {'FINISHED'}


classes = (AVAT_OT_bake, AVAT_OT_analyze, AVAT_OT_add_particles, AVAT_OT_restart, AVAT_OT_playback_value,
           AVAT_OT_particle_material, AVAT_OT_compute_anyway, AVAT_OT_protect_again, AVAT_OT_unique_particles, AVAT_OT_particles_to_vat, AVAT_OT_open_folder)
