# CelloCut for Blender

CelloCut 把网格重建、四边面重拓扑、减面和局部抛光放在 Blender 的同一个侧栏里。可以从场景中的模型开始，也可以通过 WSL2 后端批量处理 OBJ。

## 按需求选择工具

| 想做什么 | 在 CelloCut 面板中使用 | 运行条件 |
| --- | --- | --- |
| 对场景网格或 OBJ 做 GPU 重建，再导回 Blender | 检查环境 → 启动桥接 → 处理 OBJ → 导入结果 | Windows、Ubuntu WSL2、支持 CUDA 的 NVIDIA GPU |
| 生成以四边面为主的新网格，调节目标面数、锐边阈值和自适应程度 | 智能重拓扑 · AutoRemesher → Regenerate | Windows x64、外部 AutoRemesher CLI |
| 批量降低三角面数，保护 UV 接缝、材质边界和锐边 | 属性感知 QEM | Windows x64、qem.dll |
| 平滑局部凹凸或边链，利用选区、遮罩和边界锁定控制范围 | 智能重网格 · ForgePolish | Blender 4.2 及以上 |

后三项可独立运行，无需启动 WSL2。重拓扑只输出几何，原物体可在大纲视图中恢复。QEM 和抛光会修改基础网格，请先保存工程。目标面数是近似值。

## 从源码安装

插件版本为 0.3.5，声明最低 Blender 3.6。建议在 Windows x64 的 Blender 4.2 或更高版本使用。以下命令在 Git 工作区根目录运行，需要 Python 3.10 或更高版本。

1. 执行 `python tools/package.py`，得到 `dist/blender_cellocut-0.3.5-no-qem.zip`。此包可使用除 QEM 外的功能。要启用减面，请改用下方的完整构建命令。
2. 在 Blender 偏好设置的插件页选择从磁盘安装，选取生成的 ZIP，启用 CelloCut WSL2 并重启。GitHub 源码压缩包缺少构建生成的后端文件。
3. 在 3D 视图按 N，打开 CelloCut。初次试用可以选中默认立方体，按下方说明配置重拓扑，将 Target Quads 设为 1000，点击 Regenerate，查看新物体与完成摘要。

### 外部重拓扑工具

从 [AutoRemesher Releases](https://github.com/huxingyi/autoremesher/releases) 获取带 CLI 的 Windows x64 版本，参考版本为 1.2.0。解压整个目录，保留 Qt 运行库及 platforms/qoffscreen.dll。把 Windows 用户环境变量 CELLOCUT_AUTOREMESHER 设为 autoremesher.exe 的绝对路径，重新启动 Blender。也可将完整运行目录放到插件的 auto_bin 下。环境变量优先。

### 构建含 QEM 的安装包

使用 Zig 0.13 在 PowerShell 中执行以下命令。安装包仍需单独配置 AutoRemesher。

~~~powershell
zig c++ -std=c++17 -O3 -shared blender_cellocut/qem.cpp -o blender_cellocut/qem.dll
python tools/package.py --qem blender_cellocut/qem.dll
~~~

详细步骤见[操作指南](GUIDE.md)和[WSL2 安装、磁盘空间与迁移](INSTALL.md)。首次准备 GPU 环境需要联网下载依赖。

## 源码与许可

- blender_cellocut 包含插件入口、界面、后台任务、WSL2 桥接和 QEM 原生源码。
- backend 包含生成 source.zip 的 CUDA 后端和所需头文件。
- tools 和 tests 分别提供打包脚本及 Blender 回归测试。参见[贡献指南](CONTRIBUTING.md)。
- 组合插件遵循 [GPL-3.0-or-later](LICENSE)。后端及各依赖保留原许可，详见[第三方声明](THIRD_PARTY.md)。
