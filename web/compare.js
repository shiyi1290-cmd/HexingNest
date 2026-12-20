import {icon} from './icons.js';
import {
  $, $$, esc, key, api, post, triggerDownloadUrl,
  fmtMm, fmtDim, fmtArea, fmtPct, pctValue, fmtYuan, fmtDuration, dateTime,
  reviewPill, pill, dialog, notify, showError, busy, formError, empty,
} from './ui.js';
import {NestCanvas} from './canvas.js';

function deltaFmt(val, unit = '', digits = 1, invertGood = false) {
  if (val == null || !Number.isFinite(val)) return {text: '—', cls: ''};
  if (Math.abs(val) < 1e-4) return {text: `0${unit}`, cls: ''};
  const sign = val > 0 ? '+' : '';
  const str = digits === 0 ? `${sign}${Math.round(val)}${unit}` : `${sign}${val.toFixed(digits)}${unit}`;
  const isGood = invertGood ? val < 0 : val > 0;
  return {text: str, cls: isGood ? 'better' : 'worse'};
}

export function mountCompare(ctx, signal) {
  const root = ctx.root;

  let projectId = ctx.params.get('project') || ctx.pickDefaultProjectId();
  let projectPlans = [];
  let allPlans = [];
  let planAId = '';
  let planBId = '';
  let canvasDataA = null;
  let canvasDataB = null;
  let sheetA = 1;
  let sheetB = 1;
  let syncPanZoom = true;
  let syncingCam = false;

  // History table filters
  let scopeAll = false;
  let reviewFilter = 'all';
  let searchQ = '';

  root.innerHTML = `
    <div class="page">
      <div class="page-head">
        <div class="page-head-title">
          <h1>方案对比与复核实验室</h1>
          <p>并排比对板数、紧致利用率、废料与孔内套料表现，严格遵循 R07 口径核算材料节省额。</p>
        </div>
        <div class="page-head-acts">
          <label class="check-label" style="padding:0 6px">
            <input type="checkbox" id="cmp-sync" checked>
            <span>同步缩放与平移</span>
          </label>
          <button type="button" class="btn sm" id="cmp-fit-both">${icon('fit', 13)}<span>同时适应视图</span></button>
          <button type="button" class="btn sm" id="cmp-swap">${icon('compare', 13)}<span>互换 A / B</span></button>
          <a class="btn primary sm" id="cmp-open-studio" href="#studio">${icon('studio', 13)}<span>回到排样画布</span></a>
        </div>
      </div>

      <!-- Selector Bar -->
      <div class="compare-selector-bar">
        <div class="field">
          <label for="cmp-project">对比工程</label>
          <select id="cmp-project" class="select"></select>
        </div>
        <div class="field">
          <label for="cmp-plan-a">方案 A（基准参考）</label>
          <select id="cmp-plan-a" class="select"></select>
        </div>
        <div class="field">
          <label for="cmp-plan-b">方案 B（候选对比）</label>
          <select id="cmp-plan-b" class="select"></select>
        </div>
        <button type="button" class="btn" id="cmp-refresh">${icon('refresh', 14)}<span>刷新</span></button>
      </div>

      <!-- R07 Compliance Savings Banner -->
      <div id="cmp-r07-banner"></div>

      <!-- Hero Delta Strip -->
      <div class="compare-hero-grid" id="cmp-delta-grid"></div>

      <!-- Synced Dual-Sheet Canvas Preview -->
      <div class="dual-canvas-grid">
        <section class="dual-pane">
          <div class="dual-pane-head" id="pane-head-a"></div>
          <div class="dual-sheet-pills" id="pane-sheets-a"></div>
          <div class="dual-canvas-box"><canvas id="cmp-canvas-a"></canvas></div>
        </section>
        <section class="dual-pane">
          <div class="dual-pane-head" id="pane-head-b"></div>
          <div class="dual-sheet-pills" id="pane-sheets-b"></div>
          <div class="dual-canvas-box"><canvas id="cmp-canvas-b"></canvas></div>
        </section>
      </div>

      <!-- Per-Sheet Stacked Utilization Bars -->
      <section class="panel">
        <div class="panel-head">
          <h2>${icon('layers', 15)}<span>逐板利用率与余料分布对照</span></h2>
          <div class="bar-legend">
            <span><i class="bar-legend-dot" style="background:var(--accent)"></i>已排零件面积</span>
            <span><i class="bar-legend-dot" style="background:rgba(15,118,110,0.28);border:1px dashed var(--accent)"></i>右侧规整余料</span>
            <span><i class="bar-legend-dot" style="background:var(--copper-border)"></i>边角废料</span>
          </div>
        </div>
        <div class="panel-body">
          <div class="sheet-bars-grid" id="cmp-sheet-bars"></div>
        </div>
      </section>

      <!-- Saved Plan History Table -->
      <section class="panel">
        <div class="panel-head">
          <h2>${icon('audit', 15)}<span>历史方案与复核台账</span></h2>
          <div class="toolbar-inline">
            <div class="filter-pills" id="cmp-scope-pills">
              <button type="button" class="filter-pill active" data-scope="project">当前工程</button>
              <button type="button" class="filter-pill" data-scope="all">全部工程方案</button>
            </div>
            <div class="filter-pills" id="cmp-review-pills">
              <button type="button" class="filter-pill active" data-rstatus="all">全部</button>
              <button type="button" class="filter-pill" data-rstatus="unreviewed">未复核</button>
              <button type="button" class="filter-pill" data-rstatus="approved">推荐采用</button>
              <button type="button" class="filter-pill" data-rstatus="rejected">已弃用</button>
            </div>
            <div class="search-box" style="width:190px">
              ${icon('search', 13)}
              <input type="search" id="cmp-search" class="input sm" placeholder="搜索标签、批注…">
            </div>
          </div>
        </div>
        <div class="table-wrap" style="border:none;border-radius:0 0 var(--radius-md) var(--radius-md)">
          <table class="data-table">
            <thead>
              <tr>
                <th>方案标签</th>
                <th>工程 / 版本</th>
                <th class="num-col">板数</th>
                <th class="num-col">紧致密度</th>
                <th class="num-col">废料</th>
                <th class="num-col">套孔</th>
                <th class="num-col">未排</th>
                <th class="num-col">耗时</th>
                <th>复核状态</th>
                <th style="text-align:right">操作</th>
              </tr>
            </thead>
            <tbody id="cmp-table-body"></tbody>
          </table>
        </div>
      </section>
    </div>`;

  const canvasA = new NestCanvas($('#cmp-canvas-a', root), {
    readOnly: true,
    showLabels: false,
    onCameraChange(cam) {
      if (!syncPanZoom || syncingCam) return;
      syncingCam = true;
      canvasB.setCamera(cam);
      syncingCam = false;
    },
  });

  const canvasB = new NestCanvas($('#cmp-canvas-b', root), {
    readOnly: true,
    showLabels: false,
    onCameraChange(cam) {
      if (!syncPanZoom || syncingCam) return;
      syncingCam = true;
      canvasA.setCamera(cam);
      syncingCam = false;
    },
  });

  function populateProjectSelect() {
    const sel = $('#cmp-project', root);
    if (!sel) return;
    sel.innerHTML = ctx.projects.map(p =>
      `<option value="${esc(p.id)}" ${p.id === projectId ? 'selected' : ''}>${esc(p.name)}（${fmtDim(p.width)}×${fmtDim(p.height)}）</option>`
    ).join('') || '<option value="">暂无工程</option>';
    const back = $('#cmp-open-studio', root);
    if (back) back.href = projectId ? `#studio?project=${key(projectId)}` : '#studio';
  }

  function populatePlanSelects() {
    const makeOpts = selected => projectPlans.length
      ? projectPlans.map(p => {
          const tag = `${p.label || '未命名'} · r${p.revision} · ${p.metrics?.sheets ?? 0}板 · ${fmtPct(p.metrics?.density)}${p.is_active ? ' [当前]' : ''}${p.stale ? ' [过期]' : ''}`;
          return `<option value="${esc(p.id)}" ${p.id === selected ? 'selected' : ''}>${esc(tag)}</option>`;
        }).join('')
      : '<option value="">该工程尚无已保存方案</option>';
    $('#cmp-plan-a', root).innerHTML = makeOpts(planAId);
    $('#cmp-plan-b', root).innerHTML = makeOpts(planBId);
  }

  function renderComparisonMetrics() {
    const planA = projectPlans.find(p => p.id === planAId) || null;
    const planB = projectPlans.find(p => p.id === planBId) || null;
    const mA = planA?.metrics || null;
    const mB = planB?.metrics || null;
    const banner = $('#cmp-r07-banner', root);
    const grid = $('#cmp-delta-grid', root);

    if (!planA || !planB || !mA || !mB) {
      banner.innerHTML = `<div class="r07-banner caveat">
        <div class="r07-banner-main">${icon('info', 16)}<span>当前工程需要至少 1 个方案（建议 2 个不同方案）以进行 A/B 指标对照。</span></div>
      </div>`;
      grid.innerHTML = '';
      return;
    }

    // Strict R07 Monetary Savings Rule
    const unpA = mA.unplaced ?? 0;
    const unpB = mB.unplaced ?? 0;
    const staleA = Boolean(planA.stale || canvasDataA?.stale);
    const staleB = Boolean(planB.stale || canvasDataB?.stale);
    const sA = canvasDataA?.stock;
    const sB = canvasDataB?.stock;
    const sameStock = Boolean(sA && sB
      && sA.width === sB.width && sA.height === sB.height
      && sA.margin === sB.margin && sA.gap === sB.gap);
    const sameRev = planA.revision === planB.revision;
    const r07Eligible = unpA === 0 && unpB === 0 && !staleA && !staleB && sameRev && sameStock
      && mA.material_cost != null && mB.material_cost != null;

    if (r07Eligible) {
      const saved = (mA.material_cost || 0) - (mB.material_cost || 0);
      if (saved > 0.005) {
        banner.innerHTML = `<div class="r07-banner">
          <div class="r07-banner-main">${icon('ok', 16)}<span>R07 合规比价：方案 B 较方案 A 预计节省材料费 <b class="mono">${fmtYuan(saved)}</b></span></div>
          <span class="r07-banner-sub">方案 A ${fmtYuan(mA.material_cost)} → 方案 B ${fmtYuan(mB.material_cost)}（零未排 · 同修订 r${planA.revision}）</span>
        </div>`;
      } else if (saved < -0.005) {
        banner.innerHTML = `<div class="r07-banner caveat">
          <div class="r07-banner-main">${icon('info', 16)}<span>R07 合规比价：方案 B 材料费较方案 A 高 <b class="mono">${fmtYuan(-saved)}</b></span></div>
          <span class="r07-banner-sub">方案 A ${fmtYuan(mA.material_cost)} → 方案 B ${fmtYuan(mB.material_cost)}（零未排 · 同修订 r${planA.revision}）</span>
        </div>`;
      } else {
        banner.innerHTML = `<div class="r07-banner">
          <div class="r07-banner-main">${icon('ok', 16)}<span>R07 合规比价：两套方案材料费持平（均 <b class="mono">${fmtYuan(mB.material_cost)}</b>），可按紧致密度与余料宽度择优。</span></div>
          <span class="r07-banner-sub">零未排 · 同修订 r${planA.revision}</span>
        </div>`;
      }
    } else {
      const reasons = [];
      if (unpA > 0 || unpB > 0) reasons.push(`存在未排件（A:${unpA} / B:${unpB}）`);
      if (staleA || staleB) reasons.push('存在参数变更过期方案');
      if (!sameRev || !sameStock) reasons.push('修订版本或板材约束不一致');
      banner.innerHTML = `<div class="r07-banner caveat">
        <div class="r07-banner-main">${icon('warn', 16)}<span>存在未排件或约束不一致，不计节省金额</span></div>
        <span class="r07-banner-sub">R07 校验：${esc(reasons.join('；') || '不满足同单满排可比条件')}</span>
      </div>`;
    }

    const dSheets = deltaFmt((mB.sheets ?? 0) - (mA.sheets ?? 0), ' 张', 0, true);
    const dDens = deltaFmt(pctValue(mB.density) - pctValue(mA.density), '%', 1, false);
    const dWaste = deltaFmt(((mB.waste ?? 0) - (mA.waste ?? 0)) / 1000, ' cm²', 1, true);
    const dHole = deltaFmt((mB.hole_nested ?? 0) - (mA.hole_nested ?? 0), ' 件', 0, false);
    const dGap = (mA.min_gap_mm != null && mB.min_gap_mm != null)
      ? deltaFmt(mB.min_gap_mm - mA.min_gap_mm, ' mm', 2, false)
      : {text: '—', cls: ''};
    const dTime = (planA.elapsed_s != null && planB.elapsed_s != null)
      ? deltaFmt(planB.elapsed_s - planA.elapsed_s, 's', 1, true)
      : {text: '—', cls: ''};

    const cards = [
      {label: 'Δ 用板数量 (B − A)', d: dSheets, sub: `A ${mA.sheets ?? 0} 张 → B ${mB.sheets ?? 0} 张`},
      {label: 'Δ 紧致密度', d: dDens, sub: `A ${fmtPct(mA.density)} → B ${fmtPct(mB.density)}`},
      {label: 'Δ 废料面积', d: dWaste, sub: `A ${fmtArea(mA.waste)} → B ${fmtArea(mB.waste)}`},
      {label: 'Δ 孔内套料件数', d: dHole, sub: `A ${mA.hole_nested ?? 0} 件 → B ${mB.hole_nested ?? 0} 件`},
      {label: 'Δ 最小净距', d: dGap, sub: `A ${fmtMm(mA.min_gap_mm, 2)} → B ${fmtMm(mB.min_gap_mm, 2)}`},
      {label: 'Δ 求解耗时', d: dTime, sub: `A ${fmtDuration(planA.elapsed_s)} → B ${fmtDuration(planB.elapsed_s)}`},
    ];
    grid.innerHTML = cards.map(c => `
      <div class="delta-card">
        <span class="delta-card-label">${esc(c.label)}</span>
        <strong class="delta-card-val ${c.d.cls}">${esc(c.d.text)}</strong>
        <span class="delta-card-sub">${esc(c.sub)}</span>
      </div>`).join('');
  }

  function renderDualPanes() {
    const renderPane = (side, planId, cv, activeS) => {
      const plan = projectPlans.find(p => p.id === planId);
      const head = $(`#pane-head-${side}`, root);
      const pills = $(`#pane-sheets-${side}`, root);
      const tagLabel = side === 'a' ? '方案 A' : '方案 B';
      head.innerHTML = `
        <div class="dual-pane-title">
          <span class="pill ${side === 'a' ? 'steel' : 'emerald'}">${tagLabel}</span>
          <strong>${esc(plan ? (plan.label || '未命名方案') : '未选择')}</strong>
          ${plan ? reviewPill(plan.review_status) : ''}
          ${plan?.stale ? pill('已过期', 'copper') : ''}
        </div>
        <span class="mono" style="font-size:11.5px;color:var(--ink-secondary)">
          ${plan ? `密度 ${fmtPct(plan.metrics?.density)} · ${plan.metrics?.sheets ?? 0} 板` : '—'}
        </span>`;

      const perSheet = cv?.per_sheet || [];
      const total = Math.max(perSheet.length, cv?.metrics?.sheets || 0, 1);
      const map = new Map(perSheet.map(s => [s.sheet, s]));
      pills.innerHTML = Array.from({length: total}, (_, i) => {
        const no = i + 1;
        const sm = map.get(no);
        return `<button type="button" class="btn xs ${activeS === no ? 'active' : ''}" data-pane-sheet="${side}:${no}">
          板 ${no} <span class="mono" style="opacity:.85">${sm ? fmtPct(sm.density) : '空'}</span>
        </button>`;
      }).join('');
    };

    renderPane('a', planAId, canvasDataA, sheetA);
    renderPane('b', planBId, canvasDataB, sheetB);
  }

  function renderSheetBars() {
    const wrap = $('#cmp-sheet-bars', root);
    if (!wrap) return;
    const buildCol = (title, tone, cv) => {
      const stock = cv?.stock;
      const perSheet = cv?.per_sheet || [];
      if (!stock || !perSheet.length) {
        return `<div><div style="margin-bottom:8px;font-weight:700">${title}</div><div style="color:var(--ink-muted);font-size:12px">暂无板材排样数据</div></div>`;
      }
      const stockArea = Math.max(1, stock.width * stock.height);
      return `<div>
        <div style="margin-bottom:9px;display:flex;align-items:center;gap:7px">
          <span class="pill ${tone}">${title}</span>
          <span class="mono" style="font-size:11.5px;color:var(--ink-muted)">共 ${perSheet.length} 张 · ${fmtDim(stock.width)}×${fmtDim(stock.height)} mm</span>
        </div>
        <div class="sheet-bar-list">
          ${perSheet.map(ps => {
            const usedPct = Math.min(100, Math.max(0, pctValue(ps.usage)));
            const remArea = Math.max(0, (ps.right_free_mm || 0) * Math.max(0, stock.height - 2 * (stock.margin || 0)));
            const remPct = Math.min(100 - usedPct, (remArea / stockArea) * 100);
            return `<div class="sheet-bar-row">
              <div class="sheet-bar-meta">
                <strong>第 ${ps.sheet} 张（${ps.count} 件）</strong>
                <span>密度 ${fmtPct(ps.density)} · 整板 ${fmtPct(ps.usage)} · 余料 ${fmtDim(ps.right_free_mm)}mm</span>
              </div>
              <div class="stacked-track" title="已排 ${usedPct.toFixed(1)}% / 规整余料 ${remPct.toFixed(1)}%">
                <div class="stacked-used" style="width:${usedPct.toFixed(1)}%"></div>
                <div class="stacked-remnant" style="width:${remPct.toFixed(1)}%"></div>
                <div class="stacked-waste"></div>
              </div>
            </div>`;
          }).join('')}
        </div>
      </div>`;
    };
    wrap.innerHTML = buildCol('方案 A（基准）', 'steel', canvasDataA) + buildCol('方案 B（对比）', 'emerald', canvasDataB);
  }

  function renderPlansTable() {
    const tbody = $('#cmp-table-body', root);
    if (!tbody) return;
    const sourceList = scopeAll ? allPlans : projectPlans;
    const q = searchQ.trim().toLowerCase();
    const list = sourceList.filter(p => {
      if (reviewFilter !== 'all' && (p.review_status || 'unreviewed') !== reviewFilter) return false;
      if (q && !`${p.label || ''} ${p.project_name || ''} ${p.project_code || ''} ${p.review_note || ''}`.toLowerCase().includes(q)) return false;
      return true;
    });

    if (!list.length) {
      tbody.innerHTML = `<tr><td colspan="10">${empty('compare', '暂无符合条件的方案', '在「排样画布」求解或微调后会自动保存方案快照。')}</td></tr>`;
      return;
    }

    tbody.innerHTML = list.map(p => {
      const m = p.metrics || {};
      const sameProj = p.project_id === projectId;
      return `<tr>
        <td>
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
            <strong>${esc(p.label || '自动排样')}</strong>
            ${p.is_active ? pill('当前方案', 'emerald') : ''}
            ${p.stale ? pill('已过期', 'copper') : ''}
            ${sameProj && p.id === planAId ? pill('A', 'steel') : ''}
            ${sameProj && p.id === planBId ? pill('B', 'emerald') : ''}
          </div>
          ${p.review_note ? `<div style="font-size:11.5px;color:var(--ink-muted);margin-top:2px">批注：${esc(p.review_note)}</div>` : ''}
        </td>
        <td>
          <div style="font-weight:600">${esc(p.project_name || '')}</div>
          <div class="mono" style="font-size:11px;color:var(--ink-muted)">r${p.revision} · ${dateTime(p.created_at)}</div>
        </td>
        <td class="num-col">${m.sheets ?? 0}</td>
        <td class="num-col">${fmtPct(m.density)}</td>
        <td class="num-col">${fmtArea(m.waste)}</td>
        <td class="num-col">${m.hole_nested ?? 0}</td>
        <td class="num-col" style="color:${(m.unplaced || 0) > 0 ? 'var(--copper)' : 'var(--ok)'}">${m.unplaced ?? 0}</td>
        <td class="num-col">${fmtDuration(p.elapsed_s)}</td>
        <td>${reviewPill(p.review_status)}</td>
        <td style="text-align:right;white-space:nowrap">
          <div style="display:inline-flex;gap:4px">
            ${!p.is_active && !p.stale ? `<button type="button" class="btn xs soft" data-act-plan="activate" data-pid="${esc(p.project_id)}" data-plan="${esc(p.id)}">设为当前</button>` : ''}
            <button type="button" class="btn xs" data-act-plan="setA" data-pid="${esc(p.project_id)}" data-plan="${esc(p.id)}">设为 A</button>
            <button type="button" class="btn xs" data-act-plan="setB" data-pid="${esc(p.project_id)}" data-plan="${esc(p.id)}">设为 B</button>
            <button type="button" class="btn xs" data-act-plan="review" data-pid="${esc(p.project_id)}" data-plan="${esc(p.id)}">复核</button>
            ${!p.stale ? `<button type="button" class="btn xs" data-act-plan="export" data-pid="${esc(p.project_id)}" data-plan="${esc(p.id)}" title="导出此方案图纸">${icon('download', 12)}</button>` : ''}
          </div>
        </td>
      </tr>`;
    }).join('');
  }

  async function loadCanvasPair({fit = true} = {}) {
    if (!projectId) return;
    const reqs = [
      planAId ? api(`/projects/${key(projectId)}/canvas?plan_id=${key(planAId)}`, {signal}) : Promise.resolve(null),
      planBId ? api(`/projects/${key(projectId)}/canvas?plan_id=${key(planBId)}`, {signal}) : Promise.resolve(null),
    ];
    try {
      const [cvA, cvB] = await Promise.all(reqs);
      if (signal.aborted) return;
      canvasDataA = cvA;
      canvasDataB = cvB;
      sheetA = Math.min(sheetA, Math.max((cvA?.per_sheet || []).length, 1));
      sheetB = Math.min(sheetB, Math.max((cvB?.per_sheet || []).length, 1));
      renderComparisonMetrics();
      renderDualPanes();
      renderSheetBars();
      renderPlansTable();
      canvasA.setData(canvasDataA, sheetA, {fit});
      canvasB.setData(canvasDataB, sheetB, {fit});
    } catch (err) {
      if (err?.name !== 'AbortError') showError(err);
    }
  }

  async function loadAll(pid) {
    projectId = pid || projectId || ctx.pickDefaultProjectId();
    if (projectId) ctx.setProjectId(projectId);
    populateProjectSelect();
    try {
      const [pRes, allRes] = await Promise.all([
        projectId ? api(`/projects/${key(projectId)}/plans`, {signal}) : Promise.resolve({items: []}),
        api('/plans?limit=80', {signal}),
      ]);
      if (signal.aborted) return;
      projectPlans = pRes.items || [];
      allPlans = allRes.items || [];
      if (!projectPlans.some(p => p.id === planAId)) {
        planAId = projectPlans[1]?.id || projectPlans[0]?.id || '';
      }
      if (!projectPlans.some(p => p.id === planBId)) {
        const active = projectPlans.find(p => p.is_active);
        planBId = (active && active.id !== planAId ? active.id : projectPlans[0]?.id) || '';
      }
      populatePlanSelects();
      await loadCanvasPair({fit: true});
    } catch (err) {
      if (err?.name !== 'AbortError') showError(err);
    }
  }

  function openReviewModal(pid, plan) {
    const dlg = dialog(`方案复核 · ${plan.label || '未命名方案'}`, `
      <form id="rev-form" style="display:flex;flex-direction:column;gap:11px">
        <p class="form-error" hidden></p>
        <div class="field">
          <label for="rev-status">复核结论</label>
          <select id="rev-status" class="select">
            <option value="approved" ${plan.review_status === 'approved' ? 'selected' : ''}>推荐采用 (approved)</option>
            <option value="unreviewed" ${plan.review_status === 'unreviewed' ? 'selected' : ''}>未复核 (unreviewed)</option>
            <option value="rejected" ${plan.review_status === 'rejected' ? 'selected' : ''}>已弃用 (rejected)</option>
          </select>
        </div>
        <div class="field">
          <label for="rev-note">工艺复核批注（可选）</label>
          <textarea id="rev-note" class="textarea" placeholder="记录板材余料评价、切割工艺意见或弃用原因…">${esc(plan.review_note || '')}</textarea>
        </div>
        <div class="modal-actions">
          <button type="button" class="btn" data-act="cancel">取消</button>
          <button type="submit" class="btn primary">保存复核结果</button>
        </div>
      </form>`, 'compact');

    $('#rev-form', dlg).onsubmit = async e => {
      e.preventDefault();
      const form = e.currentTarget;
      const body = {
        review_status: $('#rev-status', form).value,
        review_note: $('#rev-note', form).value.trim(),
      };
      await busy($('button[type="submit"]', form), async () => {
        try {
          await post(`/projects/${key(pid)}/plans/${key(plan.id)}/review`, body);
          dlg.close();
          notify('方案复核状态已更新', 'green');
          await loadAll(projectId);
        } catch (err) { formError(form, err); }
      });
    };
  }

  function openExportPlanModal(pid, plan) {
    const hasUnplaced = (plan.metrics?.unplaced ?? 0) > 0;
    const dlg = dialog(`导出方案图纸 · ${plan.label || '方案'}`, `
      <div style="display:flex;flex-direction:column;gap:11px">
        ${hasUnplaced ? `<label class="check-label" style="color:var(--copper)">
          <input type="checkbox" id="exp-plan-partial" checked>
          <span>该方案含 ${plan.metrics.unplaced} 件未排，导出时附带缺件清单 CSV</span>
        </label>` : ''}
        <div class="export-grid">
          <button type="button" class="export-btn" data-pfmt="pdf"><strong>PDF</strong><small>1:1 打印</small></button>
          <button type="button" class="export-btn" data-pfmt="svg"><strong>SVG</strong><small>矢量图</small></button>
          <button type="button" class="export-btn" data-pfmt="dxf"><strong>DXF</strong><small>激光/CNC</small></button>
          <button type="button" class="export-btn" data-pfmt="csv"><strong>CSV</strong><small>坐标清单</small></button>
          <button type="button" class="export-btn" data-pfmt="nest"><strong>NEST</strong><small>工程归档</small></button>
          <button type="button" class="export-btn" data-pfmt="bundle"><strong>ZIP全套</strong><small>含校验清单</small></button>
        </div>
        <div class="modal-actions">
          <button type="button" class="btn" data-act="cancel">关闭</button>
        </div>
      </div>`, 'compact');

    dlg.addEventListener('click', async e => {
      const btn = e.target.closest('[data-pfmt]');
      if (!btn) return;
      const fmt = btn.dataset.pfmt;
      const partial = Boolean($('#exp-plan-partial', dlg)?.checked);
      await busy(btn, async () => {
        const rec = await post(`/projects/${key(pid)}/exports`, {format: fmt, plan_id: plan.id, partial});
        triggerDownloadUrl(rec.download_url, rec.filename);
        notify(`已导出 ${fmt.toUpperCase()}（${rec.filename}）`, 'green');
        dlg.close();
      });
    });
  }

  // Controls Wiring
  $('#cmp-sync', root).onchange = e => { syncPanZoom = e.target.checked; };
  $('#cmp-fit-both', root).onclick = () => {
    syncingCam = true;
    try {
      canvasA.fitToView();
      canvasB.fitToView();
    } finally {
      syncingCam = false;
    }
  };
  $('#cmp-swap', root).onclick = () => {
    [planAId, planBId] = [planBId, planAId];
    [sheetA, sheetB] = [sheetB, sheetA];
    populatePlanSelects();
    loadCanvasPair({fit: true});
  };
  $('#cmp-refresh', root).onclick = () => loadAll(projectId);

  $('#cmp-project', root).onchange = e => {
    planAId = '';
    planBId = '';
    sheetA = 1;
    sheetB = 1;
    loadAll(e.target.value);
  };
  $('#cmp-plan-a', root).onchange = e => {
    planAId = e.target.value;
    sheetA = 1;
    loadCanvasPair({fit: true});
  };
  $('#cmp-plan-b', root).onchange = e => {
    planBId = e.target.value;
    sheetB = 1;
    loadCanvasPair({fit: true});
  };

  root.addEventListener('click', e => {
    const sp = e.target.closest('[data-pane-sheet]');
    if (sp) {
      const [side, numStr] = sp.dataset.paneSheet.split(':');
      const no = Number(numStr);
      if (side === 'a') { sheetA = no; canvasA.setSheet(no); }
      else { sheetB = no; canvasB.setSheet(no); }
      renderDualPanes();
      return;
    }

    const sc = e.target.closest('[data-scope]');
    if (sc) {
      scopeAll = sc.dataset.scope === 'all';
      for (const b of $$('[data-scope]', root)) b.classList.toggle('active', b === sc);
      renderPlansTable();
      return;
    }

    const rf = e.target.closest('[data-rstatus]');
    if (rf) {
      reviewFilter = rf.dataset.rstatus;
      for (const b of $$('[data-rstatus]', root)) b.classList.toggle('active', b === rf);
      renderPlansTable();
    }
  });

  $('#cmp-search', root).addEventListener('input', e => {
    searchQ = e.target.value;
    renderPlansTable();
  });

  $('#cmp-table-body', root).addEventListener('click', async e => {
    const btn = e.target.closest('[data-act-plan]');
    if (!btn) return;
    const act = btn.dataset.actPlan;
    const pid = btn.dataset.pid;
    const planId = btn.dataset.plan;
    const plan = (scopeAll ? allPlans : projectPlans).find(p => p.id === planId);
    if (!plan) return;

    if (act === 'activate') {
      await busy(btn, async () => {
        await post(`/projects/${key(pid)}/plans/${key(planId)}/activate`, {});
        notify('已激活为工程当前方案', 'green');
        await ctx.refresh('projects');
        await loadAll(projectId);
      });
    } else if (act === 'setA' || act === 'setB') {
      if (pid !== projectId) {
        projectId = pid;
        if (act === 'setA') planAId = planId; else planBId = planId;
        await loadAll(pid);
      } else {
        if (act === 'setA') { planAId = planId; sheetA = 1; }
        else { planBId = planId; sheetB = 1; }
        populatePlanSelects();
        await loadCanvasPair({fit: true});
      }
      window.scrollTo({top: 0, behavior: 'smooth'});
    } else if (act === 'review') {
      openReviewModal(pid, plan);
    } else if (act === 'export') {
      openExportPlanModal(pid, plan);
    }
  });

  loadAll(projectId);

  return {
    update(kind, payload) {
      if (kind === 'theme') {
        canvasA.render();
        canvasB.render();
      } else if (kind === 'projects') {
        populateProjectSelect();
      } else if (kind === 'project_switched') {
        planAId = '';
        planBId = '';
        loadAll(payload);
      } else if (kind === 'ws' && payload && (payload.kind === 'job_done' || payload.kind === 'project_updated')) {
        loadAll(projectId);
      }
    },
    destroy() {
      canvasA.destroy();
      canvasB.destroy();
    },
  };
}
