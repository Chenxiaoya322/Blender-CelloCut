"""Blender main-thread mesh I/O and native endpoint QEM worker."""
import ctypes as ct
from pathlib import Path
import threading

import bpy
import numpy as np

_job = None


def read(items, key, width=1, dtype=np.int32):
    data = np.empty(len(items) * width, dtype)
    if data.size:
        items.foreach_get(key, data)
    return data if width == 1 else data.reshape(-1, width)


def snapshot(mesh):
    mesh.calc_loop_triangles()
    tris = mesh.loop_triangles
    loops = read(tris, "loops", 3)
    polygons = read(tris, "polygon_index")
    vertices = read(mesh.loops, "vertex_index")[loops]
    coords = read(mesh.vertices, "co", 3, np.float32)
    uv = np.empty((*loops.shape, len(mesh.uv_layers), 2), np.float32)
    for i, layer in enumerate(mesh.uv_layers):
        uv[:, :, i] = read(layer.data, "uv", 2, np.float32)[loops]
    materials = read(mesh.polygons, "material_index")[polygons]
    edges = read(mesh.edges, "vertices", 2)
    flags = np.column_stack([read(mesh.edges, key, dtype=np.bool_)
                             for key in ("use_seam", "use_edge_sharp")])
    if np.any(read(mesh.edges, "is_loose", dtype=np.bool_)) or (
            np.bincount(vertices.ravel(), minlength=len(coords)) == 0).any():
        raise ValueError("请先分离松散边或孤立顶点")
    if not np.isfinite(coords).all() or not np.isfinite(uv).all():
        raise ValueError("坐标或 UV 含无效数值")
    return coords, vertices, loops, polygons, uv, materials, edges, flags


def reduce(data, target, cancel):
    # ctypes.CDLL releases the GIL. No access to Blender RNA on this thread.
    coords, vertices, loops, polygons, uv, materials, edges, flags = data
    pinned = np.zeros(len(coords), np.uint8)
    pinned[edges[flags.any(axis=1)]] = 1
    corners = vertices.copy()
    lib = ct.CDLL(str(Path(__file__).with_name("qem.dll")))
    fn = lib.simplify
    fn.argtypes = [ct.c_int] * 4 + [ct.c_void_p] * 6
    fn.restype = ct.c_int
    live = fn(len(coords), len(vertices), uv.shape[2], target,
              *(a.ctypes.data for a in (coords, corners, materials, uv, pinned)),
              ct.byref(cancel))
    if live < 0:
        raise RuntimeError({-1: "已取消", -2: "原生简化器内存不足"}.get(live, "输入三角形索引无效"))
    if live == len(vertices):
        return None
    keep = corners[:, 0] >= 0
    ids = corners[keep].ravel()
    if len(ids) != live * 3 or ids.min() < 0 or ids.max() >= loops.size:
        raise ValueError("原生简化器返回了无效面角")
    used, remap = np.unique(vertices.ravel()[ids], return_inverse=True)
    return used, remap.astype(np.int32), polygons[keep], loops.ravel()[ids]


def edge_keys(edges):
    return (edges.min(axis=1).astype(np.int64) << 32) | edges.max(axis=1)


def build(src, data, result):
    coords, _, _, _, _, _, edges, flags = data
    used, indices, faces, corners = result
    dst = src.copy()
    try:
        dst.clear_geometry()
        dst.vertices.add(len(used))
        dst.vertices.foreach_set("co", coords[used].ravel())
        dst.loops.add(indices.size)
        dst.loops.foreach_set("vertex_index", indices.ravel())
        dst.polygons.add(len(faces))
        dst.polygons.foreach_set("loop_start", np.arange(len(faces), dtype=np.int32)*3)
        dst.update(calc_edges=True)
        for key, dtype in (("material_index", np.int32), ("use_smooth", np.bool_)):
            dst.polygons.foreach_set(key, read(src.polygons, key, dtype=dtype)[faces])
        for layer in src.uv_layers:
            out = dst.uv_layers.get(layer.name) or dst.uv_layers.new(name=layer.name, do_init=False)
            out.data.foreach_set("uv", read(layer.data, "uv", 2, np.float32)[corners].ravel())
        if src.uv_layers:
            dst.uv_layers.active_index = src.uv_layers.active_index
            for layer in src.uv_layers:
                if layer.active_render:
                    dst.uv_layers[layer.name].active_render = True
        if flags.any():
            keys = edge_keys(used[read(dst.edges, "vertices", 2)])
            for i, key in enumerate(("use_seam", "use_edge_sharp")):
                dst.edges.foreach_set(key, np.isin(keys, edge_keys(edges[flags[:, i]])))
        # User attributes can drive texture coordinates in shader nodes.
        formats = {"FLOAT": ("value", 1, np.float32), "INT": ("value", 1, np.int32),
                   "BOOLEAN": ("value", 1, np.bool_), "FLOAT_VECTOR": ("vector", 3, np.float32),
                   "FLOAT2": ("vector", 2, np.float32)}
        mappings = {"POINT": used, "FACE": faces, "CORNER": corners}
        for attr in src.attributes:
            if (attr.name.startswith(".") or attr.name in {"position", "material_index", "sharp_face"}
                    or attr.name in src.uv_layers or attr.name in src.color_attributes):
                continue
            if attr.name in {"uv_seam", "sharp_edge"}:
                continue
            if attr.domain not in mappings or attr.data_type not in formats:
                raise ValueError(f"属性 {attr.name} 暂不支持安全回写，已保留源模型")
            out = dst.attributes.get(attr.name) or dst.attributes.new(
                name=attr.name, type=attr.data_type, domain=attr.domain)
            key, width, dtype = formats[attr.data_type]
            values = read(attr.data, key, width, dtype)[mappings[attr.domain]]
            out.data.foreach_set(key, values.ravel())
        for attr in src.color_attributes:
            out = dst.color_attributes.get(attr.name) or dst.color_attributes.new(
                name=attr.name, type=attr.data_type, domain=attr.domain)
            mapping = used if attr.domain == "POINT" else corners
            out.data.foreach_set("color", read(attr.data, "color", 4, np.float32)[mapping].ravel())
        if src.color_attributes:
            for key in ("active_color_name", "default_color_name"):
                if hasattr(src.color_attributes, key):
                    setattr(dst.color_attributes, key, getattr(src.color_attributes, key))
        dst.update()
        if dst.validate(verbose=False, clean_customdata=False):
            raise ValueError("网格校验未通过，已保留源模型")
        return dst
    except Exception:
        bpy.data.meshes.remove(dst)
        raise


