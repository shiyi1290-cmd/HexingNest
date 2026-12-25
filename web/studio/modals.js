/**
 * Modal dialogs owned by Studio:
 * - Import CAD drawings / images
 * - Add parametric part (rect / l_shape / frame)
 * - Edit single or batch parts
 */

import {icon} from '../icons.js';
import {$, esc, key, post, patch, parseAnglesText, dialog, notify, busy, formError} from '../ui.js';
import {ANGLE_PRESETS} from './template.js';
import {MAX_PART_QTY, batchQuantities, quantity} from './parts.js';
import {bindQuantityTable, quantityTable} from './quantities.js';
export {openImportPartsModal} from './import.js';
export function openAddParametricModal({detail, save}) {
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
          <input id="pf-qty" type="number" step="1" min="1" max="${MAX_PART_QTY}" class="input mono" value="4" required>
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
    let angles;
    try {
      angles = parseAnglesText($('#pf-angles', form).value);
    } catch (err) {
      formError(form, err);
      return;
    }
    const body = {
      kind,
      name: $('#pf-name', form).value.trim() || '标准件',
      width: Number($('#pf-w', form).value),
      height: Number($('#pf-h', form).value),
      qty: Math.max(1, Math.round(Number($('#pf-qty', form).value))),
      angles,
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
        const result = await save(() => post(`/projects/${key(detail.id)}/parts`, body));
        if (!dlg.open || !result) return;
        dlg.close();
        notify(`已添加零件「${body.name}」`, 'green');
      } catch (err) {
        formError(form, err);
      }
    });
  };
  return dlg;
}

export function openBatchEditModal({detail, uids, save}) {
  if (!detail || !uids.length) return;
  const selected = new Set(uids);
  const rows = detail.parts.filter(p => selected.has(p.uid))
    .map(({uid, name, qty}) => ({uid, name, qty, original: qty}));
  if (rows.length !== selected.size) return;
  const single = rows.length === 1 ? detail.parts.find(p => p.uid === rows[0].uid) : null;
  const dlg = dialog(single ? '编辑零件' : '批量编辑零件', `
    <form id="batch-form" class="parts-form">
      <p class="form-error" role="alert" hidden></p>
      ${single ? `<div class="field-grid">
        <div class="field"><label for="bf-name">零件名称</label>
          <input id="bf-name" class="input" value="${esc(single.name)}" maxlength="180" required></div>
        <div class="field"><label for="bf-qty">数量（件）</label>
          <input id="bf-qty" type="number" min="1" max="${MAX_PART_QTY}" step="1" class="input mono" value="${single.qty}" required></div>
      </div>` : quantityTable}
      <div class="field">
        <label for="bf-angles">允许旋转角度（留空则不修改）</label>
        <input id="bf-angles" class="input mono" value="${single ? single.angles.join(', ') : ''}" placeholder="保持各自的角度">
        <div class="angle-choices">
          ${ANGLE_PRESETS.map(ap => `<button type="button" class="btn xs" data-ap="${esc(ap.value)}">${esc(ap.label)}</button>`).join('')}
        </div>
      </div>
      <div class="modal-actions">
        <button type="button" class="btn" data-act="cancel">取消</button>
        <button type="submit" class="btn primary">保存修改</button>
      </div>
    </form>`, single ? '' : 'wide');
  const form = $('#batch-form', dlg);
  if (single) {
    $('#bf-qty', form).focus();
    $('#bf-qty', form).select();
  }
  else bindQuantityTable(form, rows);
  dlg.addEventListener('click', e => {
    const ap = e.target.closest('[data-ap]');
    if (ap) $('#bf-angles', dlg).value = ap.dataset.ap;
  });
  form.onsubmit = async e => {
    e.preventDefault();
    const body = {uids};
    try {
      if (single) {
        const name = $('#bf-name', form).value.trim();
        if (name !== single.name) body.name = name;
        rows[0].qty = quantity($('#bf-qty', form).value);
      }
      if (rows.some(r => Number(r.qty) !== r.original)) Object.assign(body, batchQuantities(rows));
      const angles = $('#bf-angles', form).value.trim();
      if (angles && angles !== single?.angles.join(', ')) body.angles = parseAnglesText(angles);
    } catch (err) {
      formError(form, err);
      return;
    }
    if (Object.keys(body).length === 1) return dlg.close();
    await busy($('button[type="submit"]', form), async () => {
      try {
        const result = await save(() => patch(`/projects/${key(detail.id)}/parts/batch`, body));
        if (!dlg.open || !result) return;
        dlg.close();
        notify(`已更新 ${rows.length} 种零件`, 'green');
      } catch (err) {
        if (dlg.open) formError(form, err);
      }
    });
  };
  return dlg;
}
