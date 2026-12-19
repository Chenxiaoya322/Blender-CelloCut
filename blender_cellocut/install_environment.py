"""Discover, check, and selectively repair CelloCut environments inside WSL."""
import base64
from collections import deque
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import traceback
import urllib.request
import zipfile

from bridge_server import PROBE_PREFIX, STARTUP_STAGES, runtime_environment
from cuda_build import build_environment, conda_platform, host_compilers

EVENT_PREFIX = "@@CELLOCUT_EVENT@@"
TITLES = dict(discovery="环境发现", python="Python 环境", pytorch="PyTorch",
              toolkit="CUDA Toolkit", native="原生依赖", dependencies="项目依赖",
              gpu="GPU 运行", cumesh2sdf="cumesh2sdf", cppmodules="CelloCut 扩展",
              validate_obj="最小 OBJ 验收")
REPAIRABLE = {"python", "pytorch", "toolkit", "native", "dependencies", "cumesh2sdf", "cppmodules"}
PYTORCH = dict(torch="2.6.0+cu124", torchvision="0.21.0+cu124", torchaudio="2.6.0+cu124")
_event_stream = None


def emit(event, stage, **fields):
    print(EVENT_PREFIX + json.dumps(dict(event=event, stage=stage, title=TITLES[stage],
                                         **fields)), file=_event_stream, flush=True)


def read_json(path):
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8",
                                       delete=False)
    try:
        with temp:
            json.dump(value, temp, ensure_ascii=False)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


class ToolError(RuntimeError):
    def __init__(self, args, code, tail):
        super().__init__(f"{args[0]} 退出码 {code}")
        self.exit_code, self.tail = code, tail
        if any("no space left on device" in line.lower() for line in tail):
            self.error_code = "STORAGE"


class DownloadTimeout(RuntimeError):
    error_code = "DOWNLOAD_TIMEOUT"


class DiscoveryError(RuntimeError):
    error_code = "ENVIRONMENT_DISCOVERY"


class StorageError(RuntimeError):
    error_code = "STORAGE"


def clean_managed(base):
    # The caller holds install.lock. Never follow scene paths or recent.json.
    if base != Path.home() / ".local/share/cellocut" or base.resolve() != base:
        raise DiscoveryError("清理目录异常，已停止")
    for name in ("environment", "releases", "sources", "checks", "native", "mamba",
                 "micromamba", "micromamba.tar.bz2", "micromamba.tmp", "recent.json"):
        path = base / name
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            if path.is_mount():
                raise DiscoveryError("检测到挂载目录，已停止清理")
            shutil.rmtree(path)


