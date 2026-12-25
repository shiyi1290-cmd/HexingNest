# 合形排样 · HexingNest 设计文档（0.6.1）

> 本文档对应 0.6.1 公开发行版。使用与构建见 [README](../README.md)，版本改动见 [TASKS.md](./TASKS.md)。

## 1. 产品目标与双端定位

合形排样（HexingNest）是一套完全离线运行的 Windows 二维排样优化软件，覆盖工业异形件/带孔件套排与照片/印前拼版两大场景。

| 端 | 版本 | 当前定位 | 说明 |
| --- | --- | --- | --- |
| **Web 本地工作台** | `0.6.1` | **唯一演进主线** | FastAPI 回环单节点 + 零构建原生前端 + Windows 系统托盘宿主 `HexingNest.exe`。所有新功能与 UI 迭代仅在此端推进。 |
| **Qt 桌面端** | `0.2.0` | **已冻结归档** | 不再新增功能或同步扩展 Qt UI。仅保留历史源码、`dist/合形排样-0.2.0/` 与回归测试作兼容存档；**切勿破坏 `main.py --compute` 算图子进程入口**。 |

> `main.py` 同时承担隔离求解子进程入口（`main.py --compute <job_dir>`），Web 工作台仍通过该入口调度 `nesting/` 计算内核。

## 2. 技术选型与直白取舍

| 层 | 选型 | 为什么选它（取舍说明） |
| --- | --- | --- |
| 本地后端 | Python 3.13 + FastAPI + Uvicorn | 单机回环监听 `127.0.0.1:8780`，与 Python 几何/求解库同栈，零部署中间件，启动快。 |
| 持久化 | SQLite (WAL) + 磁盘 `.nest` / `.json` | 免数据库服务，单文件一键备份（`/api/v1/ops/backup`）；工程文档保留 ZIP 归档，可离线迁移。 |
| 几何校验 | Shapely / GEOS | 工业级多边形有效性、布尔距离与包含判断，独立于求解器做最终裁决。 |
| 局部压紧 | HiGHS (`highspy`) | 开源高性能 LP 求解器，用于排样后局部压紧优化，无需商业授权。 |
| 图纸交换 | `ezdxf` + ReportLab + Pillow | DXF（R2010 折线轮廓与内孔）、1:1 毫米 PDF/SVG、位图 DPI/裁切适配。 |
| 前端 UI | 零构建原生 ES Modules + HTML5 Canvas | 不依赖 webpack/vite/node_modules，由 FastAPI `StaticFiles` 直出，调试成本低、长期不易腐烂。 |
| 桌面宿主 | C# WinForms (`HexingNest.exe`) | 轻量系统托盘托管 Python 后端生命周期（stdin EOF 优雅退出），无额外 Electron 体积开销。 |

## 3. 系统分层架构

```text
浏览器 (http://127.0.0.1:8780/)
  ├── web/studio.js + web/studio/*      排样画布工作台（协调器 + 9 个子模块）
  ├── web/canvas.js + web/canvas/*      Y-up 2D CAD 画布（类 + 4 个子模块）
  ├── web/compare.js + web/compare/*    方案对比实验室（协调器 + 3 个子模块）
  ├── web/sheets.js + web/sheets/*      板材库/导出台账/引擎队列（协调器 + 4 个子模块）
  └── web/library.js                    工程与样件工作区
          │  HTTP /api/v1 + WebSocket /api/v1/ws (同源保护)
          ▼
hexing_web/ (FastAPI 单节点后端)
  ├── app.py                            80 行组合根、lifespan、中间件、异常处理
  ├── runtime.py                        Node 生命周期、same_origin、get_node
  ├── schemas.py                        Pydantic 请求模型（extra="forbid"）
  ├── services.py                       无 HTTP 耦合业务与文件导入/导出服务
  ├── routes/{system,projects,nesting,exports}.py
  ├── store.py                          SQLite WAL 事务边界、CRUD、文档缓存与审计
  ├── documents.py                      磁盘 .nest / 快照读写与回滚清理（无 SQLite 依赖）
  ├── store_views.py                    纯字典/行格式化与摘要构建（无 SQLite/IO 依赖）
  ├── runner.py                         单消费者异步队列与 SQLite 任务状态机
  ├── compute_worker.py                 --compute 子进程适配器与输出校验（无 SQLite 依赖）
  ├── snap.py                           纯几何空位自动对齐（局部滑入 + 2D FFT，无 SQLite/HTTP）
  └── geometry_api.py                   参数化造件、缩略 SVG、复用几何布局统计与微调
          │
          ▼
nesting/ (核心几何与排样内核，暂保持稳定不主动硬拆)
  ├── model.py / storage.py             毫米坐标数据结构与 .nest v2 读写
  ├── validation.py                     唯一几何与业务合规裁决器（不信任算法自评）
  ├── solver.py / patterns.py / dense.py / bitmap_board.py / compaction.py / lp_compaction.py
  │   hole_packer.py / exchange_opt.py / tail_opt.py / pocket_opt.py / remnant.py / rebalance.py
  ├── drawings.py / output.py           SVG/DXF/位图解析与导出前复核
  └── worker.py                         独立求解子进程入口
```

