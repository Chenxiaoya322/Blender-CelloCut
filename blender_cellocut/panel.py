"""CelloCut local WSL2 controls."""

import json
from pathlib import Path
from queue import Empty, SimpleQueue
import threading
from uuid import uuid4

import blf
import bpy
from bpy.app.handlers import persistent

from . import bridge_client, qem, results, setup_operator, snapshots


_events = SimpleQueue()
_generation = 0
_operation = None
_bridge_settings = None
bridge = bridge_client.Bridge()


def settings(state):
    return tuple(json.loads(state.environment_binding or '["", ""]'))


def is_busy():
    return _operation is not None


def _settings_changed(self, _context):
    self.environment_ready = False
    self.setup_failed = False
    self.setup_message = self.bridge_message = ""
    self.setup_stages = self.setup_stage = self.setup_status = self.setup_candidates = ""
    self.setup_action = self.setup_log = self.setup_error = self.setup_retry = ""
    self.setup_summary = ""


def _path_changed(self, _context):
    if self.obj_path and self.source_object is not None:
        self.source_object = None


def _object_changed(self, _context):
    if self.source_object is not None and self.obj_path:
        self.obj_path = ""


class CELLOCUT_PG_state(bpy.types.PropertyGroup):
    qem_target: bpy.props.IntProperty(name="目标面数", default=10000, min=1, description="每个物体的目标三角面数")
    qem_message: bpy.props.StringProperty(options={"SKIP_SAVE"})
    environment_binding: bpy.props.StringProperty(options={"HIDDEN"})
    environment_ready: bpy.props.BoolProperty(options={"SKIP_SAVE"})
    setup_candidates: bpy.props.StringProperty(options={"SKIP_SAVE"})
    setup_stages: bpy.props.StringProperty(options={"SKIP_SAVE"})
    setup_stage: bpy.props.StringProperty(options={"SKIP_SAVE"})
    setup_status: bpy.props.StringProperty(options={"SKIP_SAVE"})
    setup_summary: bpy.props.StringProperty(options={"SKIP_SAVE"})
    setup_action: bpy.props.StringProperty(options={"SKIP_SAVE"})
    setup_log: bpy.props.StringProperty(options={"SKIP_SAVE"})
    setup_error: bpy.props.StringProperty(options={"SKIP_SAVE"})
    setup_retry: bpy.props.StringProperty(options={"SKIP_SAVE"})
    setup_failed: bpy.props.BoolProperty(options={"SKIP_SAVE"})
    obj_path: bpy.props.StringProperty(name="OBJ 文件", subtype="FILE_PATH",
                                       update=_path_changed)
    source_object: bpy.props.PointerProperty(name="场景网格", type=bpy.types.Object,
                                             poll=lambda _self, obj: obj.type == "MESH",
                                             update=_object_changed)
    phase: bpy.props.StringProperty(default="idle", options={"SKIP_SAVE"})
    message: bpy.props.StringProperty(options={"SKIP_SAVE"})
    setup_message: bpy.props.StringProperty(options={"SKIP_SAVE"})
    bridge_message: bpy.props.StringProperty(options={"SKIP_SAVE"})
    bridge_failed: bpy.props.BoolProperty(options={"SKIP_SAVE"})
    job_id: bpy.props.StringProperty(options={"SKIP_SAVE"})
    result_path: bpy.props.StringProperty(options={"SKIP_SAVE"})
    source_name: bpy.props.StringProperty(options={"SKIP_SAVE"})
    transform_json: bpy.props.StringProperty(options={"SKIP_SAVE"})
    imported: bpy.props.BoolProperty(options={"SKIP_SAVE"})


def _message(state, kind, text):
    if kind == "setup":
        state.setup_message = text
    elif kind in {"start", "stop"}:
        state.bridge_message = text
    else:
        state.message = text


