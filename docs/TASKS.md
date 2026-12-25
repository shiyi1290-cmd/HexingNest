# 合形排样 · HexingNest 任务清单（活文档）

> 合形排样 0.6.1 · 2026-12-25。架构详情见 [DESIGN.md](./DESIGN.md)。

## 一、已完成（Done）

- [x] **M1–M5 桌面核心能力（`0.2.0`，现已冻结存档）**
  - 独立几何模型与 GEOS 校验器（`nesting/model.py`、`nesting/validation.py`）
  - 矩形快排、凹件接触、多分辨率位图搜索、内孔套料、LP 局部压紧、尾板与交换优化
  - DXF/SVG/位图导入与 PDF/SVG/DXF/CSV/`.nest` v2 导出
- [x] **Web 本地工作台（`0.6.0`，唯一演进主线）**
  - FastAPI 回环单节点、WebSocket 实时求解进度、SQLite WAL 台账、板材预设库与备份下载
  - 排样画布、方案对比实验室、工程与样件工作区、板材与导出台账
  - C# WinForms 托盘宿主 `HexingNest.exe` 与 `启动工作台.cmd`
- [x] **工程护栏建立（2026-12-24）**
  - 初始化 Git 基线（`1edff80`），完善 `.gitignore` 忽略 `var/`、`qa/`、`*.log`、`*.bak`
  - 建立三份活文档：`docs/DESIGN.md`、`docs/TASKS.md`、`AGENTS.md`，同步更新 `README.md` 与 `开发文档.md` 归档提示
- [x] **第一批前后端解耦重构（2026-12-24）**
  - **后端（GPT）**：`hexing_web/app.py`（741 → 80 行），拆出 `schemas.py`、`runtime.py`、`services.py`、`routes/*`；新增 [test_web_services.py](../tests/test_web_services.py)（33 项单测）
  - **前端（Gemini）**：`web/studio.js`（1,647 → 744 行，含后续互审加固）、`web/canvas.js`（1,314 → 1,003 行），拆出 `web/studio/*` 与 `web/canvas/*`；新增 [test_web_modules.mjs](../tests/frontend/test_web_modules.mjs)
- [x] **第二批 P1 解耦重构 + 双向交叉代码审查修复（2026-12-24）**
  - **后端（GPT 解耦 + Gemini 审查加固）**：
    - `hexing_web/store.py`（438 → 333 行），拆出 [documents.py](../hexing_web/documents.py)（90 行）与 [store_views.py](../hexing_web/store_views.py)（80 行）；修复 `copy_from` 直接覆盖可能破坏硬链接 `.bak` 回滚的问题；`select_plan()` 非过期分支跳过冗余工程反序列化
    - `hexing_web/runner.py`（250 → 169 行），拆出 [compute_worker.py](../hexing_web/compute_worker.py)（124 行）；损坏或缺少 `"plan"` 的 `output.json` 统一报友好 `ValueError`
    - `hexing_web/routes/projects.py` 图纸导入表单 `width_mm`/`height_mm` 补加 `math.isfinite` 校验
    - 新增 [test_web_store_runner.py](../tests/test_web_store_runner.py)（覆盖事务回滚、行视图、子进程协议与损坏输出拦截）
  - **前端（Gemini 解耦 + GPT 独立审查修复）**：
    - `web/compare.js`（656 → 259 行），拆出 `web/compare/{metrics,render,modals}.js`
    - `web/sheets.js`（586 → 212 行），拆出 `web/sheets/{template,presets,exports,engine}.js`
    - 修复全部审查项：**H1** 图片回调按 owner 去重 + `MAX_PHOTO_CACHE=64` LRU + 缩略图 rAF 合并；**H2** 部分导出确认绑定 `projectId+planId`；**M1** 统一切板清选中；**M2** 比价页异步序号防竞态；**M3** R07 严检缺失字段/跨工程/`NaN` 成本；**M4** 废料面积差值 `mm²→cm²` 由 `/1000` 修正为 `/100`；**M5** 求解按钮 `busy()` 后重同步双入口禁用状态；**M6** 拖拽/微调/锁定写回校验工程与请求序号；**L1** 数量步进上限 `100000`；**L2** 板材表单脏标记防 WS 覆盖；**L3** 比价页按工程过滤 WS 且刷新保相机
    - 测试补强（**S1–S3**）：[test_web_modules.mjs](../tests/frontend/test_web_modules.mjs) 增加 R07/余料/图片缓存 LRU/ES 导出符号测试；[test_web_api.py](../tests/test_web_api.py) 增加全部 24 个拆分 JS 模块 MIME 类型断言与 `width_mm=nan` 422 断言
