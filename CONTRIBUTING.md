# 参与开发

使用 Git 克隆项目并在根目录工作。修改插件时编辑 blender_cellocut，修改 GPU 代码时编辑 backend。打包脚本使用 Git 跟踪清单和磁盘上的当前内容，新文件需先 git add。禁止把私有模型、凭据或本地环境路径放入测试数据。

## 验证

在 PowerShell 中将 blender 替换为本机可执行文件路径。测试使用出厂场景，请在独立进程中执行。

~~~powershell
python -m compileall -q blender_cellocut tools tests
python tools/package.py
blender -b --factory-startup --python-exit-code 1 -P tests/smoke.py
blender -b --factory-startup --python-exit-code 1 -P tests/auto_remesh.py
~~~

smoke.py 检查注册、注销和 QEM。未提供 DLL 时验证取消操作并保留网格。auto_remesh.py 需要配置外部 CLI，覆盖取消、结果导入、源物体删除及无选中物体。测试安装包时先解压，然后在 Blender 命令末尾加上 -- 和包含 blender_cellocut 的解压目录。

涉及 CUDA 或安装逻辑的变更请在 Ubuntu WSL2 中验证环境准备、桥接、最小 OBJ 处理和导入。记录驱动、GPU、Blender 版本和实际结果。

## 提交

每次提交聚焦一个改动。提交前检查 git diff --cached，排除安装包、DLL、运行库、缓存与测试输出。更新第三方代码时一并记录来源、许可和本地修改。问题报告请附最小复现步骤、版本和已脱敏的日志。
