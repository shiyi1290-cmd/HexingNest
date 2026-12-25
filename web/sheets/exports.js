/**
 * Production drawing export ledger filter and table renderers.
 */

import {icon} from '../icons.js';
import {$, esc, key, fmtBytes, dateTime, pill, empty} from '../ui.js';

export function populateExportProjectSelect(root, projects, exportProjectFilter) {
  const sel = $('#exp-proj-filter', root);
  if (!sel) return;
  sel.innerHTML = `<option value="">全部工程</option>`
    + (projects || []).map(p => `<option value="${esc(p.id)}" ${exportProjectFilter === p.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('');
}

export function renderExportsTable(root, exportsList) {
  const tbody = $('#exports-tbody', root);
  if (!tbody) return;
  if (!exportsList.length) {
    tbody.innerHTML = `<tr><td colspan="7">${empty('download', '暂无生产图纸导出记录', '在「排样画布」或「方案对比」页导出 PDF / SVG / DXF / ZIP 后会自动登记于此。')}</td></tr>`;
    return;
  }
  tbody.innerHTML = exportsList.map(rec => {
    const fmt = String(rec.format || '').toUpperCase();
    const tone = fmt === 'DXF' ? 'copper' : fmt === 'PDF' ? 'emerald' : fmt === 'BUNDLE' ? 'steel' : 'gray';
    const sha = String(rec.sha256 || '');
    return `<tr>
      <td class="mono" style="white-space:nowrap">${dateTime(rec.created_at)}</td>
      <td><a href="#studio?project=${key(rec.project_id)}">${esc(rec.project_name || rec.project_id)}</a></td>
      <td>
        ${pill(fmt === 'BUNDLE' ? 'ZIP全套' : fmt, tone)}
        ${rec.partial ? pill('含未排', 'copper') : ''}
      </td>
      <td class="mono">${esc(rec.filename)}</td>
      <td class="num-col">${fmtBytes(rec.size_bytes)}</td>
      <td>
        <span class="sha-cell" title="${esc(sha)}">
          <span>${esc(sha.slice(0, 14))}…</span>
          <button type="button" class="btn ghost icon-only xs" data-copy-sha="${esc(sha)}" title="复制完整 SHA-256 校验值">${icon('copy', 12)}</button>
        </span>
      </td>
      <td style="text-align:right">
        <button type="button" class="btn xs soft" data-dl-url="${esc(rec.download_url)}" data-dl-name="${esc(rec.filename)}">
          ${icon('download', 12)}<span>下载</span>
        </button>
      </td>
    </tr>`;
  }).join('');
}