- [x] **拖拽体验与空位自动贴合专项优化（2026-12-24）**
  - **前端（Gemini）**：`web/canvas.js` 引入离屏静态快照拖拽（每帧仅重绘被拖零件，60–120 FPS）、背景点阵图案缓存与远视角小孔略画；松手后乐观保留落点不闪回；取消拖拽/旋转/微调的自动锁定（改由快捷键 `L` 控制，已锁定件禁止误拖）；拖动靠近邻居或板边时显示对齐参考线与状态提示（按住 `Alt` 临时禁用吸附）；`web/studio.js` 跳过相同 `plan_id` 的多余 WebSocket 整页重载
  - **后端（GPT）**：新增纯几何 [snap.py](../hexing_web/snap.py)（局部精细滑入 + 2D FFT 空位搜索 + 二分拉回，仍须通过 `nesting/validation.py` 独立复核；300 件实测 12/12 吸附成功）；`Move.lock_after` 默认改为 `None`（保持原锁状态）；复用校验与几何构建并增加 `Store` 文档缓存，300 件单次 `POST /transform` 中位耗时从 **2.56s 降至 0.81s（提速 3.15 倍）**；补充 [test_web_snap_and_perf.py](../tests/test_web_snap_and_perf.py)（20 项单测），并避免 `snapped`/`snapped_shift_mm` 瞬态字段混入 `GET /canvas` 缓存
- [x] **已拍板决策：双端策略（2026-12-24）**
  - 用户确认以后只维护和使用 **Web 本地工作台（0.6.0）**；**Qt 桌面端（0.2.0）正式冻结归档**（仅保留 `main.py --compute` 算图子进程入口与兼容代码）。
- [x] **全项目极端压测与安全边界加固（2026-12-24）**
  - **核心校验与 `.nest` 归档**：[validation.py](../nesting/validation.py) 新增 `MAX_DIM_MM = 100_000.0`、`MAX_COUNT = 100_000` 与 `valid_asset_name()`，拦截超大尺寸/数量/坐标与路径穿越素材名；[storage.py](../nesting/storage.py) 在读取 `assets/` 前（含 `verify=False`）校验扁平素材名防 Zip Slip
  - **图纸导入防 500**：[drawings.py](../nesting/drawings.py) 对 SVG `viewBox`、变换参数/矩阵、`rect`/`path`/多边形、DXF 坐标/半径/角度/凸度及位图尺寸补齐有限性与范围检查（原始坐标上限 `1e12`、归一化后 `100_000 mm`），并限制 SVG 最大嵌套深度 `128` 防 `RecursionError`
  - **Web API 与 WebSocket 加固**：[schemas.py](../hexing_web/schemas.py) 补齐尺寸/偏移/单价/厚度/文本长度上限；[geometry_api.py](../hexing_web/geometry_api.py) 与 [projects.py](../hexing_web/routes/projects.py) 对齐 `MAX_DIM_MM` 校验；[system.py](../hexing_web/routes/system.py) 改用 `ws.receive()` 安全忽略二进制帧
  - **前端画布防御与视口裁剪**：[geometry.js](../web/canvas/geometry.js) 加固 `pointInRing` / `niceStep` 对非有限值与 `null` 的防御，新增 `visibleGridBounds` 与 `visibleHatchRange`；[canvas.js](../web/canvas.js) 按当前可视区裁剪网格线与余料 45° 斜线（保持原相位），避免超大尺寸或高倍放大卡顿
  - **回归测试补强**：在 `test_validation.py`、`test_drawings.py`、`test_web_services.py`、`test_web_api.py` 与 `tests/frontend/test_web_modules.mjs` 补充上述全部边界用例
- [x] **精简默认示例工程（2026-12-24）**
  - [documents.py](../hexing_web/documents.py) 新增 `DEFAULT_DEMO_FILES`，默认仅导入 3 个代表性示例（`A4照片拼版`、`双L形相扣`、`实图原件-7件`），停止自动灌入 `qa/mixed_500/trial_01~05` 和 200/300 件压测包；保留磁盘 `examples/*.nest` 与 `Settings.trials_dir` 兼容性
  - 更新 [test_web_api.py](../tests/test_web_api.py) 断言并在 [test_web_store_runner.py](../tests/test_web_store_runner.py) 补充精简清单单测；通过运行中工作台 HTTP API 清理本机多余压测示例