## 4. 模块清单与职责

### 4.1 入口与宿主
- `启动工作台.cmd` / `HexingNest.exe`（源码 `tools/windows/HexingNest.cs`）：托盘启动与停止本机服务，可选登录自启。
- `run.py`：单节点命令行启动器与 `run.py check` 自检入口。
- `main.py`：`--compute` 隔离计算入口（Web 工作台依赖）及冻结版 Qt 桌面端入口。子进程只接收几何和既定角度；对仅有图片名的旧协议，`nesting/worker.py` 仅读取几何副本，不把图片名当作已传输的素材。输出由调用方用原工程复核。

### 4.2 Web 后端 `hexing_web/`（两轮解耦 + 自动贴合提速，18 个模块无循环依赖）
| 模块 | 行数 | 职责 |
| --- | ---: | --- |
| `hexing_web/app.py` | 80 | 组合根、lifespan、`origin_guard`、`TrustedHostMiddleware`、异常映射与静态挂载 |
| `hexing_web/schemas.py` | 115 | 所有 Pydantic 请求模型与字段约束（`Move.lock_after=None`、`snap`、`snap_radius`） |
| `hexing_web/runtime.py` | 91 | `Node` 状态容器、`canvas_cache`、`same_origin` 同源校验、`updated(plan_id, preserve_cache)` |
| `hexing_web/services.py` | 144 | `validate_stock`、`sha256_file`、`create_export`、`import_drawings`、`resolve_project_fields`、`save_project_edit` |
| `hexing_web/routes/__init__.py` | 11 | 聚合注册 `/api/v1` 子路由 |
| `hexing_web/routes/system.py` | 90 | `/health/live`、`/health`、`/auth/me`、`/ws`、`/audit`、`/ops/backup` |
| `hexing_web/routes/projects.py` | 232 | 工程 CRUD、`.nest` 导入、演示种子、零件增删改/批量/导入（含 `math.isfinite` 校验）、图片素材 |
| `hexing_web/routes/nesting.py` | 142 | `/canvas`、位姿变换（单次校验 + 吸附结果透出 + 纯净缓存）、锁定（原子同步方案快照）、求解任务（202）、取消、方案历史与激活（广播精确 `plan_id`） |
| `hexing_web/routes/exports.py` | 82 | 导出生成与下载（带 SHA-256）、板材与材质预设 CRUD |
| `hexing_web/store.py` | 397 | SQLite WAL 连接、事务边界、`manual_version` 旧库兼容迁移、纯改单价重算当前非过期方案费用、文档内存缓存（最多 8 个）、CRUD 查询与审计 |
| `hexing_web/documents.py` | 115 | `.nest` 与方案快照磁盘读写、锁快照原子更新（`update_plan_snapshot_locks`）、历史素材引用扫描、回滚恢复与提交后清理（无 SQLite） |
| `hexing_web/store_views.py` | 89 | `STOCK_FIELDS`、`has_images`、当前单价重算（`reprice`）、工程摘要/详情/方案/任务/导出纯行格式化（无 SQLite/IO） |
| `hexing_web/runner.py` | 186 | 单消费者队列调度、在途任务素材追踪（`project_assets`）、`manual_version` 防旧求解覆盖人工操作、取消、SQLite 任务状态机与 WS 通知 |
| `hexing_web/compute_worker.py` | 131 | `--compute` 参数准备（剥离 `asset`）、连续自由角度步长切换、物理锁定禁绕过求解校验、进程树清理、进度解析与独立 GEOS 输出校验 |
| `hexing_web/snap.py` | 205 | 空位自动贴合候选搜索（局部精细滑入 + 2D FFT 搜空位 + 二分拉回，无 SQLite/HTTP） |
| `hexing_web/geometry_api.py` | 288 | 参数化零件、有界缩略图、复用几何布局统计、`canvas` 返回 `stock.unit_price_m2` 与物理锁定严格拦截位姿变更 |
| `hexing_web/settings.py` | 32 | 默认端口、数据目录 `var/` 与内置板材预设 |

