/** Editable quantity column. Rows are drafts, never references to the live BOM. */
import {icon} from '../icons.js';
import {$, esc, formError} from '../ui.js';
import {MAX_PART_QTY, fileIssue, pasteQuantities, quantity} from './parts.js';

const limits = `type="number" min="1" max="${MAX_PART_QTY}" step="1" inputmode="numeric"`;
export const quantityTable = `
  <section class="qty-table">
    <div class="qty-heading">
      <strong id="qty-summary" aria-live="polite"></strong>
      <label>统一设为 <input class="input sm mono" id="qty-all" ${limits} placeholder="数量"></label>
      <button type="button" class="btn xs" id="qty-reset">重置</button>
    </div>
    <div id="qty-rows"></div>
    <small>可逐行修改，或选中一个数量框后粘贴 Excel 中的一列数量。</small>
  </section>`;

export function bindQuantityTable(form, rows, {files = false} = {}) {
  const table = $('.qty-table', form);
  const list = $('#qty-rows', form);
  const fill = $('#qty-all', form);
  const summary = $('#qty-summary', form);
  const initial = row => row.original ?? 1;
  const label = row => files ? row.file.name : row.name;
  function summarize() {
    const total = rows.reduce((n, r) => n + Number(r.qty), 0);
    const old = rows.reduce((n, r) => n + initial(r), 0);
    const issues = files ? rows.filter(r => fileIssue(r.file)).length : 0;
    summary.textContent = files
      ? `${rows.length} 个文件${issues ? ' · ' + issues + ' 个待移除' : ''}`
      : `${rows.length} 种 · ${old}${old !== total ? ' → ' + total : ''} 件`;
    if (files) $('button[type="submit"]', form).disabled = !rows.length || issues > 0;
  }

  function render() {
    table.hidden = !rows.length;
    list.innerHTML = rows.map((r, i) => {
      const issue = files ? fileIssue(r.file) : '';
      const note = files ? issue || r.file.name.split('.').pop().toUpperCase() : `原 ${r.original} 件`;
      return `<div class="qty-line ${issue ? 'is-error' : ''}">
        <span class="qty-index">${i + 1}</span>
        <span class="qty-name" title="${esc(label(r))}">${esc(label(r))}</span>
        <small>${esc(note)}</small>
        <input class="input sm mono" ${limits} required data-row-qty="${i}" value="${esc(r.qty)}"
               aria-label="${esc(label(r))} 的数量">
        ${files ? `<button class="btn xs ghost icon-only" type="button" data-remove-row="${i}"
                       aria-label="移除 ${esc(label(r))}" title="移除文件">${icon('x', 12)}</button>` : ''}
      </div>`;
    }).join('');
    summarize();
  }

  function uniformQty() {
    fill.setCustomValidity('');
    if (!fill.value) return null;
    try { return quantity(fill.value); }
    catch (err) { fill.setCustomValidity(err.message); return null; }
  }
  function clearUniform() {
    fill.value = '';
    fill.setCustomValidity('');
  }
  fill.oninput = () => {
    const qty = uniformQty();
    if (qty == null) return;
    for (const r of rows) r.qty = qty;
    render();
  };
  $('#qty-reset', form).onclick = () => {
    clearUniform();
    for (const r of rows) r.qty = initial(r);
    formError(form, '');
    render();
  };
  list.oninput = e => {
    const i = e.target.dataset.rowQty;
    if (i == null) return;
    clearUniform();
    rows[i].qty = e.target.value;
    summarize();
  };
  list.onfocusin = e => { if (e.target.dataset.rowQty != null) e.target.select(); };
  list.onpaste = e => {
    const i = e.target.dataset.rowQty;
    if (i == null) return;
    e.preventDefault();
    try {
      pasteQuantities(rows, Number(i), e.clipboardData.getData('text/plain'));
      clearUniform();
      formError(form, '');
      render();
      $(`[data-row-qty="${i}"]`, list).focus();
    } catch (err) { formError(form, err); }
  };
  list.onclick = e => {
    const btn = e.target.closest('[data-remove-row]');
    if (!btn) return;
    rows.splice(Number(btn.dataset.removeRow), 1);
    formError(form, '');
    render();
  };
  render();
  return function appendFiles(files) {
    const qty = uniformQty() ?? 1;
    for (const file of files) rows.push({file, qty});
    formError(form, '');
    render();
    list.scrollTop = list.scrollHeight;
    if (!fill.validity.valid) fill.reportValidity();
  };
}
