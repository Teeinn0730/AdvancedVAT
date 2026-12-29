# SPDX-License-Identifier: GPL-3.0-or-later
import os

import bpy


class _Panel:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Advanced VAT"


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


classes = (AVAT_PT_encode, AVAT_PT_output)
