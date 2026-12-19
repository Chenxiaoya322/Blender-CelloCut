# CelloCut WSL2 安装与存储

在 Windows Blender 中安装插件 ZIP 并启用。升级后完整重启 Blender。在 3D 视图侧栏点击「检查并准备 CelloCut 环境」。通过后点击「启动桥接」。

需要名为 Ubuntu 的 x86_64 WSL2 发行版、系统 python3 和支持 WSL CUDA 的 Windows NVIDIA 驱动。首次安装需要联网。插件使用 Python 3.10、PyTorch 2.6.0+cu124 和 CUDA Toolkit 12.4。

插件查找最近成功的环境、受管环境和旧版 releases，优先使用有成功记录的候选。按阶段检查依赖、编译扩展、GPU 和最小 OBJ。已通过的阶段跳过下载和编译。修复 diso 时使用已验证的 PyTorch 构建。首次安装及修复之前检查 Windows 宿主盘和 Linux 余量。Python、PyTorch、Toolkit 和其他修复阶段分别要求至少 25、18、12、8 GiB 可用空间。这些值是安全预估，不能保证安装期间始终有足够空间。空间不足时仍可校验完整环境。

## 高级设置

- 「重置环境设置」清空当前场景的路径和状态，保留文件。
- 「删除全部 CelloCut 受管环境」经确认后清除当前 Ubuntu 用户 ~/.local/share/cellocut 下所有版本的受管环境、源码、编译结果、专用 mamba 缓存和检查记录。先关闭旧版桥接。此操作影响所有共用这些文件的项目。保留 Ubuntu、共享 pip 缓存及外部环境。清理后重新检查会重新下载。
- 「选择目录并复制 Ubuntu 迁移命令」选择另一块本地 NTFS 盘的父目录，目标为尚不存在的 WSL-Ubuntu 子目录。插件仅复制命令。请先备份重要文件、停止桥接、保存 Ubuntu 内的工作，确认 wsl --help 支持 --manage 和 --move 后，在 PowerShell 检查并执行。此操作迁移整个 Ubuntu。迁移后重新检查，确认宿主盘已更新。

## 删除后 Windows 空间没有回升

Linux 删除文件后，动态虚拟磁盘可能仍占用原来的空间。备份重要数据后，在 PowerShell 中查询 Ubuntu 的实际位置。

    Get-ItemProperty HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss\* | Where-Object DistributionName -eq Ubuntu | Select-Object BasePath,VhdFileName

停止桥接并保存所有 WSL 工作。执行 wsl -d Ubuntu -u root -- fstrim -v /，再执行 wsl --shutdown（会停止所有发行版）。在管理员 PowerShell 中运行 diskpart，逐行执行下列命令，将引号中的路径换成查询得到的完整 VHDX 路径。确认选中 Ubuntu 的动态磁盘且已脱机才执行 compact。不要直接删除 VHDX。

    select vdisk file="完整的 Ubuntu 虚拟磁盘路径"
    detail vdisk
    compact vdisk
    exit

参考 [WSL 磁盘空间](https://learn.microsoft.com/windows/wsl/disk-space) 和 [DiskPart compact vdisk](https://learn.microsoft.com/windows-server/administration/windows-commands/compact-vdisk)。

开发打包时在项目根目录运行 python package_addon.py。
