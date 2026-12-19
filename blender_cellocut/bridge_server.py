"""Run and probe CelloCut under the same WSL runtime."""
import ctypes
import importlib
from importlib import metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import traceback

from cuda_build import conda_platform, find_toolkit, host_compilers

PROBE_PREFIX = "CELLOCUT_PROBE "
STARTUP_STAGES = ("pytorch", "native", "toolkit", "dependencies",
                  "cumesh2sdf", "cppmodules", "gpu")


class ProbeError(RuntimeError):
    def __init__(self, status, message, *, code="", items=()):
        super().__init__(message)
        self.status, self.code, self.items = status, code, list(items)


def runtime_environment(python):
    prefix = Path(python).parent.parent
    env = os.environ.copy()
    env.update(PYTHONNOUSERSITE="1",
               PATH=os.pathsep.join((str(Path(python).parent), env.get("PATH") or os.defpath)))
    env.pop("PYTHONPATH", None)
    return env


def configure(root):
    os.environ.pop("PYTHONPATH", None)
    os.environ.update(runtime_environment(sys.executable))
    os.chdir(root)
    sys.path[:0] = [str(root), str(root / "build")]


def probe_pytorch():
    expected = {"torch": "2.6.0+cu124", "torchvision": "0.21.0+cu124",
                "torchaudio": "2.6.0+cu124"}
    missing = []
    incompatible = []
    for name, version in expected.items():
        try:
            if metadata.version(name) != version:
                incompatible.append(name)
        except metadata.PackageNotFoundError:
            missing.append(name)
    if missing or incompatible:
        raise ProbeError("incompatible" if incompatible else "missing",
                         "PyTorch 包需要修复：" + "、".join(missing + incompatible),
                         items=missing + incompatible)
    try:
        import torch
        if torch.version.cuda != "12.4" or torch.__version__ != expected["torch"]:
            raise ValueError(f"torch={torch.__version__}, CUDA={torch.version.cuda}")
    except (ImportError, OSError, ValueError) as exc:
        raise ProbeError("incompatible", f"PyTorch 加载异常：{exc}", items=["torch"]) from exc
    return torch.__version__


def probe_toolkit():
    import torch
    prefix = Path(os.environ.get("CELLOCUT_BUILD_PREFIX") or sys.prefix)
    toolkit, found_compiler = find_toolkit(prefix, os.environ, torch.version.cuda)
    if not toolkit:
        message = "没有通过编译和链接测试的 CUDA Toolkit。详见探测日志。可设置 CUDA_HOME 指向可用的 Toolkit。"
        items = [f"cuda-toolkit={torch.version.cuda}"] if not found_compiler and torch.version.cuda else []
        raise ProbeError("incompatible" if found_compiler else "missing", message, items=items)
    return dict(message=f"CUDA {toolkit['version']} · {toolkit['nvcc']}", toolkit=toolkit)


def probe_native():
    prefix = Path(sys.executable).parent.parent
    missing = []
    compilers = host_compilers(os.environ)
    conda_subdir = conda_platform().replace("-", "_", 1).replace("_", "_", 1)
    for exe, package in [
        (compilers.get("CC"), f"gcc_{conda_subdir.replace('_', '-', 1)}=12"),
        (compilers.get("CXX"), f"gxx_{conda_subdir.replace('_', '-', 1)}=12"),
        (shutil.which("cmake"), "cmake<4"), (shutil.which("ninja"), "ninja"),
    ]:
        if not exe:
            missing.append(package)
        else:
            subprocess.check_output([exe, "--version"], stderr=subprocess.STDOUT)
    usr = Path(prefix.anchor) / "usr"
    include_dirs = (prefix / "include", usr / "include",
                    usr / "include" / (sysconfig.get_config_var("MULTIARCH") or ""),
                    usr / "local" / "include")
    for header, library, package in [
        ("CGAL/version.h", "", "cgal-cpp=5.6"),
        ("gmp.h", "libgmp.so", "gmp"), ("mpfr.h", "libmpfr.so", "mpfr"),
    ]:
        available = any((directory / header).is_file() for directory in include_dirs)
        if available and library:
            try:
                path = prefix / "lib" / library
                ctypes.CDLL(str(path) if path.is_file() else library)
            except OSError:
                available = False
        if not available:
            missing.append(package)
    if missing:
        raise ProbeError("missing", "缺少原生依赖：" + "、".join(missing), items=missing)
    return "编译器、构建工具及原生库可用"