def stop():
    global _job
    if _job:
        _job.cancelled.value = 1
        _job = None


class CELLOCUT_OT_qem(bpy.types.Operator):
    bl_idname = "cellocut.attribute_qem"
    bl_label = "属性感知QEM"
    bl_description = "锁定 UV 岛和材质边界，按每个物体的三角面目标直接简化源网格"
    bl_options = {"UNDO"}

    @classmethod
    def poll(cls, context):
        return (_job is None and context.mode == "OBJECT"
                and any(o.type == "MESH" for o in context.selected_objects))

    def execute(self, context):
        global _job
        if not Path(__file__).with_name("qem.dll").is_file():
            self.report({"WARNING"}, "缺少 qem.dll，请安装含 QEM 的 Windows x64 构建")
            return {"CANCELLED"}
        self.scene = context.scene
        self.target = self.scene.cellocut_state.qem_target
        self.pending = [o for o in context.selected_objects if o.type == "MESH"]
        self.cancelled = ct.c_int()
        self.done = []
        self.thread = None
        self.messages = []
        _job = self
        if bpy.app.background:
            while True:
                status = self.step(context)
                if status != {"RUNNING_MODAL"}:
                    return status
                if self.thread:
                    self.thread.join()
        self.timer = context.window_manager.event_timer_add(.1, window=context.window)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type == "ESC":
            self.cancelled.value = 1
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        return self.step(context)

    def cancel(self, context):
        if _job is self:
            stop()
        if getattr(self, "timer", None):
            context.window_manager.event_timer_remove(self.timer)
            self.timer = None

    def step(self, context):
        try:
            if _job is not self or self.cancelled.value or context.scene != self.scene:
                raise ValueError("已取消，源模型未更改")
            state = self.scene.cellocut_state
            if context.area:
                context.area.tag_redraw()
            if self.thread:
                if self.thread.is_alive():
                    return {"RUNNING_MODAL"}
                if "error" in self.box:
                    raise ValueError(self.box["error"])
                self.done.append((*self.current, self.box["result"]))
                self.thread = None
            if self.pending:
                obj = self.pending.pop()
                src = obj.data
                if len(src.polygons) <= self.target:
                    self.messages.append(f"{obj.name} 已有 {len(src.polygons)} 面，无需简化")
                    return {"RUNNING_MODAL"}
                if not getattr(obj, "is_editable", not obj.library) or src.shape_keys or obj.vertex_groups or any(
                        m.type == "MULTIRES" for m in obj.modifiers):
                    raise ValueError(f"{obj.name} 只读或含形态键、顶点组、多级精度，未修改")
                data = snapshot(src)
                self.current = obj, src, data
                state.qem_message = "Decimating..."
                box = self.box = {}
                target, cancel = self.target, self.cancelled

                def worker():
                    try:
                        box["result"] = reduce(data, target, cancel)
                    except Exception as exc:
                        box["error"] = str(exc)

                self.thread = threading.Thread(target=worker, daemon=True)
                self.thread.start()
                return {"RUNNING_MODAL"}
            self.apply(context)
            state.qem_message = "\n".join(self.messages)
            self.report({"INFO"}, state.qem_message)
            self.cancel(context)
            return {"FINISHED"}
        except Exception as exc:
            self.cancel(context)
            if hasattr(context.scene, "cellocut_state"):
                context.scene.cellocut_state.qem_message = str(exc)
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}

    def apply(self, context):
        staged = []
        try:
            for obj, src, data, result in self.done:
                if (context.mode != "OBJECT" or obj.data != src or obj.vertex_groups
                        or src.shape_keys or not all(np.array_equal(a, b)
                        for a, b in zip(snapshot(src), data))):
                    raise ValueError("源模型已更改，已停止回写")
                actual = len(src.polygons)
                if result is not None and len(result[2]) < actual:
                    dst = build(src, data, result)
                    staged.append((obj, src, dst))
                    actual = len(dst.polygons)
                suffix = " · 受边界或拓扑约束" if actual > self.target else ""
                self.messages.append(f"{obj.name} 目标 {self.target}，实际 {actual} 面{suffix}")
            for obj, src, dst in staged:
                obj.data = dst
        except Exception:
            for obj, src, dst in staged:
                if obj.data == dst:
                    obj.data = src
                bpy.data.meshes.remove(dst)
            raise
