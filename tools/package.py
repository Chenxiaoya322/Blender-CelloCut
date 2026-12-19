"""Build a Blender legacy add-on from tracked files in the working tree."""
import argparse
import ast
import io
from pathlib import Path
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
ADDON = "blender_cellocut"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--qem", type=Path, help="Include a locally built x64 qem.dll")
    args = parser.parse_args()
    files = subprocess.check_output(
        ["git", "ls-files", "-z", "backend", ADDON], cwd=ROOT
    ).decode().strip("\0").split("\0")
    tree = ast.parse((ROOT / ADDON / "__init__.py").read_text(encoding="utf8"))
    info = next(ast.literal_eval(n.value) for n in tree.body
                if isinstance(n, ast.Assign) and n.targets[0].id == "bl_info")
    version = ".".join(map(str, info["version"]))
    suffix = "-win64" if args.qem else "-no-qem"
    dest = ROOT / "dist" / f"{ADDON}-{version}{suffix}.zip"
    dest.parent.mkdir(exist_ok=True)
    payload = io.BytesIO()
    with ZipFile(payload, "w", ZIP_DEFLATED) as backend:
        for name in files:
            if name.startswith("backend/"):
                backend.write(ROOT / name, name[8:])
        assert {"LICENSE", "CMakeLists.txt", "model.py"} <= set(backend.namelist())
    with ZipFile(dest, "w", ZIP_DEFLATED) as package:
        for name in files:
            if name.startswith(ADDON + "/"):
                package.write(ROOT / name, name)
        for name in ("LICENSE", "THIRD_PARTY.md", "INSTALL.md", "GUIDE.md", "README.md"):
            package.write(ROOT / name, f"{ADDON}/{name}")
        package.writestr(f"{ADDON}/source.zip", payload.getvalue())
        if args.qem:
            package.write(args.qem, f"{ADDON}/qem.dll")
    print(dest)


if __name__ == "__main__":
    main()