def project_requirements():
    try:
        from packaging.requirements import Requirement
    except ImportError:
        from pip._vendor.packaging.requirements import Requirement
    for line in Path("requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            req = Requirement(line)
            if not req.marker or req.marker.evaluate():
                yield req


def probe_dependencies():
    missing, incompatible = [], []
    imports = {"numpy": "numpy", "trimesh": "trimesh", "pymaxflow": "maxflow",
               "diso": "diso", "pybind11": "pybind11", "h5py": "h5py"}
    details = []
    for req in project_requirements():
        if req.name.lower() in {"torch", "torchvision", "torchaudio"}:
            continue
        try:
            version = metadata.version(req.name)
        except metadata.PackageNotFoundError:
            missing.append(str(req))
            continue
        module = imports.get(req.name.lower())
        if version not in req.specifier:
            incompatible.append(str(req))
        elif module:
            try:
                importlib.import_module(module)
            except (ImportError, OSError) as exc:
                incompatible.append(str(req))
                details.append(f"{module}: {exc}")
    if missing or incompatible:
        raise ProbeError("incompatible" if incompatible else "missing",
                         "项目依赖需要修复：" + "、".join(missing + incompatible + details),
                         items=missing + incompatible)
    return "项目包版本和必要导入通过"


def cuda_error(exc):
    message = str(exc).lower()
    if "out of memory" in message:
        return "CUDA_OUT_OF_MEMORY"
    if any(word in message for word in ("driver", "no cuda gpus", "no cuda-capable",
                                        "cuda initialization", "cuda unknown error")):
        return "CUDA_DRIVER"
    return ""


def probe_gpu():
    import torch
    try:
        torch.cuda.init()
    except (RuntimeError, AssertionError) as exc:
        raise ProbeError("failed", str(exc), code=cuda_error(exc) or "CUDA_RUNTIME") from exc
    device = torch.cuda.get_device_properties(0)
    value = (torch.ones(1, device="cuda") + 1).item()
    torch.cuda.synchronize()
    if value != 2:
        raise RuntimeError("CUDA 运算结果异常")
    return f"{device.name} · {device.total_memory // (1024 ** 2)} MiB"


def extension(name, call):
    try:
        module = importlib.import_module(name)
        call(module)
    except ModuleNotFoundError as exc:
        if exc.name == name:
            raise ProbeError("missing", f"缺少扩展 {name}") from exc
        raise
    except (ImportError, OSError, AttributeError) as exc:
        raise ProbeError("incompatible", f"{name} 加载或调用失败：{exc}") from exc
    return name


def probe_cumesh2sdf():
    import torch

    try:
        torch.cuda.init()
    except (RuntimeError, AssertionError) as exc:
        raise ProbeError("failed", str(exc), code=cuda_error(exc) or "CUDA_RUNTIME") from exc

    def call(module):
        tris = torch.tensor([[[0.2, 0.2, 0.2], [0.8, 0.2, 0.2], [0.2, 0.8, 0.2]]],
                            device="cuda")
        output = module.get_udf(tris.contiguous(), 16, 3.0 / 16)
        if output.numel() == 0 or not torch.isfinite(output).all().item():
            raise ValueError("cumesh2sdf 返回无效结果")
        torch.cuda.synchronize()
    return extension("torchcumesh2sdf", call)


def probe_cppmodules():
    import torch  # Load the linked PyTorch libraries before importing cppmodules.

    def call(module):
        for name in ("tetrahedralize", "build_adjacency_map", "search_out_tet", "init_labels",
                     "surface_extraction", "simplify", "combine_clusters", "count_vertex_adjface",
                     "merge_vertices"):
            if not callable(getattr(module, name)):
                raise AttributeError(name)
        import numpy as np

        vertices = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.], [0., 0., 1.]])
        tets = np.array([[0, 1, 2, 3]], dtype=np.int32)
        _, outer = module.build_adjacency_map(vertices, tets)
        if len(outer) != 4:
            raise ValueError("cppmodules 返回的四面体外表面无效")
    return extension("cppmodules", call)