class Installer:
    def __init__(self, base, payload, script, mode, python="", root="", target="", log_path="", host_drive=""):
        self.base, self.payload, self.script = base, Path(payload), Path(script).resolve()
        self.mode, self.target = mode, target
        self.log_path = log_path
        self.host_drive = host_drive
        self.requested = (python, root)
        self.python = self.root = self.prefix = None
        self.marker_dir = base
        self.stage = "discovery"
        self.tail = deque(maxlen=30)
        self.completed = []
        self.digest = ""
        self.extension_digest = ""
        self.toolkit = None

    def event(self, event, **fields):
        pair = dict(python=str(self.python or ""), root=str(self.root or ""))
        emit(event, self.stage, **pair, log_path=self.log_path, **fields)

    def run(self, args, *, probe=False, **kwargs):
        args = list(map(str, args))
        print("▶ " + " ".join(args), flush=True)
        result = None
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace", **kwargs) as proc:
            for line in proc.stdout:
                line = line.rstrip()
                if probe and line.startswith(PROBE_PREFIX):
                    result = json.loads(line[len(PROBE_PREFIX):])
                else:
                    self.tail.append(line)
                print(line, flush=True)
            code = proc.wait()
        if result is not None:
            diagnostics = result["diagnostics"]
            if diagnostics.get("exit_code") is None and code:
                diagnostics["exit_code"] = code
            return result
        if code:
            raise ToolError(args, code, list(self.tail))
        if probe:
            raise RuntimeError("探测进程未返回状态")

    def probe_discovery(self):
        recent = read_json(self.base / "recent.json")
        releases = sorted((self.base / "releases").glob("*/env"), reverse=True)
        candidates = []
        if any(self.requested):
            candidates.append(("用户指定", *self.requested))
        if recent.get("python") and recent.get("root"):
            candidates.append(("最近成功", recent["python"], recent["root"]))
        managed = self.base / "environment"
        if managed.exists():
            candidates.append(("受管环境", str(managed / "bin/python"), ""))
        candidates.extend(("受管环境", str(env / "bin/python"), str(env.parent / "source"))
                          for env in releases)
        message = "\n".join(f"{kind}：{python} · {root}" if root else f"{kind}：{python}"
                            for kind, python, root in candidates)
        return dict(status="ready" if candidates else "missing",
                    diagnostics=dict(candidates=candidates, message=message))

    def discover(self):
        if "microsoft-standard-wsl2" not in platform.release().lower():
            raise DiscoveryError("需要 Ubuntu WSL2")
        result = self.probe_discovery()
        candidates = result["diagnostics"]["candidates"]
        message = result["diagnostics"]["message"]
        self.event("stage_progress", status=result["status"],
                   message=message or "未发现已有环境", candidates=message)
        if any(self.requested):
            python, root = self.requested
            if not python.startswith("/") or not root.startswith("/"):
                raise DiscoveryError("请同时填写 Ubuntu Python 与源码目录的绝对路径")
            self.python, self.root = Path(python), Path(root).resolve()
        else:
            self.digest = hashlib.sha256(self.payload.read_bytes()).hexdigest()
            legacy = self.base / "releases" / self.digest[:16]
            self.root = legacy / "source" if (legacy / "source/model.py").is_file() else (
                self.base / "sources" / self.digest[:16])
            def priority(item):
                kind, python, _ = item
                env = Path(python).parent.parent
                ready = kind == "最近成功" or (env.parent / "ready.json").is_file()
                return (not ready, env != legacy / "env")

            candidates.sort(key=priority)
            selected = None
            for _, python, _ in candidates:
                if not Path(python).is_file():
                    continue
                self.python = Path(python)
                if self.probe_python(self.base.parent)["status"] == "ready":
                    selected = python
                    break
            if not selected:
                selected = next((python for _, python, _ in candidates
                                 if Path(python).is_file()), None)
            if not selected and candidates:
                selected = next((python for kind, python, _ in candidates
                                 if kind == "受管环境"), None)
            self.python = Path(selected) if selected else self.base / "environment/bin/python"
        self.prefix = self.python.parent.parent
        if self.root == self.prefix.parent / "source" and self.prefix.parent.parent == self.base / "releases":
            self.marker_dir = self.prefix.parent
        else:
            key = hashlib.sha256(f"{self.python}\n{self.root}".encode()).hexdigest()[:24]
            self.marker_dir = self.base / "checks" / key
        return result

    def prepare_source(self):
        if (self.root / "model.py").is_file() and (self.root / "requirements.txt").is_file():
            return
        if any(self.requested):
            raise DiscoveryError("源码目录缺少 model.py 或 requirements.txt")
        self.root.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.root.parent) as temp:
            with zipfile.ZipFile(self.payload) as bundle:
                for name in bundle.namelist():
                    if not (Path(temp) / name).resolve().is_relative_to(Path(temp)):
                        raise DiscoveryError("源码包路径无效")
                bundle.extractall(temp)
            Path(temp).rename(self.root)

    def probe_python(self, cwd=None):
        if not self.python.exists() and not self.python.is_symlink():
            return dict(status="missing", diagnostics={"message": f"未找到 Python：{self.python}"})
        try:
            result = subprocess.run([str(self.python), "-c",
                                     "import sys; print('.'.join(map(str,sys.version_info[:3])))"],
                                    cwd=cwd or self.root, env=runtime_environment(self.python),
                                    capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return dict(status="failed", diagnostics=dict(message=str(exc), detail=traceback.format_exc()))
        if result.returncode:
            return dict(status="failed", diagnostics=dict(message=result.stderr,
                        exit_code=result.returncode, detail=result.stderr))
        version = result.stdout.strip()
        return dict(status="ready" if version.startswith("3.10.") else "incompatible",
                    diagnostics={"message": f"Python {version} · {self.python}"})

    def probe(self):
        if self.stage == "python":
            return self.probe_python()
        if self.stage == "cumesh2sdf":
            digest = hashlib.sha256()
            directory = self.root / "cumesh2sdf"
            if (directory / "setup.py").is_file():
                for path in sorted(directory.iterdir()):
                    if path.is_file() and (path.name == "setup.py"
                            or path.suffix in {".cpp", ".cu", ".cuh", ".h", ".hpp"}):
                        digest.update(path.name.encode() + b"\0")
                        digest.update(hashlib.sha256(path.read_bytes()).digest())
                self.extension_digest = digest.hexdigest()
            recorded = read_json(self.base / "native" / (hashlib.sha256(
                str(self.prefix).encode()).hexdigest() + ".json"))
            if (self.extension_digest and recorded.get("sha256")
                    and recorded["sha256"] != self.extension_digest):
                return dict(status="incompatible", diagnostics={"message": "cumesh2sdf 源码已更新"})
        env = runtime_environment(self.python)
        if self.stage == "toolkit":
            env["CELLOCUT_BUILD_PREFIX"] = str(self.prefix)
        result = self.run([self.python, "-u", self.script, self.root, "--probe", self.stage],
                          probe=True, cwd=self.root, env=env)
        if self.stage == "toolkit":
            self.toolkit = result["diagnostics"].get("toolkit")
        return result

    def tool_environment(self):
        env = runtime_environment(self.python)
        if self.toolkit:
            env = build_environment(env, self.toolkit)
        else:
            env.update(host_compilers(env))
        env.update(MAMBA_ROOT_PREFIX=str(self.base / "mamba"), CONDA_PREFIX=str(self.prefix),
                   MAX_JOBS="2")
        return env

    def mamba(self, action, packages, env):
        if action == "install" and not (self.prefix / "conda-meta").is_dir():
            raise RuntimeError("现有环境由外部管理，请在其包管理器中安装：" + "、".join(packages))
        binary = self.base / "micromamba"
        if not binary.exists():
            url = f"https://micro.mamba.pm/api/micromamba/{conda_platform()}/2.0.5"
            with tempfile.TemporaryFile() as archive:
                try:
                    with urllib.request.urlopen(url, timeout=120) as response:
                        shutil.copyfileobj(response, archive)
                except OSError as exc:
                    if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
                        raise DownloadTimeout("下载 micromamba 超时") from exc
                    raise
                archive.seek(0)
                with tarfile.open(fileobj=archive, mode="r:bz2") as bundle:
                    with bundle.extractfile("bin/micromamba") as src, binary.with_suffix(".tmp").open("wb") as dst:
                        shutil.copyfileobj(src, dst)
                binary.with_suffix(".tmp").chmod(0o755)
                binary.with_suffix(".tmp").replace(binary)
        self.run([binary, action, "-y", "-p", self.prefix, "--override-channels",
                  "-c", "conda-forge", "-c", "nvidia/label/cuda-12.4.1", *packages], env=env)

    def check_storage(self):
        drive = self.host_drive.lower()
        if len(drive) != 1 or drive not in "abcdefghijklmnopqrstuvwxyz":
            raise StorageError("无法定位 Ubuntu 虚拟磁盘所在盘，已暂停安装")
        mount = Path("/mnt") / drive
        if not mount.is_mount():
            raise StorageError(f"无法检查 Windows {drive.upper()} 盘空间")
        minimum = {"python": 25, "pytorch": 18, "toolkit": 12}.get(self.stage, 8)
        free = min(shutil.disk_usage(path).free for path in (mount, self.base)) / 2**30
        if free < minimum:
            raise StorageError(f"Ubuntu 所在 {drive.upper()} 盘与 Linux 分区可用空间较小值为 "
                               f"{free:.1f} GiB，本阶段预留要求为 {minimum} GiB，已暂停安装")

    def repair(self, result):
        self.check_storage()
        stage = self.stage
        env = self.tool_environment()
        pip = [self.python, "-m", "pip", "--isolated", "--no-cache-dir", "install"]
        items = result["diagnostics"].get("items", [])
        if stage == "python":
            if result["status"] != "missing":
                raise RuntimeError("请选择可运行的 Python 3.10，现有解释器不会被替换")
            action = "install" if self.prefix.exists() else "create"
            self.mamba(action, ["python=3.10", "pip", "setuptools<76", "wheel"], env)
        elif stage in {"native", "toolkit"}:
            self.mamba("install", items, env)
        elif stage == "pytorch":
            args = [*pip, "--constraint", self.root / "requirements.txt",
                    "--extra-index-url", "https://download.pytorch.org/whl/cu124"]
            pins = [f"{name}=={PYTORCH[name]}" for name in items]
            installed = self.run_pinned_reinstalls(args, pins, env)
            if remaining := [item for item in pins if item not in installed]:
                self.run([*args, *remaining], env=env)
        elif stage == "dependencies":
            # pip resolves transitive dependencies without reinstalling satisfied packages.
            # An installed pin whose import failed needs a separate targeted reinstall.
            # diso imports torch from setup.py. Build it last in the checked environment.
            diso = [item for item in items if item.lower().split("==")[0] == "diso"]
            for group, args in (([item for item in items if item not in diso], pip),
                                (diso, [*pip, "--no-build-isolation"])):
                if group:
                    installed = self.run_pinned_reinstalls(args, group, env)
                    if remaining := [item for item in group if item not in installed]:
                        self.run([*args, *remaining], env=env)
        elif stage == "cumesh2sdf":
            source = self.root / "cumesh2sdf"
            with tempfile.TemporaryDirectory(prefix="cellocut-extension-") as temp:
                build = Path(temp) / source.name
                shutil.copytree(source, build, ignore=shutil.ignore_patterns("build", "*.egg-info"))
                self.run([*pip, build, "--no-build-isolation", "--no-deps", "--force-reinstall"],
                         cwd=self.root, env=env)
        elif stage == "cppmodules":
            env["CMAKE_BUILD_PARALLEL_LEVEL"] = "2"
            build = self.root / "build"
            generator = [] if (build / "CMakeCache.txt").is_file() else ["-G", "Ninja"]
            self.run(["cmake", "-S", self.root, "-B", build, *generator,
                      f"-DPython3_EXECUTABLE={self.python}",
                      f"-DCMAKE_CUDA_COMPILER={env['CUDACXX']}",
                      f"-DCMAKE_CUDA_HOST_COMPILER={env['CUDAHOSTCXX']}",
                      f"-DCUDAToolkit_ROOT={env['CUDA_HOME']}"], cwd=self.root, env=env)
            self.run(["cmake", "--build", build, "--target", "cppmodules",
                      "--parallel", "2"], cwd=self.root, env=env)

    def run_pinned_reinstalls(self, pip, items, env):
        script = ("import importlib.metadata as m, json, sys;"
                  "installed={d.metadata['Name'].lower():d.version for d in m.distributions()};"
                  "print(json.dumps([s for s in sys.argv[1:] if '==' in s and "
                  "installed.get(s.split('==')[0].lower())==s.split('==')[1]]))")
        installed = json.loads(subprocess.check_output(
            [self.python, "-c", script, *items], text=True, cwd=self.root, env=env))
        if installed:
            self.run([*pip, "--force-reinstall", "--no-deps", *installed], env=env)
        return installed

    def record_extension(self):
        key = hashlib.sha256(str(self.prefix).encode()).hexdigest() + ".json"
        write_json(self.base / "native" / key, {"sha256": self.extension_digest})

    def execute(self):
        self.prepare_source()
        self.completed.append("discovery")
        self.event("stage_completed", status="ready", message="已选择环境和源码")
        if self.mode == "validate_only":
            previous = read_json(self.marker_dir / "last_check.json")
            if (previous.get("stage") == "validate_obj" and previous.get("python") == str(self.python)
                    and previous.get("root") == str(self.root)):
                self.completed.extend(stage for stage in previous.get("completed", [])
                                      if stage not in {"discovery", "validate_obj"})
        stages = ("validate_obj",) if self.mode == "validate_only" else (
            "python", *STARTUP_STAGES, "validate_obj")
        for self.stage in stages:
            self.tail.clear()
            self.event("stage_started")
            result = self.probe()
            attempted = False
            if result["status"] != "ready":
                managed = (self.prefix == self.base / "environment"
                           or self.prefix.parent.parent == self.base / "releases")
                repair_here = (self.mode == "prepare" and not any(self.requested) and managed
                               or self.mode == "repair_stage" and self.stage == self.target)
                if (repair_here and self.stage in REPAIRABLE
                        and result["status"] in {"missing", "incompatible"}
                        and not (self.stage == "python" and result["status"] != "missing")
                        and not result["diagnostics"].get("error_code")
                        and (self.stage not in {"toolkit", "native"} or result["diagnostics"].get("items"))):
                    attempted = True
                    self.event("stage_progress", **result, message=result["diagnostics"]["message"])
                    self.repair(result)
                    # Probe the compiled artifact before associating it with its source.
                    result = (self.run([self.python, "-u", self.script, self.root,
                                        "--probe", self.stage], probe=True, cwd=self.root,
                                       env=runtime_environment(self.python))
                              if self.stage == "cumesh2sdf" else self.probe())
                if result["status"] != "ready":
                    return self.failure(result)
            if self.stage == "cumesh2sdf" and self.extension_digest:
                self.record_extension()
            self.completed.append(self.stage)
            event = "stage_completed" if attempted or self.stage == "validate_obj" else "stage_skipped"
            self.event(event, **result, message=result["diagnostics"]["message"])
        record = {"timestamp": datetime.now(timezone.utc).isoformat(), "status": "ready",
                  "python": str(self.python), "root": str(self.root),
                  "sha256": self.digest, "completed": self.completed}
        write_json(self.marker_dir / "ready.json", record)
        write_json(self.marker_dir / "last_check.json", record)
        write_json(self.base / "recent.json", record)
        self.event("installation_ready", status="ready", completed=self.completed)
        return 0

    def failure(self, result):
        diagnostics = result["diagnostics"]
        raw = diagnostics.get("message", "")
        code = diagnostics.get("error_code", "")
        retry, action = "", "请查看日志中的原始错误"
        message = raw
        if code == "STORAGE":
            action = "请释放空间或在高级设置中选择 Ubuntu 迁移位置，再重新检查"
        elif code == "CUDA_OUT_OF_MEMORY":
            message, action = "CUDA 显存不足", "关闭占用显存的程序后重试"
        elif code in {"CUDA_DRIVER", "CUDA_RUNTIME"}:
            message, action = "WSL CUDA 驱动不可用", "检查 Windows NVIDIA 驱动和 WSL GPU 访问后重试"
        elif code == "DOWNLOAD_TIMEOUT":
            message, action = "当前阶段下载超时", "检查网络后重试当前下载"
            retry = "repair_stage"
        elif self.stage == "toolkit" and not diagnostics.get("items") and not code:
            action = "请查看日志中的候选路径和编译输出"
        elif result["status"] in {"missing", "incompatible"}:
            if (self.stage in REPAIRABLE and self.stage != "python"
                    and (self.stage not in {"native", "toolkit"} or diagnostics.get("items"))):
                retry = "repair_stage"
                action = ("编译缺失或不兼容的扩展" if self.stage in {"cumesh2sdf", "cppmodules"}
                          else "仅修复当前阶段的缺失或不兼容项")
            elif self.stage == "python":
                action = "检查路径或选择可运行的 Python 3.10"
        elif code != "ENVIRONMENT_DISCOVERY":
            message = "原因尚未识别，请查看日志"
        if self.stage == "validate_obj":
            retry = "validate_only"
        elif self.stage == "gpu" or code in {"CUDA_DRIVER", "CUDA_RUNTIME", "CUDA_OUT_OF_MEMORY"}:
            retry = "check"
        if retry == "repair_stage" and self.mode == "check" and self.stage in {"native", "toolkit"}:
            if not (self.prefix / "conda-meta").is_dir():
                retry, action = "", "请使用该环境的包管理器补齐依赖"
        record = dict(status=result["status"], error_code=code, message=message, action=action,
                      retry_action=retry, environment_preserved=True,
                      detail=diagnostics.get("detail") or raw, exit_code=diagnostics.get("exit_code"),
                      log_tail=list(self.tail), completed=self.completed,
                      timestamp=datetime.now(timezone.utc).isoformat(),
                      diagnostics=diagnostics)
        try:
            write_json(self.marker_dir / "last_check.json",
                       dict(stage=self.stage, python=str(self.python or ""),
                            root=str(self.root or ""), error=raw, log_path=self.log_path, **record))
        except OSError:
            marker_error = traceback.format_exc()
            print(marker_error, flush=True)
            record["detail"] += "\n" + marker_error
        self.event("stage_failed", **record)
        return 1

    def run_install(self):
        try:
            self.event("stage_started")
            self.base.mkdir(parents=True, exist_ok=True)
            with (self.base / "install.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    self.event("stage_failed", status="failed", error_code="INSTALL_LOCKED",
                               message="其他实例正在使用 CelloCut 环境，请先停止桥接或等待安装结束",
                               detail=repr(exc), exit_code=None, log_tail=[],
                               environment_preserved=True)
                    return 1
                try:
                    if self.mode == "clean":
                        clean_managed(self.base)
                        self.event("cleanup_finished", status="ready")
                        return 0
                    self.discover()
                    return self.execute()
                except Exception as exc:
                    return self.unexpected_failure(exc)
        except Exception as exc:
            return self.unexpected_failure(exc)

    def unexpected_failure(self, exc):
        detail = traceback.format_exc()
        if self.mode == "clean":
            self.event("stage_failed", status="failed", message=f"清理未完成：{exc}",
                       detail=detail, environment_preserved=False)
            return 1
        print(detail, flush=True)
        code = getattr(exc, "error_code", "")
        message = str(exc)
        if getattr(exc, "errno", None) == 28 or (isinstance(exc, ToolError) and code == "STORAGE"):
            code, message = "STORAGE", "安装期间磁盘空间不足"
        return self.failure(dict(status="failed", diagnostics=dict(
            message=message, detail=detail, error_code=code,
            exit_code=getattr(exc, "exit_code", None))))


def parse_request(args):
    if len(args) != 2 or args[0] != "--request":
        raise DiscoveryError(f"安装入口协议不匹配（收到 {len(args)} 个参数）。"
                             "请完整退出 Blender 后重新打开。")
    try:
        request = json.loads(base64.b64decode(args[1], altchars=b"-_", validate=True))
    except ValueError as exc:
        raise DiscoveryError("安装请求编码无效。") from exc
    if not isinstance(request, dict) or request.get("version") != 1:
        raise DiscoveryError("安装请求版本不匹配。")
    for key in ("payload", "check_script", "mode", "python", "root", "target", "log_path"):
        if not isinstance(request.get(key), str):
            raise DiscoveryError(f"安装请求字段缺失或类型无效：{key}")
    if request["mode"] not in {"prepare", "check", "validate_only", "repair_stage", "clean"}:
        raise DiscoveryError(f"安装请求模式无效：{request['mode']!r}")
    for key in ("payload", "check_script", "log_path"):
        if not Path(request[key]).is_absolute():
            raise DiscoveryError(f"安装请求需要 WSL 绝对路径：{key}")
    return request


def main(args):
    global _event_stream
    _event_stream = sys.stdout
    try:
        request = parse_request(args)
    except DiscoveryError as exc:
        message = str(exc)
        emit("stage_failed", "discovery", status="failed", error_code="INVALID_INSTALL_REQUEST",
             message=message, detail=message, exit_code=2, log_tail=[],
             action="完整退出 Blender 后重新打开", environment_preserved=True)
        if len(args) == 2 and args[0] != "--request":
            # A loaded legacy operator only recognizes this failure envelope.
            print(json.dumps({"status": "failed", "message": message}), flush=True)
        return 2
    with open(request["log_path"], "a", encoding="utf-8", buffering=1) as log:
        with redirect_stdout(log), redirect_stderr(log):
            return Installer(Path.home() / ".local/share/cellocut",
                             request["payload"], request["check_script"], request["mode"],
                             request["python"], request["root"], request["target"],
                             request["log_path"], request.get("host_drive", "")).run_install()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