- [x] **全项目独立 QA 与两轮双向互审缺陷清零（2026-12-24）**
  - **后端（GPT 实现 + Gemini 互审加固）**：
    - **O03 物理锁定**：[geometry_api.py](../hexing_web/geometry_api.py) 锁定件禁止一切位姿/角度/板号/吸附/绕过解锁修改；[compute_worker.py](../hexing_web/compute_worker.py) 存在锁定件时拒绝 `use_locks=False`（422）
    - **H01 单价一致**：[store.py](../hexing_web/store.py)、[store_views.py](../hexing_web/store_views.py)、[routes/projects.py](../hexing_web/routes/projects.py) 与 [geometry_api.py](../hexing_web/geometry_api.py) 在纯改单价时重算当前非过期方案费用（同笔改几何+单价不污染过期旧方案），`reprice()` 兼容缺键，`/canvas` 透出 `stock.unit_price_m2` 并补充 `has_images`
    - **H02 求解防覆盖**：`projects` 新增 `manual_version`（含旧库自动迁移），[runner.py](../hexing_web/runner.py) 仅在 `revision` 与 `manual_version` 均未变时激活求解结果，WS 携带 `activated`
    - **H04 素材清理与在途保护**：对外导出 `.nest`/`bundle` 与复制工程仅打包当前零件引用素材；删件本地清理合并 `store.plan_assets(pid) | node.runner.project_assets(pid)`（跳过缺失快照），保留历史方案与在途求解所需原图
    - **M01 / M02 / M04**：[documents.py](../hexing_web/documents.py) 原子更新方案快照锁集合；[routes/nesting.py](../hexing_web/routes/nesting.py) 激活方案广播精确 `plan_id`；`compute_worker.py` 支持 `45°→15°→30°` 连续切换自由角度步长；[storage.py](../nesting/storage.py) 支持可选业务 `metadata` 无损往返（保持 `load_project()` 3 元组签名）
  - **前端（Gemini 实现 + 两轮 GPT 独立审查修复）**：
    - **H1–H4 / M2–M3 / L3**：[studio.js](../web/studio.js) 引入显式 `targetProjectId`/`loadingProject`、按工程隔离 `editScope` 串行队列、统一 `applyCanvasState()`（任意切换即清 `partialExportKey`、保用户切板、同步清隐藏选中）、连续按 `R` 顺序计算下一角度、`startSolve` 防串台、`job_done`/`project_updated` 去重；[canvas.js](../web/canvas.js) 拆分 `pointercancel`/`cancelDrag()`、带 `token` 保留待确认落点、外部切换不改写拖拽 `_dragContext.planId`
    - **M03 / M1 / L01–L03 / O03**：[geometry.js](../web/canvas/geometry.js) 新增 `getSheetNumbers`/`pickActiveSheet`；[metrics.js](../web/compare/metrics.js) 严检 6 项板材约束、双端身份、未排数类型与同源计价；[modals.js](../web/compare/modals.js) 默认不勾选部分导出、位图禁 DXF、`nest` 固定 `partial:false` 并补齐 `signal`/`!dlg.open` 生命周期校验；[ui.js](../web/ui.js) 非法角度显式报错；[inspector.js](../web/studio/inspector.js) 与 [panels.js](../web/studio/panels.js) 全链路锁定保护
  - **回归测试补强**：后端新增 13+ 项 API/存储/队列测试，前端 [test_web_modules.mjs](../tests/frontend/test_web_modules.mjs) 扩充至 23 项（含轻量 Mock DOM 挂载 `mountStudio` 集成测试）

