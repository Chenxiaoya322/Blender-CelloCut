"""Run with Blender --factory-startup and optionally pass an extracted package root."""
import sys
from pathlib import Path

import bpy

root = Path(sys.argv[-1]) if "--" in sys.argv else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root.resolve()))
import blender_cellocut as addon

addon.register()
try:
    if bpy.app.version >= (4, 2, 0):
        assert hasattr(bpy.context.scene, "cellocut_polish_props")
    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=4)
    obj = bpy.context.active_object
    before = len(obj.data.polygons)
    bpy.context.scene.cellocut_state.qem_target = 500
    status = bpy.ops.cellocut.attribute_qem()
    if Path(addon.__file__).with_name("qem.dll").exists():
        assert status == {"FINISHED"}
        assert 0 < len(obj.data.polygons) < before
        assert not obj.data.validate()
        print("QEM", before, "->", len(obj.data.polygons))
    else:
        assert status == {"CANCELLED"}
        assert len(obj.data.polygons) == before
finally:
    addon.unregister()
print("PASSED")
