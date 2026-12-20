import {icon} from './icons.js';
import {
  $, $$, esc, key, api, post, patch, del, upload, triggerDownloadUrl,
  fmtMm, fmtDim, fmtArea, fmtPct, pctValue, fmtYuan, fmtDuration,
  formatAngles, parseAnglesText, partSilhouetteSvg,
  dialog, confirmBox, notify, showError, busy, formError, empty, isTyping,
} from './ui.js';
import {NestCanvas, renderSheetMiniCanvas} from './canvas.js';

const ANGLE_PRESETS = [
  {label: '0°/90°/180°/270°', value: '0,90,180,270'},
  {label: '0°/180°（顺纹）', value: '0,180'},
  {label: '仅 0°（固定方向）', value: '0'},
  {label: '每 45° 步进', value: '0,45,90,135,180,225,270,315'},
];

const EXPORT_FORMATS = [
  {fmt: 'pdf',    label: 'PDF',   sub: '1:1 打印稿'},
  {fmt: 'svg',    label: 'SVG',   sub: '矢量预览'},
  {fmt: 'dxf',    label: 'DXF',   sub: '激光/CNC'},
  {fmt: 'csv',    label: 'CSV',   sub: '坐标清单'},
  {fmt: 'nest',   label: 'NEST',  sub: '工程归档'},
  {fmt: 'bundle', label: 'ZIP全套', sub: '含校验清单'},
];