- [x] **提高整板利用率与多板求解提速（2026-12-24）**
  - [worker.py](../nesting/worker.py) 对仅有图片名但不传图片字节的旧版 `--compute` 请求，与 Web 几何占位口径一致；完整素材仍由宿主保留并复核。冻结 Qt 界面不变。
  - [solver.py](../nesting/solver.py) 与 [patterns.py](../nesting/patterns.py)：横竖混排、重复凹件相扣及混合矩形最短余边候选；连续副本跳过未变化的失败板，换族重新检查；单次打分复用同一零件面积。扩展 [test_solver.py](../tests/test_solver.py) 覆盖锁位、非连续板号、角度、件距、奇数副本、候选校验失败及编号冲突。
  - 与 `ae53e14` 通过 `main.py --compute` 对照，以下为构造的边界订单，**不是原始示例的提升率**。每组同输入各跑三次，件距均为 2 mm，几何复核无误，三次结果一致：

    | 订单（mm，允许板数 2，另注明除外） | 已排件数 | 旧 → 新用板 | 旧 → 新整板利用率 |
    | --- | ---: | ---: | ---: |
    | A4 照片衍生：35×49，27 份，允许 0°/90°，边距 5 | 27 | 2 → 1 | 37.12% → 74.24% |
    | 双 L 衍生：500×260，30 份，0°/180°，边距 4 | 30 | 2 → 1 | 41.54% → 83.08% |
    | 异形混排衍生：240×190，保留原 13 件及角度，边距 8 | 13 | 2 → 1 | 35.38% → 70.75% |
    | A4 混合：35×49 两份、50×80 十一份，0°/90°，边距 5 | 13 | 2 → 1 | 38.02% → 76.05% |
    | 同一 30 件 L 形订单，限制 1 张 | 21 → 30 | 1 → 1 | 58.15% → 83.08% |

  - 扩展网格及固定种子样本 156 组：整板利用率 9 组上升、147 组持平。原版 A4、双 L、异形混排、实图原件 7 件的整板利用率持平；原版异形混排的包围盒密度单独从 82.66% 提至 87.54%。实图衍生 300 件、异形压力测试 200 件新旧均 1 板全排且方案文件逐字节一致。

