# SPDX-License-Identifier: GPL-3.0-or-later
"""Advanced VAT: fluid, rigid and soft vertex animation textures, and bone animation textures.

The workflow (target -> encode -> mesh, textures and JSON -> node based preview) follows
OpenVAT by Luke Stilson (GPL-3.0-or-later, https://github.com/sharpen3d/openvat).
"""

import bpy

from . import controls, emitter, gizmo, operators, panels, playback, props

classes = props.classes + operators.classes + panels.classes + controls.classes


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.advanced_vat = bpy.props.PointerProperty(type=props.AVAT_Settings)
    # On the window manager because it must never be saved: a stale value would lock the UI.
    bpy.types.WindowManager.advanced_vat_progress = bpy.props.FloatProperty(default=-1.0)
    emitter.register()
    gizmo.register()
    playback.register()


def unregister():
    playback.unregister()
    gizmo.unregister()
    emitter.unregister()
    del bpy.types.WindowManager.advanced_vat_progress
    del bpy.types.Scene.advanced_vat
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
