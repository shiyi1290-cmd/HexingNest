/**
 * Left dock BOM panel rendering and delegated event binding.
 */

import {icon} from '../icons.js';
import {$, $$, esc, key, fmtDim, fmtArea, partSilhouetteSvg, empty} from '../ui.js';
import {filterParts, selectionInfo, MAX_PART_QTY} from './parts.js';

export function syncChecks(root, parts, visible, selected) {
  const state = selectionInfo(parts, visible, selected);
  const count = state.targets.length;
  const check = $('#bom-select-all', root);
  check.disabled = !visible.length;
  check.checked = count > 0 && count === visible.length;
  check.indeterminate = count > 0 && count < visible.length;
  $('#bom-batch-bar', root).hidden = !state.valid.size;
  $('#bom-batch-n', root).textContent = String(state.valid.size);
  $('#btn-batch-edit', root).disabled = !count;
  $('#batch-label', root).textContent = state.hidden ? `编辑可见 ${count} 种` : '批量编辑';
  const note = $('#bom-hidden', root);
  note.hidden = !state.hidden;
  note.textContent = `${state.hidden} 种已隐藏，不会修改。点「已选」查看全部。`;
  return state;
}

export function highlightBom(root, uid, reveal = false) {
  for (const row of $$('[data-bom-uid]', root)) {
    const active = row.dataset.bomUid === uid;
    row.classList.toggle('active', active);
    if (active && reveal) row.scrollIntoView({block: 'nearest', inline: 'nearest'});
  }
}

export function renderBomPanel(root, {detail, canvasData, bomSearch, bomFilter, selectedUids, highlightUid, isLight}) {
  const listEl = $('#bom-list', root);
  if (!listEl || !detail) return [];
  const parts = detail.parts || [];
  const totalQty = parts.reduce((acc, p) => acc + (p.qty || 0), 0);
  $('#bom-count', root).textContent = `${parts.length} 种 · ${totalQty} 件`;
  const unplacedMap = new Map();
  for (const u of (canvasData?.unplaced || [])) {
    unplacedMap.set(u.uid, (unplacedMap.get(u.uid) || 0) + 1);
  }
  const sheets = new Map();
  for (const p of (canvasData?.placements || [])) {
    if (!sheets.has(p.uid)) sheets.set(p.uid, new Set());
    sheets.get(p.uid).add(p.sheet);
  }
  const filtered = filterParts(parts, bomSearch, bomFilter, unplacedMap, selectedUids);
  $('#bom-results', root).hidden = !bomSearch.trim() && bomFilter === 'all';
  $('#bom-match', root).textContent = `${bomFilter === 'selected' ? '已选' : '找到'} ${filtered.length} / ${parts.length} 种`;
  for (const pill of $$('[data-bfilter]', root)) {
    pill.classList.toggle('active', pill.dataset.bfilter === bomFilter);
  }
  if (!filtered.length) {
    listEl.innerHTML = empty('shapes', parts.length ? '无匹配零件' : '尚无零件',
      parts.length ? '请调整筛选条件，或点击「显示全部」。' : '拖入 SVG、DXF 或图片，或点击「导入图纸」一次设置数量。');
    return filtered;
  }

  listEl.innerHTML = filtered.map(p => {
    const unp = unplacedMap.get(p.uid) || 0;
    const boards = Array.from(sheets.get(p.uid) || []).sort((a, b) => a - b);
    const thumbHtml = p.asset
      ? `<img src="/api/v1/projects/${key(detail.id)}/assets/${key(p.asset)}" alt="${esc(p.name)}" loading="lazy">`
      : partSilhouetteSvg(p, isLight);
    return `
      <div class="bom-row ${highlightUid === p.uid ? 'active' : ''}" data-bom-uid="${esc(p.uid)}">
        <input type="checkbox" class="bom-check" data-check-uid="${esc(p.uid)}" ${selectedUids.has(p.uid) ? 'checked' : ''} aria-label="选择 ${esc(p.name)}">
        <div class="bom-thumb">${thumbHtml}</div>
        <div class="bom-info">
          <div class="bom-top">
            <span class="bom-name" title="${esc(p.name)} · ${esc(p.uid)}">${esc(p.name)}</span>
            <span class="bom-badges">
              ${p.holes_count > 0 ? `<span class="mini-tag gold" title="含 ${p.holes_count} 个内孔">孔</span>` : ''}
              ${boards.length ? `<span class="mini-tag steel" title="第 ${boards.join('、')} 张板，单击定位">板 ${boards[0]}${boards.length > 1 ? '+' : ''}</span>` : ''}
              ${p.asset ? '<span class="mini-tag steel" title="位图零件">图</span>' : ''}
              ${unp > 0 ? `<span class="mini-tag copper" title="当前方案有 ${unp} 件未排">未排${unp}</span>` : ''}
            </span>
          </div>
          <div class="bom-dims" title="${fmtArea(p.area)}">
            <span>${fmtDim(p.width)}×${fmtDim(p.height)} mm</span>
            <span class="bom-code" title="${esc(p.uid)}">${esc(p.uid)}</span>
          </div>
          <div class="bom-controls">
            <div class="qty-stepper" data-qty-uid="${esc(p.uid)}">
              <button type="button" class="qty-btn" data-qty-delta="-1" ${p.qty <= 1 ? 'disabled' : ''} title="减少数量">${icon('minus', 11)}</button>
              <input type="number" class="qty-val" data-qty-input="${esc(p.uid)}" min="1" max="${MAX_PART_QTY}" step="1" required
                     value="${p.qty}" aria-label="${esc(p.name)} 的数量" title="输入数量，回车保存，Esc 恢复">
              <button type="button" class="qty-btn" data-qty-delta="1" ${p.qty >= MAX_PART_QTY ? 'disabled' : ''} title="增加数量">${icon('plus', 11)}</button>
            </div>
            <div class="bom-row-acts">
              <button type="button" class="btn ghost icon-only xs" data-edit-uid="${esc(p.uid)}" title="编辑名称、数量与允许角度">${icon('edit', 12)}</button>
              <button type="button" class="btn ghost icon-only xs" data-del-uid="${esc(p.uid)}" title="删除该零件">${icon('delete', 12)}</button>
            </div>
          </div>
        </div>
      </div>`;
  }).join('');

  return filtered;
}

