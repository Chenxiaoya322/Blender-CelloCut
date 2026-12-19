# 第三方代码与外部工具

组合 Blender 插件沿用 [ForgePolish 集成声明](blender_cellocut/forgepolish/NOTICE.md) 中的 GPL-3.0-or-later。独立组件保留原版权与许可。

| 组件 | 来源和范围 | 许可 |
| --- | --- | --- |
| CelloCut 后端 | 从 0.3.5 安装包的 source.zip 提取，打包时恢复原目录层级 | [Apache-2.0](backend/LICENSE) |
| cumesh2sdf | 后端 CUDA 扩展 | [Apache-2.0](backend/cumesh2sdf/LICENSE) |
| Eigen | 后端随附的 Eigen 和 unsupported/Eigen 头文件 | [以 MPL-2.0 为主，部分文件另有许可](backend/third_party/eigen/COPYING.README)，保留 COPYING.* |
| libigl | 后端随附的 include 目录 | [MPL-2.0](backend/third_party/libigl/LICENSE.MPL2) 及 [GPL](backend/third_party/libigl/LICENSE.GPL)，以各文件声明为准 |
| FST ForgePolish | YLIANG 的 [1.1.0 源码](https://github.com/YLIANG021/FST_ForgePolish/tree/e73da1e70d6126d6dceb39ace7a9c18d8f4cd4fd)，调整了注册、操作符、侧栏及报告 | [GPL-3.0-or-later](blender_cellocut/forgepolish/LICENSE) |

## AutoRemesher

Copyright (c) 2026 Dust3D Project。参考 [1068b15](https://github.com/huxingyi/autoremesher/tree/1068b15b6297fe530ff4f86a403e1b1365be322e) 及其 [MIT 许可](https://github.com/huxingyi/autoremesher/blob/1068b15b6297fe530ff4f86a403e1b1365be322e/LICENSE)。

auto_worker.py 通过独立命令行进程交换临时 OBJ 文件。仓库和打包脚本不分发 AutoRemesher、Qt、TBB 或微软运行库。若自行重新分发这些二进制文件，请单独核对相应版本的许可、声明和源码提供要求。

安装包内后端许可位于 source.zip，ForgePolish 的许可和修改说明位于 forgepolish 目录。
