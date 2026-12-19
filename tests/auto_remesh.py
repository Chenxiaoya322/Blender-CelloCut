import bpy, sys, time, tempfile
from pathlib import Path
root = Path(sys.argv[-1]) if "--" in sys.argv else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root.resolve()))
import blender_cellocut as addon
from blender_cellocut import auto_panel as a
addon.register()
ops=bpy.ops.cellocut
cube=bpy.context.active_object
cube.location.x=4.5
bpy.context.view_layer.update()
params=bpy.context.scene.cellocut_auto
params.target_quads=50000
def folders():
    return set(Path(tempfile.gettempdir()).glob("cellocut_ar_*"))
before=folders()
assert ops.auto_start()=={"FINISHED"},a._message
old=a._job
print(old.arguments)
limit=time.monotonic()+20
while old.is_alive() and old.progress[0]<2 and time.monotonic()<limit:
    time.sleep(.01)
print("progress",old.progress, old.error)
assert old.is_alive() and old.progress[0]>=2
t=time.perf_counter()
ops.auto_cancel()
print("cancel ms",(time.perf_counter()-t)*1000)
assert a._message=="已取消"
params.target_quads=1000
assert ops.auto_start()=={"FINISHED"},a._message
job=a._job
job.join(30)
assert not job.is_alive()
bpy.app.timers.unregister(a.tick)
a.tick()
print(a._message)
assert a._message.startswith("已完成"),a._message
obj=bpy.context.active_object
assert cube.hide_get() and obj!=cube and cube.location==obj.location and len(cube.data.polygons)==6
assert sum(len(p.vertices)==4 for p in obj.data.polygons)==job.result[3]
assert not obj.data.validate(verbose=True)
old.join(5)
assert not old.is_alive() and not (folders()-before)
assert ops.auto_start()=={"FINISHED"}
export_job=a._job
ops.auto_cancel()
export_job.join(5)
assert not export_job.is_alive() and not (folders()-before)
assert ops.auto_start()=={"FINISHED"}
pending=a._job
pending.join(30)
bpy.data.objects.remove(obj,do_unlink=True)
bpy.app.timers.unregister(a.tick)
a.tick()
assert a._failed and "源物体已删除" in a._message and not (folders()-before)
print(a._message)
bpy.context.view_layer.objects.active=None
assert ops.auto_start()=={"CANCELLED"} and a._failed
print(a._message)
addon.unregister()
print("PASSED")
