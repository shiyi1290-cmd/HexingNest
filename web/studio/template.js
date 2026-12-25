/**
 * Pure constants and shell markup template for the Studio workspace.
 * No DOM access or network side effects at import time.
 */

import {icon} from '../icons.js';

export const ANGLE_PRESETS = [
  {label: '0°/90°/180°/270°', value: '0,90,180,270'},
  {label: '0°/180°（顺纹）', value: '0,180'},
  {label: '仅 0°（固定方向）', value: '0'},
  {label: '每 45° 步进', value: '0,45,90,135,180,225,270,315'},
];

export const EXPORT_FORMATS = [
  {fmt: 'pdf',    label: 'PDF',   sub: '1:1 打印稿'},
  {fmt: 'svg',    label: 'SVG',   sub: '矢量预览'},
  {fmt: 'dxf',    label: 'DXF',   sub: '激光/CNC'},
  {fmt: 'csv',    label: 'CSV',   sub: '坐标清单'},
  {fmt: 'nest',   label: 'NEST',  sub: '工程归档'},
  {fmt: 'bundle', label: 'ZIP全套', sub: '含校验清单'},
];

export function buildStudioShell() {
  return `
    <div class="studio" id="studio-root">
      <!-- Left Dock: BOM & Import -->
      <aside class="dock dock-left" aria-label="零件清单">
        <div class="dock-head">
          <div class="dock-title">
            ${icon('shapes', 15)}
            <strong>零件清单</strong>
            <span class="dock-meta" id="bom-count">0 种 · 0 件</span>
          </div>
          <button type="button" class="btn ghost icon-only xs" id="btn-collapse-left" title="收起零件清单" aria-label="收起零件清单">
            ${icon('panelLeft', 14)}
          </button>
        </div>
        <div class="bom-actions">
          <button type="button" class="btn primary sm" id="btn-import-parts">
            ${icon('upload', 13)}<span>导入图纸</span>
          </button>
          <button type="button" class="btn sm" id="btn-add-part">
            ${icon('plus', 13)}<span>参数化造件</span>
          </button>
        </div>
        <div class="bom-filters">
          <div class="search-box">
            ${icon('search', 13)}
            <input type="search" id="bom-search" class="input sm" aria-label="搜索零件名称、编号或尺寸" placeholder="名称、编号、长×宽" title="/ 搜索，Enter 定位第一项，Esc 清空">
            <kbd class="search-key">/</kbd>
          </div>
          <div class="bom-filter-row">
            <div class="filter-pills" id="bom-filter-pills" role="group" aria-label="零件筛选">
              <button type="button" class="filter-pill active" data-bfilter="all">全部</button>
              <button type="button" class="filter-pill" data-bfilter="holes">有内孔</button>
              <button type="button" class="filter-pill" data-bfilter="image">图片</button>
              <button type="button" class="filter-pill" data-bfilter="unplaced">未排</button>
            </div>
            <label class="check-label" style="font-size:11px;color:var(--ink-muted)" title="全选当前筛选零件">
              <input type="checkbox" id="bom-select-all"><span>全选</span>
            </label>
          </div>
          <div class="bom-results" id="bom-results" hidden>
            <span id="bom-match" aria-live="polite"></span>
            <button type="button" class="btn ghost xs" id="bom-reset">显示全部</button>
          </div>
        </div>
        <div class="bom-batch-bar" id="bom-batch-bar" hidden>
          <button type="button" class="btn xs ghost" id="bom-show-selected" title="查看全部已选零件">已选 <strong id="bom-batch-n">0</strong> 种</button>
          <button type="button" class="btn primary xs" id="btn-batch-edit">${icon('batch', 12)}<span id="batch-label">批量编辑</span></button>
          <button type="button" class="btn ghost xs" id="btn-batch-clear">取消</button>
          <small id="bom-hidden" hidden></small>
        </div>
        <div class="bom-list" id="bom-list"></div>
      </aside>

      <!-- Center Stage: Filmstrip + Drafting Canvas + Metrics Strip -->
      <section class="stage" aria-label="排样画布工作区">
        <div class="stage-toolbar">
          <div style="display:flex;align-items:center;gap:6px;min-width:0;flex:1">
            <button type="button" class="btn ghost icon-only sm" id="btn-expand-left" title="展开零件清单" hidden>
              ${icon('panelLeft', 15)}
            </button>
            <button type="button" class="btn xs icon-only" id="btn-sheet-prev" aria-label="上一张板" title="上一张板 (Page Up)" hidden>${icon('arrowLeft', 14)}</button>
            <div class="sheet-strip" id="sheet-strip"></div>
            <button type="button" class="btn xs icon-only" id="btn-sheet-next" aria-label="下一张板" title="下一张板 (Page Down)" hidden>${icon('arrowRight', 14)}</button>
            <button type="button" class="btn sm" id="btn-overview" aria-label="全板总览" title="同时预览全部板材排布">${icon('overview', 13)}<span>总览</span></button>
          </div>
          <div class="tool-cluster">
            <button type="button" class="btn icon-only sm active" id="tool-select" title="双击放大 · 空格平移 · Ctrl 直线拖动 · Shift 微调 · Alt 关闭吸附 · Esc 取消拖动" aria-label="选择模式">
              ${icon('cursor', 14)}
            </button>
            <button type="button" class="btn icon-only sm" id="tool-measure" title="两点测距标尺 · 顶点吸附 (M)" aria-label="测距标尺">
              ${icon('caliper', 14)}
            </button>
            <i class="tool-sep"></i>
            <div class="layers-wrap">
              <button type="button" class="btn sm" id="btn-layers" title="画布显示图层">
                ${icon('layers', 14)}<span>图层</span>
              </button>
              <div class="layers-popover" id="layers-popover" hidden>
                <div class="layers-popover-title">制图显示图层</div>
                <label class="check-label"><input type="checkbox" data-layer="showGrid" checked><span>工程网格</span></label>
                <label class="check-label"><input type="checkbox" data-layer="showRulers" checked><span>毫米标尺</span></label>
                <label class="check-label"><input type="checkbox" data-layer="showMargin" checked><span>边距安全框</span></label>
                <label class="check-label"><input type="checkbox" data-layer="showRemnant" checked><span>包络框与余料区</span></label>
                <label class="check-label"><input type="checkbox" data-layer="showHoleHighlight" checked><span>孔内套料高亮</span></label>
                <label class="check-label"><input type="checkbox" data-layer="showLockHighlight" checked><span>锁定零件高亮</span></label>
                <label class="check-label"><input type="checkbox" data-layer="showLabels" checked><span>零件标注名称</span></label>
              </div>
            </div>
            <i class="tool-sep"></i>
            <button type="button" class="btn icon-only sm" id="btn-zoom-out" title="缩小视图">${icon('zoomOut', 14)}</button>
            <button type="button" class="zoom-label" id="btn-zoom-fit" title="点击适应整板视图 (F)">100%</button>
            <button type="button" class="btn icon-only sm" id="btn-zoom-in" title="放大视图">${icon('zoomIn', 14)}</button>
            <button type="button" class="btn xs" id="btn-zoom-11" title="按 1px = 1mm 比例显示">1:1</button>
            <i class="tool-sep"></i>
            <button type="button" class="btn ghost icon-only sm" id="btn-toggle-right" title="收起/展开右侧工艺与导出面板">
              ${icon('panelRight', 15)}
            </button>
          </div>
        </div>

        <div class="stale-ribbon" id="stale-ribbon" hidden>
          <div class="stale-ribbon-msg">
            ${icon('warn', 15)}
            <span>工程参数或零件已变更，当前显示为旧版本参考方案，不可直接正式导出。</span>
          </div>
          <button type="button" class="btn copper xs" id="btn-ribbon-solve">
            ${icon('play', 11)}<span>立即重新排样</span>
          </button>
        </div>

        <div class="job-strip" id="job-strip" hidden>
          <i class="spin" style="width:13px;height:13px"></i>
          <strong id="job-stage">正在求解…</strong>
          <div class="job-strip-bar"><div class="job-strip-fill" id="job-fill" style="width:8%"></div></div>
          <span class="mono" id="job-meta">0% · 0.0s</span>
          <button type="button" class="btn danger xs" id="btn-job-cancel">${icon('stop', 10)}<span>取消求解</span></button>
        </div>

        <div class="canvas-host" id="canvas-host">
          <canvas id="studio-canvas"></canvas>
          <div class="cursor-hud" id="cursor-hud" hidden>X 0.0 · Y 0.0 mm</div>
          <div class="measure-hud" id="measure-hud" hidden>
            ${icon('caliper', 13)}
            <span id="measure-hud-text">点击两点测距（自动吸附多边形顶点）</span>
            <button type="button" class="btn xs" id="btn-measure-clear" style="height:20px;background:rgba(255,255,255,0.12);border-color:rgba(255,255,255,0.22);color:#fff">清除</button>
            <button type="button" class="btn xs" id="btn-measure-exit" style="height:20px;background:rgba(255,255,255,0.12);border-color:rgba(255,255,255,0.22);color:#fff">退出</button>
          </div>
          <div class="canvas-tip" id="canvas-tip" hidden></div>
          <div class="sel-inspector" id="sel-inspector" hidden></div>
          <div class="overview-grid-wrap" id="overview-wrap" hidden></div>
        </div>

        <div class="metrics-strip" id="metrics-strip"></div>
      </section>

      <!-- Right Dock: Parameters, Solve, GEOS Validation, Export -->
      <aside class="dock dock-right" aria-label="工艺参数与导出">
        <div class="dock-head">
          <div class="dock-title">
            ${icon('sliders', 15)}
            <strong>工艺 · 求解 · 导出</strong>
          </div>
          <button type="button" class="btn ghost icon-only xs" id="btn-collapse-right" title="收起右侧面板" aria-label="收起右侧面板">
            ${icon('panelRight', 14)}
          </button>
        </div>
        <div class="inspector-scroll">
          <!-- 1. Stock & Nesting Params -->
          <section class="insp-card" data-card="params">
            <button type="button" class="insp-card-head" data-toggle-card="params">
              <span class="insp-card-head-left">${icon('sheets', 14)}<span>板材与排样参数</span></span>
              ${icon('chevronDown', 13)}
            </button>
            <div class="insp-card-body">
              <div class="field">
                <label for="p-preset">快速套用板材预设</label>
                <select id="p-preset" class="select sm"></select>
              </div>
              <form id="stock-form" style="display:flex;flex-direction:column;gap:8px">
                <div class="field-grid">
                  <div class="field">
                    <label for="p-width">板宽 (mm)</label>
                    <input id="p-width" name="width" type="number" step="0.5" min="1" class="input sm mono" required>
                  </div>
                  <div class="field">
                    <label for="p-height">板高 (mm)</label>
                    <input id="p-height" name="height" type="number" step="0.5" min="1" class="input sm mono" required>
                  </div>
                </div>
                <div class="field-grid">
                  <div class="field">
                    <label for="p-margin">边距 margin (mm)</label>
                    <input id="p-margin" name="margin" type="number" step="0.5" min="0" class="input sm mono" required>
                  </div>
                  <div class="field">
                    <label for="p-gap">件距 gap (mm)</label>
                    <input id="p-gap" name="gap" type="number" step="0.5" min="0" class="input sm mono" required>
                  </div>
                </div>
                <div class="field-grid">
                  <div class="field">
                    <label for="p-sheets">最大板数</label>
                    <input id="p-sheets" name="sheets" type="number" step="1" min="1" max="1000" class="input sm mono" required>
                  </div>
                  <div class="field">
                    <label for="p-price">单价 (¥/m²)</label>
                    <input id="p-price" name="unit_price_m2" type="number" step="1" min="0" class="input sm mono" required>
                  </div>
                </div>
                <label class="check-label">
                  <input id="p-hole" name="allow_hole_nesting" type="checkbox">
                  <span>允许孔内套料（小件嵌入大件内孔）</span>
                </label>
                <button type="submit" class="btn sm block" id="btn-save-stock">
                  ${icon('save', 13)}<span>保存板材与约束参数</span>
                </button>
              </form>
              <div class="lock-quick-row">
                <span style="font-size:11.5px;color:var(--ink-secondary)">已锁定 <b class="mono" id="lock-count">0</b> 件</span>
                <div style="display:flex;gap:4px">
                  <button type="button" class="btn xs" id="btn-lock-all" title="锁定当前全部已排件">${icon('lock', 11)}<span>全锁</span></button>
                  <button type="button" class="btn xs" id="btn-lock-clear" title="清空全部锁定">${icon('unlock', 11)}<span>清空</span></button>
                </div>
              </div>
            </div>
          </section>

          <!-- 2. Intelligent Solve -->
          <section class="insp-card" data-card="solve">
            <button type="button" class="insp-card-head" data-toggle-card="solve">
              <span class="insp-card-head-left">${icon('spark', 14)}<span>智能求解</span></span>
              ${icon('chevronDown', 13)}
            </button>
            <div class="insp-card-body">
              <label class="check-label">
                <input id="s-use-locks" type="checkbox" checked>
                <span>保留已锁定零件位置</span>
              </label>
              <label class="check-label">
                <input id="s-hole" type="checkbox" checked>
                <span>本次求解启用孔内套料</span>
              </label>
              <div class="field">
                <label for="s-angle-step">旋转角度策略</label>
                <select id="s-angle-step" class="select sm">
                  <option value="">默认允许角（按各零件设定）</option>
                  <option value="15">自由角度 · 每 15° 试排</option>
                  <option value="30">自由角度 · 每 30° 试排</option>
                  <option value="45">自由角度 · 每 45° 试排</option>
                </select>
              </div>
              <div class="field">
                <label for="s-label">方案标签（可选）</label>
                <input id="s-label" type="text" class="input sm" maxlength="120" placeholder="例如：孔内套料+15° 对比">
              </div>
              <button type="button" class="btn primary block" id="btn-solve">
                ${icon('play', 13)}<span>开始优化排样</span>
              </button>
            </div>
          </section>

          <!-- 3. GEOS Geometry Validation -->
          <section class="insp-card" data-card="geos">
            <button type="button" class="insp-card-head" data-toggle-card="geos">
              <span class="insp-card-head-left">${icon('shield', 14)}<span>几何校验 (GEOS)</span></span>
              <span id="geos-badge"></span>
            </button>
            <div class="insp-card-body" id="geos-body"></div>
          </section>

          <!-- 4. Quick Export -->
          <section class="insp-card" data-card="export">
            <button type="button" class="insp-card-head" data-toggle-card="export">
              <span class="insp-card-head-left">${icon('download', 14)}<span>生产图纸导出</span></span>
              ${icon('chevronDown', 13)}
            </button>
            <div class="insp-card-body" id="export-body"></div>
          </section>
        </div>
      </aside>
    </div>
    <div class="drop-overlay" id="studio-drop-overlay" hidden>
      <div class="drop-overlay-box">
        ${icon('upload', 26)}
        <span>释放文件以导入零件（SVG / DXF / PNG / JPG）或 .nest 工程</span>
      </div>
    </div>`;
}