def start(kind, scene, operation, *, keep_stages=False):
    global _operation
    _operation = kind
    generation = _generation
    selected = settings(scene.cellocut_state)
    if kind == "setup":
        state = scene.cellocut_state
        state.setup_failed = False
        state.setup_error = state.setup_action = state.setup_retry = ""
        state.setup_summary = ""
        state.setup_stage = state.setup_status = ""
        if not keep_stages:
            state.setup_stages = ""
        state.bridge_message = ""
    elif kind in {"start", "stop"}:
        scene.cellocut_state.bridge_failed = False
    _message(scene.cellocut_state, kind, {
        "setup": "正在准备环境，请查看 Blender 控制台安装日志", "start": "正在启动 WSL2 桥接",
        "stop": "正在停止 WSL2 桥接", "remesh": "正在处理 OBJ",
    }[kind])

    def progress(message):
        _events.put((generation, scene, selected, kind, False, message, ""))

    def worker():
        try:
            value, error = operation(progress), ""
        except Exception as exc:
            value, error = None, str(exc)
        _events.put((generation, scene, selected, kind, True, value, error))

    threading.Thread(target=worker, name=f"cellocut-{kind}", daemon=True).start()


def _apply_event(state, kind, value, error):
    if kind == "setup":
        state.setup_failed = bool(error)
        if not error:
            stages, log, candidates = state.setup_stages, state.setup_log, state.setup_candidates
            state.environment_binding = json.dumps(value)
            state.environment_ready = True
            state.setup_stages, state.setup_log, state.setup_candidates = stages, log, candidates
            state.setup_status = "ready"
    elif kind == "remesh":
        state.phase = "failed" if error else "ready"
        if not error:
            state.result_path = value
    elif kind in {"start", "stop"}:
        state.bridge_failed = bool(error)
    _message(state, kind, error or {
        "setup": "环境校验通过", "start": "WSL2 桥接已启动",
        "stop": "WSL2 桥接已停止", "remesh": "结果可导入当前场景",
    }[kind])


def _apply_setup_progress(state, event):
    stage, kind = event["stage"], event["event"]
    state.setup_stage = stage
    state.setup_log = event.get("log_path", state.setup_log)
    if "candidates" in event:
        state.setup_candidates = event["candidates"]
    state.setup_status = event.get("status", "running")
    stages = json.loads(state.setup_stages or "{}")
    if kind != "installation_ready":
        status = {"stage_started": "检查中", "stage_progress": "处理中",
                  "stage_skipped": "通过", "stage_completed": "通过",
                  "stage_failed": "失败"}.get(kind, "")
        stages[stage] = [event["title"], status]
        state.setup_stages = json.dumps(stages, ensure_ascii=False)
    if kind == "stage_failed":
        state.setup_error = json.dumps(event, ensure_ascii=False)
        state.setup_summary = event.get("message", "")
        state.setup_action = event.get("action", "")
        state.setup_retry = event.get("retry_action", "")
        state.setup_failed = True
    message = event.get("message", "")
    if kind in {"stage_started", "stage_skipped", "stage_completed"}:
        message = event["title"] + (" · 检查中" if kind == "stage_started" else " · 通过")
    if message:
        state.setup_message = message


def _timer():
    global _operation, _bridge_settings
    updated = False
    while True:
        try:
            generation, scene, selected, kind, done, value, error = _events.get_nowait()
        except Empty:
            break
        if generation != _generation:
            continue
        updated = True
        if done:
            _operation = None
            if kind == "start":
                _bridge_settings = selected if not error else None
            elif kind == "stop":
                _bridge_settings = None
        try:
            state = scene.cellocut_state
            if settings(state) != selected:
                continue
            if done:
                _apply_event(state, kind, value, error)
            elif kind == "setup" and isinstance(value, dict):
                _apply_setup_progress(state, value)
            elif value:
                _message(state, kind, value)
        except ReferenceError:
            continue
    if updated:
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
    return 0.2


@persistent
def _load_pre(_unused):
    global _generation, _operation, _bridge_settings, bridge
    qem.stop()
    _generation += 1
    _operation = None
    _bridge_settings = None
    previous, bridge = bridge, bridge_client.Bridge()
    previous.stop(close=True)


