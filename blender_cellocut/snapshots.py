"""Capture an immutable OBJ source on Blender's main thread."""

from __future__ import annotations

import math
from pathlib import Path
import shutil
import tempfile


def capture_source(context, obj_path: str, source_object):
    directory = Path(tempfile.mkdtemp(prefix="cellocut-source-"))
    output = directory / "input.obj"
    try:
        if obj_path:
            source = Path(obj_path)
            if source.suffix.lower() != ".obj" or not source.is_file():
                raise ValueError("请选择已存在的 .obj 文件")
            shutil.copyfile(source, output)
            if output.stat().st_size == 0:
                raise ValueError("OBJ 文件为空")
            return str(output), source.stem, None

        if source_object is None or source_object.type != "MESH":
            raise ValueError("请选择 .obj 文件或吸取一个场景网格")
        if source_object.name not in context.scene.objects:
            raise ValueError("吸取的网格不在当前场景")
        depsgraph = context.evaluated_depsgraph_get()
        evaluated = source_object.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            if hasattr(mesh, "calc_loop_triangles"):
                mesh.calc_loop_triangles()
            triangles = mesh.loop_triangles
            if not mesh.vertices or not triangles:
                raise ValueError("场景网格没有可导出的三角面")
            coordinates = [tuple(vertex.co) for vertex in mesh.vertices]
            if any(not math.isfinite(value) for point in coordinates for value in point):
                raise ValueError("网格包含非有限坐标")
            for axis in range(3):
                values = [point[axis] for point in coordinates]
                if max(values) <= min(values):
                    raise ValueError("网格包围盒在某个坐标轴上没有跨度")
            with output.open("w", encoding="ascii", newline="\n") as stream:
                for point in coordinates:
                    stream.write("v {:.9g} {:.9g} {:.9g}\n".format(*point))
                for triangle in triangles:
                    stream.write("f {} {} {}\n".format(*(index + 1 for index in triangle.vertices)))
            transform = tuple(tuple(value for value in row) for row in source_object.matrix_world)
            return str(output), source_object.name, transform
        finally:
            evaluated.to_mesh_clear()
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise
