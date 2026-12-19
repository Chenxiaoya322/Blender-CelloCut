"""OBJ and process I/O. This worker receives owned arrays and never accesses bpy."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
from array import array
from collections import deque

import numpy as np

_default_cli = Path(__file__).resolve().parent / "auto_bin" / "autoremesher.exe"
CLI = Path(os.environ.get("CELLOCUT_AUTOREMESHER") or _default_cli).expanduser().resolve()
PROGRESS = re.compile(r"^(\d+)% done\.(.*)")


class Cancelled(Exception):
    pass


class RemeshJob(threading.Thread):
    def __init__(self, geometry, arguments):
        super().__init__(daemon=True, name="CelloCut AutoRemesher")
        self.geometry = geometry
        self.arguments = arguments
        self.cancelled = threading.Event()
        self.process = None
        self.progress = (0, "导出 OBJ")
        self.error = ""
        self.result = None
        self.elapsed = ""

    def cancel(self):
        self.cancelled.set()
        process = self.process
        if process is not None:
            process.kill()  # The worker owns wait(), pipe closure and cleanup.

    def check(self):
        if self.cancelled.is_set():
            raise Cancelled

    def run(self):
        try:
            with tempfile.TemporaryDirectory(prefix="cellocut_ar_") as folder:
                path = Path(folder)
                self.export(path / "input.obj")
                self.geometry = None
                self.check()
                self.progress = (0, "Initializing")
                self.invoke(path)
                self.check()
                self.progress = (self.progress[0], "读取 OBJ")
                self.result = self.read_result(path / "output.obj")
        except Cancelled:
            pass
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__

    def export(self, path):
        coords, corners, offsets = self.geometry
        if not np.isfinite(coords).all():
            raise ValueError("网格包含无效坐标")
        with path.open("w", encoding="ascii", newline="\n") as out:
            for i in range(0, len(coords), 4096):
                self.check()
                np.savetxt(out, coords[i:i+4096], fmt="v %.9g %.9g %.9g")
            corners += 1
            # Preserve polygons for AutoRemesher's own tinyobj triangulation.
            for i, (start, end) in enumerate(zip(offsets, offsets[1:])):
                if i % 1024 == 0:
                    self.check()
                out.write("f " + " ".join(map(str, corners[start:end].tolist())) + "\n")

    def invoke(self, path):
        env = os.environ.copy()
        env.update(QT_QPA_PLATFORM="offscreen", QT_PLUGIN_PATH=str(CLI.parent),
                   QT_QPA_PLATFORM_PLUGIN_PATH=str(CLI.parent / "platforms"))
        args = [str(CLI), "--input", "input.obj", "--output", "output.obj", *self.arguments]
        tail = deque(maxlen=4)
        with subprocess.Popen(args, cwd=path, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace",
                              creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS) as proc:
            self.process = proc
            try:
                self.check()  # Cancellation may race with CreateProcess.
                for line in proc.stdout:
                    self.check()
                    match = PROGRESS.match(line)
                    if match:
                        self.progress = (int(match[1]), match[2].strip())
                    elif line.startswith("Time: "):
                        self.elapsed = line.split()[1]
                    elif line.startswith("Error:"):
                        raise RuntimeError(line.strip())
                    elif line.strip():
                        tail.append(line.strip())
                code = proc.wait()
            finally:
                if proc.poll() is None:
                    proc.kill()
                self.process = None
        if code or not (path / "output.obj").is_file():
            raise RuntimeError(f"AutoRemesher 未生成结果 ({code}) " + " ".join(tail)[-240:])

    def read_result(self, path):
        # Upstream saveMeshToFile emits xyz vertices and plain one-based faces.
        coords, corners, starts = array("f"), array("i"), array("i")
        quads = 0
        with path.open("rb") as obj:
            for i, line in enumerate(obj):
                if i % 1024 == 0:
                    self.check()
                if line.startswith(b"v "):
                    x, y, z = line.split()[1:]
                    coords.extend((float(x), float(y), float(z)))
                elif line.startswith(b"f "):
                    face = list(map(int, line.split()[1:]))
                    if len(face) < 3 or len(set(face)) != len(face):
                        raise ValueError("输出 OBJ 包含无效面")
                    starts.append(len(corners))
                    corners.extend(face)
                    quads += len(face) == 4
        xyz = np.frombuffer(coords, np.float32)
        indices = np.frombuffer(corners, np.int32)
        if (not starts or not np.isfinite(xyz).all() or indices.min() < 1
                or indices.max() > len(xyz) // 3):
            raise ValueError("输出 OBJ 为空或顶点索引、坐标无效")
        indices -= 1
        return xyz, indices, np.frombuffer(starts, np.int32), quads