class CELLOCUT_OT_start_bridge(bpy.types.Operator):
    bl_idname = "cellocut.start_bridge"
    bl_label = "启动桥接"

    def execute(self, context):
        scene = context.scene
        if is_busy() or bridge.alive or not all(settings(scene.cellocut_state)):
            return {"CANCELLED"}
        current = bridge
        selected = settings(scene.cellocut_state)
        start("start", scene, lambda _progress: current.start(*selected))
        return {"FINISHED"}


class CELLOCUT_OT_stop_bridge(bpy.types.Operator):
    bl_idname = "cellocut.stop_bridge"
    bl_label = "停止桥接"

    def execute(self, context):
        if is_busy() or not bridge.alive:
            return {"CANCELLED"}
        current = bridge
        start("stop", context.scene, lambda _progress: current.stop())
        return {"FINISHED"}


class CELLOCUT_OT_remesh(bpy.types.Operator):
    bl_idname = "cellocut.remesh"
    bl_label = "处理 OBJ"

    def execute(self, context):
        scene = context.scene
        state = scene.cellocut_state
        if is_busy() or not bridge.alive or settings(state) != _bridge_settings:
            return {"CANCELLED"}
        try:
            path, name, transform = snapshots.capture_source(
                context, bpy.path.abspath(state.obj_path) if state.obj_path else "",
                state.source_object)
        except (OSError, ValueError, RuntimeError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        job_id = uuid4().hex
        state.job_id = job_id
        state.source_name = name
        state.transform_json = json.dumps(transform)
        state.result_path = ""
        state.imported = False
        state.phase = "running"
        current = bridge

        def operation(_progress):
            try:
                return current.remesh(job_id, path)
            finally:
                source = Path(path)
                source.unlink(missing_ok=True)
                if not source.with_name("result.obj").exists():
                    shutil.rmtree(source.parent, ignore_errors=True)

        start("remesh", scene, operation)
        return {"FINISHED"}


class CELLOCUT_OT_import_result(bpy.types.Operator):
    bl_idname = "cellocut.import_result"
    bl_label = "导入CelloCut结果"

    def execute(self, context):
        state = context.scene.cellocut_state
        if state.phase != "ready" or not state.result_path:
            self.report({"ERROR"}, "尚无可导入的结果")
            return {"CANCELLED"}
        try:
            transform = json.loads(state.transform_json) if state.transform_json else None
            obj = results.import_result(context.scene, state.result_path, transform,
                                        f"CelloCut_{state.source_name}")
        except (OSError, ValueError, RuntimeError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        state.imported = True
        state.message = f"已导入 {obj.name}；再次点击会添加副本"
        return {"FINISHED"}


def wrapped_labels(layout, context, message):
    # Measure actual glyphs, including CJK text and paths without spaces.
    scale = context.preferences.system.ui_scale
    font = 0
    size = max(1, round(12 * scale))
    if bpy.app.version < (4, 0, 0):
        blf.size(font, size, 72)
    else:
        blf.size(font, size)
    width = max(12, context.region.width - round(56 * scale))
    for paragraph in message.splitlines():
        line = ""
        for char in paragraph:
            if line and blf.dimensions(font, line + char)[0] > width:
                layout.label(text=line)
                line = ""
            line += char
        if line:
            layout.label(text=line)


class CELLOCUT_PT_smart_qem(bpy.types.Panel):
    bl_label = "智能减面 · 属性感知 QEM"
    bl_idname = "CELLOCUT_PT_smart_qem"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "CelloCut"
    bl_order = 1

    def draw(self, context):
        state = context.scene.cellocut_state
        layout = self.layout
        layout.prop(state, "qem_target")
        layout.operator("cellocut.attribute_qem", icon="MOD_DECIM")
        if state.qem_message:
            wrapped_labels(layout, context, state.qem_message)


class CELLOCUT_PT_panel(bpy.types.Panel):
    bl_label = "CelloCut"
    bl_order = 0
    bl_idname = "CELLOCUT_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "CelloCut"

    def draw(self, context):
        state = context.scene.cellocut_state
        layout = self.layout
        connection = layout.box()
        connection.label(text="本地 WSL2 (Ubuntu)")
        busy = is_busy()
        connected = bridge.alive and settings(state) == _bridge_settings
        setup = connection.column()
        setup.enabled = not busy and not bridge.alive
        setup.operator("cellocut.setup_environment", text="检查并准备 CelloCut 环境")
        if state.setup_stages:
            stages = json.loads(state.setup_stages)
            completed = [title for title, status in stages.values() if status == "通过"]
            if completed:
                wrapped_labels(connection, context, "已完成  " + "、".join(completed))
            if state.setup_failed and state.setup_stage in stages:
                wrapped_labels(connection, context, "失败步骤  " + stages[state.setup_stage][0])
            elif state.setup_stage in stages and busy and _operation == "setup":
                title, status = stages[state.setup_stage]
                wrapped_labels(connection, context, f"当前阶段  {title} · {status}")
        if state.setup_failed and state.setup_summary:
            wrapped_labels(connection, context, "失败原因  " + state.setup_summary)
        elif state.setup_message:
            wrapped_labels(connection, context, state.setup_message)
        if state.setup_failed:
            if state.setup_action:
                wrapped_labels(connection, context, state.setup_action)
            error = json.loads(state.setup_error or "{}")
            if error.get("environment_preserved"):
                connection.label(text="已有环境已保留")
            if state.setup_retry:
                text = {"validate_only": "重试验收", "check": "重新检查",
                        "repair_stage": "修复当前阶段"}[state.setup_retry]
                if error.get("error_code") == "DOWNLOAD_TIMEOUT":
                    text = "重试当前下载"
                elif state.setup_retry == "repair_stage" and state.setup_stage in {"cumesh2sdf", "cppmodules"}:
                    text = "编译缺失扩展"
                setup = connection.column()
                setup.enabled = not busy and not bridge.alive
                setup.operator("cellocut.setup_environment", text=text).retry = True
            connection.operator("cellocut.setup_details", text="复制错误详情").copy = True
        if state.setup_log:
            connection.operator("cellocut.setup_details", text="打开日志").copy = False
        row = connection.row()
        row.enabled = not busy and (bridge.alive or all(settings(state)))
        row.operator("cellocut.stop_bridge" if bridge.alive else "cellocut.start_bridge")
        status = "已连接" if connected else "未连接"
        connection.label(text=f"状态：{status}")
        if state.bridge_message:
            wrapped_labels(connection, context, state.bridge_message)
        task = layout.box()
        task.label(text="选择一个 OBJ 输入")
        task.prop(state, "obj_path")
        task.prop(state, "source_object", text="场景网格")
        task.label(text="当前输入：" + (
            "本地 OBJ 文件" if state.obj_path else
            "场景网格" if state.source_object is not None else "未选择"))
        row = task.row()
        row.enabled = (connected and not busy
                       and bool(state.obj_path or state.source_object))
        row.operator("cellocut.remesh")
        if state.job_id:
            task.label(text=f"作业：{state.job_id[:8]}…")
        if state.message:
            wrapped_labels(task, context, state.message)
        row = task.row()
        row.enabled = state.phase == "ready" and bool(state.result_path)
        row.operator("cellocut.import_result", text="导入CelloCut结果")
        if state.imported:
            task.label(text="该结果已导入；再次点击将新增副本")


CLASSES = (
    CELLOCUT_PG_state,
    qem.CELLOCUT_OT_qem,
    setup_operator.CELLOCUT_OT_setup_environment,
    setup_operator.CELLOCUT_OT_setup_details,
    CELLOCUT_OT_start_bridge,
    CELLOCUT_OT_stop_bridge,
    CELLOCUT_OT_remesh,
    CELLOCUT_OT_import_result,
    CELLOCUT_PT_panel,
    CELLOCUT_PT_smart_qem,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.cellocut_state = bpy.props.PointerProperty(type=CELLOCUT_PG_state)
    bpy.app.handlers.load_pre.append(_load_pre)
    bpy.app.timers.register(_timer, first_interval=0.2, persistent=True)


def unregister():
    _load_pre(None)
    if bpy.app.timers.is_registered(_timer):
        bpy.app.timers.unregister(_timer)
    if _load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_load_pre)
    del bpy.types.Scene.cellocut_state
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)

