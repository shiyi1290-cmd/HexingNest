# 合形排样 · HexingNest

Windows 本地二维排样工作台。导入零件图纸或图片，设置数量、板材尺寸和件距，在浏览器里排样、比较方案并导出图纸。工作台运行在本机，不需要云端账号。

**[下载 Windows x64 免安装版](https://github.com/shiyi1290-cmd/HexingNest/releases/download/v0.6.1/HexingNest-0.6.1-Windows-x64.zip)** · [版本与校验文件](https://github.com/shiyi1290-cmd/HexingNest/releases) · [使用说明](docs/工作台使用说明.txt)

![合形排样工作台：300 件示例的排样画布、零件清单与几何校验](docs/workbench.png)

## 开始使用

1. 下载 Release 中的 `HexingNest-0.6.1-Windows-x64.zip`，完整解压到可写目录。GitHub 的 **Source code** 是源码，不是免安装包。
2. 双击 `HexingNest.exe`。默认浏览器会打开 [本机工作台](http://127.0.0.1:8780/)，无需另装 Python。若端口已被占用，可运行 `HexingNest.exe --port 8781`。
3. 从“工程与样件”打开三个默认示例之一，或新建工程。导入图纸时可以统一设数量、逐行调整或粘贴 Excel 的一列数量。确认毫米尺寸、旋转角度、板边距和件距，再开始排样。
4. 查看已排数、未排数和几何校验。可移动或锁定零件，再次排样并对比方案。

关闭网页后服务仍在运行。右击系统托盘图标，选择“退出合形排样（停止服务）”。**升级前请退出程序并备份整个 `var` 目录**，其中包含本机工程、方案、导出记录和数据库。

## 功能和范围

- **零件清单**：筛选后仅批量修改当前可见的勾选项。按 `/` 搜名称、编号或尺寸（如 `80x40`），回车定位，同款零件可逐个查看。
- **画布**：双击或按 `Z` 聚焦，`F` 查看整板；`PageUp / PageDown` 切换实际用板，每张板分别记忆视口。按住 Ctrl 拖动可沿单轴移动，Esc 取消拖动。已锁定件须先解锁。
- **多板增密**：满足条件时尝试在最后两张板之间重排未锁定件，保留末板贯通余料；排布密度提高不代表用板数减少，此步骤会增加计算时间。

- **输入**：支持 SVG、DXF 的部分二维轮廓，PNG/JPG 按照片外框拼版。缺少物理尺寸时需要手动确认。也可直接创建矩形、L 形或带孔框。
- **求解**：支持多板、异形件、旋转、锁定、可选孔内套料和手动调整。按未排件数、用板数和排样紧密度比较方案。启发式搜索不保证全局最优。
- **校验**：对件数、旋转、越界、重叠和净距做几何复核。排样内部空隙与整板利用率分开统计，外部未用板材不计入排样内部空隙。
- **输出**：PDF、SVG、DXF、CSV、可重新打开的 `.nest` 工程及打包文件。示例用于演示和回归测试，实际加工前请复核尺寸及工艺要求。

## 从源码运行

开发环境：Windows x64、Python 3.13、Windows PowerShell 5.1 或 PowerShell 7。在仓库根目录执行：

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt -r requirements-web.txt
.\.venv\Scripts\python.exe -B run.py check
.\.venv\Scripts\python.exe -B run.py --open
~~~

默认只监听 `127.0.0.1:8780`。用 `--data` 指定独立数据目录，用 `--port` 更换端口。源码模式可按 Ctrl+C 停止服务。如需托盘启动器，运行 `powershell.exe -File tools/windows/build.ps1` 后双击根目录的 `HexingNest.exe`。

## 测试与打包

~~~powershell
$env:QT_QPA_PLATFORM = "offscreen"
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q tests
node --test tests/frontend/test_web_modules.mjs
.\.venv\Scripts\python.exe -B tools/build_web.py
.\.venv\Scripts\python.exe -B tools/check_web_portable.py release/HexingNest-0.6.1-Windows-x64.zip --large
~~~

`tools/build_web.py` 使用 PyInstaller 和 Windows .NET Framework 的 C# 编译器，生成含独立引擎的 ZIP 及 SHA-256 校验文件。验收脚本在临时目录解压并启动托盘程序，使用随机本机端口完成导入、求解、导出、回读与退出测试；`--large` 会额外重新求解 300 件示例。

## 项目结构

| 路径 | 内容 |
| --- | --- |
| `run.py`、`hexing_web/` | 本机服务、工程存储、API、WebSocket 和求解队列 |
| `web/` | 排样画布、方案对比、工程与样件、板材与导出 |
| `nesting/` | 图纸解析、几何模型、排样算法、校验和导出 |
| `tools/windows/`、`HexingNest.spec` | Windows 托盘启动器和免安装包配置 |
| `examples/` | 源码附带 9 个基础工程，免安装版只预置 3 个精选示例 |
| `main.py`、`合形排样.spec` | 保留的旧版 Qt 桌面入口及构建配置，非 v0.6.1 工作台入口 |

## 样件来源

部分演示工程基于 [minilogique/plate-z](https://github.com/minilogique/plate-z) 的 7 份 DXF。原始图纸、署名、校验记录、修改说明和 GPL-3.0 许可见 [references/plate-z](references/plate-z/)。对应的实图衍生样件及生成脚本见 [nesting/variants.py](nesting/variants.py)、[tools/real_jobs.py](tools/real_jobs.py) 和 [tools/mixed_pool_bench.py](tools/mixed_pool_bench.py)。这份样件许可不作为整个应用的授权声明。