export function bindBomEvents(root, handlers, signal) {
  const list = $('#bom-list', root);
  const search = $('#bom-search', root);
  search.addEventListener('input', e => handlers.onSearch(e.target.value), {signal});
  search.addEventListener('keydown', e => {
    if (e.isComposing) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      handlers.onFirst();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      handlers.onFilterChange('all', true);
    }
  }, {signal});
  $('#bom-filter-pills', root).addEventListener('click', e => {
    const btn = e.target.closest('[data-bfilter]');
    if (btn) handlers.onFilterChange(btn.dataset.bfilter);
  }, {signal});
  $('#bom-select-all', root).addEventListener('change', e => {
    handlers.onSelectAll(e.target.checked);
  }, {signal});
  $('#bom-reset', root).onclick = () => handlers.onFilterChange('all', true);
  $('#bom-show-selected', root).onclick = () => handlers.onFilterChange('selected', true);
  $('#btn-batch-edit', root).onclick = handlers.onBatchEdit;
  $('#btn-batch-clear', root).onclick = handlers.onBatchClear;

  list.addEventListener('keydown', e => {
    const input = e.target.closest('[data-qty-input]');
    if (!input) return;
    if (e.key === 'Escape') input.value = input.defaultValue;
    if (e.key === 'Enter' || e.key === 'Escape') input.blur();
  }, {signal});
  list.addEventListener('change', e => {
    const input = e.target.closest('[data-qty-input]');
    if (!input) return;
    if (!input.reportValidity()) {
      input.value = input.defaultValue;
      return;
    }
    handlers.onQty(input.dataset.qtyInput, Number(input.value), input);
  }, {signal});
  list.addEventListener('click', async e => {
    if (e.target.closest('[data-qty-input]')) return;
    const cb = e.target.closest('[data-check-uid]');
    if (cb) {
      e.stopPropagation();
      handlers.onToggleCheck(cb.dataset.checkUid, cb.checked);
      return;
    }

    const qBtn = e.target.closest('[data-qty-delta]');
    if (qBtn) {
      e.stopPropagation();
      const input = $('[data-qty-input]', qBtn.closest('[data-qty-uid]'));
      if (!input.reportValidity()) return;
      const next = Number(input.value) + Number(qBtn.dataset.qtyDelta);
      if (next < 1 || next > MAX_PART_QTY) return;
      input.value = String(next);
      await handlers.onQty(input.dataset.qtyInput, next, input);
      return;
    }

    const editBtn = e.target.closest('[data-edit-uid]');
    if (editBtn) {
      e.stopPropagation();
      handlers.onEditPart(editBtn.dataset.editUid);
      return;
    }

    const delBtn = e.target.closest('[data-del-uid]');
    if (delBtn) {
      e.stopPropagation();
      await handlers.onDeletePart(delBtn.dataset.delUid, delBtn);
      return;
    }

    const row = e.target.closest('[data-bom-uid]');
    if (row) {
      handlers.onHighlightPart(row.dataset.bomUid);
    }
  }, {signal});
}