def remesh(model, source, output, ratio):
    partial = output.with_suffix(".part.obj")
    try:
        model.remesh(str(source), str(partial), ratio)
        import trimesh
        import numpy as np

        mesh = trimesh.load_mesh(partial, process=False)
        if (not len(mesh.vertices) or not len(mesh.faces)
                or not np.isfinite(mesh.vertices).all()
                or mesh.faces.min() < 0 or mesh.faces.max() >= len(mesh.vertices)):
            raise ValueError("CelloCut 输出无效")
        partial.replace(output)
    finally:
        partial.unlink(missing_ok=True)


def probe_validate_obj():
    from model import CelloCut

    with tempfile.TemporaryDirectory(prefix="cellocut-check-") as directory:
        source = Path(directory) / "input.obj"
        source.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\n"
                          "f 1 3 2\nf 1 2 4\nf 1 4 3\nf 2 3 4\n", encoding="ascii")
        remesh(CelloCut(64, 20), source, source.with_name("result.obj"), 0.0)
    return "最小 OBJ 输出通过验证"


def probe(stage):
    try:
        result = globals()["probe_" + stage]()
        return dict(status="ready", diagnostics=result if isinstance(result, dict) else {"message": result})
    except Exception as exc:
        traceback.print_exc()
        return dict(status=getattr(exc, "status", "failed"), diagnostics=dict(
            message=str(exc), error_code=getattr(exc, "code", "") or cuda_error(exc),
            detail=traceback.format_exc(), items=getattr(exc, "items", []),
            exit_code=getattr(exc, "returncode", None)))


def main(out):
    if "microsoft-standard-wsl2" not in os.uname().release.lower():
        raise RuntimeError("需要 Ubuntu WSL2")
    if sys.version_info[:2] != (3, 10):
        raise RuntimeError("需要 Python 3.10.x")
    configure(Path(sys.argv[1]).resolve(strict=True))
    if "--probe" in sys.argv[2:]:
        result = probe(sys.argv[sys.argv.index("--probe") + 1])
        out(result, PROBE_PREFIX)
        return int(result["status"] != "ready")

    stages = STARTUP_STAGES + (("validate_obj",) if "--check" in sys.argv[2:] else ())
    for stage in stages:
        result = probe(stage)
        if result["status"] != "ready":
            out({**result["diagnostics"], "status": "failed", "stage": stage})
            return 1
    if "--check" in sys.argv[2:]:
        out({"status": "ready"})
        return 0

    from model import CelloCut
    model = CelloCut(512, 20)
    out({"status": "ready"})
    for line in sys.stdin:
        job_id = None
        try:
            request = json.loads(line)
            cmd = request["cmd"]
            if cmd == "quit":
                out({"status": "bye"})
                break
            if cmd == "ping":
                out({"status": "ready"})
                continue
            if cmd != "remesh":
                raise ValueError(f"未知命令 {cmd!r}")
            job_id = request["job_id"]
            source = Path(request["input_path"])
            out({"status": "running", "job_id": job_id})
            remesh(model, source, source.with_name("result.obj"), float(request["decimate_ratio"]))
            out({"status": "succeeded", "job_id": job_id})
        except Exception as exc:
            traceback.print_exc()
            out({"status": "failed", "job_id": job_id, "message": str(exc)})
    return 0


if __name__ == "__main__":
    with os.fdopen(os.dup(1), "w", encoding="utf-8") as protocol:
        os.dup2(2, 1)
        sys.stdin.reconfigure(encoding="utf-8")

        def out(obj, prefix=""):
            print(prefix + json.dumps(obj), file=protocol, flush=True)

        try:
            # Keep cleanup and repairs out for the lifetime of a live bridge.
            # Installer probes already hold the exclusive lock in their parent.
            if "--probe" not in sys.argv[2:] and "--check" not in sys.argv[2:]:
                import fcntl
                base = Path.home() / ".local/share/cellocut"
                base.mkdir(parents=True, exist_ok=True)
                lock = (base / "install.lock").open("a")
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            sys.exit(main(out))
        except Exception as exc:
            traceback.print_exc()
            out({"status": "failed", "message": str(exc)})
            sys.exit(1)
