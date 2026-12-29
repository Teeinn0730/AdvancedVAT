# SPDX-License-Identifier: GPL-3.0-or-later
import os

import bpy

from . import emitter


class _Panel:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Advanced VAT"


def _draw_cost(layout, obj):
    if emitter.APPROVED not in emitter.identifiers(emitter.modifier(obj)):
        return  # a tree the upgrade could not handle has no guard to report on
    cost = emitter.liquid_cost(obj)
    level = emitter.level(cost)
    blocked = emitter.is_blocked(obj)
    dangerous = cost > emitter.LIMIT
    box = layout.box().column(align=True)
    row = box.row()
    row.alert = dangerous
    icon = 'ERROR' if dangerous else 'INFO' if level == "Heavy" else 'CHECKMARK'
    row.label(text=f"Liquid Cost: {level}", icon=icon)
    millions = cost / 1e6
    box.label(text=f"Up to {millions:,.2f} M faces")
    box.label(text=f"About {emitter.seconds(obj, cost):,.1f} s per frame")
    if dangerous:
        box.label(text=f"About {millions * emitter.GIGABYTES:,.1f} GB of memory")
    if blocked:
        box.label(text="Not computed, showing points instead")
        box.operator("advanced_vat.compute_anyway", icon='PLAY')
    elif emitter.value(obj, emitter.APPROVED) > emitter.LIMIT:
        box.operator("advanced_vat.protect_again", icon='LOCKED')


class AVAT_PT_particles(_Panel, bpy.types.Panel):
    bl_label = "Particle System"

    def draw(self, context):
        layout = self.layout
        layout.operator_menu_enum("advanced_vat.add_particles", "preset", icon='PARTICLES')
        obj = context.active_object
        mod = emitter.modifier(obj)
        if mod is None:
            layout.label(text="Add one, or select a particle object")
            return
        row = layout.row(align=True)
        row.operator("advanced_vat.restart", icon='PLAY')
        row.operator("object.simulation_nodes_cache_bake", text="Cache", icon='FILE_CACHE').selected = True
        row.operator("object.simulation_nodes_cache_delete", text="", icon='TRASH').selected = True
        layout.prop(context.scene.advanced_vat, "show_controls")
        _draw_cost(layout, obj)
        if mod.node_group.users > 1:
            layout.operator("advanced_vat.unique_particles", icon='DUPLICATE')


LABELS = {"Arc Mode": "Mode", "Arc Speed": "Speed", "Arc Spread": "Spread",  # they stand below Arc, like in Unity
          "Dissolve Strength": "Strength", "Dissolve by Age": "By Age", "Dissolve Pattern": "Pattern",
          "Dissolve Follow": "Follow", "Dissolve Edge": "Edge", "Dissolve Softness": "Softness"}


def _unused(obj, name):
    """Inputs that do nothing with the current choices are hidden."""
    shape = emitter.SHAPES[emitter.value(obj, "Shape")][0]
    render = emitter.RENDERS[emitter.value(obj, "Render As")][0]
    return ((name in {"Radius", "Radius Thickness", "Arc", "Arc Mode", "Arc Speed", "Arc Spread"} and shape not in emitter.ROUND)
            or (name == "Arc Speed" and emitter.ARC_MODES[emitter.value(obj, "Arc Mode")][0] not in {'LOOP', 'PING_PONG'})
            or (name == "Angle" and shape != 'CONE') or (name == "Box Size" and shape != 'BOX')
            or (name == "Shape Object" and shape != 'MESH')
            or (name in {"Mesh Object", "Random Rotation"} and render != 'MESH')
            or name == emitter.APPROVED
            or (name == "Material" and render == 'MESH')
            or (name in {"Surface Radius", "Voxel Size", "Threshold", "Adaptivity", "Smooth Iterations", "Curvature Smooth",
                         "Curvature Size"} and render != 'SURFACE'))


