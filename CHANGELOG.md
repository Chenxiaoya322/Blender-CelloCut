# 版本记录

## 未发布

- 以 0.3.5 为基线整理 Git 源码，保留原插件版本号。
- 从 backend 生成 source.zip，仅收录 Eigen 和 libigl 的库头文件、实现和许可，省去上游示例、基准与测试工程。
- 支持用 CELLOCUT_AUTOREMESHER 指向外部程序，保留 auto_bin 回退路径。新构建不附带该程序。
- QEM 可选打包，缺少 DLL 时给出安装提示并保留当前网格。

## 0.3.5

包含 WSL2 重建、QEM、ForgePolish 和 AutoRemesher。基线来自 blender_cellocut_0.3.5.zip，包内 59 个文件均与开发目录对应文件逐字节一致。
