> **Note**:This is an **unofficial third-party plugin** that wraps
> [CelloCut](https://github.com/rangeryx-66/CelloCut) (Apache-2.0) into
> Blender, adding one-click WSL2 setup, attribute-aware QEM decimation,
> retopology and polishing. It is not affiliated with or endorsed by the
> original CelloCut authors.

### Acknowledgements
Built on **CelloCut: Constructive Watertight Remeshing via Tetrahedral Cell Cuts**
(C Yang, Y Zeng, D Fang, et al.). Thanks to the original authors.
- Paper: https://arxiv.org/abs/2605.17853
- Upstream repo: https://github.com/rangeryx-66/CelloCut

🎯 核心痛点 · 为什么需要它

SDF 生成式模型的通病 —— 拓扑破碎:生成出来的网格普遍带着破洞、自交、非流形与薄壁歧义,看着完整,实际没法直接进管线。
传统工具的局限 —— 修不干净:MeshLab 等主流修复工具多为局部表面修补,修完仍会残留歧义结构,并在表面留下暗斑 / 伪影,治标不治本。
CelloCut 的优势与"甜蜜的烦恼":CelloCut 以体积划分构造性地输出干净规整、全局水密的网格,彻底绕开歧义与暗斑;但其默认结果三角面数偏大、拓扑细碎,仍需后处理才能投产。
本插件的答案 —— 一站式闭环:在 CelloCut 水密输出之上,集成智能减面 + 重拓扑 + 抛光工具套组,一条链路把"破碎 → 水密 → 轻量化 → 规整光滑"全部解决,直接产出可用的生产级资产。

✨ 一键环境

自动部署 WSL2 运行环境和全部依赖,无需手动配环境
完整报错日志文档,部署失败可快速定位与修复
<img width="1289" height="364" alt="屏幕截图 2026-12-19 173550" src="https://github.com/user-attachments/assets/217d04b1-4c95-4c29-8343-65d492633477" />


🩹 拓扑修复(CelloCut)

把水密重划分当作体积划分问题,而非局部表面修补:给每个四面体单元打 interior/exterior 标签,直接构造性地导出水密表面
处理孔洞、自相交、非流形、单层薄壁等歧义结构,输出全局一致的内外判定
论文对齐默认参数:512³ UDF 网格、epsilon=1/512、decimate_ratio=0.95、lambda_fill=20
<img width="4588" height="5403" alt="a7bbb8b0c3c805721c2ccbba91616203" src="https://github.com/user-attachments/assets/dfa3575f-fae0-487f-803b-ee2c100cb8c2" />

✂️ 减面 · 重拓扑 · 抛光

属性感知 QEM 减面:减面时保留 UV / 法线 / 颜色等属性边界
<img width="3398" height="4590" alt="b7d269f66c7bc22cad38ee66dd9c601b" src="https://github.com/user-attachments/assets/6ecf6f80-c653-43a9-9135-c7291d679f4f" />

智能重拓扑·AutoRemesher将减面后的三角形网格重拓扑为平整的四边形网格
<img width="1440" height="1920" alt="0f2b0959c2920295420ad0fd772437cb" src="https://github.com/user-attachments/assets/bcd8e79e-e61d-4c5a-a143-3ef8f60e67f2" />

可选体积保持/表面收缩模式
边链/框选区/默认整体表面抛光
<img width="3442" height="4590" alt="8bbe668ae0582816ddb7799679a9e5eb" src="https://github.com/user-attachments/assets/35f0583d-2077-4b39-8064-b4871c22bc30" />

提供单模型与批量推理的简洁 Python 入口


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
