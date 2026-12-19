"""Discover and validate the CUDA toolchain used by the installer."""
from itertools import product
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile


def cpu_arch():
    machine = platform.machine().lower()
    return {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)


def target_name():
    return f"{cpu_arch()}-{platform.system().lower()}"


def conda_platform():
    arch = "64" if cpu_arch() == "x86_64" else cpu_arch()
    return f"{platform.system().lower()}-{arch}"


def host_compilers(env):
    path = env.get("PATH", "")
    conda_triple = f"{cpu_arch()}-conda-linux-gnu"
    tools = {}
    for variable, suffix, fallback in (("CC", "cc", "gcc"), ("CXX", "c++", "g++")):
        names = (f"{conda_triple}-{suffix}", fallback) if platform.system() == "Linux" else (fallback,)
        compiler = next((found for name in names if (found := shutil.which(name, path=path))), None)
        if compiler:
            tools[variable] = compiler
    return tools


def candidates(prefix, env):
    # Preserve the location of symlinks such as cuda -> cuda-12.4.
    roots = [Path(env[key]).expanduser().absolute() for key in
             ("CUDA_HOME", "CUDA_PATH", "CONDA_PREFIX") if env.get(key)]
    roots.append(prefix)
    on_path = list(dict.fromkeys(Path(found).absolute()
                                 for directory in env.get("PATH", "").split(os.pathsep) if directory
                                 if (found := shutil.which("nvcc", path=directory))))
    for nvcc in on_path:
        roots.extend((nvcc.parent.parent, nvcc.resolve().parent.parent))
    if platform.system() != "Windows":
        local = Path(prefix.anchor) / "usr" / "local"
        roots.extend(sorted(local.glob("cuda*")))

    layouts = {}
    compilers = {}
    for base in dict.fromkeys(roots):
        prefixes = (base, base / "environment")
        layouts[base] = tuple(root for sub in prefixes for root in (sub / "targets" / target_name(), sub))
        compilers[base] = tuple(dict.fromkeys(Path(found) for sub in prefixes if
                                            (found := shutil.which("nvcc", path=str(sub / "bin")))))
    all_compilers = tuple(dict.fromkeys([*(p for paths in compilers.values() for p in paths), *on_path]))
    for base, locations in layouts.items():
        includes = (directory / "include" for directory in locations)
        libraries = (directory / name for directory in locations
                     for name in (("lib", "lib64") if directory.parent.name == "targets" else ("lib64", "lib")))
        yield base, tuple(includes), tuple(libraries), compilers[base] or all_compilers


def build_environment(env, toolkit):
    env = dict(env, **host_compilers(env))
    nvcc = Path(toolkit["nvcc"])
    env.update(CUDA_HOME=toolkit["home"], CUDA_PATH=toolkit["home"],
               CUDACXX=str(nvcc), PYTORCH_NVCC=str(nvcc),
               PATH=os.pathsep.join((str(nvcc.parent), env["PATH"])),
               CELLOCUT_CUDA_INCLUDE=toolkit["include"], CELLOCUT_CUDA_LIB=toolkit["lib"])
    if platform.system() == "Linux":
        # Also support third-party PyTorch extensions built by pip, such as diso.
        for key, directory in (("CPATH", toolkit["include"]), ("LIBRARY_PATH", toolkit["lib"])):
            env[key] = os.pathsep.join(filter(None, (directory, env.get(key))))
        if env.get("CC"):
            env["CUDAHOSTCXX"] = env["CC"]
    return env


def command_output(args, env):
    try:
        result = subprocess.run(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                encoding="utf-8", errors="replace", timeout=45)
        return result.returncode == 0, result.stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)


def find_toolkit(prefix, env, framework_cuda, log=print):
    windows = platform.system() == "Windows"
    runtime_lib = ("cudart.lib" if windows else
                   "libcudart.dylib" if platform.system() == "Darwin" else "libcudart.so")
    versions = {}
    viable = {}
    for base, includes, libraries, compilers in candidates(prefix, env):
        log(f"CUDA 根目录 {base} · nvcc: {', '.join(map(str, compilers)) or '未找到'}")
        headers = [path for path in includes if (path / "cuda_runtime.h").is_file()
                   and (path / "cuda_runtime_api.h").is_file()]
        libs = [path for path in libraries if (path / runtime_lib).is_file()]
        for include in includes:
            log(f"  include {include} · {'找到 CUDA 头文件' if include in headers else '缺少 CUDA 头文件'}")
        for lib in libraries:
            log(f"  lib {lib} · {'找到 ' if lib in libs else '缺少 '}{runtime_lib}")
        for nvcc in compilers:
            if nvcc not in versions:
                ok, output = command_output([nvcc, "--version"], env)
                version = re.search(r"release (\d+\.\d+)", output) if ok else None
                versions[nvcc] = version[1] if version else None
                if not version:
                    log(f"  {nvcc} · 无法获取 CUDA 版本\n{output}")
            version = versions[nvcc]
            if not version:
                continue
            if version != framework_cuda:
                log(f"  {nvcc} · CUDA {version}，框架 CUDA {framework_cuda}")
                if framework_cuda and version.split(".")[0] != framework_cuda.split(".")[0]:
                    log("  CUDA 主版本不兼容，跳过该编译器")
                    continue
            for include, lib in product(headers, libs):
                # CUDA_HOME must point at the compiler's prefix for PyTorch.
                viable.setdefault((nvcc, include, lib), dict(nvcc=str(nvcc), include=str(include),
                                  lib=str(lib), home=str(nvcc.parent.parent), version=version))

    passed = []
    with tempfile.TemporaryDirectory(prefix="cellocut-cuda-") as temp:
        binary = Path(temp) / ("probe.exe" if windows else "probe")
        source = binary.with_suffix(".cu")
        for (nvcc, include, lib), toolkit in viable.items():
            major, minor = map(int, toolkit["version"].split("."))
            source.write_text("#include <cuda_runtime.h>\n"
                              f"static_assert(CUDART_VERSION == {major * 1000 + minor * 10}, "
                              '"CUDA header version differs from nvcc");\n'
                              "int main() { int version = 0; return cudaRuntimeGetVersion(&version); }\n",
                              encoding="ascii")
            selected_env = build_environment(env, toolkit)
            args = [nvcc, "-std=c++17", "-I", include, "-L", lib, "--cudart=shared",
                    source, "-o", binary]
            if selected_env.get("CUDAHOSTCXX"):
                args.extend(("-ccbin", selected_env["CUDAHOSTCXX"]))
            ok, output = command_output(args, selected_env)
            log(f"  {nvcc} · -I {include} · -L {lib} · {'编译链接通过' if ok else '编译链接失败'}")
            if ok:
                passed.append(toolkit)
            elif output:
                log(output)
    return min(passed, key=lambda toolkit: toolkit["version"] != framework_cuda, default=None), bool(versions)
