/**
 * Floating placement coordinate, rotation, lock, and nudge inspector.
 */

import {icon} from '../icons.js';
import {$, esc} from '../ui.js';
import {copiesOf} from './parts.js';

export function renderSelectionInspector(root, {detail, canvasData, selectedPlacement, overviewMode, nudgeStep}) {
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
  const lockBlocked = stale || isLocked;
  const copies = copiesOf(canvasData.placements, pl.uid);
  const position = copies.indexOf(pl) + 1;

  const angleControl = angles.length <= 6
    ? `<div class="sel-angles">
        ${angles.map(a => `<button type="button" class="btn xs mono ${pl.angle === a ? 'active' : ''}" data-sel-angle="${a}" ${lockBlocked ? 'disabled' : ''}>${a}°</button>`).join('')}
      </div>`
    : `<div style="display:flex;gap:6px;align-items:center">
        <select class="select sm mono" id="sel-angle-select" ${lockBlocked ? 'disabled' : ''}>
          ${angles.map(a => `<option value="${a}" ${pl.angle === a ? 'selected' : ''}>${a}°</option>`).join('')}
        </select>
        <button type="button" class="btn sm" data-sel-rotate="1" ${lockBlocked ? 'disabled' : ''} title="旋转至下一允许角 (R)">${icon('rotate', 13)}</button>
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
      <div class="sel-locator">
        <button type="button" class="btn xs" data-sel-focus title="居中放大选中件 (Z)">${icon('target', 12)}聚焦</button>
        ${copies.length > 1 ? `
          <button type="button" class="btn icon-only xs" data-sel-copy="-1" aria-label="上一个同款" title="上一个同款">${icon('arrowLeft', 12)}</button>
          <span class="mono">${position} / ${copies.length}</span>
          <button type="button" class="btn icon-only xs" data-sel-copy="1" aria-label="下一个同款" title="下一个同款">${icon('arrowRight', 12)}</button>` : ''}
        <button type="button" class="btn ghost xs" data-sel-fit title="适应整板 (F)">整板</button>
      </div>
      <form id="sel-coord-form" class="sel-coord-row">
        <div class="field">
          <label for="sel-x">X (mm)</label>
          <input id="sel-x" type="number" step="0.01" required class="input sm mono" value="${pl.x}" ${lockBlocked ? 'disabled' : ''}>
        </div>
        <div class="field">
          <label for="sel-y">Y (mm)</label>
          <input id="sel-y" type="number" step="0.01" required class="input sm mono" value="${pl.y}" ${lockBlocked ? 'disabled' : ''}>
        </div>
        <button type="submit" class="btn primary sm" ${lockBlocked ? 'disabled' : ''}>定位</button>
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
          <button type="button" class="btn xs mono" data-nudge-step="1" ${lockBlocked ? 'disabled' : ''} title="切换微调步长">${nudgeStep}mm</button>
          <button type="button" class="btn icon-only xs" data-nudge="-1,0" ${lockBlocked ? 'disabled' : ''} title="左移 ${nudgeStep}mm">${icon('arrowLeft', 12)}</button>
          <button type="button" class="btn icon-only xs" data-nudge="0,1" ${lockBlocked ? 'disabled' : ''} title="上移 ${nudgeStep}mm">${icon('arrowUp', 12)}</button>
          <button type="button" class="btn icon-only xs" data-nudge="0,-1" ${lockBlocked ? 'disabled' : ''} title="下移 ${nudgeStep}mm">${icon('arrowDown', 12)}</button>
          <button type="button" class="btn icon-only xs" data-nudge="1,0" ${lockBlocked ? 'disabled' : ''} title="右移 ${nudgeStep}mm">${icon('arrowRight', 12)}</button>
        </div>
      </div>
      <div style="font-size:11px;color:var(--ink-muted);line-height:1.5">${isLocked ? '已物理锁定：位置与角度不可修改，请先解锁 (L)' : '拖动：Ctrl 直线 · Shift 精调 · Alt 关闭吸附 · Esc 取消'}</div>
    </div>`;
}

export function bindSelectionInspectorEvents(root, handlers, signal) {
  const host = $('#sel-inspector', root);

  host.addEventListener('click', async e => {
    if (e.target.closest('[data-sel-focus]')) return handlers.onFocus();
    if (e.target.closest('[data-sel-fit]')) return handlers.onFit();
    const copy = e.target.closest('[data-sel-copy]');
    if (copy) return handlers.onCopy(Number(copy.dataset.selCopy));
    if (e.target.closest('[data-sel-close]')) {
      handlers.onClose();
      return;
    }
    if (e.target.closest('[data-sel-lock]')) {
      await handlers.onToggleLock();
      return;
    }
    if (e.target.closest('[data-sel-rotate]')) {
      await handlers.onRotate();
      return;
    }
    if (e.target.closest('[data-nudge-step]')) {
      handlers.onCycleNudgeStep();
      return;
    }
    const angBtn = e.target.closest('[data-sel-angle]');
    if (angBtn) {
      await handlers.onSetAngle(Number(angBtn.dataset.selAngle));
      return;
    }
    const nudgeBtn = e.target.closest('[data-nudge]');
    if (nudgeBtn) {
      const [nx, ny] = nudgeBtn.dataset.nudge.split(',').map(Number);
      await handlers.onNudge(nx, ny);
    }
  }, {signal});

  host.addEventListener('change', async e => {
    const sel = e.target.closest('#sel-angle-select');
    if (sel) {
      await handlers.onSetAngle(Number(sel.value));
    }
  }, {signal});

  host.addEventListener('submit', async e => {
    if (e.target.id !== 'sel-coord-form') return;
    e.preventDefault();
    const x = Number($('#sel-x', e.target).value);
    const y = Number($('#sel-y', e.target).value);
    if (!Number.isFinite(x) || !Number.isFinite(y)) return;
    await handlers.onSetCoords(x, y);
  }, {signal});
}
