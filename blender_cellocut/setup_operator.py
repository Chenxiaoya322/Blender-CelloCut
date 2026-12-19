"""Run environment checks and route structured events to the Blender timer."""
import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile
import traceback
from collections import deque

import bpy

from . import bridge_client

EVENT_PREFIX = "@@CELLOCUT_EVENT@@"


def ubuntu_disk():
    if os.name == "nt":
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Lxss") as root:
            for index in range(winreg.QueryInfoKey(root)[0]):
                with winreg.OpenKey(root, winreg.EnumKey(root, index)) as key:
                    if winreg.QueryValueEx(key, "DistributionName")[0].lower() == "ubuntu":
                        base = Path(winreg.QueryValueEx(key, "BasePath")[0])
                        try:
                            name = winreg.QueryValueEx(key, "VhdFileName")[0]
                        except FileNotFoundError:
                            name = "ext4.vhdx"
                        return (base / name).resolve(strict=True)
    raise OSError("未找到 Ubuntu 虚拟磁盘")


def run_setup(python, root, mode, target, progress):
    directory = Path(__file__).parent
    last_failure = None
    result = None
    last_event = {}
    fallback_log = deque(maxlen=30)
    with tempfile.NamedTemporaryFile(prefix="cellocut-setup-", suffix=".log", delete=False) as log:
        log_path = log.name
    print("[CelloCut]", log_path)
    try:
        paths = [bridge_client.wsl_path(directory / name) for name in
                 ("install_environment.py", "source.zip", "bridge_server.py")]
        wsl_log = bridge_client.wsl_path(log_path)
        script, payload, check_script = paths
        request = dict(version=1, payload=payload, check_script=check_script, mode=mode,
                       python=python, root=root, target=target, log_path=wsl_log)
        try:
            request["host_drive"] = ubuntu_disk().drive.rstrip(":")
        except OSError:
            pass  # Offline validation and cleanup can still run.
        encoded = base64.urlsafe_b64encode(json.dumps(request).encode("utf-8")).decode("ascii")
        cmd = [*bridge_client.WSL, "python3", "-u", script, "--request", encoded]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace",
                              **bridge_client.NO_WINDOW) as proc:
            for line in proc.stdout:
                if not line.startswith(EVENT_PREFIX):
                    # WSL launcher errors can arrive before the installer opens its log.
                    with open(log_path, "a", encoding="utf-8") as log:
                        log.write(line)
                    fallback_log.append(line.rstrip())
                    continue
                event = json.loads(line[len(EVENT_PREFIX):])
                event["log_path"] = log_path
                last_event = event
                progress(event)
                if event["event"] == "stage_failed":
                    last_failure = event
                if event["event"] in {"installation_ready", "cleanup_finished"}:
                    result = event
            code = proc.wait()
    except Exception:
        detail = traceback.format_exc()
        with open(log_path, "a", encoding="utf-8") as log:
            log.write(detail)
        code = None
    else:
        detail = f"安装进程退出码 {code}"
    if code != 0 or result is None:
        if last_failure is None:
            last_failure = dict(event="stage_failed", stage=last_event.get("stage", "discovery"),
                                title=last_event.get("title", "环境准备"),
                                message="原因尚未识别，请查看日志", status="failed",
                                detail=detail, exit_code=code, log_tail=list(fallback_log),
                                log_path=log_path, environment_preserved=True)
            progress(last_failure)
        raise RuntimeError(last_failure["message"])
    return result["python"], result["root"]


class CELLOCUT_OT_setup_environment(bpy.types.Operator):
    bl_idname = "cellocut.setup_environment"
    bl_label = "检查并准备 CelloCut 环境"

    mode: bpy.props.EnumProperty(items=[
        ("prepare", "检查并准备", ""), ("check", "仅检查", ""),
        ("repair_stage", "修复当前阶段", ""), ("validate_only", "仅验收", "")],
        default="prepare")
    retry: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        from . import panel
        if panel.is_busy() or panel.bridge.alive:
            return {"CANCELLED"}
        scene = context.scene
        state = scene.cellocut_state
        mode, target = "prepare", ""
        python = root = ""
        if self.retry:
            mode = state.setup_retry
            target = state.setup_stage
            saved = json.loads(state.setup_error or "{}")
            python, root = saved.get("python", ""), saved.get("root", "")
        if mode not in {"prepare", "check", "repair_stage", "validate_only"}:
            return {"CANCELLED"}
        state.environment_ready = False
        panel.start("setup", scene, lambda progress: run_setup(python, root, mode, target, progress),
                    keep_stages=mode == "validate_only")
        return {"FINISHED"}


class CELLOCUT_OT_setup_details(bpy.types.Operator):
    bl_idname = "cellocut.setup_details"
    bl_label = "查看安装诊断"

    copy: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        state = context.scene.cellocut_state
        if self.copy:
            detail = json.loads(state.setup_error or "{}")
            context.window_manager.clipboard = json.dumps(detail, ensure_ascii=False, indent=2)
            return {"FINISHED"}
        try:
            os.startfile(state.setup_log)
        except (AttributeError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}