- [x] **随机异形件整单的末板余料（2026-12-24）**
  - 旧优化在 3 组不同的 300 件凹形订单上，`ae53e14` 与 `741f12b` 的方案逐字节一致。两张板已是净面积下限，本项以全部排完、末板能直切保留更大一块余料为目标，不宣称整板利用率上升。
  - 在 [dense.py](../nesting/dense.py) 复用求解进程池；新增 [remnant.py](../nesting/remnant.py) 做末板右缘局部试排和整单复核，[lp_compaction.py](../nesting/lp_compaction.py) 增加直切线压紧。见 [DESIGN.md §6.1](DESIGN.md#61-多板整单保留末板直切余料)。[test_dense_opt.py](../tests/test_dense_opt.py) 覆盖锁、非连续板号、套孔、零/小数件距、旋转外框、无 HiGHS、拒绝违规及不完整候选。
  - 采样：从 500 种混合池按原顺序保留外轮廓至少 5 点、外轮廓面积小于凸包面积 99% 的 494 种。各批 `Random(seed).sample(eligible, 300)`，各一种一件，批内按四个直角旋转等价去重，不要求跨批去重。原件轮廓、孔和角度不变；板 2440×1220 mm、上限 8、边距 8 mm、件距 2 mm、按原池禁孔内套料。余料净宽 = 2430 − 末板最右坐标，净高 1204 mm。

    | 种子 | 阶段 | 741f12b → 新版右侧可用净宽（mm） | 净增（mm） |
    | --- | --- | ---: | ---: |
    | 2026122401 | 开发对照 | 486.05 → 499.92 | 13.87 |
    | 2026122402 | 开发对照 | 983.97 → 990.03 | 6.06 |
    | 2026122403 | 开发对照 | 332.30 → 339.63 | 7.33 |
    | 2026122404 | 算法固定后加抽 | 323.12 → 323.42 | 0.30 |
    | 2026122405 | 算法固定后加抽 | 681.13 → 681.36 | 0.23 |
    | 2026122406 | 算法固定后加抽 | 545.38 → 546.21 | 0.83 |

  - 6 组均用 2 板排完 300 件，首板逐件一致，末板净距 ≥ 2 mm。额外计算换取余料，非提速；后 3 批均不到 1 mm 增量，不把开发样本当通用收益。原始订单、计时和对照工程在独立 QA 目录中，不入 Git。

- [x] **随机异形整单的跨板增密（2026-12-25）**
  - [rebalance.py](../nesting/rebalance.py) 在保留上一步余料的前提下，先排受限末板、再排前板，另试小件补空和双轴压紧。只移动未锁定件。范围、预算和验收条件见 [DESIGN.md §6.2](DESIGN.md#62-保留余料的跨板增密)。不改变整板计费、几何校验和 `--compute` 协议。
  - 同上 494 种异形池、相同板材参数。前六批保持原输入；代码冻结后加抽三批，种子为 2026122407–09。批内 300 个不同凹形各一件，批间可重复。比较 `fe88704` 与 `cbbbbfc`，各批密度等权平均，而不是把多次重跑当作额外样本。

    | 批次（种子末两位） | 平均排布密度（前 → 后） | 提高（百分点） | 末板平均贯通净宽（mm） | 平均整板利用率（不变） |
    | --- | ---: | ---: | ---: | ---: |
    | 原有 01–06 | 81.7501% → 82.0263% | 0.2761 | 563.43 → 565.43 | 70.7045% |
    | 加抽 07–09 | 82.4638% → 82.5622% | 0.0985 | 411.91 → 412.49 | 73.7801% |
    | 九批合计 | 81.9880% → 82.2049% | 0.2169 | 512.92 → 514.45 | 71.7297% |

  - 三批加抽订单的密度分别提高 0.0411、0.1656、0.0887 个百分点。末板净宽分别增加 0、1.02、0.72 mm；净高 1204 mm。每批净面积均超过一张整板，均用两张排完，不代表节省整板。另取第 7 批在两板各锁两件回算，4 个完整位姿不变，300 件全排、几何校验无错误。验收数据仅保存在本机 QA 目录，不纳入 Git。
  - 两版各 9 批 × 3 次真实 `main.py --compute`，54 次均全排、独立校验零错误；每版同一订单的三次输出 SHA-256 一致。另从原始 JSON 重建旋转轮廓和净面积，复算间距、边距、板号、密度与整块余料。三单并行下单次耗时中位数由 19.824 s 增至 34.345 s（各 27 次，不是单任务专用机器计时）。九批中八批末板净宽增加，一批持平。

- [x] **工作台：导入、批量数量、查找与多板微调（2026-12-25）**
  - 在独立测试工程复现旧版的筛选误改、按编号和尺寸查找失败、勾选重建 300 行、缩放视口串板、拖动中 Esc 后仍提交。新增文件数量队列、按种设置数量、粘贴一列数据、定位实物副本与单板视口记忆。参见 [DESIGN.md §4.4](DESIGN.md#44-图纸数量清单与画布联动)。
  - 工作台复测：三图分别导入 2、5、2 件，筛选后只改中间一项为 6；粘贴 4、3、7 后把第一项直接改成 8，18 件求解完成。另测连续输入 15 紧接加号得到 16，隐藏选择不受影响，损坏文件无部分写入。
  - 300 种异形件工程中按编号查找并聚焦，重复勾选未重建整表；另用实际板号 1、3 的工程验证锁定副本、跨板找件、视口恢复、Esc 撤销拖动和 Ctrl 单轴移动。导入、改数量会使原排样过期，未更改求解算法。
  - 独立复核后补测连续两次保存失败时的还原与重试、统一数量误输科学计数法后继续添加文件、名称含带空格的 mm 单位、纯扩展名拦截。新增模块均纳入静态资源 MIME 和 no-store 测试。

## 二、暂不主动拆分（稳定观察项 / P2）

> 原则：工作台核心前后端模块已完成解耦，以下模块目前运行稳定，**不为了凑行数硬拆**；仅在后续真需要改对应功能时再顺手按阶段拆分。

- [ ] `hexing_web/geometry_api.py`（211 行）：涉及新几何统计时，可分离纯几何计算与画布响应序列化。
- [ ] `nesting/dense.py`（1,079 行）：末板余料搜索和跨板增密已独立；如需调整其他阶段，再按构造/尾板/LP 压紧拆模块（严格保持确定性）。
- [ ] `nesting/drawings.py`（905 行）：图纸读写稳定，后续新增格式或改解析时再按 DXF/SVG/位图拆模块。

## 三、功能演进与验收待办（Backlog）

- [ ] 异形余料板与禁放区支持（对接 Web 画布与求解内核）
- [ ] 纹理方向约束（板材与零件平行约束开关及校验）
- [ ] 浏览器端 E2E 冒烟脚本（覆盖导入 → 求解 → 拖拽微调 → 对比 → 导出下载全流程）
- [ ] 清理 Starlette TestClient 对 `httpx` 的弃用提示（`httpx2` 迁移评估）
