import {icon} from './icons.js';
import {
  $, $$, esc, key, api, post, patch, del, upload,
  fmtDim, fmtPct, safeThumbImg, projectStatusPill, sourceKindInfo, pill,
  dialog, confirmBox, notify, showError, busy, formError, empty,
} from './ui.js';

export function mountLibrary(ctx, signal) {
  const root = ctx.root;

  let projects = ctx.projects || [];
  let searchQ = '';
  let statusFilter = 'all'; // 'all' | 'solved' | 'partial' | 'draft'
  let sourceFilter = 'all'; // 'all' | 'demo' | 'user' | 'import'

  root.innerHTML = `
    <div class="page" id="library-page">
      <div class="page-head">
        <div class="page-head-title">
          <h1>工程与样件工作区</h1>
          <p>按场景快速启动新排样任务，或拖入本地 .nest 工程包继续优化与复核。</p>
        </div>
        <div class="page-head-acts">
          <button type="button" class="btn sm" id="btn-seed-demo">${icon('spark', 13)}<span>补齐示例工程</span></button>
          <button type="button" class="btn primary sm" id="btn-new-blank">${icon('plus', 13)}<span>新建空白工程</span></button>
        </div>
      </div>

      <!-- 3 Domain-Native Scenario Starters -->
      <section class="starter-grid" aria-label="按场景快速新建">
        <button type="button" class="starter-card" id="start-industrial">
          <span class="starter-ico">${icon('shapes', 19)}</span>
          <div class="starter-body">
            <strong>工业零件套排</strong>
            <p>预置金属/亚克力整板、切割间隙与孔内套料，支持 SVG/DXF 异形件及带孔件混排。</p>
          </div>
        </button>
        <button type="button" class="starter-card" id="start-photo">
          <span class="starter-ico steel">${icon('image', 19)}</span>
          <div class="starter-body">
            <strong>照片 / 印前拼版</strong>
            <p>预置 A4/A3 相纸规格与 1:1 物理尺寸约束，保护原图比例不拉伸，一键多页 PDF 导出。</p>
          </div>
        </button>
        <button type="button" class="starter-card" id="start-nest">
          <span class="starter-ico copper">${icon('archive', 19)}</span>
          <div class="starter-body">
            <strong>导入 .nest 工程</strong>
            <p>读取离线 .nest 压缩归档（含原图素材、锁定状态与历史修订），也可直接拖放到本页。</p>
          </div>
        </button>
      </section>
      <input type="file" id="nest-file-input" accept=".nest" hidden>

      <!-- Search & Filter Toolbar -->
      <div class="library-toolbar">
        <div class="toolbar-inline">
          <div class="search-box" style="width:240px">
            ${icon('search', 14)}
            <input type="search" id="lib-search" class="input" placeholder="搜索工程名称、编号或材质…">
          </div>
          <div class="filter-pills" id="lib-status-pills">
            <button type="button" class="filter-pill active" data-lstatus="all">全部状态</button>
            <button type="button" class="filter-pill" data-lstatus="solved">已排完</button>
            <button type="button" class="filter-pill" data-lstatus="partial">有未排</button>
            <button type="button" class="filter-pill" data-lstatus="draft">草稿</button>
          </div>
          <div class="filter-pills" id="lib-source-pills">
            <button type="button" class="filter-pill active" data-lsource="all">全部来源</button>
            <button type="button" class="filter-pill" data-lsource="demo">示例</button>
            <button type="button" class="filter-pill" data-lsource="user">自建</button>
            <button type="button" class="filter-pill" data-lsource="import">导入</button>
          </div>
        </div>
        <span class="mono" style="font-size:12px;color:var(--ink-muted)" id="lib-total">0 个工程</span>
      </div>

      <!-- Architectural Project Cards -->
      <div class="project-grid" id="lib-grid"></div>
    </div>

    <div class="drop-overlay" id="lib-drop-overlay" hidden>
      <div class="drop-overlay-box">
        ${icon('archive', 28)}
        <span>释放 .nest 工程归档文件以导入到工作区</span>
      </div>
    </div>`;

  function renderGrid() {
    const grid = $('#lib-grid', root);
    const totalEl = $('#lib-total', root);
    if (!grid) return;

    const q = searchQ.trim().toLowerCase();
    const list = projects.filter(p => {
      if (statusFilter !== 'all' && p.status !== statusFilter) return false;
      if (sourceFilter !== 'all' && p.source_kind !== sourceFilter) return false;
      if (q && !`${p.name || ''} ${p.code || ''} ${p.material || ''} ${p.notes || ''}`.toLowerCase().includes(q)) return false;
      return true;
    });

    if (totalEl) totalEl.textContent = `显示 ${list.length} / ${projects.length} 个工程`;

    if (!list.length) {
      grid.innerHTML = `<div style="grid-column:1/-1">${empty('library', '没有匹配的工程', '尝试切换筛选条件，或点击上方场景卡片创建新工程。')}</div>`;
      return;
    }

    grid.innerHTML = list.map(p => {
      const m = p.active_metrics || {};
      const src = sourceKindInfo(p.source_kind);
      const isCurrent = p.id === ctx.projectId;
      return `
        <article class="project-card ${isCurrent ? 'current' : ''}" data-pid="${esc(p.id)}">
          <div class="project-thumb-wrap" data-open-pid="${esc(p.id)}" title="点击打开排样画布">
            <div class="project-thumb-plate">${safeThumbImg(p.thumbnail_svg, p.name)}</div>
            <div class="project-thumb-badges">
              ${projectStatusPill(p.status)}
              ${pill(src.label, src.tone)}
            </div>
          </div>
          <div class="project-card-body">
            <div class="project-card-head">
              <strong title="${esc(p.name)}">${esc(p.name)}</strong>
              <span class="project-code">${esc(p.code || '')}</span>
            </div>
            <div class="project-spec-line" title="${esc(p.material || '')}">
              ${fmtDim(p.width)}×${fmtDim(p.height)} mm · ${esc(p.material || '标准板')} · ${p.thickness_mm ?? 0}mm
            </div>
            <div class="project-metrics-mini">
              <div class="pm-cell"><span>件数</span><b>${p.parts_count ?? 0}</b></div>
              <div class="pm-cell"><span>板数</span><b>${m.sheets ?? '—'}</b></div>
              <div class="pm-cell"><span>紧致密度</span><b style="color:var(--accent)">${m.density != null ? fmtPct(m.density) : '—'}</b></div>
              <div class="pm-cell"><span>套孔</span><b style="color:${(m.hole_nested || 0) > 0 ? 'var(--gold)' : 'var(--ink)'}">${m.hole_nested ?? 0}</b></div>
            </div>
            <div class="project-card-foot">
              <button type="button" class="btn primary sm" data-open-pid="${esc(p.id)}">
                ${icon('studio', 13)}<span>打开排样</span>
              </button>
              <div class="project-card-acts">
                <button type="button" class="btn ghost icon-only sm" data-dup-pid="${esc(p.id)}" title="复制工程">${icon('copy', 14)}</button>
                <button type="button" class="btn ghost icon-only sm" data-edit-pid="${esc(p.id)}" title="重命名与编辑说明">${icon('edit', 14)}</button>
                <button type="button" class="btn ghost icon-only sm" data-del-pid="${esc(p.id)}" title="删除工程">${icon('delete', 14)}</button>
              </div>
            </div>
          </div>
        </article>`;
    }).join('');
  }

  async function fetchProjects() {
    try {
      const out = await api('/projects', {signal});
      if (signal.aborted) return;
      projects = out.items || [];
      renderGrid();
    } catch (err) {
      if (err?.name !== 'AbortError') showError(err);
    }
  }

  function openNewProjectModal(scenario = 'industrial') {
    const presets = ctx.presets || [];
    const pickPreset = () => {
      if (scenario === 'photo') {
        return presets.find(p => /A4|相纸|照片|A3/.test(p.name + p.material)) || presets[0];
      }
      return presets.find(p => p.allow_hole_nesting) || presets[0];
    };
    const pr = pickPreset() || {
      width: scenario === 'photo' ? 210 : 2440,
      height: scenario === 'photo' ? 297 : 1220,
      material: scenario === 'photo' ? '相纸' : 'Q235 碳钢',
      thickness_mm: scenario === 'photo' ? 0.3 : 2.0,
      margin: scenario === 'photo' ? 5 : 8,
      gap: 2,
      sheets: 1,
      unit_price_m2: scenario === 'photo' ? 12 : 165,
      allow_hole_nesting: scenario !== 'photo',
    };

    const title = scenario === 'photo' ? '新建照片 / 印前拼版工程' : '新建工业零件套排工程';
    const defaultName = scenario === 'photo' ? '照片拼版工程' : '工业套排工程';

    const dlg = dialog(title, `
      <form id="np-form" style="display:flex;flex-direction:column;gap:10px">
        <p class="form-error" hidden></p>
        <div class="field-grid">
          <div class="field">
            <label for="np-name">工程名称</label>
            <input id="np-name" class="input" value="${esc(defaultName)}" maxlength="120" required>
          </div>
          <div class="field">
            <label for="np-preset">套用板材库预设</label>
            <select id="np-preset" class="select">
              <option value="">自定义参数</option>
              ${presets.map(p => `<option value="${esc(p.id)}" ${pr.id === p.id ? 'selected' : ''}>${esc(p.name)}（${fmtDim(p.width)}×${fmtDim(p.height)}）</option>`).join('')}
            </select>
          </div>
        </div>
        <div class="field-grid cols-3">
          <div class="field">
            <label for="np-w">板宽 (mm)</label>
            <input id="np-w" type="number" step="0.5" min="1" class="input mono" value="${pr.width}" required>
          </div>
          <div class="field">
            <label for="np-h">板高 (mm)</label>
            <input id="np-h" type="number" step="0.5" min="1" class="input mono" value="${pr.height}" required>
          </div>
          <div class="field">
            <label for="np-sheets">最大板数</label>
            <input id="np-sheets" type="number" step="1" min="1" max="1000" class="input mono" value="${pr.sheets || 1}" required>
          </div>
        </div>
        <div class="field-grid cols-3">
          <div class="field">
            <label for="np-margin">边距 margin (mm)</label>
            <input id="np-margin" type="number" step="0.5" min="0" class="input mono" value="${pr.margin}" required>
          </div>
          <div class="field">
            <label for="np-gap">件距 gap (mm)</label>
            <input id="np-gap" type="number" step="0.5" min="0" class="input mono" value="${pr.gap}" required>
          </div>
          <div class="field">
            <label for="np-price">单价 (¥/m²)</label>
            <input id="np-price" type="number" step="1" min="0" class="input mono" value="${pr.unit_price_m2 ?? 0}" required>
          </div>
        </div>
        <div class="field-grid">
          <div class="field">
            <label for="np-mat">材质名称</label>
            <input id="np-mat" class="input" value="${esc(pr.material || '')}">
          </div>
          <div class="field">
            <label for="np-thick">板厚 (mm)</label>
            <input id="np-thick" type="number" step="0.1" min="0" class="input mono" value="${pr.thickness_mm ?? 1}">
          </div>
        </div>
        <label class="check-label">
          <input id="np-hole" type="checkbox" ${pr.allow_hole_nesting ? 'checked' : ''}>
          <span>允许孔内套料（小件嵌入大件内孔）</span>
        </label>
        ${scenario === 'industrial' ? `<label class="check-label">
          <input id="np-starter-parts" type="checkbox">
          <span>同时生成示例 L 形件与带孔方框（便于快速验证套排）</span>
        </label>` : ''}
        <div class="modal-actions">
          <button type="button" class="btn" data-act="cancel">取消</button>
          <button type="submit" class="btn primary">${icon('plus', 13)}<span>创建并进入画布</span></button>
        </div>
      </form>`);

    $('#np-preset', dlg).onchange = e => {
      const sel = presets.find(x => x.id === e.target.value);
      if (!sel) return;
      $('#np-w', dlg).value = sel.width;
      $('#np-h', dlg).value = sel.height;
      $('#np-sheets', dlg).value = sel.sheets || 1;
      $('#np-margin', dlg).value = sel.margin;
      $('#np-gap', dlg).value = sel.gap;
      $('#np-price', dlg).value = sel.unit_price_m2 ?? 0;
      $('#np-mat', dlg).value = sel.material || '';
      $('#np-thick', dlg).value = sel.thickness_mm ?? 1;
      $('#np-hole', dlg).checked = Boolean(sel.allow_hole_nesting);
    };

    $('#np-form', dlg).onsubmit = async e => {
      e.preventDefault();
      const form = e.currentTarget;
      const body = {
        name: $('#np-name', form).value.trim() || defaultName,
        width: Number($('#np-w', form).value),
        height: Number($('#np-h', form).value),
        sheets: Math.max(1, Math.round(Number($('#np-sheets', form).value))),
        margin: Number($('#np-margin', form).value),
        gap: Number($('#np-gap', form).value),
        unit_price_m2: Number($('#np-price', form).value),
        material: $('#np-mat', form).value.trim(),
        thickness_mm: Number($('#np-thick', form).value),
        allow_hole_nesting: $('#np-hole', form).checked,
      };
      const addStarter = Boolean($('#np-starter-parts', form)?.checked);

      await busy($('button[type="submit"]', form), async () => {
        try {
          const created = await post('/projects', body);
          if (addStarter) {
            const fw = Math.min(300, Math.max(20, Math.round(body.width * 0.4)));
            const fh = Math.min(220, Math.max(20, Math.round(body.height * 0.4)));
            const hm = Math.min(32, Math.max(3, Math.floor(Math.min(fw, fh) / 5)));
            await post(`/projects/${key(created.id)}/parts`, {
              kind: 'frame', name: '带孔外框', width: fw,
              height: fh, qty: 2, angles: [0, 90], hole_margin: hm,
            }).catch(() => {});
            await post(`/projects/${key(created.id)}/parts`, {
              kind: 'l_shape', name: 'L形支架', width: Math.min(180, Math.max(20, Math.round(body.width * 0.25))),
              height: Math.min(140, Math.max(20, Math.round(body.height * 0.25))), qty: 4, angles: [0, 90, 180, 270],
            }).catch(() => {});
          }
          dlg.close();
          notify(`工程「${created.name}」已创建`, 'green');
          await ctx.refresh('projects');
          ctx.setProjectId(created.id);
          ctx.go('studio', {project: created.id});
        } catch (err) { formError(form, err); }
      });
    };
  }

  function openEditProjectModal(proj) {
    const dlg = dialog(`编辑工程信息 · ${proj.name}`, `
      <form id="ep-form" style="display:flex;flex-direction:column;gap:10px">
        <p class="form-error" hidden></p>
        <div class="field">
          <label for="ep-name">工程名称</label>
          <input id="ep-name" class="input" value="${esc(proj.name)}" maxlength="120" required>
        </div>
        <div class="field-grid">
          <div class="field">
            <label for="ep-mat">材质</label>
            <input id="ep-mat" class="input" value="${esc(proj.material || '')}">
          </div>
          <div class="field">
            <label for="ep-price">单价 (¥/m²)</label>
            <input id="ep-price" type="number" step="1" min="0" class="input mono" value="${proj.unit_price_m2 ?? 0}">
          </div>
        </div>
        <div class="field">
          <label for="ep-notes">备注说明</label>
          <textarea id="ep-notes" class="textarea">${esc(proj.notes || '')}</textarea>
        </div>
        <div class="modal-actions">
          <button type="button" class="btn" data-act="cancel">取消</button>
          <button type="submit" class="btn primary">保存信息</button>
        </div>
      </form>`, 'compact');

    $('#ep-form', dlg).onsubmit = async e => {
      e.preventDefault();
      const form = e.currentTarget;
      const body = {
        name: $('#ep-name', form).value.trim(),
        material: $('#ep-mat', form).value.trim(),
        unit_price_m2: Number($('#ep-price', form).value),
        notes: $('#ep-notes', form).value.trim(),
      };
      await busy($('button[type="submit"]', form), async () => {
        try {
          await patch(`/projects/${key(proj.id)}`, body);
          dlg.close();
          notify('工程信息已保存', 'green');
          await ctx.refresh('projects');
          await fetchProjects();
        } catch (err) { formError(form, err); }
      });
    };
  }

  async function importNestFile(file) {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith('.nest')) {
      notify('请选择扩展名为 .nest 的工程归档文件。', 'orange');
      return;
    }
    const fd = new FormData();
    fd.append('file', file);
    try {
      const created = await upload('/projects/import-nest', fd);
      notify(`已导入工程「${created.name}」`, 'green');
      await ctx.refresh('projects');
      ctx.setProjectId(created.id);
      ctx.go('studio', {project: created.id});
    } catch (err) {
      showError(err);
    }
  }

  // Event Wiring
  $('#start-industrial', root).onclick = () => openNewProjectModal('industrial');
  $('#btn-new-blank', root).onclick = () => openNewProjectModal('industrial');
  $('#start-photo', root).onclick = () => openNewProjectModal('photo');

  const nestInput = $('#nest-file-input', root);
  $('#start-nest', root).onclick = () => nestInput.click();
  nestInput.onchange = () => {
    const f = nestInput.files?.[0];
    nestInput.value = '';
    if (f) importNestFile(f);
  };

  $('#btn-seed-demo', root).onclick = e => busy(e.currentTarget, async () => {
    const out = await post('/projects/seed-demo', {});
    if (out.seeded > 0) {
      notify(`已补齐 ${out.seeded} 个内置示例工程`, 'green');
      await ctx.refresh('projects');
      await fetchProjects();
    } else {
      notify('所有内置示例工程均已存在', 'blue');
    }
  });

  $('#lib-search', root).addEventListener('input', e => {
    searchQ = e.target.value;
    renderGrid();
  });

  $('#lib-status-pills', root).addEventListener('click', e => {
    const btn = e.target.closest('[data-lstatus]');
    if (!btn) return;
    statusFilter = btn.dataset.lstatus;
    for (const b of $$('[data-lstatus]', root)) b.classList.toggle('active', b === btn);
    renderGrid();
  });

  $('#lib-source-pills', root).addEventListener('click', e => {
    const btn = e.target.closest('[data-lsource]');
    if (!btn) return;
    sourceFilter = btn.dataset.lsource;
    for (const b of $$('[data-lsource]', root)) b.classList.toggle('active', b === btn);
    renderGrid();
  });

  $('#lib-grid', root).addEventListener('click', async e => {
    const openEl = e.target.closest('[data-open-pid]');
    if (openEl) {
      const pid = openEl.dataset.openPid;
      ctx.setProjectId(pid);
      ctx.go('studio', {project: pid});
      return;
    }

    const dupBtn = e.target.closest('[data-dup-pid]');
    if (dupBtn) {
      const pid = dupBtn.dataset.dupPid;
      await busy(dupBtn, async () => {
        const copy = await post(`/projects/${key(pid)}/duplicate`, {});
        notify(`已复制工程「${copy.name}」`, 'green');
        await ctx.refresh('projects');
        await fetchProjects();
      });
      return;
    }

    const editBtn = e.target.closest('[data-edit-pid]');
    if (editBtn) {
      const proj = projects.find(p => p.id === editBtn.dataset.editPid);
      if (proj) openEditProjectModal(proj);
      return;
    }

    const delBtn = e.target.closest('[data-del-pid]');
    if (delBtn) {
      const pid = delBtn.dataset.delPid;
      const proj = projects.find(p => p.id === pid);
      const ok = await confirmBox('删除工程', `确定永久删除工程「${proj?.name || pid}」及其所有方案与导出文件？此操作不可撤销。`, '确认删除', true);
      if (!ok) return;
      await busy(delBtn, async () => {
        await del(`/projects/${key(pid)}`);
        notify('工程已删除', 'green');
        await ctx.refresh('projects');
        await fetchProjects();
      });
    }
  });

  // Full-page .nest drag-drop overlay
  const pageEl = $('#library-page', root);
  const dropOverlay = $('#lib-drop-overlay', root);
  let dragDepth = 0;
  pageEl.addEventListener('dragenter', e => {
    if (!e.dataTransfer?.types?.includes('Files')) return;
    e.preventDefault();
    dragDepth++;
    dropOverlay.hidden = false;
  }, {signal});
  pageEl.addEventListener('dragover', e => {
    if (!e.dataTransfer?.types?.includes('Files')) return;
    e.preventDefault();
  }, {signal});
  pageEl.addEventListener('dragleave', () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) dropOverlay.hidden = true;
  }, {signal});
  pageEl.addEventListener('drop', e => {
    if (!e.dataTransfer?.files?.length) return;
    e.preventDefault();
    dragDepth = 0;
    dropOverlay.hidden = true;
    importNestFile(e.dataTransfer.files[0]);
  }, {signal});

  renderGrid();
  fetchProjects();

  return {
    update(kind) {
      if (kind === 'projects') {
        projects = ctx.projects || [];
        renderGrid();
      }
    },
    destroy() {},
  };
}
