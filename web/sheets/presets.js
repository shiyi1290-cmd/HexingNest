/**
 * Sheet & material price library table and CRUD modal.
 */

import {icon} from '../icons.js';
import {$, esc, key, post, patch, fmtDim, fmtYuan, pill, dialog, notify, busy, formError, empty} from '../ui.js';

export function renderPresetsTable(root, presets) {
  const tbody = $('#presets-tbody', root);
  if (!tbody) return;
  if (!presets.length) {
    tbody.innerHTML = `<tr><td colspan="7">${empty('sheets', '暂无板材预设', '点击右上角「新增板材预设」添加常用工业板或相纸规格。')}</td></tr>`;
    return;
  }
  tbody.innerHTML = presets.map(p => `
    <tr>
      <td>
        <strong>${esc(p.name)}</strong>
        ${p.notes ? `<div style="font-size:11.5px;color:var(--ink-muted)">${esc(p.notes)}</div>` : ''}
      </td>
      <td>${esc(p.material || '—')} <span class="mono" style="color:var(--ink-muted)">· ${p.thickness_mm ?? 0} mm</span></td>
      <td class="num-col">${fmtDim(p.width)} × ${fmtDim(p.height)}</td>
      <td class="num-col">${fmtDim(p.margin)} / ${fmtDim(p.gap)} mm</td>
      <td class="num-col">${fmtYuan(p.unit_price_m2)}</td>
      <td>${p.allow_hole_nesting ? pill('允许套孔', 'gold') : pill('常规外轮廓', 'gray')}</td>
      <td style="text-align:right;white-space:nowrap">
        <div style="display:inline-flex;gap:4px">
          <button type="button" class="btn xs soft" data-pact="create-proj" data-id="${esc(p.id)}">以此板材新建工程</button>
          <button type="button" class="btn xs" data-pact="edit" data-id="${esc(p.id)}">编辑</button>
          <button type="button" class="btn ghost icon-only xs" data-pact="del" data-id="${esc(p.id)}" title="删除预设">${icon('delete', 13)}</button>
        </div>
      </td>
    </tr>`).join('');
}

export function openPresetModal({preset, onSaved}) {
  const isEdit = Boolean(preset);
  const pr = preset || {
    name: '', material: 'Q235 碳钢', thickness_mm: 2.0, width: 2440, height: 1220,
    sheets: 1, margin: 8, gap: 2, unit_price_m2: 165, allow_hole_nesting: true, notes: '',
  };
  const dlg = dialog(isEdit ? `编辑板材预设 · ${pr.name}` : '新增板材与材质单价预设', `
    <form id="preset-form" style="display:flex;flex-direction:column;gap:10px">
      <p class="form-error" hidden></p>
      <div class="field-grid">
        <div class="field">
          <label for="pr-name">预设名称</label>
          <input id="pr-name" class="input" value="${esc(pr.name)}" maxlength="120" required placeholder="例如：2mm 304不锈钢标准板">
        </div>
        <div class="field">
          <label for="pr-mat">材质名称</label>
          <input id="pr-mat" class="input" value="${esc(pr.material || '')}" required>
        </div>
      </div>
      <div class="field-grid cols-3">
        <div class="field">
          <label for="pr-w">板宽 (mm)</label>
          <input id="pr-w" type="number" step="0.5" min="1" class="input mono" value="${pr.width}" required>
        </div>
        <div class="field">
          <label for="pr-h">板高 (mm)</label>
          <input id="pr-h" type="number" step="0.5" min="1" class="input mono" value="${pr.height}" required>
        </div>
        <div class="field">
          <label for="pr-thick">厚度 (mm)</label>
          <input id="pr-thick" type="number" step="0.1" min="0" class="input mono" value="${pr.thickness_mm ?? 1}" required>
        </div>
      </div>
      <div class="field-grid cols-3">
        <div class="field">
          <label for="pr-margin">边距 margin (mm)</label>
          <input id="pr-margin" type="number" step="0.5" min="0" class="input mono" value="${pr.margin}" required>
        </div>
        <div class="field">
          <label for="pr-gap">件距 gap (mm)</label>
          <input id="pr-gap" type="number" step="0.5" min="0" class="input mono" value="${pr.gap}" required>
        </div>
        <div class="field">
          <label for="pr-price">单价 (¥/m²)</label>
          <input id="pr-price" type="number" step="1" min="0" class="input mono" value="${pr.unit_price_m2 ?? 0}" required>
        </div>
      </div>
      <div class="field-grid">
        <div class="field">
          <label for="pr-sheets">默认最大板数</label>
          <input id="pr-sheets" type="number" step="1" min="1" max="1000" class="input mono" value="${pr.sheets || 1}" required>
        </div>
        <div class="field" style="justify-content:end">
          <label class="check-label" style="height:31px">
            <input id="pr-hole" type="checkbox" ${pr.allow_hole_nesting ? 'checked' : ''}>
            <span>默认启用孔内套料</span>
          </label>
        </div>
      </div>
      <div class="field">
        <label for="pr-notes">工艺备注（可选）</label>
        <input id="pr-notes" class="input" value="${esc(pr.notes || '')}" placeholder="如激光割缝参考、库存规格说明">
      </div>
      <div class="modal-actions">
        <button type="button" class="btn" data-act="cancel">取消</button>
        <button type="submit" class="btn primary">${isEdit ? '保存修改' : '创建预设'}</button>
      </div>
    </form>`);

  $('#preset-form', dlg).onsubmit = async e => {
    e.preventDefault();
    const form = e.currentTarget;
    // Exact Stock schema keys only (extra="forbid")
    const body = {
      name: $('#pr-name', form).value.trim(),
      material: $('#pr-mat', form).value.trim(),
      thickness_mm: Number($('#pr-thick', form).value),
      unit_price_m2: Number($('#pr-price', form).value),
      width: Number($('#pr-w', form).value),
      height: Number($('#pr-h', form).value),
      sheets: Math.max(1, Math.round(Number($('#pr-sheets', form).value))),
      margin: Number($('#pr-margin', form).value),
      gap: Number($('#pr-gap', form).value),
      allow_hole_nesting: $('#pr-hole', form).checked,
      notes: $('#pr-notes', form).value.trim(),
    };
    await busy($('button[type="submit"]', form), async () => {
      try {
        if (isEdit) {
          await patch(`/presets/${key(preset.id)}`, body);
          notify(`板材预设「${body.name}」已更新`, 'green');
        } else {
          await post('/presets', body);
          notify(`板材预设「${body.name}」已创建`, 'green');
        }
        dlg.close();
        await onSaved?.();
      } catch (err) { formError(form, err); }
    });
  };
}
