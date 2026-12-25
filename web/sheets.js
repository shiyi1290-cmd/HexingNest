import {icon} from './icons.js';
import {
  $, $$, key, api, post, del, triggerDownloadUrl, downloadPostBlob, copyText,
  confirmBox, notify, showError, busy,
} from './ui.js';
import {VALID_TABS, buildSheetsShell} from './sheets/template.js';
import {renderPresetsTable, openPresetModal} from './sheets/presets.js';
import {populateExportProjectSelect, renderExportsTable} from './sheets/exports.js';
import {renderHealthCards, renderJobsTable, renderAuditTable} from './sheets/engine.js';

export function mountSheets(ctx, signal) {
  const root = ctx.root;

  const initialTab = ctx.params.get('tab');
  let activeTab = VALID_TABS.has(initialTab) ? initialTab : 'presets';

  let presets = ctx.presets || [];
  let exportsList = [];
  let exportProjectFilter = '';
  let jobsList = [];
  let auditList = [];
  let auditQ = '';
  let auditLoaded = false;

  root.innerHTML = buildSheetsShell();

  function syncTabs() {
    for (const btn of $$('[data-stab]', root)) {
      const on = btn.dataset.stab === activeTab;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-selected', String(on));
    }
    for (const sec of $$('[data-panel]', root)) {
      sec.hidden = sec.dataset.panel !== activeTab;
    }

    const acts = $('#sheets-head-acts', root);
    if (activeTab === 'presets') {
      acts.innerHTML = `<button type="button" class="btn primary sm" id="btn-add-preset">${icon('plus', 13)}<span>新增板材预设</span></button>`;
      $('#btn-add-preset', acts).onclick = () => openPresetModal({preset: null, onSaved: refreshPresets});
    } else if (activeTab === 'engine') {
      acts.innerHTML = `<button type="button" class="btn sm" id="btn-backup-db">${icon('storage', 13)}<span>下载 SQLite 在线备份</span></button>`;
      $('#btn-backup-db', acts).onclick = e => busy(e.currentTarget, async () => {
        const name = await downloadPostBlob('/ops/backup', 'hexing.sqlite3');
        notify(`已生成并下载在线备份：${name}`, 'green');
      });
    } else {
      acts.innerHTML = `<a class="btn sm" href="#studio">${icon('studio', 13)}<span>返回画布导出</span></a>`;
    }

    if (activeTab === 'presets') renderPresetsTable(root, presets);
    else if (activeTab === 'exports') loadExports();
    else if (activeTab === 'engine') {
      renderHealthCards(root, ctx.health);
      loadJobs();
    }
  }

  async function refreshPresets() {
    await ctx.refresh('presets');
    presets = ctx.presets || [];
    renderPresetsTable(root, presets);
  }

  async function loadExports() {
    populateExportProjectSelect(root, ctx.projects, exportProjectFilter);
    try {
      const q = exportProjectFilter ? `?project_id=${key(exportProjectFilter)}&limit=100` : '?limit=100';
      const out = await api('/exports' + q, {signal});
      if (signal.aborted) return;
      exportsList = out.items || [];
      renderExportsTable(root, exportsList);
    } catch (err) {
      if (err?.name !== 'AbortError') showError(err);
    }
  }

  async function loadJobs() {
    try {
      const out = await api('/jobs?limit=50', {signal});
      if (signal.aborted) return;
      jobsList = out.items || [];
      renderJobsTable(root, jobsList);
    } catch (err) {
      if (err?.name !== 'AbortError') showError(err);
    }
  }

  async function loadAudit() {
    try {
      const q = auditQ.trim() ? `&q=${key(auditQ.trim())}` : '';
      const out = await api('/audit?limit=100' + q, {signal});
      if (signal.aborted) return;
      auditList = out.items || [];
      auditLoaded = true;
      renderAuditTable(root, auditList);
    } catch (err) {
      if (err?.name !== 'AbortError') showError(err);
    }
  }

  // Event Wiring
  root.addEventListener('click', e => {
    const tabBtn = e.target.closest('[data-stab]');
    if (tabBtn) {
      activeTab = tabBtn.dataset.stab;
      syncTabs();
    }
  }, {signal});

  $('#presets-tbody', root).addEventListener('click', async e => {
    const btn = e.target.closest('[data-pact]');
    if (!btn) return;
    const act = btn.dataset.pact;
    const pr = presets.find(x => x.id === btn.dataset.id);
    if (!pr) return;

    if (act === 'create-proj') {
      await busy(btn, async () => {
        const created = await post('/projects', {
          name: `${pr.name} 排样`,
          preset_id: pr.id,
        });
        notify(`已基于「${pr.name}」新建工程`, 'green');
        await ctx.refresh('projects');
        ctx.setProjectId(created.id);
        ctx.go('studio', {project: created.id});
      });
    } else if (act === 'edit') {
      openPresetModal({preset: pr, onSaved: refreshPresets});
    } else if (act === 'del') {
      const ok = await confirmBox('删除板材预设', `确定删除板材预设「${pr.name}」？不会影响已创建的工程。`, '确认删除', true);
      if (!ok) return;
      await busy(btn, async () => {
        await del(`/presets/${key(pr.id)}`);
        notify('板材预设已删除', 'green');
        await refreshPresets();
      });
    }
  });

  $('#exp-proj-filter', root).onchange = e => {
    exportProjectFilter = e.target.value;
    loadExports();
  };
  $('#exp-refresh', root).onclick = () => loadExports();

  $('#exports-tbody', root).addEventListener('click', e => {
    const cp = e.target.closest('[data-copy-sha]');
    if (cp) {
      copyText(cp.dataset.copySha, '已复制完整 SHA-256 校验值');
      return;
    }
    const dl = e.target.closest('[data-dl-url]');
    if (dl) {
      triggerDownloadUrl(dl.dataset.dlUrl, dl.dataset.dlName);
    }
  });

  $('#jobs-refresh', root).onclick = () => {
    ctx.refresh('health').catch(() => {});
    loadJobs();
  };

  $('#jobs-tbody', root).addEventListener('click', async e => {
    const cancelBtn = e.target.closest('[data-cancel-jid]');
    if (!cancelBtn) return;
    await busy(cancelBtn, async () => {
      await post(`/jobs/${key(cancelBtn.dataset.cancelJid)}/cancel`, {});
      notify('已发送取消指令', 'orange');
      await loadJobs();
      ctx.refresh('health').catch(() => {});
    });
  });

  $('#audit-details', root).addEventListener('toggle', e => {
    if (e.currentTarget.open && !auditLoaded) loadAudit();
  });

  let auditTimer = null;
  $('#audit-search', root).addEventListener('input', e => {
    auditQ = e.target.value;
    clearTimeout(auditTimer);
    auditTimer = setTimeout(loadAudit, 220);
  });
  $('#audit-refresh', root).onclick = () => loadAudit();

  syncTabs();

  return {
    update(kind, payload) {
      if (kind === 'presets') {
        presets = ctx.presets || [];
        if (activeTab === 'presets') renderPresetsTable(root, presets);
      } else if (kind === 'projects') {
        if (activeTab === 'exports') populateExportProjectSelect(root, ctx.projects, exportProjectFilter);
      } else if (kind === 'health') {
        if (activeTab === 'engine') renderHealthCards(root, ctx.health);
      } else if (kind === 'ws' && payload) {
        if (payload.kind === 'export_created' && activeTab === 'exports') {
          loadExports();
        } else if ((payload.kind === 'job_progress' || payload.kind === 'job_done') && activeTab === 'engine') {
          renderHealthCards(root, ctx.health);
          loadJobs();
        }
      }
    },
    destroy() {
      clearTimeout(auditTimer);
    },
  };
}