### 4.3 Web 前端 `web/`（两轮解耦后，零构建原生 ES Modules）
| 模块 | 行数 | 职责 |
| --- | ---: | --- |
| `web/index.html` / `web/app.js` | 34 / 498 | 应用壳、哈希路由、工程切换器、WebSocket 与健康状态轮询 |
| `web/ui.js` / `web/icons.js` | 490 / 72 | 通用请求封装、格式化、弹窗/提示、纯 SVG 图标模板 |
| `web/studio.js` | 985 | 排样画布协调器（`targetProjectId`/`loadingProject` 隔离、按工程隔离 `editScope` 串行队列、`applyCanvasState` 统一替换/清确认/保切板/清选中、物理锁定拦截、`job_done`/`project_updated` 去重） |
| `web/studio/{template,bom,inspector,panels,modals}.js` | 292/185/146/232/195 | 工作台模板、清单渲染、选中件检视和同款跳转、板号与状态、造件与批量编辑弹窗 |
| `web/studio/{dock,parts,import,quantities}.js` | 139/74/105/111 | 工程内清单状态、无 DOM 的搜索与数量校验、文件队列、导入和批改共用的数量列 |
| `web/canvas.js` | 1338 | `NestCanvas` 主画布类（离屏快照拖拽、点阵缓存、小孔 LOD、乐观落点、`pointercancel` 丢弃、`cancelDrag()`、带 `token` 待确认落点与不可变外部 `_dragContext`） |
| `web/canvas/{geometry,photo,mini,overlays}.js` | 212/107/96/149 | 无 DOM 几何、`getSheetNumbers`/`pickActiveSheet`、`evaluateDragHint`、LRU/按 owner 去重图片缓存、rAF 合并缩略图、测距与毫米标尺 |
| `web/compare.js` | 263 | 方案对比实验室协调器（双画布同步、非连续板号、双标识信任画布缓存、按工程过滤 WS 刷新保相机） |
| `web/compare/{metrics,render,modals}.js` | 129/335/111 | 纯 R07 严检（6 约束/身份/未排类型/同源计价/单价一致）与面积差换算（`/100`）、真实板号渲染、弹窗（默认不勾选部分导出、位图禁 DXF、`nest` 固定 `partial:false`、生命周期防护） |
| `web/sheets.js` | 212 | 板材库/导出台账/引擎队列协调器 |
| `web/sheets/{template,presets,exports,engine}.js` | 142/136/48/80 | 壳模板与页签集合、预设表与弹窗、导出台账、引擎健康/队列/审计渲染 |
| `web/library.js` | 504 | 工程与样件工作区 |

### 4.4 图纸数量、清单与画布联动