export function mountStudio(ctx, signal) {
  const root = ctx.root;

  // Local studio UI state
  let detail = null;
  let canvasData = null;
  let activeSheet = 1;
  let overviewMode = false;
  let leftCollapsed = false;
  let rightCollapsed = false;
  let layersOpen = false;
  let toolMode = 'select'; // 'select' | 'measure'
  let bomSearch = '';
  let bomFilter = 'all'; // 'all' | 'holes' | 'image' | 'unplaced'
  let selectedUids = new Set(); // BOM batch checkboxes
  let highlightUid = '';
  let selectedPlacement = null; // {uid, copy, sheet}
  let nudgeStep = 1;
  let partialExport = false;
  let activeJob = null;
  let loadSeq = 0;

  // Display layers
  const layers = {
    showGrid: true,
    showRulers: true,
    showMargin: true,
    showRemnant: true,
    showHoleHighlight: true,
    showLockHighlight: true,
    showLabels: true,
  };

  root.innerHTML = `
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
            ${icon('upload', 13)}<span>导入图纸/图</span>
          </button>
          <button type="button" class="btn sm" id="btn-add-part">
            ${icon('plus', 13)}<span>参数化造件</span>
          </button>
        </div>
        <div class="bom-filters">
          <div class="search-box">
            ${icon('search', 13)}
            <input type="search" id="bom-search" class="input sm" placeholder="搜索零件名称…">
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
        </div>
        <div class="bom-batch-bar" id="bom-batch-bar" hidden>
          <span>已选 <strong id="bom-batch-n">0</strong> 种</span>
          <div style="display:flex;gap:4px">
            <button type="button" class="btn primary xs" id="btn-batch-edit">${icon('batch', 12)}<span>批量编辑</span></button>
            <button type="button" class="btn ghost xs" id="btn-batch-clear">取消</button>
          </div>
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
            <div class="sheet-strip" id="sheet-strip"></div>
          </div>
          <div class="tool-cluster">
            <button type="button" class="btn icon-only sm active" id="tool-select" title="选择与拖拽微调 (V)" aria-label="选择模式">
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

  const studioEl = $('#studio-root', root);
  const canvasEl = $('#studio-canvas', root);
  const tipEl = $('#canvas-tip', root);
  const cursorHud = $('#cursor-hud', root);
  const measureHud = $('#measure-hud', root);

  const nestCanvas = new NestCanvas(canvasEl, {
    ...layers,
    onSelect(item) {
      selectedPlacement = item ? {uid: item.uid, copy: item.copy, sheet: item.sheet} : null;
      highlightUid = item ? item.uid : '';
      nestCanvas.setHighlightUid(highlightUid);
      renderBomList();
      renderSelectionInspector();
    },
    onHover(item, pos) {
      if (!item || !pos) {
        tipEl.hidden = true;
        return;
      }
      const partMeta = canvasData?.parts?.[item.uid] || {};
      const flags = [];
      if (item.hole_nested) flags.push('孔内套料');
      if (item.locked) flags.push('已锁定');
      if (partMeta.asset_url) flags.push('位图');
      tipEl.innerHTML = `<strong>${esc(item.name)} #${item.copy}</strong>${flags.length ? ` · ${esc(flags.join(' / '))}` : ''}
        <small>X ${fmtDim(item.x)} · Y ${fmtDim(item.y)} mm · ${item.angle}° · ${fmtDim(partMeta.width)}×${fmtDim(partMeta.height)} mm</small>`;
      tipEl.hidden = false;
      const hostRect = $('#canvas-host', root).getBoundingClientRect();
      const left = Math.min(hostRect.width - tipEl.offsetWidth - 10, pos.x + 14);
      const top = Math.max(8, pos.y - tipEl.offsetHeight - 10);
      tipEl.style.left = `${Math.max(8, left)}px`;
      tipEl.style.top = `${top}px`;
    },
    async onTransform(movePayload) {
      if (!detail) return;
      try {
        const updated = await post(`/projects/${key(detail.id)}/placements/transform`, movePayload);
        canvasData = updated;
        selectedPlacement = {uid: movePayload.uid, copy: movePayload.copy, sheet: movePayload.sheet};
        nestCanvas.setData(canvasData, activeSheet);
        nestCanvas.setSelected(selectedPlacement);
        renderAllPanels();
        ctx.refresh('projects').catch(() => {});
      } catch (err) {
        nestCanvas.clearGhost();
        showError(err);
      }
    },
    onZoomChange(scale) {
      const btn = $('#btn-zoom-fit', root);
      if (btn) btn.textContent = `${Math.round(scale * 100)}%`;
    },
    onCursorMove(pt) {
      if (!pt) {
        cursorHud.hidden = true;
        return;
      }
      cursorHud.hidden = false;
      cursorHud.textContent = `X ${pt[0].toFixed(1)} · Y ${pt[1].toFixed(1)} mm`;
    },
    onMeasureChange(res) {
      const txt = $('#measure-hud-text', root);
      if (!txt) return;
      if (res) {
        txt.textContent = `距离 ${res.dist.toFixed(2)} mm（ΔX ${Math.abs(res.dx).toFixed(2)} · ΔY ${Math.abs(res.dy).toFixed(2)} mm）`;
      } else {
        txt.textContent = '点击两点测距（自动吸附多边形顶点）';
      }
    },
  });

  function applyDockState() {
    studioEl.classList.toggle('left-collapsed', leftCollapsed);
    studioEl.classList.toggle('right-collapsed', rightCollapsed);
    $('#btn-expand-left', root).hidden = !leftCollapsed;
    setTimeout(() => nestCanvas.resize(), 0);
  }

  function setToolMode(next) {
    toolMode = next === 'measure' ? 'measure' : 'select';
    nestCanvas.setMode(toolMode);
    $('#tool-select', root).classList.toggle('active', toolMode === 'select');
    $('#tool-measure', root).classList.toggle('active', toolMode === 'measure');
    measureHud.hidden = toolMode !== 'measure';
    if (toolMode === 'measure') tipEl.hidden = true;
  }

  function populatePresetDropdown() {
    const sel = $('#p-preset', root);
    if (!sel) return;
    sel.innerHTML = `<option value="">— 选择板材库预设快速填充 —</option>`
      + ctx.presets.map(p => `<option value="${esc(p.id)}">${esc(p.name)}（${fmtDim(p.width)}×${fmtDim(p.height)} · ${esc(p.material)} · ¥${p.unit_price_m2}/m²）</option>`).join('');
  }

  function syncStockForm() {
    if (!detail) return;
    const form = $('#stock-form', root);
    if (!form) return;
    $('#p-width', form).value = detail.width ?? 2440;
    $('#p-height', form).value = detail.height ?? 1220;
    $('#p-margin', form).value = detail.margin ?? 8;
    $('#p-gap', form).value = detail.gap ?? 2;
    $('#p-sheets', form).value = detail.sheets ?? 1;
    $('#p-price', form).value = detail.unit_price_m2 ?? 0;
    $('#p-hole', form).checked = Boolean(detail.allow_hole_nesting);
    const solveHole = $('#s-hole', root);
    if (solveHole) solveHole.checked = Boolean(detail.allow_hole_nesting);
  }

  function renderSheetStrip() {
    const strip = $('#sheet-strip', root);
    if (!strip) return;
    const perSheet = canvasData?.per_sheet || [];
    const totalSheets = Math.max(perSheet.length, canvasData?.metrics?.sheets || 0, 1);
    const byNum = new Map(perSheet.map(s => [s.sheet, s]));
    let html = '';
    for (let i = 1; i <= totalSheets; i++) {
      const meta = byNum.get(i);
      const pct = meta ? pctValue(meta.density ?? meta.usage) : 0;
      const isAct = !overviewMode && activeSheet === i;
      html += `
        <button type="button" class="sheet-pill ${isAct ? 'active' : ''}" data-sheet="${i}">
          <div class="sheet-pill-text">第 ${i} 张 <span>${meta ? fmtPct(meta.density ?? meta.usage) : '空'}</span></div>
          <div class="sheet-pill-bar"><i style="width:${Math.min(100, Math.round(pct))}%"></i></div>
        </button>`;
    }
    html += `
      <button type="button" class="btn sm ${overviewMode ? 'active' : ''}" id="btn-overview" title="同时预览全部板材排布">
        ${icon('overview', 13)}<span>全板总览</span>
      </button>`;
    strip.innerHTML = html;
  }

  function renderOverview() {
    const wrap = $('#overview-wrap', root);
    if (!wrap) return;
    wrap.hidden = !overviewMode;
    if (!overviewMode) return;
    const perSheet = canvasData?.per_sheet || [];
    const count = Math.max(perSheet.length, canvasData?.metrics?.sheets || 0, 1);
    const byNum = new Map(perSheet.map(s => [s.sheet, s]));
    const isLight = ctx.getTheme() !== 'dark';
    wrap.innerHTML = `
      <div class="overview-grid">
        ${Array.from({length: count}, (_, idx) => {
          const no = idx + 1;
          const m = byNum.get(no);
          return `
            <div class="overview-card ${activeSheet === no ? 'active' : ''}" data-ov-sheet="${no}">
              <div class="overview-card-canvas"><canvas data-mini-sheet="${no}"></canvas></div>
              <div class="overview-card-foot">
                <strong>第 ${no} 张板</strong>
                <span>${m ? `${m.count} 件 · 密度 ${fmtPct(m.density)} · 余料 ${fmtDim(m.right_free_mm)}mm` : '暂无排入件'}</span>
              </div>
            </div>`;
        }).join('')}
      </div>`;
    for (const c of $$('[data-mini-sheet]', wrap)) {
      renderSheetMiniCanvas(c, canvasData, Number(c.dataset.miniSheet), isLight);
    }
  }

  function renderBomList() {
    const listEl = $('#bom-list', root);
    const countEl = $('#bom-count', root);
    const batchBar = $('#bom-batch-bar', root);
    if (!listEl || !detail) return;

    const parts = detail.parts || [];
    const totalQty = parts.reduce((acc, p) => acc + (p.qty || 0), 0);
    if (countEl) countEl.textContent = `${parts.length} 种 · ${totalQty} 件`;

    // Count unplaced per uid
    const unplacedMap = new Map();
    for (const u of (canvasData?.unplaced || [])) {
      unplacedMap.set(u.uid, (unplacedMap.get(u.uid) || 0) + 1);
    }

    const q = bomSearch.trim().toLowerCase();
    const filtered = parts.filter(p => {
      if (q && !String(p.name || '').toLowerCase().includes(q)) return false;
      if (bomFilter === 'holes' && !(p.holes_count > 0)) return false;
      if (bomFilter === 'image' && !p.asset) return false;
      if (bomFilter === 'unplaced' && !unplacedMap.has(p.uid)) return false;
      return true;
    });

    // Sync batch bar
    const validSelected = new Set([...selectedUids].filter(u => parts.some(p => p.uid === u)));
    selectedUids = validSelected;
    if (batchBar) {
      batchBar.hidden = selectedUids.size === 0;
      const nEl = $('#bom-batch-n', root);
      if (nEl) nEl.textContent = String(selectedUids.size);
    }
    const selAll = $('#bom-select-all', root);
    if (selAll) {
      selAll.checked = filtered.length > 0 && filtered.every(p => selectedUids.has(p.uid));
    }

    if (!filtered.length) {
      listEl.innerHTML = empty('shapes', parts.length ? '无匹配零件' : '尚无零件',
        parts.length ? '请调整筛选条件或清空搜索关键词。' : '点击上方「导入图纸/图」或「参数化造件」，也可直接拖放 SVG / DXF / 图片。');
      return;
    }

    const isLight = ctx.getTheme() !== 'dark';
    listEl.innerHTML = filtered.map(p => {
      const unp = unplacedMap.get(p.uid) || 0;
      const thumbHtml = p.asset
        ? `<img src="/api/v1/projects/${key(detail.id)}/assets/${key(p.asset)}" alt="${esc(p.name)}" loading="lazy">`
        : partSilhouetteSvg(p, isLight);
      return `
        <div class="bom-row ${highlightUid === p.uid ? 'active' : ''}" data-bom-uid="${esc(p.uid)}">
          <input type="checkbox" class="bom-check" data-check-uid="${esc(p.uid)}" ${selectedUids.has(p.uid) ? 'checked' : ''} aria-label="选择 ${esc(p.name)}">
          <div class="bom-thumb">${thumbHtml}</div>
          <div class="bom-info">
            <div class="bom-top">
              <span class="bom-name" title="${esc(p.name)}">${esc(p.name)}</span>
              <span class="bom-badges">
                ${p.holes_count > 0 ? `<span class="mini-tag gold" title="含 ${p.holes_count} 个内孔">孔</span>` : ''}
                ${p.asset ? '<span class="mini-tag steel" title="位图零件">图</span>' : ''}
                ${unp > 0 ? `<span class="mini-tag copper" title="当前方案有 ${unp} 件未排">未排${unp}</span>` : ''}
              </span>
            </div>
            <div class="bom-dims">
              <span>${fmtDim(p.width)}×${fmtDim(p.height)} mm</span>
              <span>·</span>
              <span>${fmtArea(p.area)}</span>
            </div>
            <div class="bom-controls">
              <div class="qty-stepper" data-qty-uid="${esc(p.uid)}">
                <button type="button" class="qty-btn" data-qty-delta="-1" ${p.qty <= 1 ? 'disabled' : ''} title="减少数量">${icon('minus', 11)}</button>
                <span class="qty-val">${p.qty}</span>
                <button type="button" class="qty-btn" data-qty-delta="1" title="增加数量">${icon('plus', 11)}</button>
              </div>
              <div class="bom-row-acts">
                <button type="button" class="btn ghost icon-only xs" data-edit-uid="${esc(p.uid)}" title="编辑名称、数量与允许角度">${icon('edit', 12)}</button>
                <button type="button" class="btn ghost icon-only xs" data-del-uid="${esc(p.uid)}" title="删除该零件">${icon('delete', 12)}</button>
              </div>
            </div>
          </div>
        </div>`;
    }).join('');
  }

  function renderSelectionInspector() {
    const box = $('#sel-inspector', root);
    if (!box) return;
    if (!selectedPlacement || !canvasData || !detail || overviewMode) {
      box.hidden = true;
      return;
    }
    const pl = (canvasData.placements || []).find(
      p => p.uid === selectedPlacement.uid && p.copy === selectedPlacement.copy && p.sheet === selectedPlacement.sheet
    );
    if (!pl) {
      box.hidden = true;
      return;
    }
    const partDetail = (detail.parts || []).find(p => p.uid === pl.uid);
    const angles = Array.isArray(partDetail?.angles) && partDetail.angles.length ? partDetail.angles : [0, 90, 180, 270];
    const hasLockList = Array.isArray(canvasData.locks);
    const locks = new Set((canvasData.locks || []).map(([u, c]) => `${u}#${c}`));
    const isLocked = hasLockList ? locks.has(`${pl.uid}#${pl.copy}`) : Boolean(pl.locked);
    const stale = Boolean(canvasData.stale);

    const angleControl = angles.length <= 6
      ? `<div class="sel-angles">
          ${angles.map(a => `<button type="button" class="btn xs mono ${pl.angle === a ? 'active' : ''}" data-sel-angle="${a}" ${stale ? 'disabled' : ''}>${a}°</button>`).join('')}
        </div>`
      : `<div style="display:flex;gap:6px;align-items:center">
          <select class="select sm mono" id="sel-angle-select" ${stale ? 'disabled' : ''}>
            ${angles.map(a => `<option value="${a}" ${pl.angle === a ? 'selected' : ''}>${a}°</option>`).join('')}
          </select>
          <button type="button" class="btn sm" data-sel-rotate="1" ${stale ? 'disabled' : ''} title="旋转至下一允许角 (R)">${icon('rotate', 13)}</button>
        </div>`;

    box.hidden = false;
    box.innerHTML = `
      <div class="sel-insp-head">
        <div class="sel-insp-title">
          <strong>${esc(partDetail?.name || pl.uid)} #${pl.copy}</strong>
          <span class="pill gray">板 ${pl.sheet}</span>
          ${isLocked ? '<span class="pill steel">已锁定</span>' : ''}
          ${pl.hole_nested ? '<span class="pill gold">孔内套料</span>' : ''}
        </div>
        <button type="button" class="btn ghost icon-only xs" data-sel-close="1" title="取消选中 (Esc)">${icon('x', 12)}</button>
      </div>
      <div class="sel-insp-body">
        <form id="sel-coord-form" class="sel-coord-row">
          <div class="field">
            <label for="sel-x">X (mm)</label>
            <input id="sel-x" type="number" step="0.1" class="input sm mono" value="${pl.x}" ${stale ? 'disabled' : ''}>
          </div>
          <div class="field">
            <label for="sel-y">Y (mm)</label>
            <input id="sel-y" type="number" step="0.1" class="input sm mono" value="${pl.y}" ${stale ? 'disabled' : ''}>
          </div>
          <button type="submit" class="btn primary sm" ${stale ? 'disabled' : ''}>定位</button>
        </form>
        <div class="field">
          <label>旋转角度（当前 ${pl.angle}° · 快捷键 R）</label>
          ${angleControl}
        </div>
        <div class="sel-nudge-row">
          <button type="button" class="btn sm ${isLocked ? 'active' : ''}" data-sel-lock="1" ${stale ? 'disabled' : ''}>
            ${icon(isLocked ? 'unlock' : 'lock', 12)}<span>${isLocked ? '解锁 (L)' : '锁定 (L)'}</span>
          </button>
          <div class="nudge-pad">
            <button type="button" class="btn xs mono" data-nudge-step="1" title="切换微调步长">${nudgeStep}mm</button>
            <button type="button" class="btn icon-only xs" data-nudge="-1,0" ${stale ? 'disabled' : ''} title="左移 ${nudgeStep}mm">${icon('arrowLeft', 12)}</button>
            <button type="button" class="btn icon-only xs" data-nudge="0,1" ${stale ? 'disabled' : ''} title="上移 ${nudgeStep}mm">${icon('arrowUp', 12)}</button>
            <button type="button" class="btn icon-only xs" data-nudge="0,-1" ${stale ? 'disabled' : ''} title="下移 ${nudgeStep}mm">${icon('arrowDown', 12)}</button>
            <button type="button" class="btn icon-only xs" data-nudge="1,0" ${stale ? 'disabled' : ''} title="右移 ${nudgeStep}mm">${icon('arrowRight', 12)}</button>
          </div>
        </div>
      </div>`;
  }

  function renderMetricsStrip() {
    const el = $('#metrics-strip', root);
    if (!el) return;
    const m = canvasData?.metrics || {};
    const gapReq = canvasData?.stock?.gap ?? 0;
    const minGap = m.min_gap_mm;
    const gapOk = minGap == null || minGap >= gapReq - 1e-4;
    const unplaced = m.unplaced ?? 0;

    el.innerHTML = `
      <div class="metric-cell"><span>紧致/整板</span><b class="good">${fmtPct(m.density)} / ${fmtPct(m.usage)}</b></div>
      <i class="metric-div"></i>
      <div class="metric-cell"><span>废料</span><b>${fmtArea(m.waste)}</b></div>
      <i class="metric-div"></i>
      <div class="metric-cell"><span>板数</span><b>${m.sheets ?? 0} 张</b></div>
      <i class="metric-div"></i>
      <div class="metric-cell"><span>套孔件</span><b class="${(m.hole_nested || 0) > 0 ? 'gold' : ''}">${m.hole_nested ?? 0}</b></div>
      <i class="metric-div"></i>
      <div class="metric-cell"><span>已排 / 未排</span><b class="${unplaced > 0 ? 'warn' : 'ok'}">${m.placed ?? 0} / ${unplaced}</b></div>
      <i class="metric-div"></i>
      <div class="metric-cell"><span>最小净距</span><b class="${gapOk ? 'ok' : 'danger'}">${minGap != null ? fmtMm(minGap, 2) : '—'}</b></div>
      <i class="metric-div"></i>
      <div class="metric-cell"><span>材料估价</span><b>${m.material_cost != null ? fmtYuan(m.material_cost) : '—'}</b></div>`;
  }

  function renderGeosAndExport() {
    const stale = Boolean(canvasData?.stale);
    const valid = Boolean(canvasData?.valid);
    const errors = canvasData?.errors || [];
    const unplaced = canvasData?.unplaced || [];
    const minGap = canvasData?.metrics?.min_gap_mm;
    const reqGap = canvasData?.stock?.gap ?? 0;

    // Stale ribbon
    $('#stale-ribbon', root).hidden = !stale;

    // Lock count
    const lockCount = $('#lock-count', root);
    if (lockCount) lockCount.textContent = String((canvasData?.locks || []).length);

    // GEOS card
    const badgeEl = $('#geos-badge', root);
    const bodyEl = $('#geos-body', root);
    if (badgeEl && bodyEl) {
      if (stale) {
        badgeEl.innerHTML = '<span class="pill copper">参数已变更</span>';
      } else if (valid && unplaced.length === 0) {
        badgeEl.innerHTML = '<span class="pill green">合规通过</span>';
      } else if (valid && unplaced.length > 0) {
        badgeEl.innerHTML = `<span class="pill copper">未排 ${unplaced.length} 件</span>`;
      } else if (errors.length) {
        badgeEl.innerHTML = `<span class="pill red">${errors.length} 项异常</span>`;
      } else {
        badgeEl.innerHTML = '<span class="pill gray">待求解</span>';
      }

      let html = '';
      if (valid && !stale) {
        const gapLine = minGap != null ? `最小净距 ${fmtMm(minGap, 2)} ≥ 要求 ${fmtMm(reqGap, 1)}` : '轮廓与边距检查全部通过';
        html += `<div class="callout ok">${icon('ok', 14)}<span>全部合规 · ${esc(gapLine)}</span></div>`;
      } else if (errors.length) {
        html += `<div class="geos-list">${errors.map(err => `<div class="geos-item err">${esc(err)}</div>`).join('')}</div>`;
      } else {
        html += `<div class="callout">${icon('info', 14)}<span>点击「开始优化排样」后将由独立 GEOS 几何校验器逐件复核。</span></div>`;
      }

      if (unplaced.length) {
        const partLookup = new Map((detail?.parts || []).map(p => [p.uid, p.name]));
        html += `<div style="font-size:11.5px;font-weight:600;color:var(--copper);margin-top:2px">未排零件清单（${unplaced.length} 件）</div>
          <div class="geos-list">
            ${unplaced.slice(0, 20).map(u => `<div class="geos-item"><b>${esc(partLookup.get(u.uid) || u.uid)} #${u.copy}</b> · ${esc(u.reason || '空间不足')}</div>`).join('')}
            ${unplaced.length > 20 ? `<div class="geos-item">其余 ${unplaced.length - 20} 件未排项可在 CSV 清单查看</div>` : ''}
          </div>`;
      }
      bodyEl.innerHTML = html;
    }

    // Export card
    const expEl = $('#export-body', root);
    if (expEl) {
      const hasImages = (detail?.parts || []).some(p => Boolean(p.asset));
      const hasPlacements = (canvasData?.placements || []).length > 0;
      let html = '';
      if (stale) {
        html += `<div class="callout warn">${icon('warn', 14)}<span>参数已变更，正式生产图纸导出已锁定；请重新排样后再导出（仍可备份 .nest 工程）。</span></div>`;
      }
      if (unplaced.length > 0 && !stale) {
        html += `<label class="check-label" style="font-size:12px;color:var(--copper)">
          <input type="checkbox" id="chk-partial-export" ${partialExport ? 'checked' : ''}>
          <span>确认含未排件导出（自动附缺件清单 CSV）</span>
        </label>`;
      }
      html += `<div class="export-grid">
        ${EXPORT_FORMATS.map(f => {
          const isNest = f.fmt === 'nest';
          const dxfBlocked = f.fmt === 'dxf' && hasImages;
          const disabled = (!isNest && (stale || !hasPlacements || !valid)) || dxfBlocked;
          let title = `导出 ${f.label}（${f.sub}）`;
          if (dxfBlocked) title = '含位图零件的工程仅支持 PDF / SVG 导出，不支持 DXF';
          else if (stale && !isNest) title = '参数已变更，请先重新排样';
          else if (!hasPlacements && !isNest) title = '请先完成排样后再导出图纸';
          return `<button type="button" class="export-btn" data-export-fmt="${f.fmt}" ${disabled ? 'disabled' : ''} title="${esc(title)}">
            <strong>${esc(f.label)}</strong>
            <small>${esc(f.sub)}</small>
          </button>`;
        }).join('')}
      </div>`;
      if (hasImages) {
        html += `<div style="font-size:11px;color:var(--ink-muted)">提示：当前工程包含照片/位图，请使用 1:1 PDF 或 SVG 导出。</div>`;
      }
      expEl.innerHTML = html;
    }
  }

  function renderJobStrip() {
    const strip = $('#job-strip', root);
    const solveBtn = $('#btn-solve', root);
    if (!strip || !solveBtn) return;
    const running = activeJob && (activeJob.status === 'running' || activeJob.status === 'queued')
      && activeJob.project_id === detail?.id;
    strip.hidden = !running;
    if (running) {
      const pct = Math.max(4, Math.min(99, Math.round((activeJob.progress || 0) * 100)));
      $('#job-stage', root).textContent = activeJob.stage || '正在排样优化…';
      $('#job-fill', root).style.width = `${pct}%`;
      $('#job-meta', root).textContent = `${pct}% · ${fmtDuration(activeJob.elapsed_s || 0)}`;
      solveBtn.disabled = true;
      solveBtn.innerHTML = `${icon('clock', 13)}<span>求解进行中…</span>`;
    } else {
      solveBtn.disabled = !(detail?.parts?.length > 0);
      solveBtn.innerHTML = `${icon('play', 13)}<span>开始优化排样</span>`;
    }
  }

  function renderAllPanels() {
    renderSheetStrip();
    renderBomList();
    renderSelectionInspector();
    renderMetricsStrip();
    renderGeosAndExport();
    renderJobStrip();
    renderOverview();
  }

  async function loadProject(pid, {fit = true} = {}) {
    const targetPid = pid || ctx.pickDefaultProjectId();
    if (!targetPid) {
      detail = null;
      canvasData = null;
      $('#bom-list', root).innerHTML = empty('library', '暂无工程', '请前往「工程与样件」新建或导入工程。',
        '<a class="btn primary sm" href="#library" style="margin-top:6px">前往新建工程</a>');
      renderMetricsStrip();
      return;
    }
    const seq = ++loadSeq;
    ctx.setProjectId(targetPid);
    try {
      const [det, cv] = await Promise.all([
        api(`/projects/${key(targetPid)}`, {signal}),
        api(`/projects/${key(targetPid)}/canvas`, {signal}),
      ]);
      if (seq !== loadSeq || signal.aborted) return;
      detail = det;
      canvasData = cv;
      activeJob = det.active_job || null;
      const totalSheets = Math.max((cv.per_sheet || []).length, cv.metrics?.sheets || 0, 1);
      if (activeSheet > totalSheets) activeSheet = 1;
      if (fit) {
        selectedPlacement = null;
        highlightUid = '';
        selectedUids.clear();
        overviewMode = false;
      }
      populatePresetDropdown();
      syncStockForm();
      nestCanvas.setHighlightUid(highlightUid);
      nestCanvas.setData(canvasData, activeSheet, {fit});
      renderAllPanels();
    } catch (err) {
      if (err?.name !== 'AbortError') showError(err);
    }
  }

  async function startSolve() {
    if (!detail) return;
    const stepRaw = $('#s-angle-step', root).value;
    const payload = {
      use_locks: $('#s-use-locks', root).checked,
      allow_hole_nesting: $('#s-hole', root).checked,
      free_angle_step: stepRaw ? Number(stepRaw) : null,
      label: ($('#s-label', root).value || '').trim(),
    };
    const job = await post(`/projects/${key(detail.id)}/solve`, payload);
    activeJob = job;
    renderJobStrip();
    notify('已提交排样优化任务', 'green');
    ctx.refresh('health').catch(() => {});
  }

  async function rotateSelected() {
    if (!detail || !canvasData || !selectedPlacement || canvasData.stale) return;
    const pl = (canvasData.placements || []).find(
      p => p.uid === selectedPlacement.uid && p.copy === selectedPlacement.copy && p.sheet === selectedPlacement.sheet
    );
    if (!pl) return;
    const partDetail = (detail.parts || []).find(p => p.uid === pl.uid);
    const angles = Array.isArray(partDetail?.angles) && partDetail.angles.length ? partDetail.angles : [0, 90, 180, 270];
    if (angles.length <= 1) {
      notify('该零件仅允许固定方向，无法旋转。', 'orange');
      return;
    }
    const idx = angles.indexOf(pl.angle);
    const nextAngle = angles[(idx + 1) % angles.length];
    try {
      canvasData = await post(`/projects/${key(detail.id)}/placements/transform`, {
        uid: pl.uid,
        copy: Math.round(pl.copy),
        sheet: Math.round(pl.sheet),
        angle: Math.round(nextAngle),
        lock_after: true,
      });
      nestCanvas.setData(canvasData, activeSheet);
      nestCanvas.setSelected(selectedPlacement);
      renderAllPanels();
    } catch (err) {
      showError(err);
    }
  }

  function syncLocks(nextLocks) {
    if (!canvasData) return;
    canvasData.locks = Array.isArray(nextLocks) ? nextLocks : [];
    const lockSet = new Set(canvasData.locks.map(([u, c]) => `${u}#${c}`));
    for (const pl of (canvasData.placements || [])) {
      pl.locked = lockSet.has(`${pl.uid}#${pl.copy}`);
    }
  }

  async function toggleSelectedLock() {
    if (!detail || !canvasData || !selectedPlacement || canvasData.stale) return;
    try {
      const out = await post(`/projects/${key(detail.id)}/locks`, {
        action: 'toggle',
        uid: selectedPlacement.uid,
        copy: Math.round(selectedPlacement.copy),
      });
      syncLocks(out.locks);
      nestCanvas.setData(canvasData, activeSheet);
      nestCanvas.setSelected(selectedPlacement);
      renderAllPanels();
    } catch (err) {
      showError(err);
    }
  }

  function openImportPartsModal(preloadedFiles = null) {
    if (!detail) return;
    const dlg = dialog('导入 CAD 图纸 / 位图照片', `
      <form id="imp-form" style="display:flex;flex-direction:column;gap:11px">
        <p class="form-error" hidden></p>
        <div class="callout">
          ${icon('info', 15)}
          <span>支持 <b>SVG / DXF</b> 矢量轮廓与 <b>PNG / JPG / BMP / TIFF</b> 位图照片。若位图缺少 DPI 或需统一成品尺寸，请填写下方目标毫米尺寸（R01 尺寸可信规范）。</span>
        </div>
        <div class="field">
          <label for="imp-files">选择文件（可多选）</label>
          <input id="imp-files" type="file" class="input" style="padding-top:4px;height:auto" multiple
            accept=".svg,.dxf,.png,.jpg,.jpeg,.bmp,.tif,.tiff">
          <small id="imp-file-hint" style="color:var(--ink-muted);font-size:11.5px"></small>
        </div>
        <div class="field-grid cols-3">
          <div class="field">
            <label for="imp-w">目标宽度 (mm，可选)</label>
            <input id="imp-w" type="number" step="0.1" min="0.1" class="input mono" placeholder="按原图/DPI">
          </div>
          <div class="field">
            <label for="imp-h">目标高度 (mm，可选)</label>
            <input id="imp-h" type="number" step="0.1" min="0.1" class="input mono" placeholder="按原图/DPI">
          </div>
          <div class="field">
            <label for="imp-fit">比例不符处理</label>
            <select id="imp-fit" class="select">
              <option value="contain">留白完整保留 (contain)</option>
              <option value="cover">居中裁切铺满 (cover)</option>
            </select>
          </div>
        </div>
        <div class="modal-actions">
          <button type="button" class="btn" data-act="cancel">取消</button>
          <button type="submit" class="btn primary">${icon('upload', 13)}<span>导入到当前工程</span></button>
        </div>
      </form>`);

    let droppedList = preloadedFiles ? Array.from(preloadedFiles) : null;
    const hintEl = $('#imp-file-hint', dlg);
    if (droppedList && droppedList.length) {
      hintEl.textContent = `已拖入 ${droppedList.length} 个文件：${droppedList.map(f => f.name).slice(0, 4).join('、')}${droppedList.length > 4 ? '…' : ''}`;
    }
    $('#imp-files', dlg).addEventListener('change', () => {
      droppedList = null;
      hintEl.textContent = '';
    });

    $('#imp-form', dlg).onsubmit = async e => {
      e.preventDefault();
      const form = e.currentTarget;
      const files = droppedList || Array.from($('#imp-files', form).files || []);
      if (!files.length) {
        formError(form, new Error('请先选择至少一个图纸或图片文件。'));
        return;
      }
      const fd = new FormData();
      for (const f of files) fd.append('files', f);
      const wVal = $('#imp-w', form).value.trim();
      const hVal = $('#imp-h', form).value.trim();
      if (wVal || hVal) {
        const w = Number(wVal), h = Number(hVal);
        if (!(w > 0 && h > 0)) {
          formError(form, new Error('若指定目标尺寸，请同时填写大于 0 的宽度和高度。'));
          return;
        }
        fd.append('width_mm', String(w));
        fd.append('height_mm', String(h));
      }
      fd.append('fit', $('#imp-fit', form).value);

      const submitBtn = $('button[type="submit"]', form);
      await busy(submitBtn, async () => {
        try {
          const res = await upload(`/projects/${key(detail.id)}/parts/import`, fd);
          dlg.close();
          notify(`已成功导入 ${res.added} 种零件`, 'green');
          if (res.warnings?.length) {
            notify(res.warnings[0], 'orange');
          }
          await loadProject(detail.id, {fit: false});
          ctx.refresh('projects').catch(() => {});
        } catch (err) {
          formError(form, err);
        }
      });
    };
  }

  function openAddParametricModal() {
    if (!detail) return;
    const dlg = dialog('参数化生成标准零件', `
      <form id="part-form" style="display:flex;flex-direction:column;gap:11px">
        <p class="form-error" hidden></p>
        <div class="field-grid">
          <div class="field">
            <label for="pf-kind">几何类型</label>
            <select id="pf-kind" class="select">
              <option value="rect">矩形板件 (rect)</option>
              <option value="l_shape">L 形凹角件 (l_shape)</option>
              <option value="frame">带内孔方框 (frame)</option>
            </select>
          </div>
          <div class="field">
            <label for="pf-name">零件名称</label>
            <input id="pf-name" class="input" value="标准件" maxlength="120" required>
          </div>
        </div>
        <div class="field-grid cols-3">
          <div class="field">
            <label for="pf-w">宽度 (mm)</label>
            <input id="pf-w" type="number" step="0.5" min="1" class="input mono" value="120" required>
          </div>
          <div class="field">
            <label for="pf-h">高度 (mm)</label>
            <input id="pf-h" type="number" step="0.5" min="1" class="input mono" value="80" required>
          </div>
          <div class="field">
            <label for="pf-qty">数量 (件)</label>
            <input id="pf-qty" type="number" step="1" min="1" max="10000" class="input mono" value="4" required>
          </div>
        </div>
        <div class="field-grid" id="pf-l-extra" hidden>
          <div class="field">
            <label for="pf-aw">L 形竖臂宽 (mm)</label>
            <input id="pf-aw" type="number" step="0.5" min="1" class="input mono" value="45">
          </div>
          <div class="field">
            <label for="pf-ah">L 形横臂高 (mm)</label>
            <input id="pf-ah" type="number" step="0.5" min="1" class="input mono" value="35">
          </div>
        </div>
        <div class="field" id="pf-frame-extra" hidden>
          <label for="pf-hm">方框边框宽度 (mm)</label>
          <input id="pf-hm" type="number" step="0.5" min="1" class="input mono" value="18">
        </div>
        <div class="field">
          <label for="pf-angles">允许旋转角度（逗号分隔整数）</label>
          <input id="pf-angles" class="input mono" value="0, 90, 180, 270">
          <div style="display:flex;gap:4px;flex-wrap:wrap;margin-top:4px">
            ${ANGLE_PRESETS.map(ap => `<button type="button" class="btn xs" data-ap="${esc(ap.value)}">${esc(ap.label)}</button>`).join('')}
          </div>
        </div>
        <div class="modal-actions">
          <button type="button" class="btn" data-act="cancel">取消</button>
          <button type="submit" class="btn primary">${icon('plus', 13)}<span>添加到零件清单</span></button>
        </div>
      </form>`);

    const kindSel = $('#pf-kind', dlg);
    const syncExtras = () => {
      const k = kindSel.value;
      $('#pf-l-extra', dlg).hidden = k !== 'l_shape';
      $('#pf-frame-extra', dlg).hidden = k !== 'frame';
    };
    kindSel.onchange = syncExtras;
    syncExtras();

    dlg.addEventListener('click', e => {
      const ap = e.target.closest('[data-ap]');
      if (ap) $('#pf-angles', dlg).value = ap.dataset.ap;
    });

    $('#part-form', dlg).onsubmit = async e => {
      e.preventDefault();
      const form = e.currentTarget;
      const kind = kindSel.value;
      const body = {
        kind,
        name: $('#pf-name', form).value.trim() || '标准件',
        width: Number($('#pf-w', form).value),
        height: Number($('#pf-h', form).value),
        qty: Math.max(1, Math.round(Number($('#pf-qty', form).value))),
        angles: parseAnglesText($('#pf-angles', form).value),
      };
      if (kind === 'l_shape') {
        body.arm_width = Number($('#pf-aw', form).value);
        body.arm_height = Number($('#pf-ah', form).value);
      } else if (kind === 'frame') {
        body.hole_margin = Number($('#pf-hm', form).value);
      }
      const btn = $('button[type="submit"]', form);
      await busy(btn, async () => {
        try {
          await post(`/projects/${key(detail.id)}/parts`, body);
          dlg.close();
          notify(`已添加零件「${body.name}」`, 'green');
          await loadProject(detail.id, {fit: false});
          ctx.refresh('projects').catch(() => {});
        } catch (err) {
          formError(form, err);
        }
      });
    };
  }

  function openBatchEditModal(uids) {
    if (!detail || !uids.length) return;
    const single = uids.length === 1 ? (detail.parts || []).find(p => p.uid === uids[0]) : null;
    const dlg = dialog(single ? `编辑零件 · ${single.name}` : `批量编辑 ${uids.length} 种零件`, `
      <form id="batch-form" style="display:flex;flex-direction:column;gap:11px">
        <p class="form-error" hidden></p>
        ${single ? `<div class="field">
          <label for="bf-name">零件名称</label>
          <input id="bf-name" class="input" value="${esc(single.name)}" maxlength="120" required>
        </div>` : ''}
        <div class="field">
          <label for="bf-qty">数量（留空则不修改）</label>
          <input id="bf-qty" type="number" step="1" min="1" max="10000" class="input mono" value="${single ? single.qty : ''}" placeholder="保持各自原数量">
        </div>
        <div class="field">
          <label for="bf-angles">允许旋转角度（留空则不修改）</label>
          <input id="bf-angles" class="input mono" value="${single ? (single.angles || [0, 90, 180, 270]).join(', ') : ''}" placeholder="例如：0, 90, 180, 270">
          <div style="display:flex;gap:4px;flex-wrap:wrap;margin-top:4px">
            ${ANGLE_PRESETS.map(ap => `<button type="button" class="btn xs" data-ap="${esc(ap.value)}">${esc(ap.label)}</button>`).join('')}
          </div>
        </div>
        <div class="modal-actions">
          <button type="button" class="btn" data-act="cancel">取消</button>
          <button type="submit" class="btn primary">保存修改</button>
        </div>
      </form>`);

    dlg.addEventListener('click', e => {
      const ap = e.target.closest('[data-ap]');
      if (ap) $('#bf-angles', dlg).value = ap.dataset.ap;
    });

    $('#batch-form', dlg).onsubmit = async e => {
      e.preventDefault();
      const form = e.currentTarget;
      const body = {uids};
      if (single) {
        const nameVal = $('#bf-name', form).value.trim();
        if (nameVal) body.name = nameVal;
      }
      const qtyRaw = $('#bf-qty', form).value.trim();
      if (qtyRaw) body.qty = Math.max(1, Math.round(Number(qtyRaw)));
      const angRaw = $('#bf-angles', form).value.trim();
      if (angRaw) body.angles = parseAnglesText(angRaw);

      if (body.qty == null && body.angles == null && !body.name) {
        dlg.close();
        return;
      }
      const btn = $('button[type="submit"]', form);
      await busy(btn, async () => {
        try {
          await patch(`/projects/${key(detail.id)}/parts/batch`, body);
          dlg.close();
          selectedUids.clear();
          notify('零件参数已更新', 'green');
          await loadProject(detail.id, {fit: false});
          ctx.refresh('projects').catch(() => {});
        } catch (err) {
          formError(form, err);
        }
      });
    };
  }

  // Event Wiring
  $('#btn-collapse-left', root).onclick = () => { leftCollapsed = true; applyDockState(); };
  $('#btn-expand-left', root).onclick = () => { leftCollapsed = false; applyDockState(); };
  $('#btn-collapse-right', root).onclick = () => { rightCollapsed = true; applyDockState(); };
  $('#btn-toggle-right', root).onclick = () => { rightCollapsed = !rightCollapsed; applyDockState(); };

  $('#btn-import-parts', root).onclick = () => openImportPartsModal();
  $('#btn-add-part', root).onclick = () => openAddParametricModal();

  $('#bom-search', root).addEventListener('input', e => {
    bomSearch = e.target.value;
    renderBomList();
  });

  $('#bom-filter-pills', root).addEventListener('click', e => {
    const btn = e.target.closest('[data-bfilter]');
    if (!btn) return;
    bomFilter = btn.dataset.bfilter;
    for (const b of $$('[data-bfilter]', root)) b.classList.toggle('active', b === btn);
    renderBomList();
  });

  $('#bom-select-all', root).addEventListener('change', e => {
    const checked = e.target.checked;
    const rows = $$('[data-check-uid]', $('#bom-list', root));
    for (const cb of rows) {
      if (checked) selectedUids.add(cb.dataset.checkUid);
      else selectedUids.delete(cb.dataset.checkUid);
    }
    renderBomList();
  });

  $('#btn-batch-edit', root).onclick = () => openBatchEditModal(Array.from(selectedUids));
  $('#btn-batch-clear', root).onclick = () => { selectedUids.clear(); renderBomList(); };

  // BOM list interactions (delegated)
  $('#bom-list', root).addEventListener('click', async e => {
    if (!detail) return;
    const cb = e.target.closest('[data-check-uid]');
    if (cb) {
      e.stopPropagation();
      if (cb.checked) selectedUids.add(cb.dataset.checkUid);
      else selectedUids.delete(cb.dataset.checkUid);
      renderBomList();
      return;
    }

    const qBtn = e.target.closest('[data-qty-delta]');
    if (qBtn) {
      e.stopPropagation();
      const uid = qBtn.closest('[data-qty-uid]').dataset.qtyUid;
      const part = (detail.parts || []).find(p => p.uid === uid);
      if (!part) return;
      const nextQty = Math.max(1, part.qty + Number(qBtn.dataset.qtyDelta));
      if (nextQty === part.qty) return;
      await busy(qBtn, async () => {
        await patch(`/projects/${key(detail.id)}/parts/batch`, {uids: [uid], qty: nextQty});
        await loadProject(detail.id, {fit: false});
        ctx.refresh('projects').catch(() => {});
      });
      return;
    }

    const editBtn = e.target.closest('[data-edit-uid]');
    if (editBtn) {
      e.stopPropagation();
      openBatchEditModal([editBtn.dataset.editUid]);
      return;
    }

    const delBtn = e.target.closest('[data-del-uid]');
    if (delBtn) {
      e.stopPropagation();
      const uid = delBtn.dataset.delUid;
      const part = (detail.parts || []).find(p => p.uid === uid);
      const ok = await confirmBox('删除零件', `确定从工程中删除「${part?.name || uid}」？修改后原方案将标记为参数已变更。`, '确认删除', true);
      if (!ok) return;
      await busy(delBtn, async () => {
        await del(`/projects/${key(detail.id)}/parts/${key(uid)}`);
        selectedUids.delete(uid);
        if (highlightUid === uid) highlightUid = '';
        notify('已删除零件', 'green');
        await loadProject(detail.id, {fit: false});
        ctx.refresh('projects').catch(() => {});
      });
      return;
    }

    const row = e.target.closest('[data-bom-uid]');
    if (row) {
      const uid = row.dataset.bomUid;
      highlightUid = highlightUid === uid ? '' : uid;
      nestCanvas.setHighlightUid(highlightUid);
      // Jump to first sheet containing this part if not on active sheet
      if (highlightUid && canvasData?.placements) {
        const onCurrent = canvasData.placements.some(p => p.uid === highlightUid && p.sheet === activeSheet);
        if (!onCurrent) {
          const first = canvasData.placements.find(p => p.uid === highlightUid);
          if (first) {
            overviewMode = false;
            activeSheet = first.sheet;
            nestCanvas.setSheet(activeSheet);
            renderSheetStrip();
            renderOverview();
          }
        }
      }
      renderBomList();
    }
  });

  // Sheet filmstrip & overview interactions
  $('#sheet-strip', root).addEventListener('click', e => {
    const ov = e.target.closest('#btn-overview');
    if (ov) {
      overviewMode = !overviewMode;
      renderSheetStrip();
      renderOverview();
      renderSelectionInspector();
      return;
    }
    const pillBtn = e.target.closest('[data-sheet]');
    if (pillBtn) {
      overviewMode = false;
      activeSheet = Number(pillBtn.dataset.sheet);
      selectedPlacement = null;
      nestCanvas.setSheet(activeSheet);
      renderAllPanels();
    }
  });

  $('#overview-wrap', root).addEventListener('click', e => {
    const card = e.target.closest('[data-ov-sheet]');
    if (!card) return;
    overviewMode = false;
    activeSheet = Number(card.dataset.ovSheet);
    nestCanvas.setSheet(activeSheet, {fit: true});
    renderAllPanels();
  });

  // Canvas toolbar controls
  $('#tool-select', root).onclick = () => setToolMode('select');
  $('#tool-measure', root).onclick = () => setToolMode(toolMode === 'measure' ? 'select' : 'measure');
  $('#btn-measure-clear', root).onclick = () => nestCanvas.clearMeasure();
  $('#btn-measure-exit', root).onclick = () => setToolMode('select');

  $('#btn-zoom-in', root).onclick = () => nestCanvas.zoomBy(1.22);
  $('#btn-zoom-out', root).onclick = () => nestCanvas.zoomBy(1 / 1.22);
  $('#btn-zoom-fit', root).onclick = () => nestCanvas.fitToView();
  $('#btn-zoom-11', root).onclick = () => nestCanvas.resetOneToOne();

  // Layers popover
  const layersPop = $('#layers-popover', root);
  $('#btn-layers', root).onclick = e => {
    e.stopPropagation();
    layersOpen = !layersOpen;
    layersPop.hidden = !layersOpen;
    $('#btn-layers', root).classList.toggle('active', layersOpen);
  };
  layersPop.addEventListener('change', e => {
    const cb = e.target.closest('[data-layer]');
    if (!cb) return;
    layers[cb.dataset.layer] = cb.checked;
    nestCanvas.setOptions({[cb.dataset.layer]: cb.checked});
  });

  // Floating selection coordinate inspector events
  $('#sel-inspector', root).addEventListener('click', async e => {
    if (!detail || !selectedPlacement) return;
    if (e.target.closest('[data-sel-close]')) {
      selectedPlacement = null;
      nestCanvas.setSelected(null);
      renderSelectionInspector();
      return;
    }
    if (e.target.closest('[data-sel-lock]')) {
      await toggleSelectedLock();
      return;
    }
    if (e.target.closest('[data-sel-rotate]')) {
      await rotateSelected();
      return;
    }
    if (e.target.closest('[data-nudge-step]')) {
      nudgeStep = nudgeStep === 1 ? 0.5 : (nudgeStep === 0.5 ? 5 : 1);
      renderSelectionInspector();
      return;
    }
    const angBtn = e.target.closest('[data-sel-angle]');
    if (angBtn) {
      const targetAngle = Number(angBtn.dataset.selAngle);
      try {
        canvasData = await post(`/projects/${key(detail.id)}/placements/transform`, {
          uid: selectedPlacement.uid,
          copy: Math.round(selectedPlacement.copy),
          sheet: Math.round(selectedPlacement.sheet),
          angle: Math.round(targetAngle),
          lock_after: true,
        });
        nestCanvas.setData(canvasData, activeSheet);
        nestCanvas.setSelected(selectedPlacement);
        renderAllPanels();
      } catch (err) { showError(err); }
      return;
    }
    const nudgeBtn = e.target.closest('[data-nudge]');
    if (nudgeBtn) {
      const [nx, ny] = nudgeBtn.dataset.nudge.split(',').map(Number);
      try {
        canvasData = await post(`/projects/${key(detail.id)}/placements/transform`, {
          uid: selectedPlacement.uid,
          copy: Math.round(selectedPlacement.copy),
          sheet: Math.round(selectedPlacement.sheet),
          dx: Number((nx * nudgeStep).toFixed(2)),
          dy: Number((ny * nudgeStep).toFixed(2)),
          lock_after: true,
        });
        nestCanvas.setData(canvasData, activeSheet);
        nestCanvas.setSelected(selectedPlacement);
        renderAllPanels();
      } catch (err) { showError(err); }
    }
  });

  $('#sel-inspector', root).addEventListener('change', async e => {
    const sel = e.target.closest('#sel-angle-select');
    if (!sel || !detail || !selectedPlacement) return;
    try {
      canvasData = await post(`/projects/${key(detail.id)}/placements/transform`, {
        uid: selectedPlacement.uid,
        copy: Math.round(selectedPlacement.copy),
        sheet: Math.round(selectedPlacement.sheet),
        angle: Math.round(Number(sel.value)),
        lock_after: true,
      });
      nestCanvas.setData(canvasData, activeSheet);
      nestCanvas.setSelected(selectedPlacement);
      renderAllPanels();
    } catch (err) { showError(err); }
  });

  $('#sel-inspector', root).addEventListener('submit', async e => {
    if (e.target.id !== 'sel-coord-form' || !detail || !selectedPlacement) return;
    e.preventDefault();
    const x = Number($('#sel-x', e.target).value);
    const y = Number($('#sel-y', e.target).value);
    if (!Number.isFinite(x) || !Number.isFinite(y)) return;
    try {
      canvasData = await post(`/projects/${key(detail.id)}/placements/transform`, {
        uid: selectedPlacement.uid,
        copy: Math.round(selectedPlacement.copy),
        sheet: Math.round(selectedPlacement.sheet),
        x, y,
        lock_after: true,
      });
      nestCanvas.setData(canvasData, activeSheet);
      nestCanvas.setSelected(selectedPlacement);
      renderAllPanels();
      notify(`已精确定位至 (${x}, ${y}) mm`, 'green');
    } catch (err) { showError(err); }
  });

  // Right dock accordions
  root.addEventListener('click', e => {
    const hdr = e.target.closest('[data-toggle-card]');
    if (hdr) {
      hdr.closest('.insp-card').classList.toggle('collapsed');
    }
  });

  // Preset quick fill
  $('#p-preset', root).addEventListener('change', e => {
    const pr = ctx.presets.find(p => p.id === e.target.value);
    if (!pr) return;
    const form = $('#stock-form', root);
    $('#p-width', form).value = pr.width;
    $('#p-height', form).value = pr.height;
    $('#p-margin', form).value = pr.margin;
    $('#p-gap', form).value = pr.gap;
    $('#p-sheets', form).value = pr.sheets || 1;
    $('#p-price', form).value = pr.unit_price_m2 ?? 0;
    $('#p-hole', form).checked = Boolean(pr.allow_hole_nesting);
    notify(`已填充「${pr.name}」参数，请点击「保存板材与约束参数」生效`, 'blue');
  });

  // Save stock params (strict exact ProjectFields keys)
  $('#stock-form', root).onsubmit = async e => {
    e.preventDefault();
    if (!detail) return;
    const form = e.currentTarget;
    const body = {
      width: Number($('#p-width', form).value),
      height: Number($('#p-height', form).value),
      margin: Number($('#p-margin', form).value),
      gap: Number($('#p-gap', form).value),
      sheets: Math.max(1, Math.round(Number($('#p-sheets', form).value))),
      unit_price_m2: Number($('#p-price', form).value),
      allow_hole_nesting: $('#p-hole', form).checked,
    };
    const prId = $('#p-preset', root).value;
    const pr = prId ? ctx.presets.find(p => p.id === prId) : null;
    if (pr) {
      body.material = pr.material;
      body.thickness_mm = pr.thickness_mm;
    }
    await busy($('#btn-save-stock', form), async () => {
      await patch(`/projects/${key(detail.id)}`, body);
      $('#p-preset', root).value = '';
      notify('板材与排样约束已保存', 'green');
      await loadProject(detail.id, {fit: true});
      ctx.refresh('projects').catch(() => {});
    });
  };

  // Locks quick actions
  $('#btn-lock-all', root).onclick = e => busy(e.currentTarget, async () => {
    if (!detail) return;
    const out = await post(`/projects/${key(detail.id)}/locks`, {action: 'lock_all'});
    syncLocks(out.locks);
    nestCanvas.setData(canvasData, activeSheet);
    renderAllPanels();
    notify(`已锁定全部 ${out.locks.length} 件`, 'green');
  });

  $('#btn-lock-clear', root).onclick = e => busy(e.currentTarget, async () => {
    if (!detail) return;
    const out = await post(`/projects/${key(detail.id)}/locks`, {action: 'clear'});
    syncLocks(out.locks);
    nestCanvas.setData(canvasData, activeSheet);
    renderAllPanels();
    notify('已清空全部零件锁定', 'green');
  });

  // Solve & Cancel
  $('#btn-solve', root).onclick = e => busy(e.currentTarget, startSolve);
  $('#btn-ribbon-solve', root).onclick = e => busy(e.currentTarget, startSolve);
  $('#btn-job-cancel', root).onclick = e => busy(e.currentTarget, async () => {
    if (!activeJob) return;
    await post(`/jobs/${key(activeJob.job_id || activeJob.id)}/cancel`, {});
    notify('已取消排样任务', 'orange');
    ctx.refresh('health').catch(() => {});
  });

  // Export panel clicks
  $('#export-body', root).addEventListener('change', e => {
    if (e.target.id === 'chk-partial-export') {
      partialExport = e.target.checked;
    }
  });

  $('#export-body', root).addEventListener('click', async e => {
    const btn = e.target.closest('[data-export-fmt]');
    if (!btn || !detail) return;
    const fmt = btn.dataset.exportFmt;
    const unplacedCount = (canvasData?.unplaced || []).length;
    if (unplacedCount > 0 && fmt !== 'nest' && !partialExport) {
      const ok = await confirmBox(
        '确认含未排件导出',
        `当前方案尚有 ${unplacedCount} 件未排入板材。按 R06 规范，部分排完导出将自动附带缺件清单 CSV，确认继续导出？`,
        '确认导出',
      );
      if (!ok) return;
      partialExport = true;
      const chk = $('#chk-partial-export', root);
      if (chk) chk.checked = true;
    }
    await busy(btn, async () => {
      const payload = {format: fmt, partial: Boolean(partialExport)};
      if (canvasData?.plan_id) payload.plan_id = canvasData.plan_id;
      const rec = await post(`/projects/${key(detail.id)}/exports`, payload);
      triggerDownloadUrl(rec.download_url, rec.filename);
      notify(`已生成 ${fmt.toUpperCase()}（SHA-256: ${String(rec.sha256 || '').slice(0, 10)}…）`, 'green', '#sheets?tab=exports', '查看台账');
    });
  });

  // Close layers popover on outside click
  const onDocClick = e => {
    if (layersOpen && !e.target.closest('.layers-wrap')) {
      layersOpen = false;
      layersPop.hidden = true;
      $('#btn-layers', root).classList.remove('active');
    }
  };
  document.addEventListener('click', onDocClick, {signal});

  // Global Studio CAD keyboard shortcuts
  const onKeyDown = e => {
    if (isTyping(e)) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key.toLowerCase();
    if (k === 'v') { setToolMode('select'); }
    else if (k === 'm') { setToolMode('measure'); }
    else if (k === 'f') { nestCanvas.fitToView(); }
    else if (k === 'r') { rotateSelected(); }
    else if (k === 'l') { toggleSelectedLock(); }
    else if (k === 'escape') {
      if (toolMode === 'measure') setToolMode('select');
      else if (overviewMode) { overviewMode = false; renderSheetStrip(); renderOverview(); renderSelectionInspector(); }
      else if (selectedPlacement) { selectedPlacement = null; nestCanvas.setSelected(null); renderSelectionInspector(); }
    }
  };
  window.addEventListener('keydown', onKeyDown, {signal});

  // Drag & Drop onto Studio (drawings, images, or .nest archive)
  const dropOverlay = $('#studio-drop-overlay', root);
  let dragDepth = 0;
  const onDragEnter = e => {
    if (!e.dataTransfer?.types?.includes('Files')) return;
    e.preventDefault();
    dragDepth++;
    dropOverlay.hidden = false;
  };
  const onDragOver = e => {
    if (!e.dataTransfer?.types?.includes('Files')) return;
    e.preventDefault();
  };
  const onDragLeave = () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) dropOverlay.hidden = true;
  };
  const onDrop = async e => {
    if (!e.dataTransfer?.files?.length) return;
    e.preventDefault();
    dragDepth = 0;
    dropOverlay.hidden = true;
    const files = Array.from(e.dataTransfer.files);
    const nestFile = files.find(f => f.name.toLowerCase().endsWith('.nest'));
    if (nestFile) {
      const fd = new FormData();
      fd.append('file', nestFile);
      try {
        const created = await upload('/projects/import-nest', fd);
        notify(`已导入工程「${created.name}」`, 'green');
        await ctx.refresh('projects');
        await loadProject(created.id, {fit: true});
      } catch (err) { showError(err); }
      return;
    }
    openImportPartsModal(files);
  };
  studioEl.addEventListener('dragenter', onDragEnter, {signal});
  studioEl.addEventListener('dragover', onDragOver, {signal});
  studioEl.addEventListener('dragleave', onDragLeave, {signal});
  studioEl.addEventListener('drop', onDrop, {signal});

  // Initial load
  const initialPid = ctx.params.get('project') || ctx.pickDefaultProjectId();
  loadProject(initialPid, {fit: true});

  return {
    update(kind, payload) {
      if (kind === 'theme') {
        nestCanvas.render();
        renderBomList();
        if (overviewMode) renderOverview();
      } else if (kind === 'presets') {
        populatePresetDropdown();
      } else if (kind === 'project_switched') {
        activeSheet = 1;
        loadProject(payload, {fit: true});
      } else if (kind === 'ws' && payload) {
        if (payload.kind === 'job_progress') {
          const job = payload.job || payload;
          if (detail && job.project_id === detail.id) {
            activeJob = job;
            renderJobStrip();
          }
        } else if (payload.kind === 'job_done') {
          const job = payload.job || payload;
          if (detail && job.project_id === detail.id) {
            activeJob = null;
            renderJobStrip();
            if (job.status === 'completed') {
              notify('排样优化完成，已自动更新画布', 'green');
              loadProject(detail.id, {fit: false});
            } else if (job.status === 'failed') {
              notify(`求解失败：${job.error || '请检查参数'}`, 'red');
            } else if (job.status === 'cancelled') {
              notify('求解任务已取消', 'orange');
            }
          }
        } else if (payload.kind === 'project_updated' && detail && payload.project_id === detail.id) {
          loadProject(detail.id, {fit: false});
        }
      }
    },
    destroy() {
      nestCanvas.destroy();
    },
  };
}
