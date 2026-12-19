"""Inspect a packaged add-on without requiring Blender."""
from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZipFile

for path in map(Path, sys.argv[1:]):
    with ZipFile(path) as addon:
        assert addon.testzip() is None
        assert all(name.startswith("blender_cellocut/") for name in addon.namelist())
        assert "blender_cellocut/__init__.py" in addon.namelist()
        assert "blender_cellocut/LICENSE" in addon.namelist()
        binaries = {n for n in addon.namelist() if n.endswith((".dll", ".exe", ".pyc"))}
        assert binaries == ({"blender_cellocut/qem.dll"} if path.stem.endswith("-win64") else set())
        with ZipFile(BytesIO(addon.read("blender_cellocut/source.zip"))) as backend:
            assert backend.testzip() is None
            assert {"CMakeLists.txt", "LICENSE", "model.py", "decimate.py",
                    "cumesh2sdf/setup.py", "third_party/eigen/Eigen/Core",
                    "third_party/libigl/LICENSE.MPL2"} <= set(backend.namelist())
    print("OK", path)