class _Module(_Panel):
    bl_parent_id = "AVAT_PT_particles"
    bl_options = {'DEFAULT_CLOSED'}
    module = ""

    @classmethod
    def poll(cls, context):
        return emitter.modifier(context.active_object) is not None

    def draw_header(self, context):
        toggle = emitter.MODULES[self.module][0]
        if toggle:
            mod = emitter.modifier(context.active_object)
            self.layout.prop(mod, f'["{emitter.identifiers(mod)[toggle]}"]', text="")

    def draw(self, context):
        layout, obj = self.layout, context.active_object
        layout.use_property_split = True
        layout.use_property_decorate = False
        mod = emitter.modifier(obj)
        ids = emitter.identifiers(mod)
        toggle, inputs = emitter.MODULES[self.module]
        if self.module == "Shape":
            layout.prop(context.scene.advanced_vat, "show_shape")
        layout.active = toggle is None or bool(mod[ids[toggle]])
        for name, kind, *_ in inputs:
            if name not in ids or _unused(obj, name):
                continue
            path = f'["{ids[name]}"]'
            if name in emitter.CHOICES:
                layout.prop(obj, emitter.CHOICES[name][0], text=LABELS.get(name, name))
            elif kind in {'Object', 'Collection', 'Material'}:
                layout.prop_search(mod, path, bpy.data, kind.lower() + "s", text=name)
            else:
                layout.prop(mod, path, text=LABELS.get(name, name))
        node = mod.node_group.nodes.get(emitter.CURVES.get(self.module, ""))
        if node and node.type == 'VALTORGB':
            layout.template_color_ramp(node, "color_ramp", expand=True)
        elif node:
            layout.template_curve_mapping(node, "mapping")
        render = emitter.RENDERS[emitter.value(obj, "Render As")][0]
        if self.module in {"Render", "Color over Lifetime"} and render != 'MESH':
            material = emitter.value(obj, "Material")
            if material is None:
                layout.operator("advanced_vat.particle_material", icon='MATERIAL')
            if context.scene.render.engine == 'CYCLES' and context.scene.cycles.transparent_max_bounces < 32:
                layout.label(text="Dark spots? Raise this:", icon='INFO')
                layout.prop(context.scene.cycles, "transparent_max_bounces", text="Transparent Bounces")
            shading = context.space_data.shading.type if context.space_data.type == 'VIEW_3D' else ""
            if shading in {'SOLID', 'WIREFRAME'}:
                layout.label(text="Colors show in Material Preview", icon='INFO')
        if self.module == "Render" and render in {'MESH', 'SURFACE'}:
            layout.operator("advanced_vat.particles_to_vat", icon='EXPORT')


module_panels = tuple(
    type("AVAT_PT_module_" + name.replace(" ", "_").lower(), (_Module, bpy.types.Panel),
         {"bl_label": name, "module": name, "bl_options": set() if name in {"Main", "Emission", "Shape"} else {'DEFAULT_CLOSED'}})
    for name in emitter.MODULES)


class AVAT_PT_encode(_Panel, bpy.types.Panel):
    bl_label = "VAT Encoding"

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        scene, s = context.scene, context.scene.advanced_vat
        layout.row().prop(s, "mode", expand=True)
        layout.prop(s, "target")
        if s.target == 'COLLECTION':
            layout.prop(s, "collection")
        elif s.mode == 'RIGID':
            count = sum(o.type == 'MESH' for o in context.selected_objects)
            layout.label(text=f"{count} selected piece(s)", icon='RIGID_BODY')
        col = layout.column(align=True)
        col.prop(scene, "frame_start", text="Frame Start")
        col.prop(scene, "frame_end", text="End")
        col.prop(s, "frame_step", text="Step")
        if s.mode != 'RIGID':
            layout.prop(s, "space")
        if s.mode in {'FLUID', 'SOFT'}:
            layout.prop(s, "bake_normals")
        if s.mode == 'BONE':
            layout.prop(s, "bone_source")
            if s.bone_source == 'AUTO':
                layout.prop(s, "bone_count")
                layout.prop(s, "bone_iterations")
        if s.mode == 'FLUID':
            row = layout.row(heading="Limit Triangles")
            row.prop(s, "limit_triangles", text="")
            sub = row.row()
            sub.active = s.limit_triangles
            sub.prop(s, "max_triangles", text="")
            progress = context.window_manager.advanced_vat_progress
            if progress >= 0:
                layout.progress(factor=progress, text=f"{progress:.0%}  (Esc to cancel)")
            else:
                layout.operator("advanced_vat.analyze", icon='VIEWZOOM')
            if s.analysis:
                box = layout.box().column(align=True)
                for line in s.analysis.split("\n"):
                    name, value = line.split("\t")
                    split = box.split(factor=0.42)
                    split.label(text=name)
                    split.label(text=value)


class AVAT_PT_output(_Panel, bpy.types.Panel):
    bl_label = "VAT Output"

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        s = context.scene.advanced_vat
        progress = context.window_manager.advanced_vat_progress
        layout.prop(s, "output_directory", text="Directory")
        layout.prop(s, "asset_name")
        layout.prop(s, "engine")
        layout.prop(s, "precision")
        if s.mode in {'FLUID', 'SOFT'} and s.bake_normals:
            layout.prop(s, "pack_normals")
            if s.pack_normals and s.precision == 'EXR16':
                layout.label(text="Coarse normals, PNG16 is better", icon='INFO')
        layout.prop(s, "max_texture_size")
        layout.prop(s, "export_mesh")
        if progress >= 0:
            layout.progress(factor=progress, text=f"{progress:.0%}  (Esc to cancel)")
        else:
            row = layout.row()
            row.scale_y = 1.6
            row.enabled = bool(s.output_directory)
            row.operator("advanced_vat.bake", icon='RENDER_ANIMATION')
        if not s.output_directory:
            layout.label(text="Set an output directory", icon='INFO')
        elif os.path.isdir(bpy.path.abspath(s.output_directory)):
            layout.operator("advanced_vat.open_folder", icon='FILE_FOLDER')
        if s.report:
            box = layout.box().column(align=True)
            for line in s.report.split(", "):
                box.label(text=line)


classes = (AVAT_PT_particles, *module_panels, AVAT_PT_encode, AVAT_PT_output)
