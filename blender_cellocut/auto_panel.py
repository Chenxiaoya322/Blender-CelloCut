"""CelloCut sidebar and main-thread handoff for AutoRemesher."""
import bpy
import numpy as np
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, FloatProperty, IntProperty, PointerProperty

from .auto_worker import CLI, RemeshJob
from .panel import wrapped_labels

PARAMETERS = ("sharp_edge", "smooth_normal", "adaptivity", "anisotropy",
              "target_quads", "edge_scaling")
_job = None
_source = None
_message = ""
_failed = False


class CELLOCUT_PG_auto(bpy.types.PropertyGroup):
    progress_fallback: IntProperty(min=0, max=100, get=lambda self: _job.progress[0] if _job else 0)
    expanded: BoolProperty(default=True)
    sharp_edge: FloatProperty(name="Sharp Edge", min=30, max=180, default=75.05, precision=2)
    smooth_normal: FloatProperty(name="Smooth Normal", min=0, max=180, default=0, precision=2)
    adaptivity: FloatProperty(name="Adaptivity", min=0, max=1, default=1, precision=2, step=1)
    anisotropy: FloatProperty(name="Anisotropy", min=0, max=1, default=1, precision=2, step=1)
    target_quads: IntProperty(name="Target Quads", min=1000, max=1000000, default=50000)
    edge_scaling: FloatProperty(name="Edge Scaling", min=1, max=4, default=1, precision=2, step=1)


def snapshot(mesh):
    if not len(mesh.polygons):
        raise ValueError("网格没有可重拓扑的面")
    xyz = np.empty(len(mesh.vertices) * 3, np.float32)
    corners = np.empty(len(mesh.loops), np.int32)
    offsets = np.empty(len(mesh.polygons) + 1, np.int32)
    mesh.vertices.foreach_get("co", xyz)
    mesh.loops.foreach_get("vertex_index", corners)
    mesh.polygons.foreach_get("loop_start", offsets[:-1])
    offsets[-1] = len(corners)
    return xyz.reshape(-1, 3), corners, offsets


def redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def finish(message, failed=False):
    global _job, _source, _message, _failed
    _job = _source = None
    _message, _failed = message, failed
    redraw()


class CELLOCUT_OT_auto_import(bpy.types.Operator):
    bl_idname = "cellocut.auto_import"
    bl_label = "导入 AutoRemesher 结果"
    bl_options = {"INTERNAL", "UNDO"}

    def execute(self, context):
        if not _job or _job.is_alive() or _job.result is None:
            return {"CANCELLED"}
        scene, source, matrix = _source
        xyz, corners, starts, quads = _job.result
        mesh = bpy.data.meshes.new(source.name + "_AutoRemesher")
        obj = None
        try:
            mesh.vertices.add(len(xyz) // 3)
            mesh.vertices.foreach_set("co", xyz)
            mesh.loops.add(len(corners))
            mesh.loops.foreach_set("vertex_index", corners)
            mesh.polygons.add(len(starts))
            mesh.polygons.foreach_set("loop_start", starts)
            mesh.update(calc_edges=True)
            obj = bpy.data.objects.new(mesh.name, mesh)
            obj.matrix_world = matrix
            scene.collection.objects.link(obj)
            if (context.mode == "OBJECT" and context.view_layer.objects.active == source
                    and source.select_get()):
                source.select_set(False)
                obj.select_set(True)
                context.view_layer.objects.active = obj
                source.hide_set(True)
        except Exception as exc:
            if obj:
                bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)
            self.report({"ERROR"}, f"结果导入失败 · {exc}")
            return {"CANCELLED"}
        return {"FINISHED"}


def tick():
    if _job is None:
        return None
    if _job.is_alive():
        progress = _job.progress
        if progress != _job.displayed:
            _job.displayed = progress
            redraw()
        return 0.05
    try:
        if _job.error:
            raise RuntimeError(_job.error)
        scene, source, _matrix = _source
        try:
            valid = scene == bpy.context.scene and scene.objects.get(source.name) == source
        except ReferenceError:
            valid = False
        if not valid:
            raise RuntimeError("源物体已删除或当前场景已切换，未导入结果")
        if "FINISHED" not in bpy.ops.cellocut.auto_import():
            raise RuntimeError("结果导入失败")
        xyz, _, starts, quads = _job.result
        summary = (f"已完成\nQuads: {quads:,}\nNon-quads: {len(starts)-quads:,}"
                   f"\nVertices: {len(xyz)//3:,}")
        if _job.elapsed:
            summary += f"\n耗时 {_job.elapsed} 秒"
        finish(summary)
    except Exception as exc:
        finish(f"失败 · {exc}", True)
    return None


