"""Validate and add one OBJ result to the current Blender scene."""

from __future__ import annotations

import math
from pathlib import Path

import bpy
from mathutils import Matrix


def read_obj(path: str):
    vertices, faces = [], []
    with Path(path).open("r", encoding="utf-8") as stream:
        for raw in stream:
            fields = raw.split("#", 1)[0].split()
            if not fields:
                continue
            if fields[0] == "v":
                if len(fields) < 4:
                    raise ValueError("结果 OBJ 顶点格式无效")
                point = tuple(float(value) for value in fields[1:4])
                if not all(math.isfinite(value) for value in point):
                    raise ValueError("结果 OBJ 包含非有限顶点")
                vertices.append(point)
            elif fields[0] == "f":
                face = []
                for field in fields[1:]:
                    index = int(field.split("/", 1)[0])
                    resolved = index - 1 if index > 0 else len(vertices) + index
                    if index == 0 or resolved < 0 or resolved >= len(vertices):
                        raise ValueError("结果 OBJ 面索引无效")
                    face.append(resolved)
                if len(face) < 3 or len(set(face)) != len(face):
                    raise ValueError("结果 OBJ 包含无效面")
                faces.append(face)
    if not vertices or not faces:
        raise ValueError("结果 OBJ 没有网格数据")
    return vertices, faces


def import_result(scene, path: str, transform, name: str):
    vertices, faces = read_obj(path)
    existing = {obj.as_pointer() for obj in scene.objects}
    mesh = bpy.data.meshes.new(name)
    obj = None
    try:
        mesh.from_pydata(vertices, [], faces)
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        if transform is not None:
            obj.matrix_world = Matrix(transform)
        scene.collection.objects.link(obj)
        if not existing.issubset({item.as_pointer() for item in scene.objects}):
            raise RuntimeError("导入后原场景对象发生变化")
        return obj
    except Exception:
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        raise
