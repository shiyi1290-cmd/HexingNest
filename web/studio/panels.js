/**
 * Stateless renderers for Studio secondary panels:
 * stock preset dropdown, stock form sync, sheet filmstrip, overview grid,
 * metrics strip, GEOS validation & export cards, and live solver job bar.
 */

import {icon} from '../icons.js';
import {$, $$, esc, fmtMm, fmtDim, fmtArea, fmtPct, pctValue, fmtYuan, fmtDuration} from '../ui.js';
import {renderSheetMiniCanvas} from '../canvas.js';
import {getSheetNumbers} from '../canvas/geometry.js';
import {EXPORT_FORMATS} from './template.js';

export function populatePresetDropdown(root, presets) {
  const sel = $('#p-preset', root);
  if (!sel) return;
  sel.innerHTML = `<option value="">— 选择板材库预设快速填充 —</option>`
    + presets.map(p => `<option value="${esc(p.id)}">${esc(p.name)}（${fmtDim(p.width)}×${fmtDim(p.height)} · ${esc(p.material)} · ¥${p.unit_price_m2}/m²）</option>`).join('');
}

export function syncStockForm(root, detail) {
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

export function renderSheetStrip(root, canvasData, {activeSheet, overviewMode}) {
  const strip = $('#sheet-strip', root);
  if (!strip) return;
  const perSheet = canvasData?.per_sheet || [];
  const byNum = new Map(perSheet.map(s => [s.sheet, s]));
  let html = '';
  const sheets = getSheetNumbers(canvasData);
  const prev = $('#btn-sheet-prev', root), next = $('#btn-sheet-next', root);
  prev.hidden = next.hidden = sheets.length < 2;
  prev.disabled = activeSheet === sheets[0];
  next.disabled = activeSheet === sheets.at(-1);
  $('#btn-overview', root).classList.toggle('active', overviewMode);
  for (const i of sheets) {
    const meta = byNum.get(i);
    const pct = meta ? pctValue(meta.density ?? meta.usage) : 0;
    const isAct = !overviewMode && activeSheet === i;
    html += `
      <button type="button" class="sheet-pill ${isAct ? 'active' : ''}" data-sheet="${i}"
              aria-pressed="${isAct}" title="第 ${i} 张 · ${meta?.count || 0} 件 · 密度 ${fmtPct(meta?.density)}">
        <div class="sheet-pill-text">第 ${i} 张 <span>${meta ? fmtPct(meta.density ?? meta.usage) : '空'}</span></div>
        <div class="sheet-pill-bar"><i style="width:${Math.min(100, Math.round(pct))}%"></i></div>
      </button>`;
  }
  strip.innerHTML = html;
  $('.sheet-pill.active', strip)?.scrollIntoView({block: 'nearest', inline: 'nearest'});
}

export function renderOverviewGrid(root, canvasData, {activeSheet, overviewMode, isLight}) {
  const wrap = $('#overview-wrap', root);
  if (!wrap) return;
  wrap.hidden = !overviewMode;
  if (!overviewMode) return;
  const perSheet = canvasData?.per_sheet || [];
  const byNum = new Map(perSheet.map(s => [s.sheet, s]));
  wrap.innerHTML = `
    <div class="overview-grid">
      ${getSheetNumbers(canvasData).map(no => {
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

export function renderMetricsStrip(root, canvasData) {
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

export function renderGeosAndExport(root, {detail, canvasData, partialExport}) {
  const stale = Boolean(canvasData?.stale);
  const valid = Boolean(canvasData?.valid);
  const errors = canvasData?.errors || [];
  const unplaced = canvasData?.unplaced || [];
  const minGap = canvasData?.metrics?.min_gap_mm;
  const reqGap = canvasData?.stock?.gap ?? 0;

  // Stale ribbon
  $('#stale-ribbon', root).hidden = !stale;

  // Lock count & physical lock enforcement on solve checkbox
  const lockCountVal = (canvasData?.locks || []).length;
  const lockCount = $('#lock-count', root);
  if (lockCount) lockCount.textContent = String(lockCountVal);
  const useLocksEl = $('#s-use-locks', root);
  if (useLocksEl) {
    const forceLocks = !stale && lockCountVal > 0;
    if (forceLocks) useLocksEl.checked = true;
    useLocksEl.disabled = forceLocks;
    useLocksEl.title = forceLocks
      ? '当前存在已锁定零件（物理锁定），求解将强制保留其位置；如需重排请先解锁'
      : '';
  }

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

export function renderJobStrip(root, {detail, activeJob}) {
  const strip = $('#job-strip', root);
  const solveBtn = $('#btn-solve', root);
  const ribbonSolveBtn = $('#btn-ribbon-solve', root);
  if (!strip || !solveBtn) return;
  const running = Boolean(activeJob && (activeJob.status === 'running' || activeJob.status === 'queued')
    && activeJob.project_id === detail?.id);
  strip.hidden = !running;
  if (ribbonSolveBtn) ribbonSolveBtn.disabled = running;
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