- `POST /projects/{pid}/parts/import`（相对 `/api/v1`）：表单可按 `files` 顺序重复提交 `quantities`。省略时沿用原导入数量；提供时一文件一项，1 至 100000 的十进制整数。一张图拆成多种零件时，每种都使用这一项，不能把文件数当作件数。任一文件或数量有误时整批不写入。成功返回 `project`、`added`（种数）、`added_qty`（件数）、`added_uids`、`warnings`。
- `PATCH /projects/{pid}/parts/batch`：统一数量沿用 `qty`，不同数量使用 `quantities: {uid: 数量}`，二者互斥。数量映射的键必须与 `uids` 集合相同，所有数量一次校验、一次保存。清单修改走按工程隔离的串行队列，不让旧请求修改新工程的选中状态。修改数量仍按几何变更处理，须重新排样。
- 导入与批量编辑都可先统一赋值再逐行改，或从当前行粘贴一列数量。整列先校验再应用；空行、非整数、多列、越界时保持原值。筛选时仅批改**当前可见且勾选**的种类；隐藏项保留勾选，点击「已选」可一起查看。勾选不重建整张清单。
- `/` 聚焦搜索，支持名称、编号、正反尺寸（如 `80x40`）；回车聚焦首条结果。点击零件优先定位本板副本，检视器用箭头按实际板号、副本号切换；定位只改视口，锁定件仍可查看。双击或 `Z` 聚焦，`F` 适应整板。`PageUp / PageDown` 跳过空板，各板独立记忆视口，切换工程时清空。
- 拖动仍按 Y-up 毫米坐标提交。`Ctrl` 按位移较大方向限制为单轴并关闭吸附，`Shift` 精调，`Alt` 临时关闭吸附。`Esc`、窗口失焦或离开当前板时取消未提交的拖动，松手不再发起写请求。确认落点仍经原锁定检查及服务端几何校验。

## 5. 核心工程铁律与数据口径

1. **统一坐标系**：工程与后端数据一律采用**板材左下角为原点、X 向右、Y 向上、单位 mm**；仅 Canvas 渲染层和 SVG 视图变换处翻转 Y 轴。
2. **网格与离散精度**：几何校验按 `0.01 mm` 网格统一坐标；DXF 圆/圆弧按弦高误差 `≤ 0.04 mm` 离散为折线，导出 PDF/SVG/DXF 为折线轮廓。不自动补偿刀缝，不生成 G-code。
3. **独立几何裁决**：所有求解结果与手动微调均须经过 `nesting/validation.py` 独立复核（轮廓有效性、越界、禁区、重叠、净距、数量与允许角度），不信任算法内部打分。
4. **修订号与导出闸门**：板材约束或零件变更会递增 `project.revision`。旧方案仅作参考并标记 `stale`，禁止作为当前结果正式导出；部分排完导出确认状态按 `projectId + planId` 绑定，换工程或新方案必须重新确认。
5. **R01–R07 合规口径**：
   - R01 尺寸可信（位图缺少 DPI 须确认物理宽高，表单浮点须有限且大于 0）；
   - R02 轮廓可靠（错误定位到具体零件）；
   - R03 约束生效（边距、件距、角度、孔内套料开关、**严格物理锁定**：已锁定件禁止拖拽/坐标/旋转/换板及 `solve(use_locks=False)`，须先通过 `/locks` 解锁，锁集合原子持久化至方案快照）；
   - R04 数量守恒（已排 + 未排 = 请求数）；
   - R05 工程可复用（`.nest` v2 打包原素材与可选业务属性 `metadata` 并兼容读取 v1/旧档；对外导出与复制仅保留当前零件引用素材，本地历史快照与在途求解任务所需素材独立保留）；
   - R06 导出可核验（SHA-256 摘要、`bundle` 含 `manifest.json`）；
   - R07 方案可比较（仅在同工程、双端身份与未排件数量类型一致、同修订、6 项板材约束完全一致、双侧明确零未排且同源计价/同单价 `stock.unit_price_m2` 有限数时报告节省金额）。
6. **运行数据隔离**：所有可变运行状态（SQLite 数据库、工程/方案文件、导出归档、日志、锁文件）统一落在 `var/` 目录，与源码严格隔离，不纳入 Git。

## 6. 排样候选与性能口径

