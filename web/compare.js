import {$, $$, key, api, post, notify, showError, busy} from './ui.js';
import {NestCanvas} from './canvas.js';
import {pickActiveSheet} from './canvas/geometry.js';
import {
  buildCompareShell,
  populateProjectSelect,
  populatePlanSelects,
  renderComparisonMetrics,
  renderDualPanes,
  renderSheetBars,
  renderPlansTable,
} from './compare/render.js';
import {openReviewModal, openExportPlanModal} from './compare/modals.js';

export function mountCompare(ctx, signal) {
  const root = ctx.root;

  let projectId = ctx.params.get('project') || ctx.pickDefaultProjectId();
  let projectPlans = [];
  let allPlans = [];
  let planAId = '';
  let planBId = '';
  let canvasDataA = null;
  let canvasDataB = null;
  let sheetA = 1;
  let sheetB = 1;
  let syncPanZoom = true;
  let syncingCam = false;

  // History table filters
  let scopeAll = false;
  let reviewFilter = 'all';
  let searchQ = '';
  let allSeq = 0;
  let pairSeq = 0;

  root.innerHTML = buildCompareShell();

  const canvasA = new NestCanvas($('#cmp-canvas-a', root), {
    readOnly: true,
    showLabels: false,
    onCameraChange(cam) {
      if (!syncPanZoom || syncingCam) return;
      syncingCam = true;
      canvasB.setCamera(cam);
      syncingCam = false;
    },
  });

  const canvasB = new NestCanvas($('#cmp-canvas-b', root), {
    readOnly: true,
    showLabels: false,
    onCameraChange(cam) {
      if (!syncPanZoom || syncingCam) return;
      syncingCam = true;
      canvasA.setCamera(cam);
      syncingCam = false;
    },
  });

  function drawTable() {
    renderPlansTable(root, {
      plans: scopeAll ? allPlans : projectPlans,
      projectId,
      planAId,
      planBId,
      reviewFilter,
      searchQ,
    });
  }

  function drawPanes() {
    renderDualPanes(root, {projectPlans, planAId, planBId, canvasDataA, canvasDataB, sheetA, sheetB});
  }

  async function loadCanvasPair({fit = true} = {}) {
    if (!projectId) return;
    const reqId = ++pairSeq;
    const reqPid = projectId;
    const reqA = planAId;
    const reqB = planBId;
    const reqs = [
      reqA ? api(`/projects/${key(reqPid)}/canvas?plan_id=${key(reqA)}`, {signal}) : Promise.resolve(null),
      reqB ? api(`/projects/${key(reqPid)}/canvas?plan_id=${key(reqB)}`, {signal}) : Promise.resolve(null),
    ];
    try {
      const [cvA, cvB] = await Promise.all(reqs);
      if (signal.aborted || reqId !== pairSeq || projectId !== reqPid || planAId !== reqA || planBId !== reqB) return;
      canvasDataA = cvA;
      canvasDataB = cvB;
      sheetA = pickActiveSheet(sheetA, cvA);
      sheetB = pickActiveSheet(sheetB, cvB);
      renderComparisonMetrics(root, {projectPlans, planAId, planBId, canvasDataA, canvasDataB});
      drawPanes();
      renderSheetBars(root, {canvasDataA, canvasDataB});
      drawTable();
      canvasA.setData(canvasDataA, sheetA, {fit});
      canvasB.setData(canvasDataB, sheetB, {fit});
    } catch (err) {
      if (err?.name !== 'AbortError' && reqId === pairSeq) showError(err);
    }
  }

  async function loadAll(pid, {fit = true} = {}) {
    const reqId = ++allSeq;
    projectId = pid || projectId || ctx.pickDefaultProjectId();
    const targetPid = projectId;
    if (targetPid) ctx.setProjectId(targetPid);
    populateProjectSelect(root, {projects: ctx.projects, projectId: targetPid});
    try {
      const [pRes, allRes] = await Promise.all([
        targetPid ? api(`/projects/${key(targetPid)}/plans`, {signal}) : Promise.resolve({items: []}),
        api('/plans?limit=80', {signal}),
      ]);
      if (signal.aborted || reqId !== allSeq || projectId !== targetPid) return;
      projectPlans = pRes.items || [];
      allPlans = allRes.items || [];
      if (!projectPlans.some(p => p.id === planAId)) {
        planAId = projectPlans[1]?.id || projectPlans[0]?.id || '';
      }
      if (!projectPlans.some(p => p.id === planBId)) {
        const active = projectPlans.find(p => p.is_active);
        planBId = (active && active.id !== planAId ? active.id : projectPlans[0]?.id) || '';
      }
      populatePlanSelects(root, {projectPlans, planAId, planBId});
      await loadCanvasPair({fit});
    } catch (err) {
      if (err?.name !== 'AbortError' && reqId === allSeq) showError(err);
    }
  }

  // Controls Wiring
  $('#cmp-sync', root).onchange = e => { syncPanZoom = e.target.checked; };
  $('#cmp-fit-both', root).onclick = () => {
    syncingCam = true;
    try {
      canvasA.fitToView();
      canvasB.fitToView();
    } finally {
      syncingCam = false;
    }
  };
  $('#cmp-swap', root).onclick = () => {
    [planAId, planBId] = [planBId, planAId];
    [sheetA, sheetB] = [sheetB, sheetA];
    populatePlanSelects(root, {projectPlans, planAId, planBId});
    loadCanvasPair({fit: true});
  };
  $('#cmp-refresh', root).onclick = () => loadAll(projectId);

  $('#cmp-project', root).onchange = e => {
    planAId = '';
    planBId = '';
    sheetA = 1;
    sheetB = 1;
    loadAll(e.target.value);
  };
  $('#cmp-plan-a', root).onchange = e => {
    planAId = e.target.value;
    sheetA = 1;
    loadCanvasPair({fit: true});
  };
  $('#cmp-plan-b', root).onchange = e => {
    planBId = e.target.value;
    sheetB = 1;
    loadCanvasPair({fit: true});
  };

  root.addEventListener('click', e => {
    const sp = e.target.closest('[data-pane-sheet]');
    if (sp) {
      const [side, numStr] = sp.dataset.paneSheet.split(':');
      const no = Number(numStr);
      if (side === 'a') { sheetA = no; canvasA.setSheet(no); }
      else { sheetB = no; canvasB.setSheet(no); }
      drawPanes();
      return;
    }

    const sc = e.target.closest('[data-scope]');
    if (sc) {
      scopeAll = sc.dataset.scope === 'all';
      for (const b of $$('[data-scope]', root)) b.classList.toggle('active', b === sc);
      drawTable();
      return;
    }

    const rf = e.target.closest('[data-rstatus]');
    if (rf) {
      reviewFilter = rf.dataset.rstatus;
      for (const b of $$('[data-rstatus]', root)) b.classList.toggle('active', b === rf);
      drawTable();
    }
  }, {signal});

  $('#cmp-search', root).addEventListener('input', e => {
    searchQ = e.target.value;
    drawTable();
  });

  $('#cmp-table-body', root).addEventListener('click', async e => {
    const btn = e.target.closest('[data-act-plan]');
    if (!btn) return;
    const act = btn.dataset.actPlan;
    const pid = btn.dataset.pid;
    const planId = btn.dataset.plan;
    const plan = (scopeAll ? allPlans : projectPlans).find(p => p.id === planId);
    if (!plan) return;

    if (act === 'activate') {
      await busy(btn, async () => {
        await post(`/projects/${key(pid)}/plans/${key(planId)}/activate`, {});
        notify('已激活为工程当前方案', 'green');
        await ctx.refresh('projects');
        await loadAll(projectId);
      });
    } else if (act === 'setA' || act === 'setB') {
      if (pid !== projectId) {
        projectId = pid;
        if (act === 'setA') planAId = planId; else planBId = planId;
        await loadAll(pid);
      } else {
        if (act === 'setA') { planAId = planId; sheetA = 1; }
        else { planBId = planId; sheetB = 1; }
        populatePlanSelects(root, {projectPlans, planAId, planBId});
        await loadCanvasPair({fit: true});
      }
      window.scrollTo({top: 0, behavior: 'smooth'});
    } else if (act === 'review') {
      openReviewModal({pid, plan, onSaved: () => loadAll(projectId)});
    } else if (act === 'export') {
      let hasImages = false;
      const matchesA = canvasDataA?.project_id === pid && canvasDataA?.plan_id === plan.id && canvasDataA?.parts;
      const matchesB = canvasDataB?.project_id === pid && canvasDataB?.plan_id === plan.id && canvasDataB?.parts;
      if (matchesA) {
        hasImages = Object.values(canvasDataA.parts).some(p => Boolean(p.asset_url));
      } else if (matchesB) {
        hasImages = Object.values(canvasDataB.parts).some(p => Boolean(p.asset_url));
      } else {
        const proj = ctx.projects.find(p => p.id === pid);
        if (typeof proj?.has_images === 'boolean') {
          hasImages = proj.has_images;
        } else {
          try {
            const det = await api(`/projects/${key(pid)}`, {signal});
            if (signal.aborted) return;
            hasImages = (det.parts || []).some(p => Boolean(p.asset));
          } catch (err) {
            if (err?.name !== 'AbortError') showError(err);
            return;
          }
        }
      }
      if (signal.aborted) return;
      openExportPlanModal({pid, plan, hasImages, signal});
    }
  });

  loadAll(projectId);

  return {
    update(kind, payload) {
      if (kind === 'theme') {
        canvasA.render();
        canvasB.render();
      } else if (kind === 'projects') {
        populateProjectSelect(root, {projects: ctx.projects, projectId});
      } else if (kind === 'project_switched') {
        planAId = '';
        planBId = '';
        loadAll(payload);
      } else if (kind === 'ws' && payload && (payload.kind === 'job_done' || payload.kind === 'project_updated')) {
        const evtPid = payload.project_id || payload.job?.project_id;
        if (!scopeAll && evtPid && evtPid !== projectId) return;
        loadAll(projectId, {fit: false});
      }
    },
    destroy() {
      canvasA.destroy();
      canvasB.destroy();
    },
  };
}
