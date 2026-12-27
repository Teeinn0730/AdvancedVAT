# SPDX-License-Identifier: GPL-3.0-or-later
import bpy

from . import playback


def _precision_changed(self, _context):
    # Half floats have room for coarse normals only, so there it is a choice to make on purpose.
    self.pack_normals = self.precision != 'EXR16'


class AVAT_Settings(bpy.types.PropertyGroup):
    mode: bpy.props.EnumProperty(
        name="Mode", default='FLUID',
        items=[
            ('FLUID', "Fluid", "Topology may change on every frame: Mantaflow liquid, particle surfaces, remeshed geometry"),
            ('RIGID', "Rigid", "Every object is one piece that only moves, rotates and scales uniformly"),
            ('SOFT', "Soft", "Topology is constant and vertices deform: cloth, shape keys, armatures"),
            ('BONE', "Bone", "Like Soft, but stores a few moving bones instead of every vertex. Textures are far smaller, "
                             "fine wrinkles may get lost"),
        ])
    target: bpy.props.EnumProperty(
        name="Target", default='SELECTION',
        items=[
            ('SELECTION', "Selection", "Fluid, Soft and Bone use the active object, Rigid uses every selected mesh"),
            ('COLLECTION', "Collection", "Use every visible object of a collection"),
        ])
    collection: bpy.props.PointerProperty(name="Collection", type=bpy.types.Collection)
    frame_step: bpy.props.IntProperty(
        name="Frame Step", default=1, min=1, soft_max=10,
        description="Keep every Nth frame. Texture height shrinks accordingly and playback speed is preserved")
    space: bpy.props.EnumProperty(
        name="Transform", default='WORLD',
        items=[
            ('WORLD', "World", "Bake world transforms; the pivot is the world origin"),
            ('LOCAL', "Object", "Ignore the object's own transform; the pivot is the object origin"),
        ])
    limit_triangles: bpy.props.BoolProperty(
        name="Limit Triangles", default=False,
        description="Decimate frames that exceed the triangle budget. "
                    "Without a limit the busiest frame decides the size of the exported mesh")
    max_triangles: bpy.props.IntProperty(name="Max Triangles", default=20000, min=16, soft_max=200000)
    bone_source: bpy.props.EnumProperty(
        name="Bones", default='AUTO',
        items=[
            ('AUTO', "Automatic (SSDR)", "Find bones and weights that reproduce any deformation: cloth, soft bodies, shape keys"),
            ('ARMATURE', "From Armature", "Use the bones and weights the mesh already has. Fast and exact for up to four "
                                          "bones per vertex"),
        ])
    bone_count: bpy.props.IntProperty(
        name="Max Bones", default=64, min=1, soft_max=256, max=1024,
        description="More bones follow the original more closely, take longer to find and need wider textures")
    bone_iterations: bpy.props.IntProperty(
        name="Iterations", default=20, min=1, soft_max=50, max=200,
        description="Rounds of improving bones and weights. Stops earlier when nothing improves")
    bake_normals: bpy.props.BoolProperty(
        name="Bake Normals", default=True, description="Write a normal texture for smooth shading")

    output_directory: bpy.props.StringProperty(name="Output Directory", subtype='DIR_PATH', default="")
    asset_name: bpy.props.StringProperty(
        name="Asset Name", default="", description="File name prefix. Empty uses the target's name")
    engine: bpy.props.EnumProperty(
        name="Engine", default='UNITY',
        description="Axis convention and units baked into the textures",
        items=[
            ('UNITY', "Unity", "FBX. Shaders and an importer are included in the unity folder"),
            ('UNREAL', "Unreal (experimental)", "FBX, Z up, centimetres. No material included, not tested in the engine"),
            ('GLTF', "glTF / Godot (experimental)", "GLB, Y up. No shader included, not tested in an engine"),
        ])
    precision: bpy.props.EnumProperty(
        name="Precision", default='EXR16', update=_precision_changed,
        items=[
            ('EXR16', "EXR16 (half)", "Good default. Position step is about 1/2000 of the animation's size"),
            ('PNG16', "PNG16", "Same memory as EXR16 but 1/65535 steps, best for large scenes. "
                               "The engine must keep 16 bits per channel"),
            ('EXR32', "EXR32 (float)", "Full precision, twice the memory"),
        ])
    pack_normals: bpy.props.BoolProperty(
        name="Pack Normals", default=False,
        description="Store normals in the unused alpha channel of the position texture instead of a texture of their own. "
                    "Saves memory. Off by at most 0.6 degrees with PNG16, which is hardly visible, but 2.6 with EXR16, "
                    "which can show as facets on shiny surfaces")
    max_texture_size: bpy.props.EnumProperty(
        name="Max Texture Size", default='8192',
        items=[(s, s, "") for s in ('2048', '4096', '8192', '16384')])
    export_mesh: bpy.props.BoolProperty(name="Export Mesh", default=True)

    show_shape: bpy.props.BoolProperty(
        name="Show Shape", default=True, description="Outline the emission shape of the selected particle object in the viewport")

    show_controls: bpy.props.BoolProperty(
        name="Playback Panel", default=True, description="Floating playback controls while a particle object is active")
    playback_speed: bpy.props.FloatProperty(
        name="Playback Speed", default=1.0, min=0.01, soft_max=5.0, max=100.0,
        description="Speed of the preview. Does not change the simulation, renders or VAT")
    playback_time: bpy.props.FloatProperty(
        name="Playback Time", options={'SKIP_SAVE'}, min=0.0, get=playback.get_time, set=playback.set_time,
        description="Seconds since the first frame")
    resimulate: bpy.props.BoolProperty(
        name="Resimulate", default=True, update=playback.catch_up, description="Replay up to the current frame whenever a particle setting changes")
    show_bounds: bpy.props.BoolProperty(name="Show Bounds", description="Box around the particles", update=playback.touch)
    only_selected: bpy.props.BoolProperty(
        name="Show Only Selected", description="Hide the other particle objects in the viewport", update=playback.touch)
    controls_offset: bpy.props.IntVectorProperty(size=2, default=(12, 12))
    controls_closed: bpy.props.BoolProperty()

    analysis: bpy.props.StringProperty(default="", options={'SKIP_SAVE'})  # lines of "name<tab>value"
    report: bpy.props.StringProperty(default="", options={'SKIP_SAVE'})


classes = (AVAT_Settings,)