- Web 仍通过 `main.py --compute` 调用 `nesting.solver.solve`。保留原有构造及密排结果，不改变 `score` 的顺序（未排件数、实际用板数、各板包围盒内总空隙），也不改变导出和计价口径。
- 矩形混单在有未排或跨板时补试最短余边优先；仅在前两项目标严格改善、未排净面积不增加、独立校验通过时采纳。连续同族副本可以跳过已试过且未变化的前面几张板；换族后重新从第一张已开板找空位。
- [patterns.py](../nesting/patterns.py) 只按整数网格计算可用方向的行带或列带，节距计件距，最外侧不多扣一次件距。单规格可转矩形可横竖混排；重复正交凹件可从真实接触姿态构造相扣单元。单族可重复铺设，小于 18 件的混合订单还可把相扣组合临时当作矩形排入，奇数余件独立排。仅尝试无孔、全正交、每种轮廓最多 16 点的订单，候选配对每姿态最多 8 条分片；这些限制只作用于附加候选。
- 单元须展开为原始零件再评分，逐一核对锁定件的 UID、副本号、板号、坐标和角度。只接受严格更优且通过原始项目 GEOS 复核的方案，平局、无效或不满足锁位时沿用原方案。
- **整板利用率** `usage` = 已排净面积 ÷（实际使用张数 × 单板面积）。**排布密度** `density` = 已排净面积 ÷ 各使用板包围盒面积之和。整板利用率不随同板同件的平移压紧而提升，包围盒以外的板材不计入空隙。比较时必须同步检查已排数量、实际用板数和原约束，不能靠遗漏零件或放开旋转换取提升。

### 6.1 多板整单：保留末板直切余料

- 默认密排在全部零件排完后调用 [remnant.py](../nesting/remnant.py)。只在订单至少 40 件、实际使用多张板、末板至少 12 件时追加搜索。末板指**实际占用的最大板号**，不是板数上限。原计划为保底，**本阶段**前面板的零件和各板归属不变。
- 复用密排进程池：一支仅做平移，两支各取末板最靠右的至多 14 / 24 个可动件，固定其余位置试排。随后由 [lp_compaction.py](../nesting/lp_compaction.py) 的 `press_right_edge` 在不扩大当前候选纵向范围的条件下压低右边界，并对总移动距离加惩罚。每次位移回到 0.01 mm 网格，发生冲突时只对冲突对追加约束。无 HiGHS 时仍可尝试局部重排。
- 指标以实际旋转轮廓为准。板宽 W、高 H、边距 m、件距 g，末板所有外轮廓最右坐标为 X，右侧贯通条带的**可用净宽**为 `max(0, W − m − g − X)`，净高为 `H − 2m`。上下左右四边的贯通余料按对应跨距分别计面积，只取最大的一块；不相加、不算孔洞或内部碎片。这是留足边距和件距的可排区域，不等于切割后的实物尺寸，不额外推算刀缝。
- 只接受右侧净宽和四边最大贯通面积都严格增加、原有评分不变差的候选。逐件核对末板实例和锁定位姿，整单交由 `nesting.validation.validate` 复核，失败保留旧解。结果不改计价与整板利用率，不作全局最大空矩形承诺。

### 6.2 保留余料的跨板增密

- 上一步完成后，[dense.py](../nesting/dense.py) 对默认密排、80–600 件、只允许直角倍数、已启用 HiGHS 的完整多板订单追加 [rebalance.py](../nesting/rebalance.py)。仅处理**实际占用的最后两张板**，不假设板号连续。更早板原样保留；两个目标板之间仅未锁定实例可以换板。
- 同一进程池按固定顺序收集八个候选。一支保留末板排布，把前板靠边的小件试填到末板已有包围盒内。其余先按旧末板最右轮廓（或再收窄 15 mm）限制可搜索宽度，倒序先排末板，再让较宽的前板接收余件。部分候选临时保留前板的 4 或 8 个大件，仅用于初排；真实锁在所有阶段均保持不动。剩余至多 6 件时尝试两轮有界换位补入，排不全就放弃。
- [lp_compaction.py](../nesting/lp_compaction.py) 的 `press_box` 用高×宽度变化量 + 宽×高度变化量估计面积变化，限制各边不得向外扩张，对平移距离加惩罚，只保留网格化后实际包围盒面积减小的步。右侧直切余料的 `press_right_edge` 仍用原单边目标。
- 候选必须使用原板号集合、保留全部 `(uid, copy)` 和锁定位姿。相对阶段入口，**末板右侧贯通净宽与四边最大整块净面积分别不减**，且整单包围盒总面积严格减少（同件同板数即 `score` 严格改善）。依评分排序后再按原工程独立 GEOS 校验，没有合格解就返回原计划；不通过缩小实际板宽、删件或放宽角度/间距来提高指标。此阶段以增加计算时间换取更高排布密度，整板计价及利用率口径不变。
