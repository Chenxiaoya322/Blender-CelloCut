"""CelloCut bridge for Ubuntu WSL2."""

bl_info = {
    "name": "CelloCut WSL2",
    "author": "CelloCut contributors",
    "version": (0, 3, 5),
    "blender": (3, 6, 0),
    "location": "View3D > Sidebar > CelloCut",
    "description": "Remesh OBJ files in Ubuntu WSL2 and import results",
    "category": "Import-Export",
}

import bpy
from . import panel, auto_panel

if bpy.app.version >= (4, 2, 0):
    from . import forgepolish
else:
    forgepolish = None


def register():
    panel.register()
    auto_panel.register()
    if forgepolish:
        forgepolish.register()


def unregister():
    if forgepolish:
        forgepolish.unregister()
    auto_panel.unregister()
    panel.unregister()


