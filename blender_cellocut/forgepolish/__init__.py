# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted for CelloCut from FST ForgePolish by YLIANG. See NOTICE.md.
import bpy

from . import i18n
from .operators.polish import (
    MESH_OT_cellocut_create_facesets_from_edges,
    MESH_OT_cellocut_polish_groups,
    MESH_OT_cellocut_select_faceset_boundaries,
)
from .ui.panel import CELLOCUTPOLISH_PG_properties, CELLOCUT_PT_smart_remesh

classes = [
    CELLOCUTPOLISH_PG_properties,
    MESH_OT_cellocut_create_facesets_from_edges,
    MESH_OT_cellocut_select_faceset_boundaries,
    MESH_OT_cellocut_polish_groups,
    CELLOCUT_PT_smart_remesh,
]


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    i18n.register()
    bpy.types.Scene.cellocut_polish_props = bpy.props.PointerProperty(
        type=CELLOCUTPOLISH_PG_properties
    )


def unregister():
    if hasattr(bpy.types.Scene, "cellocut_polish_props"):
        del bpy.types.Scene.cellocut_polish_props

    i18n.unregister()

    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
