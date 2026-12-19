"""Manage the Ubuntu WSL2 bridge from Blender."""

import json
from pathlib import Path
from queue import Empty, Queue
import subprocess
import threading

WSL_UBUNTU = ["wsl.exe", "--distribution", "Ubuntu"]
WSL = [*WSL_UBUNTU, "--cd", "/", "--exec"]
NO_WINDOW = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}


def wsl_path(path):
    return subprocess.check_output(
        [*WSL, "wslpath", "-a", str(path)], encoding="utf-8", timeout=30,
        **NO_WINDOW,
    ).rstrip("\r\n")


def command(python, root):
    if not python.startswith("/") or not root.startswith("/"):
        raise ValueError("请输入 Ubuntu 中的绝对 Python 路径和源码目录")
    script = wsl_path(Path(__file__).with_name("bridge_server.py"))
    return [*WSL_UBUNTU, "--cd", root, "--exec", "env", "-u", "PYTHONPATH", "PYTHONNOUSERSITE=1",
            python, "-u", script, root]


class Bridge:
    def __init__(self):
        self.process = None
        self.closed = False
        self.lock = threading.Lock()

    def start(self, python, root):
        args = command(python, root)
        with self.lock:
            if self.closed or self.alive:
                raise RuntimeError("桥接已启动")
            self.messages = Queue()
            self.process = subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, encoding="utf-8", errors="replace", **NO_WINDOW,
            )
            process = self.process
            messages = self.messages

        def receive():
            with process.stdout:
                for line in process.stdout:
                    messages.put(line)
            messages.put(None)

        def log():
            with process.stderr:
                for line in process.stderr:
                    print("[CelloCut]", line.rstrip())

        threading.Thread(target=receive, daemon=True).start()
        threading.Thread(target=log, daemon=True).start()
        try:
            response = self.receive(120)
            if response["status"] != "ready":
                stage = response.get("stage")
                message = response.get("message", "桥接启动失败")
                raise RuntimeError(f"{stage}：{message}" if stage else message)
        except Exception:
            self.stop(process)
            raise

    @property
    def alive(self):
        return self.process is not None and self.process.poll() is None

    def receive(self, timeout=None):
        try:
            line = self.messages.get(timeout=timeout)
        except Empty as exc:
            raise RuntimeError("等待 WSL2 桥接响应超时") from exc
        if line is None:
            raise RuntimeError("WSL2 桥接进程已退出，请查看 Blender 控制台")
        return json.loads(line)

    def send(self, request):
        with self.lock:
            if not self.alive:
                raise RuntimeError("请先启动 WSL2 桥接")
            self.process.stdin.write(json.dumps(request) + "\n")
            self.process.stdin.flush()

    def remesh(self, job_id, path):
        self.send({"cmd": "remesh", "job_id": job_id, "input_path": wsl_path(path),
                   "decimate_ratio": 0.95})
        while True:
            response = self.receive()
            if response.get("job_id") != job_id:
                raise RuntimeError("桥接返回的作业 ID 不匹配")
            status = response["status"]
            if status == "running":
                continue
            output = Path(path).with_name("result.obj")
            if status == "succeeded" and output.is_file():
                return str(output)
            raise RuntimeError(response.get("message", "CelloCut 未生成结果"))

    def stop(self, expected=None, *, close=False):
        with self.lock:
            if close:
                self.closed = True
            process = self.process
            if process is None or (expected is not None and expected is not process):
                return
            try:
                if process.poll() is None:
                    process.stdin.write('{"cmd":"quit"}\n')
                    process.stdin.flush()
                process.stdin.close()
            except OSError:
                pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
