/**
 * Compare Lab shell template and stateless view renderers.
 */

import {icon} from '../icons.js';
import {
  $, esc, key,
  fmtMm, fmtDim, fmtArea, fmtPct, pctValue, fmtYuan, fmtDuration, dateTime,
  reviewPill, pill, empty,
} from '../ui.js';
import {deltaFmt, wasteDeltaCm2, evaluateR07Comparison, computeSheetBarSegments} from './metrics.js';
import {getSheetNumbers} from '../canvas/geometry.js';

export function buildCompareShell() {
  return `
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
}

export function populateProjectSelect(root, {projects, projectId}) {
  const sel = $('#cmp-project', root);
  if (!sel) return;
  sel.innerHTML = projects.map(p =>
    `<option value="${esc(p.id)}" ${p.id === projectId ? 'selected' : ''}>${esc(p.name)}（${fmtDim(p.width)}×${fmtDim(p.height)}）</option>`
  ).join('') || '<option value="">暂无工程</option>';
  const back = $('#cmp-open-studio', root);
  if (back) back.href = projectId ? `#studio?project=${key(projectId)}` : '#studio';
}

export function populatePlanSelects(root, {projectPlans, planAId, planBId}) {
  const makeOpts = selected => projectPlans.length
    ? projectPlans.map(p => {
        const tag = `${p.label || '未命名'} · r${p.revision} · ${p.metrics?.sheets ?? 0}板 · ${fmtPct(p.metrics?.density)}${p.is_active ? ' [当前]' : ''}${p.stale ? ' [过期]' : ''}`;
        return `<option value="${esc(p.id)}" ${p.id === selected ? 'selected' : ''}>${esc(tag)}</option>`;
      }).join('')
    : '<option value="">该工程尚无已保存方案</option>';
  $('#cmp-plan-a', root).innerHTML = makeOpts(planAId);
  $('#cmp-plan-b', root).innerHTML = makeOpts(planBId);
}

export function renderComparisonMetrics(root, {projectPlans, planAId, planBId, canvasDataA, canvasDataB}) {
  const planA = projectPlans.find(p => p.id === planAId) || null;
  const planB = projectPlans.find(p => p.id === planBId) || null;
  const mA = planA?.metrics || null;
  const mB = planB?.metrics || null;
  const banner = $('#cmp-r07-banner', root);
  const grid = $('#cmp-delta-grid', root);

  const r07 = evaluateR07Comparison(planA, planB, canvasDataA, canvasDataB);
  if (r07.status === 'incomplete') {
    banner.innerHTML = `<div class="r07-banner caveat">
      <div class="r07-banner-main">${icon('info', 16)}<span>当前工程需要至少 1 个方案（建议 2 个不同方案）以进行 A/B 指标对照。</span></div>
    </div>`;
    grid.innerHTML = '';
    return;
  }

  if (r07.eligible) {
    if (r07.status === 'cheaper') {
      banner.innerHTML = `<div class="r07-banner">
        <div class="r07-banner-main">${icon('ok', 16)}<span>R07 合规比价：方案 B 较方案 A 预计节省材料费 <b class="mono">${fmtYuan(r07.saved)}</b></span></div>
        <span class="r07-banner-sub">方案 A ${fmtYuan(r07.costA)} → 方案 B ${fmtYuan(r07.costB)}（零未排 · 同修订 r${r07.revision}）</span>
      </div>`;
    } else if (r07.status === 'pricier') {
      banner.innerHTML = `<div class="r07-banner caveat">
        <div class="r07-banner-main">${icon('info', 16)}<span>R07 合规比价：方案 B 材料费较方案 A 高 <b class="mono">${fmtYuan(-r07.saved)}</b></span></div>
        <span class="r07-banner-sub">方案 A ${fmtYuan(r07.costA)} → 方案 B ${fmtYuan(r07.costB)}（零未排 · 同修订 r${r07.revision}）</span>
      </div>`;
    } else {
      banner.innerHTML = `<div class="r07-banner">
        <div class="r07-banner-main">${icon('ok', 16)}<span>R07 合规比价：两套方案材料费持平（均 <b class="mono">${fmtYuan(r07.costB)}</b>），可按紧致密度与余料宽度择优。</span></div>
        <span class="r07-banner-sub">零未排 · 同修订 r${r07.revision}</span>
      </div>`;
    }
  } else {
    banner.innerHTML = `<div class="r07-banner caveat">
      <div class="r07-banner-main">${icon('warn', 16)}<span>存在未排件或约束不一致，不计节省金额</span></div>
      <span class="r07-banner-sub">R07 校验：${esc(r07.reasons.join('；') || '不满足同单满排可比条件')}</span>
    </div>`;
  }

  const dSheets = deltaFmt((mB.sheets ?? 0) - (mA.sheets ?? 0), ' 张', 0, true);
  const dDens = deltaFmt(pctValue(mB.density) - pctValue(mA.density), '%', 1, false);
  const dWaste = deltaFmt(wasteDeltaCm2(mA.waste, mB.waste), ' cm²', 1, true);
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

export function renderDualPanes(root, {projectPlans, planAId, planBId, canvasDataA, canvasDataB, sheetA, sheetB}) {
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
    const map = new Map(perSheet.map(s => [s.sheet, s]));
    pills.innerHTML = getSheetNumbers(cv).map(no => {
      const sm = map.get(no);
      return `<button type="button" class="btn xs ${activeS === no ? 'active' : ''}" data-pane-sheet="${side}:${no}">
        板 ${no} <span class="mono" style="opacity:.85">${sm ? fmtPct(sm.density) : '空'}</span>
      </button>`;
    }).join('');
  };

  renderPane('a', planAId, canvasDataA, sheetA);
  renderPane('b', planBId, canvasDataB, sheetB);
}

export function renderSheetBars(root, {canvasDataA, canvasDataB}) {
  const wrap = $('#cmp-sheet-bars', root);
  if (!wrap) return;
  const buildCol = (title, tone, cv) => {
    const stock = cv?.stock;
    const perSheet = cv?.per_sheet || [];
    if (!stock || !perSheet.length) {
      return `<div><div style="margin-bottom:8px;font-weight:700">${title}</div><div style="color:var(--ink-muted);font-size:12px">暂无板材排样数据</div></div>`;
    }
    return `<div>
      <div style="margin-bottom:9px;display:flex;align-items:center;gap:7px">
        <span class="pill ${tone}">${title}</span>
        <span class="mono" style="font-size:11.5px;color:var(--ink-muted)">共 ${perSheet.length} 张 · ${fmtDim(stock.width)}×${fmtDim(stock.height)} mm</span>
      </div>
      <div class="sheet-bar-list">
        ${perSheet.map(ps => {
          const {usedPct, remPct} = computeSheetBarSegments(ps, stock);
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

export function renderPlansTable(root, {plans, projectId, planAId, planBId, reviewFilter, searchQ}) {
  const tbody = $('#cmp-table-body', root);
  if (!tbody) return;
  const q = searchQ.trim().toLowerCase();
  const list = plans.filter(p => {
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
