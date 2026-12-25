/**
 * Engine health cards, solver job queue table, and audit log table renderers.
 */

import {icon} from '../icons.js';
import {$, esc, key, fmtDuration, fmtUptime, dateTime, jobPill, empty} from '../ui.js';

export function renderHealthCards(root, h) {
  const alertsEl = $('#engine-alerts', root);
  const gridEl = $('#health-grid', root);
  if (!gridEl) return;

  if (h?.alerts?.length) {
    alertsEl.innerHTML = `<div class="callout warn">${icon('warn', 15)}<span>${esc(h.alerts.join('；'))}</span></div>`;
  } else {
    alertsEl.innerHTML = '';
  }

  const cards = [
    {label: 'HexingNest 版本', val: h?.version || '0.6.1', sub: h?.status === 'ok' ? '引擎运行正常' : '需关注'},
    {label: 'HiGHS LP 求解器', val: h?.highs_version || '—', sub: '本地紧致压缩核心'},
    {label: 'CPU / 内存', val: h ? `${Math.round(h.cpu_percent)}% / ${Math.round(h.memory_percent)}%` : '—', sub: h ? `${h.cpu_count} 逻辑核心` : ''},
    {label: '数据盘可用空间', val: h ? `${h.disk_free_gb} GB` : '—', sub: h ? `总容量 ${h.disk_total_gb} GB` : ''},
    {label: '服务连续运行', val: h ? fmtUptime(h.uptime_s) : '—', sub: `工程 ${h?.project_count ?? 0} · 方案 ${h?.plan_count ?? 0}`},
    {label: '待排队列', val: `${(h?.active_job ? 1 : 0) + (h?.queued_jobs ?? 0)} 个`, sub: h?.active_job ? '当前正在求解' : '求解器空闲'},
  ];
  gridEl.innerHTML = cards.map(c => `
    <div class="health-card">
      <span>${esc(c.label)}</span>
      <strong>${esc(c.val)}</strong>
      <small>${esc(c.sub)}</small>
    </div>`).join('');
}

export function renderJobsTable(root, jobsList) {
  const tbody = $('#jobs-tbody', root);
  if (!tbody) return;
  if (!jobsList.length) {
    tbody.innerHTML = `<tr><td colspan="7">${empty('cpu', '暂无排样求解任务记录', '在「排样画布」点击开始优化排样后，任务状态会实时显示在这里。')}</td></tr>`;
    return;
  }
  tbody.innerHTML = jobsList.map(j => {
    const active = j.status === 'running' || j.status === 'queued';
    const pct = Math.round((j.progress || 0) * 100);
    return `<tr>
      <td>${jobPill(j.status)}</td>
      <td><a href="#studio?project=${key(j.project_id)}">${esc(j.project_name || j.project_id)}</a></td>
      <td>${esc(j.label || '自动排样')}</td>
      <td>
        <span>${esc(j.stage || j.status)}</span>
        ${active ? `<span class="mono" style="margin-left:6px;color:var(--accent)">${pct}%</span>` : ''}
        ${j.error ? `<div style="font-size:11.5px;color:var(--danger);margin-top:2px">${esc(j.error)}</div>` : ''}
      </td>
      <td class="num-col">${fmtDuration(j.elapsed_s)}</td>
      <td class="mono" style="white-space:nowrap">${dateTime(j.created_at)}</td>
      <td style="text-align:right;white-space:nowrap">
        ${active
          ? `<button type="button" class="btn danger xs" data-cancel-jid="${esc(j.job_id || j.id)}">取消任务</button>`
          : `<a class="btn xs" href="#studio?project=${key(j.project_id)}">打开工程</a>`}
      </td>
    </tr>`;
  }).join('');
}

export function renderAuditTable(root, auditList) {
  const tbody = $('#audit-tbody', root);
  if (!tbody) return;
  if (!auditList.length) {
    tbody.innerHTML = `<tr><td colspan="5">${empty('audit', '暂无审计记录', '')}</td></tr>`;
    return;
  }
  tbody.innerHTML = auditList.map(row => `
    <tr>
      <td class="mono" style="white-space:nowrap">${dateTime(row.created_at, 'full')}</td>
      <td class="mono">${esc(row.actor || 'local')}</td>
      <td><span class="pill gray">${esc(row.action)}</span></td>
      <td class="mono" style="font-size:11.5px">${esc(row.target)}</td>
      <td style="font-size:12px;color:var(--ink-secondary);max-width:360px;word-break:break-all">${esc(row.detail)}</td>
    </tr>`).join('');
}