class CELLOCUT_OT_auto_start(bpy.types.Operator):
    bl_idname = "cellocut.auto_start"
    bl_label = "Regenerate"
    bl_description = "重拓扑活动物体的基础网格，保留原物体并生成新物体"

    def execute(self, context):
        global _job, _source
        if _job:
            return {"CANCELLED"}
        try:
            obj = context.active_object
            if context.mode != "OBJECT" or not obj or obj.type != "MESH" or not obj.select_get():
                raise ValueError("请在物体模式下选中一个网格")
            if not CLI.is_file():
                raise FileNotFoundError("请将 CELLOCUT_AUTOREMESHER 设为 autoremesher.exe 的完整路径并重启 Blender")
            params = context.scene.cellocut_auto
            args = []
            for key in PARAMETERS:
                value = getattr(params, key)
                args.extend(["--" + key.replace("_", "-"), str(value) if isinstance(value, int) else f"{value:.2f}"])
            _source = context.scene, obj, obj.matrix_world.copy()
            _job = RemeshJob(snapshot(obj.data), args)
            _job.displayed = None
            _job.start()
            bpy.app.timers.register(tick, first_interval=0.05)
            redraw()
        except Exception as exc:
            if _job:
                _job.cancel()
            finish(f"失败 · {exc}", True)
            return {"CANCELLED"}
        return {"FINISHED"}


def stop():
    if bpy.app.timers.is_registered(tick):
        bpy.app.timers.unregister(tick)
    if _job:
        _job.cancel()


class CELLOCUT_OT_auto_cancel(bpy.types.Operator):
    bl_idname = "cellocut.auto_cancel"
    bl_label = "Cancel"

    def execute(self, context):
        if not _job:
            return {"CANCELLED"}
        stop()
        finish("已取消")
        return {"FINISHED"}


class CELLOCUT_PT_auto(bpy.types.Panel):
    bl_label = "智能重拓扑·AutoRemesher"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "CelloCut"
    bl_order = 2

    def draw(self, context):
        layout = self.layout
        params = context.scene.cellocut_auto
        box = layout.box()
        box.prop(params, "expanded", text="Parameters", emboss=False,
                 icon="TRIA_DOWN" if params.expanded else "TRIA_RIGHT")
        if params.expanded:
            col = box.column(align=True)
            col.enabled = _job is None
            for key in PARAMETERS:
                col.label(text=params.bl_rna.properties[key].name)
                row = col.split(factor=0.76, align=True)
                row.prop(params, key, text="", slider=True)
                row.prop(params, key, text="")
        row = layout.row(align=True)
        start = row.row(align=True)
        start.enabled = _job is None
        start.operator("cellocut.auto_start", icon="FILE_REFRESH")
        if _job:
            row.operator("cellocut.auto_cancel", icon="CANCEL")
            percent, stage = _job.progress
            if hasattr(layout, "progress"):
                layout.progress(factor=percent / 100, type="BAR", text="")
            else:
                layout.prop(params, "progress_fallback", text="", slider=True)
            wrapped_labels(layout, context, f"{percent}%  {stage}")
        elif _message:
            status = layout.column(align=True)
            status.alert = _failed
            wrapped_labels(status, context, _message)


@persistent
def reset(_unused):
    global _job, _source, _message, _failed
    stop()
    _job = _source = None
    _message, _failed = "", False


classes = (CELLOCUT_PG_auto, CELLOCUT_OT_auto_import, CELLOCUT_OT_auto_start,
           CELLOCUT_OT_auto_cancel, CELLOCUT_PT_auto)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.cellocut_auto = PointerProperty(type=CELLOCUT_PG_auto)
    bpy.app.handlers.load_pre.append(reset)


def unregister():
    reset(None)
    bpy.app.handlers.load_pre.remove(reset)
    del bpy.types.Scene.cellocut_auto
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
