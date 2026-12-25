import {icon} from './icons.js';
import {
  $, esc, key, api, post, patch, upload, triggerDownloadUrl,
  fmtDim, confirmBox, notify, showError, busy, empty, isTyping,
} from './ui.js';
import {NestCanvas} from './canvas.js';
import {getSheetNumbers, pickActiveSheet} from './canvas/geometry.js';
import {buildStudioShell} from './studio/template.js';
import {mountPartsDock} from './studio/dock.js';
import {copiesOf} from './studio/parts.js';
import {renderSelectionInspector, bindSelectionInspectorEvents} from './studio/inspector.js';
import {
  populatePresetDropdown,
  syncStockForm,
  renderSheetStrip,
  renderOverviewGrid,
  renderMetricsStrip,
  renderGeosAndExport,
  renderJobStrip,
} from './studio/panels.js';

export function mountStudio(ctx, signal) {
  const root = ctx.root;

  // Local studio UI state
  let detail = null;
  let canvasData = null;
  let activeSheet = 1;
  let overviewMode = false;
  let leftCollapsed = false;
  let rightCollapsed = false;
  let layersOpen = false;
  let toolMode = 'select'; // 'select' | 'measure'
  const cameras = new Map();
  let highlightUid = '';
  let selectedPlacement = null; // {uid, copy, sheet}
  let nudgeStep = 1;
  let partialExportKey = '';
  let stockDirty = false;
  let activeJob = null;
  let targetProjectId = '';
  let loadingProject = false;
  let loadSeq = 0;
  function createEditScope() {
    return {chain: Promise.resolve(), queued: 0, needsResync: false};
  }
  let editScope = createEditScope();
  let lastJobDonePlanId = '';

  function exportConfirmKey() {
    if (!detail?.id || !canvasData?.plan_id) return '';
    return `${detail.id}:${canvasData.plan_id}`;
  }

  function isPartialConfirmed() {
    const k = exportConfirmKey();
    return Boolean(k && partialExportKey === k);
  }

  function isWorkspaceReady(pid = detail?.id) {
    return !signal.aborted && !loadingProject && Boolean(pid)
      && detail?.id === pid && targetProjectId === pid;
  }

  function isPlacementLocked(uid, copy, sheet = null) {
    if (!canvasData || !uid) return false;
    if (Array.isArray(canvasData.locks)) {
      return canvasData.locks.some(([u, c]) => u === uid && c === copy);
    }
    const pl = (canvasData.placements || []).find(
      p => p.uid === uid && p.copy === copy && (sheet == null || p.sheet === sheet)
    );
    return Boolean(pl?.locked);
  }

  function isSelectedLocked() {
    return selectedPlacement
      ? isPlacementLocked(selectedPlacement.uid, selectedPlacement.copy, selectedPlacement.sheet)
      : false;
  }

  function applyCanvasState(nextCv, {
    nextDetail = detail,
    fit = false,
    preferredSheet = activeSheet,
    preserveSelection = true,
    settledToken = null,
    source = 'external',
  } = {}) {
    const prevPid = detail?.id || '';
    const nextPid = nextDetail?.id || '';
    const prevPlanId = canvasData?.plan_id || '';
    const nextPlanId = nextCv?.plan_id || '';
    if (fit || prevPid !== nextPid || prevPlanId !== nextPlanId) {
      if (fit || prevPid !== nextPid || source === 'external') cameras.clear();
      partialExportKey = '';
    }
    detail = nextDetail;
    canvasData = nextCv;
    activeSheet = pickActiveSheet(preferredSheet, nextCv);
    if (!preserveSelection || !selectedPlacement) {
      selectedPlacement = null;
      if (!preserveSelection) highlightUid = '';
    } else {
      const stillExists = (canvasData?.placements || []).some(
        p => p.uid === selectedPlacement.uid && p.copy === selectedPlacement.copy && p.sheet === activeSheet
      );
      if (!stillExists) {
        selectedPlacement = null;
        highlightUid = '';
      }
    }
    nestCanvas.setHighlightUid(highlightUid);
    nestCanvas.setData(canvasData, activeSheet, {fit, settledToken, source});
    nestCanvas.setSelected(selectedPlacement);
    renderAllPanels();
  }

  function runSerializedEdit(targetPid, task) {
    if (signal.aborted || !targetPid || targetProjectId !== targetPid || !detail || detail.id !== targetPid) {
      return Promise.resolve();
    }
    const scope = editScope;
    scope.queued += 1;
    const run = async () => {
      try {
        if (signal.aborted || scope !== editScope || targetProjectId !== targetPid) return;
        await task(scope);
      } finally {
        scope.queued = Math.max(0, scope.queued - 1);
        if (scope === editScope && scope.queued === 0 && scope.needsResync
            && !signal.aborted && targetProjectId === targetPid) {
          scope.needsResync = false;
          await loadProject(targetPid, {fit: false});
        }
      }
    };
    scope.chain = scope.chain.then(run, run);
    return scope.chain;
  }

  // Display layers
  const layers = {
    showGrid: true,
    showRulers: true,
    showMargin: true,
    showRemnant: true,
    showHoleHighlight: true,
    showLockHighlight: true,
    showLabels: true,
  };

  root.innerHTML = buildStudioShell();

  const studioEl = $('#studio-root', root);
  const canvasEl = $('#studio-canvas', root);
  const tipEl = $('#canvas-tip', root);
  const cursorHud = $('#cursor-hud', root);
  const measureHud = $('#measure-hud', root);

  const nestCanvas = new NestCanvas(canvasEl, {
    ...layers,
    onSelect: selectItem,
    onHover(item, pos) {
      if (!item || !pos) {
        tipEl.hidden = true;
        return;
      }
      const partMeta = canvasData?.parts?.[item.uid] || {};
      const flags = [];
      if (item.hole_nested) flags.push('孔内套料');
      if (item.locked) flags.push('已锁定');
      if (partMeta.asset_url) flags.push('位图');
      tipEl.innerHTML = `<strong>${esc(item.name)} #${item.copy}</strong>${flags.length ? ` · ${esc(flags.join(' / '))}` : ''}
        <small>X ${fmtDim(item.x)} · Y ${fmtDim(item.y)} mm · ${item.angle}° · ${fmtDim(partMeta.width)}×${fmtDim(partMeta.height)} mm</small>`;
      tipEl.hidden = false;
      const hostRect = $('#canvas-host', root).getBoundingClientRect();
      const left = Math.min(hostRect.width - tipEl.offsetWidth - 10, pos.x + 14);
      const top = Math.max(8, pos.y - tipEl.offsetHeight - 10);
      tipEl.style.left = `${Math.max(8, left)}px`;
      tipEl.style.top = `${top}px`;
    },
    onTransform(movePayload, meta = null) {
      const targetPid = meta?.context?.projectId || detail?.id || '';
      const validOrigin = targetPid && targetPid === targetProjectId && detail?.id === targetPid
        && !loadingProject
        && (!meta?.context?.planId || meta.context.planId === (canvasData?.plan_id || ''));
      if (!validOrigin) {
        nestCanvas.clearPendingMove(meta?.token);
        return Promise.resolve();
      }
      return runSerializedEdit(targetPid, async scope => {
        if (canvasData?.stale) {
          nestCanvas.clearPendingMove(meta?.token);
          return;
        }
        if (isPlacementLocked(movePayload.uid, movePayload.copy, movePayload.sheet)) {
          nestCanvas.clearPendingMove(meta?.token);
          notify('该零件已物理锁定，请按 L 解锁后再修改。', 'orange');
          return;
        }
        try {
          const updated = await post(`/projects/${key(targetPid)}/placements/transform`, movePayload);
          if (signal.aborted || scope !== editScope || targetProjectId !== targetPid) return;
          if (activeSheet === movePayload.sheet
              && (!selectedPlacement || (selectedPlacement.uid === movePayload.uid && selectedPlacement.copy === movePayload.copy))) {
            selectedPlacement = {uid: movePayload.uid, copy: movePayload.copy, sheet: movePayload.sheet};
          }
          applyCanvasState(updated, {
            preferredSheet: activeSheet,
            preserveSelection: true,
            settledToken: meta?.token ?? null,
            source: 'local_edit',
          });
          if (updated.snapped && updated.snapped_shift_mm >= 0.1) {
            notify(`已自动对齐空位（微调 ${updated.snapped_shift_mm} mm）`, 'green');
          }
          ctx.refresh('projects').catch(() => {});
        } catch (err) {
          if (!signal.aborted && scope === editScope && targetProjectId === targetPid) {
            nestCanvas.clearPendingMove(meta?.token);
            showError(err);
            scope.needsResync = true;
          }
        }
      });
    },
    onZoomChange(scale) {
      const btn = $('#btn-zoom-fit', root);
      if (btn) btn.textContent = `${Math.round(scale * 100)}%`;
    },
    onCursorMove(pt) {
      if (!pt) {
        cursorHud.hidden = true;
        return;
      }
      cursorHud.hidden = false;
      cursorHud.textContent = `X ${pt[0].toFixed(1)} · Y ${pt[1].toFixed(1)} mm`;
    },
    onMeasureChange(res) {
      const txt = $('#measure-hud-text', root);
      if (!txt) return;
      if (res) {
        txt.textContent = `距离 ${res.dist.toFixed(2)} mm（ΔX ${Math.abs(res.dx).toFixed(2)} · ΔY ${Math.abs(res.dy).toFixed(2)} mm）`;
      } else {
        txt.textContent = '点击两点测距（自动吸附多边形顶点）';
      }
    },
  });

  const dock = mountPartsDock(root, {
    state: () => ({detail, canvasData, highlightUid, isLight: ctx.getTheme() !== 'dark'}),
    mutation: partMutation,
    locate: locatePart,
  }, signal);

  function drawBom() { dock.render(); }

  function selectItem(item) {
    selectedPlacement = item ? {uid: item.uid, copy: item.copy, sheet: item.sheet} : null;
    highlightUid = item?.uid || '';
    nestCanvas.setSelected(selectedPlacement);
    nestCanvas.setHighlightUid(highlightUid);
    dock.highlight(highlightUid);
    drawInspector();
  }

  function focusSelection() {
    if (!selectedPlacement || overviewMode) return;
    const inspector = $('#sel-inspector', root);
    nestCanvas.focusSelected(inspector.getBoundingClientRect());
    tipEl.hidden = true;
  }

  function locatePart(uid, offset = 0) {
    if (!isWorkspaceReady()) return;
    const copies = copiesOf(canvasData?.placements || [], uid);
    if (!copies.length) {
      selectItem(null);
      highlightUid = uid;
      dock.highlight(uid);
      notify('该零件尚未排入板材。', 'blue');
      return;
    }
    let index = copies.findIndex(p => p.sheet === activeSheet);
    if (offset && selectedPlacement) {
      index = copies.findIndex(p => p.copy === selectedPlacement.copy);
      index = (index + offset + copies.length) % copies.length;
    }
    const item = copies[Math.max(0, index)];
    nestCanvas.cancelDrag();
    setToolMode('select');
    if (item.sheet !== activeSheet || overviewMode) switchSheet(item.sheet);
    selectItem(item);
    focusSelection();
  }

  function drawInspector() {
    renderSelectionInspector(root, {detail, canvasData, selectedPlacement, overviewMode, nudgeStep});
  }

  function drawOverview() {
    renderOverviewGrid(root, canvasData, {activeSheet, overviewMode, isLight: ctx.getTheme() !== 'dark'});
  }

  function renderAllPanels() {
    renderSheetStrip(root, canvasData, {activeSheet, overviewMode});
    drawBom();
    drawInspector();
    renderMetricsStrip(root, canvasData);
    renderGeosAndExport(root, {detail, canvasData, partialExport: isPartialConfirmed()});
    renderJobStrip(root, {detail, activeJob});
    drawOverview();
  }

  function switchSheet(no, {fit = false} = {}) {
    const changed = activeSheet !== no;
    const leavingOverview = overviewMode;
    overviewMode = false;
    if (changed || fit) {
      nestCanvas.cancelDrag();
      if (changed) cameras.set(activeSheet, nestCanvas.getCamera());
      activeSheet = no;
      selectedPlacement = null;
      highlightUid = '';
      nestCanvas.setSelected(null);
      nestCanvas.setHighlightUid('');
      nestCanvas.clearMeasure();
      tipEl.hidden = cursorHud.hidden = true;
      const view = !fit && cameras.get(no);
      if (view) nestCanvas.setCamera(view);
      nestCanvas.setSheet(no, {fit: !view});
    }
    if (changed || fit || leavingOverview) {
      renderSheetStrip(root, canvasData, {activeSheet, overviewMode});
      dock.highlight('');
      drawOverview();
      drawInspector();
    }
  }

  function stepSheet(delta) {
    const sheets = getSheetNumbers(canvasData);
    const no = sheets[sheets.indexOf(activeSheet) + delta];
    if (no != null) switchSheet(no);
  }

  function applyDockState() {
    studioEl.classList.toggle('left-collapsed', leftCollapsed);
    studioEl.classList.toggle('right-collapsed', rightCollapsed);
    $('#btn-expand-left', root).hidden = !leftCollapsed;
    setTimeout(() => nestCanvas.resize(), 0);
  }

  function setToolMode(next) {
    toolMode = next === 'measure' ? 'measure' : 'select';
    nestCanvas.setMode(toolMode);
    $('#tool-select', root).classList.toggle('active', toolMode === 'select');
    $('#tool-measure', root).classList.toggle('active', toolMode === 'measure');
    measureHud.hidden = toolMode !== 'measure';
    if (toolMode === 'measure') tipEl.hidden = true;
  }

  function syncLocks(nextLocks) {
    if (!canvasData) return;
    canvasData.locks = Array.isArray(nextLocks) ? nextLocks : [];
    const lockSet = new Set(canvasData.locks.map(([u, c]) => `${u}#${c}`));
    for (const pl of (canvasData.placements || [])) {
      pl.locked = lockSet.has(`${pl.uid}#${pl.copy}`);
    }
  }

  function applyTransform(payload, {notice} = {}) {
    if (!isWorkspaceReady() || !selectedPlacement) return Promise.resolve();
    const sel = {...selectedPlacement};
    if (isPlacementLocked(sel.uid, sel.copy, sel.sheet)) {
      notify('该零件已物理锁定，请按 L 解锁后再修改。', 'orange');
      return Promise.resolve();
    }
    const targetPid = detail.id;
    return runSerializedEdit(targetPid, async scope => {
      if (canvasData?.stale) return;
      if (isPlacementLocked(sel.uid, sel.copy, sel.sheet)) {
        notify('该零件已物理锁定，请按 L 解锁后再修改。', 'orange');
        return;
      }
      try {
        const updated = await post(`/projects/${key(targetPid)}/placements/transform`, {
          uid: sel.uid,
          copy: Math.round(sel.copy),
          sheet: Math.round(sel.sheet),
          ...payload,
        });
        if (signal.aborted || scope !== editScope || targetProjectId !== targetPid) return;
        applyCanvasState(updated, {preferredSheet: activeSheet, preserveSelection: true, source: 'local_edit'});
        if (notice) notify(notice, 'green');
      } catch (err) {
        if (!signal.aborted && scope === editScope && targetProjectId === targetPid) {
          showError(err);
          scope.needsResync = true;
        }
      }
    });
  }

  async function loadProject(pid, {fit = true} = {}) {
    const nextPid = pid || ctx.pickDefaultProjectId();
    if (!nextPid) {
      dock.reset();
      targetProjectId = '';
      loadingProject = false;
      detail = null;
      canvasData = null;
      partialExportKey = '';
      selectedPlacement = null;
      editScope = createEditScope();
      nestCanvas.cancelDrag();
      nestCanvas.setData(null, 1, {fit: true});
      $('#bom-list', root).innerHTML = empty('library', '暂无工程', '请前往「工程与样件」新建或导入工程。',
        '<a class="btn primary sm" href="#library" style="margin-top:6px">前往新建工程</a>');
      renderMetricsStrip(root, canvasData);
      return;
    }
    const switchingProject = nextPid !== detail?.id;
    targetProjectId = nextPid;
    loadingProject = true;
    const seq = ++loadSeq;
    if (switchingProject || fit) {
      partialExportKey = '';
      selectedPlacement = null;
      highlightUid = '';
      dock.reset();
      cameras.clear();
      overviewMode = false;
      stockDirty = false;
      nestCanvas.cancelDrag();
    }
    if (switchingProject) {
      editScope = createEditScope();
      lastJobDonePlanId = '';
      activeJob = null;
      detail = null;
      canvasData = null;
      nestCanvas.setData(null, 1, {fit: true});
      renderAllPanels();
      const bomListEl = $('#bom-list', root);
      if (bomListEl) bomListEl.innerHTML = '';
      const bomCountEl = $('#bom-count', root);
      if (bomCountEl) bomCountEl.textContent = '加载中…';
      const batchBarEl = $('#bom-batch-bar', root);
      if (batchBarEl) batchBarEl.hidden = true;
    }
    ctx.setProjectId(nextPid);
    try {
      const [det, cv] = await Promise.all([
        api(`/projects/${key(nextPid)}`, {signal}),
        api(`/projects/${key(nextPid)}/canvas`, {signal}),
      ]);
      if (seq !== loadSeq || signal.aborted || targetProjectId !== nextPid) return;
      activeJob = det.active_job || null;
      populatePresetDropdown(root, ctx.presets);
      if (fit || !stockDirty) {
        syncStockForm(root, det);
      }
      applyCanvasState(cv, {
        nextDetail: det,
        fit,
        preferredSheet: switchingProject ? 1 : activeSheet,
        preserveSelection: !switchingProject && !fit,
      });
    } catch (err) {
      if (err?.name !== 'AbortError' && seq === loadSeq) showError(err);
    } finally {
      if (seq === loadSeq) loadingProject = false;
    }
  }

  // Capture the originating project even if its dialog outlives an A → B → A switch.
  function partMutation(after) {
    const pid = detail?.id;
    const origin = editScope;
    return async request => {
      if (origin !== editScope || !isWorkspaceReady(pid)) return null;
      let result = null;
      await runSerializedEdit(pid, async scope => {
        const seq = loadSeq;
        // Refresh once at the end of the queue, including rejected writes.
        scope.needsResync = true;
        const response = await request();
        if (signal.aborted || scope !== editScope || targetProjectId !== pid) return;
        if (seq !== loadSeq) return;
        result = response;
        after?.(response);
        ctx.refresh('projects').catch(() => {});
      });
      return origin === editScope && isWorkspaceReady(pid) ? result : null;
    };
  }

  async function startSolve() {
    if (!isWorkspaceReady()) return;
    const targetPid = detail.id;
    const scope = editScope;
    const stepRaw = $('#s-angle-step', root).value;
    const hasLocks = !canvasData?.stale && (canvasData?.locks || []).length > 0;
    const payload = {
      use_locks: hasLocks ? true : $('#s-use-locks', root).checked,
      allow_hole_nesting: $('#s-hole', root).checked,
      free_angle_step: stepRaw ? Number(stepRaw) : null,
      label: ($('#s-label', root).value || '').trim(),
    };
    const job = await post(`/projects/${key(targetPid)}/solve`, payload);
    if (signal.aborted || scope !== editScope || targetProjectId !== targetPid) return;
    activeJob = job;
    renderJobStrip(root, {detail, activeJob});
    notify('已提交排样优化任务', 'green');
    ctx.refresh('health').catch(() => {});
  }

  function rotateSelected() {
    if (!isWorkspaceReady() || !canvasData || !selectedPlacement || canvasData.stale) return Promise.resolve();
    if (isSelectedLocked()) {
      notify('该零件已物理锁定，请按 L 解锁后再旋转。', 'orange');
      return Promise.resolve();
    }
    const targetPid = detail.id;
    const sel = {...selectedPlacement};
    return runSerializedEdit(targetPid, async scope => {
      if (!canvasData || canvasData.stale) return;
      const pl = (canvasData.placements || []).find(
        p => p.uid === sel.uid && p.copy === sel.copy && p.sheet === sel.sheet
      );
      if (!pl) return;
      if (pl.locked || isPlacementLocked(sel.uid, sel.copy, sel.sheet)) {
        notify('该零件已物理锁定，请按 L 解锁后再旋转。', 'orange');
        return;
      }
      const partDetail = (detail?.parts || []).find(p => p.uid === pl.uid);
      const angles = Array.isArray(partDetail?.angles) && partDetail.angles.length ? partDetail.angles : [0, 90, 180, 270];
      if (angles.length <= 1) {
        notify('该零件仅允许固定方向，无法旋转。', 'orange');
        return;
      }
      const idx = angles.indexOf(pl.angle);
      const nextAngle = angles[(idx + 1) % angles.length];
      try {
        const updated = await post(`/projects/${key(targetPid)}/placements/transform`, {
          uid: sel.uid,
          copy: Math.round(sel.copy),
          sheet: Math.round(sel.sheet),
          angle: Math.round(nextAngle),
        });
        if (signal.aborted || scope !== editScope || targetProjectId !== targetPid) return;
        applyCanvasState(updated, {preferredSheet: activeSheet, preserveSelection: true, source: 'local_edit'});
      } catch (err) {
        if (!signal.aborted && scope === editScope && targetProjectId === targetPid) {
          showError(err);
          scope.needsResync = true;
        }
      }
    });
  }

  function toggleSelectedLock() {
    if (!isWorkspaceReady() || !canvasData || !selectedPlacement || canvasData.stale) return Promise.resolve();
    const targetPid = detail.id;
    const sel = {...selectedPlacement};
    return runSerializedEdit(targetPid, async scope => {
      if (canvasData?.stale) return;
      try {
        const out = await post(`/projects/${key(targetPid)}/locks`, {
          action: 'toggle',
          uid: sel.uid,
          copy: Math.round(sel.copy),
        });
        if (signal.aborted || scope !== editScope || targetProjectId !== targetPid) return;
        syncLocks(out.locks);
        nestCanvas.setData(canvasData, activeSheet, {source: 'local_edit'});
        nestCanvas.setSelected(selectedPlacement);
        renderAllPanels();
      } catch (err) {
        if (!signal.aborted && scope === editScope && targetProjectId === targetPid) {
          showError(err);
          scope.needsResync = true;
        }
      }
    });
  }

  // Dock collapse & part import triggers
  $('#btn-collapse-left', root).onclick = () => { leftCollapsed = true; applyDockState(); };
  $('#btn-expand-left', root).onclick = () => { leftCollapsed = false; applyDockState(); };
  $('#btn-collapse-right', root).onclick = () => { rightCollapsed = true; applyDockState(); };
  $('#btn-toggle-right', root).onclick = () => { rightCollapsed = !rightCollapsed; applyDockState(); };
  bindSelectionInspectorEvents(root, {
    onClose() { selectItem(null); },
    onFocus: focusSelection,
    onFit: () => nestCanvas.fitToView(),
    onCopy: offset => { if (selectedPlacement) locatePart(selectedPlacement.uid, offset); },
    onToggleLock: toggleSelectedLock,
    onRotate: rotateSelected,
    onCycleNudgeStep() {
      nudgeStep = nudgeStep === 1 ? 0.5 : (nudgeStep === 0.5 ? 5 : 1);
      drawInspector();
    },
    onSetAngle: angle => applyTransform({angle: Math.round(angle)}),
    onNudge: (nx, ny) => applyTransform({
      dx: Number((nx * nudgeStep).toFixed(2)),
      dy: Number((ny * nudgeStep).toFixed(2)),
    }),
    onSetCoords: (x, y) => applyTransform({x, y}, {notice: `已精确定位至 (${x}, ${y}) mm`}),
  }, signal);

  $('#btn-sheet-prev', root).onclick = () => stepSheet(-1);
  $('#btn-sheet-next', root).onclick = () => stepSheet(1);
  $('#btn-overview', root).onclick = () => {
    overviewMode = !overviewMode;
    renderSheetStrip(root, canvasData, {activeSheet, overviewMode});
    drawOverview();
    drawInspector();
  };
  $('#sheet-strip', root).addEventListener('click', e => {
    const pillBtn = e.target.closest('[data-sheet]');
    if (pillBtn) {
      switchSheet(Number(pillBtn.dataset.sheet));
    }
  }, {signal});

  $('#overview-wrap', root).addEventListener('click', e => {
    const card = e.target.closest('[data-ov-sheet]');
    if (!card) return;
    switchSheet(Number(card.dataset.ovSheet), {fit: true});
  }, {signal});

  // Canvas toolbar controls
  canvasEl.addEventListener('dblclick', () => {
    if (toolMode === 'select') focusSelection();
  }, {signal});
  $('#tool-select', root).onclick = () => setToolMode('select');
  $('#tool-measure', root).onclick = () => setToolMode(toolMode === 'measure' ? 'select' : 'measure');
  $('#btn-measure-clear', root).onclick = () => nestCanvas.clearMeasure();
  $('#btn-measure-exit', root).onclick = () => setToolMode('select');
  $('#btn-zoom-in', root).onclick = () => nestCanvas.zoomBy(1.22);
  $('#btn-zoom-out', root).onclick = () => nestCanvas.zoomBy(1 / 1.22);
  $('#btn-zoom-fit', root).onclick = () => nestCanvas.fitToView();
  $('#btn-zoom-11', root).onclick = () => nestCanvas.resetOneToOne();

  // Layers popover
  const layersPop = $('#layers-popover', root);
  $('#btn-layers', root).onclick = e => {
    e.stopPropagation();
    layersOpen = !layersOpen;
    layersPop.hidden = !layersOpen;
    $('#btn-layers', root).classList.toggle('active', layersOpen);
  };
  layersPop.addEventListener('change', e => {
    const cb = e.target.closest('[data-layer]');
    if (!cb) return;
    layers[cb.dataset.layer] = cb.checked;
    nestCanvas.setOptions({[cb.dataset.layer]: cb.checked});
  }, {signal});

  // Right dock accordions
  root.addEventListener('click', e => {
    const hdr = e.target.closest('[data-toggle-card]');
    if (hdr) {
      hdr.closest('.insp-card').classList.toggle('collapsed');
    }
  }, {signal});

  // Preset quick fill & dirty tracking for stock form
  const stockFormEl = $('#stock-form', root);
  stockFormEl.addEventListener('input', () => { stockDirty = true; });
  stockFormEl.addEventListener('change', () => { stockDirty = true; });

  $('#p-preset', root).addEventListener('change', e => {
    const pr = ctx.presets.find(p => p.id === e.target.value);
    if (!pr) return;
    stockDirty = true;
    const form = $('#stock-form', root);
    $('#p-width', form).value = pr.width;
    $('#p-height', form).value = pr.height;
    $('#p-margin', form).value = pr.margin;
    $('#p-gap', form).value = pr.gap;
    $('#p-sheets', form).value = pr.sheets || 1;
    $('#p-price', form).value = pr.unit_price_m2 ?? 0;
    $('#p-hole', form).checked = Boolean(pr.allow_hole_nesting);
    notify(`已填充「${pr.name}」参数，请点击「保存板材与约束参数」生效`, 'blue');
  });

  // Save stock params (strict exact ProjectFields keys)
  $('#stock-form', root).onsubmit = async e => {
    e.preventDefault();
    if (!detail) return;
    const form = e.currentTarget;
    const body = {
      width: Number($('#p-width', form).value),
      height: Number($('#p-height', form).value),
      margin: Number($('#p-margin', form).value),
      gap: Number($('#p-gap', form).value),
      sheets: Math.max(1, Math.round(Number($('#p-sheets', form).value))),
      unit_price_m2: Number($('#p-price', form).value),
      allow_hole_nesting: $('#p-hole', form).checked,
    };
    const prId = $('#p-preset', root).value;
    const pr = prId ? ctx.presets.find(p => p.id === prId) : null;
    if (pr) {
      body.material = pr.material;
      body.thickness_mm = pr.thickness_mm;
    }
    await busy($('#btn-save-stock', form), async () => {
      await patch(`/projects/${key(detail.id)}`, body);
      stockDirty = false;
      $('#p-preset', root).value = '';
      notify('板材与排样约束已保存', 'green');
      await loadProject(detail.id, {fit: true});
      ctx.refresh('projects').catch(() => {});
    });
  };

  // Locks quick actions
  $('#btn-lock-all', root).onclick = e => busy(e.currentTarget, async () => {
    if (!isWorkspaceReady()) return;
    const targetPid = detail.id;
    await runSerializedEdit(targetPid, async scope => {
      try {
        const out = await post(`/projects/${key(targetPid)}/locks`, {action: 'lock_all'});
        if (signal.aborted || scope !== editScope || targetProjectId !== targetPid) return;
        syncLocks(out.locks);
        nestCanvas.setData(canvasData, activeSheet, {source: 'local_edit'});
        renderAllPanels();
        notify(`已锁定全部 ${out.locks.length} 件`, 'green');
      } catch (err) {
        if (!signal.aborted && scope === editScope && targetProjectId === targetPid) {
          showError(err);
          scope.needsResync = true;
        }
      }
    });
  });

  $('#btn-lock-clear', root).onclick = e => busy(e.currentTarget, async () => {
    if (!isWorkspaceReady()) return;
    const targetPid = detail.id;
    await runSerializedEdit(targetPid, async scope => {
      try {
        const out = await post(`/projects/${key(targetPid)}/locks`, {action: 'clear'});
        if (signal.aborted || scope !== editScope || targetProjectId !== targetPid) return;
        syncLocks(out.locks);
        nestCanvas.setData(canvasData, activeSheet, {source: 'local_edit'});
        renderAllPanels();
        notify('已清空全部零件锁定', 'green');
      } catch (err) {
        if (!signal.aborted && scope === editScope && targetProjectId === targetPid) {
          showError(err);
          scope.needsResync = true;
        }
      }
    });
  });

  // Solve & Cancel
  const runSolveButton = btn => busy(btn, startSolve).finally(() => {
    if (!signal.aborted) renderJobStrip(root, {detail, activeJob});
  });
  $('#btn-solve', root).onclick = e => runSolveButton(e.currentTarget);
  $('#btn-ribbon-solve', root).onclick = e => runSolveButton(e.currentTarget);
  $('#btn-job-cancel', root).onclick = e => busy(e.currentTarget, async () => {
    if (!activeJob) return;
    await post(`/jobs/${key(activeJob.job_id || activeJob.id)}/cancel`, {});
    notify('已取消排样任务', 'orange');
    ctx.refresh('health').catch(() => {});
  });

  // Export panel clicks
  $('#export-body', root).addEventListener('change', e => {
    if (e.target.id === 'chk-partial-export') {
      partialExportKey = e.target.checked ? exportConfirmKey() : '';
    }
  });

  $('#export-body', root).addEventListener('click', async e => {
    const btn = e.target.closest('[data-export-fmt]');
    if (!btn) return;
    if (loadingProject || !detail || detail.id !== targetProjectId) {
      notify('正在切换或同步方案，请稍候再导出。', 'orange');
      return;
    }
    const fmt = btn.dataset.exportFmt;
    const targetPid = detail.id;
    const targetPlanId = canvasData?.plan_id || '';
    const targetKey = exportConfirmKey();
    const targetSeq = loadSeq;
    const unplacedCount = (canvasData?.unplaced || []).length;
    if (unplacedCount > 0 && fmt !== 'nest' && !isPartialConfirmed()) {
      const ok = await confirmBox(
        '确认含未排件导出',
        `当前方案尚有 ${unplacedCount} 件未排入板材。按 R06 规范，部分排完导出将自动附带缺件清单 CSV，确认继续导出？`,
        '确认导出',
      );
      if (!ok) return;
      if (signal.aborted || loadingProject || detail?.id !== targetPid || targetProjectId !== targetPid
          || (canvasData?.plan_id || '') !== targetPlanId
          || exportConfirmKey() !== targetKey || loadSeq !== targetSeq) {
        notify('当前方案在确认期间已切换，已取消导出，请重新确认。', 'orange');
        return;
      }
      partialExportKey = targetKey;
      const chk = $('#chk-partial-export', root);
      if (chk) chk.checked = true;
    }
    await busy(btn, async () => {
      if (signal.aborted || loadingProject || detail?.id !== targetPid || targetProjectId !== targetPid
          || (canvasData?.plan_id || '') !== targetPlanId || loadSeq !== targetSeq) {
        notify('当前方案已变更，已取消导出，请重新确认。', 'orange');
        return;
      }
      const needsPartial = fmt !== 'nest' && unplacedCount > 0;
      const confirmed = needsPartial && Boolean(targetKey && partialExportKey === targetKey);
      if (needsPartial && !confirmed) {
        notify('部分导出确认已失效，请重新确认。', 'orange');
        return;
      }
      const payload = {format: fmt, partial: confirmed};
      if (targetPlanId) payload.plan_id = targetPlanId;
      const rec = await post(`/projects/${key(targetPid)}/exports`, payload);
      triggerDownloadUrl(rec.download_url, rec.filename);
      notify(`已生成 ${fmt.toUpperCase()}（SHA-256: ${String(rec.sha256 || '').slice(0, 10)}…）`, 'green', '#sheets?tab=exports', '查看台账');
    });
  });

  // Close layers popover on outside click
  const onDocClick = e => {
    if (layersOpen && !e.target.closest('.layers-wrap')) {
      layersOpen = false;
      layersPop.hidden = true;
      $('#btn-layers', root).classList.remove('active');
    }
  };
  document.addEventListener('click', onDocClick, {signal});

  // Global Studio CAD keyboard shortcuts
  const onKeyDown = e => {
    if (e.key === 'Escape' && nestCanvas.cancelDrag()) return;
    if (isTyping(e)) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const k = e.key.toLowerCase();
    if (k === '/') {
      e.preventDefault();
      if (leftCollapsed) { leftCollapsed = false; applyDockState(); }
      dock.focusSearch();
    } else if (k === 'pageup' || k === 'pagedown') {
      e.preventDefault();
      stepSheet(k === 'pageup' ? -1 : 1);
    } else if (k === 'z') focusSelection();
    else if (k === 'v') { setToolMode('select'); }
    else if (k === 'm') { setToolMode('measure'); }
    else if (k === 'f') { nestCanvas.fitToView(); }
    else if (k === 'r') { rotateSelected(); }
    else if (k === 'l') { toggleSelectedLock(); }
    else if (k === 'escape') {
      if (toolMode === 'measure') setToolMode('select');
      else if (overviewMode) {
        overviewMode = false;
        renderSheetStrip(root, canvasData, {activeSheet, overviewMode});
        drawOverview();
        drawInspector();
      } else if (highlightUid) selectItem(null);
    }
  };
  window.addEventListener('keydown', onKeyDown, {signal});

  // Drag & Drop onto Studio (drawings, images, or .nest archive)
  const dropOverlay = $('#studio-drop-overlay', root);
  let dragDepth = 0;
  const onDragEnter = e => {
    if (!e.dataTransfer?.types?.includes('Files')) return;
    e.preventDefault();
    dragDepth++;
    dropOverlay.hidden = false;
  };
  const onDragOver = e => {
    if (!e.dataTransfer?.types?.includes('Files')) return;
    e.preventDefault();
  };
  const onDragLeave = () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) dropOverlay.hidden = true;
  };
  const onDrop = async e => {
    if (!e.dataTransfer?.files?.length) return;
    e.preventDefault();
    dragDepth = 0;
    dropOverlay.hidden = true;
    const files = Array.from(e.dataTransfer.files);
    const nestFile = files.find(f => f.name.toLowerCase().endsWith('.nest'));
    if (nestFile) {
      if (files.length !== 1) return notify('请单独拖入一个 .nest 工程，图纸请另行导入。', 'orange');
      const origin = editScope, seq = loadSeq;
      const fd = new FormData();
      fd.append('file', nestFile);
      try {
        const created = await upload('/projects/import-nest', fd, {signal});
        if (signal.aborted || origin !== editScope || seq !== loadSeq) return;
        notify(`已导入工程「${created.name}」`, 'green');
        await ctx.refresh('projects');
        if (!signal.aborted && origin === editScope && seq === loadSeq) await loadProject(created.id, {fit: true});
      } catch (err) { showError(err); }
      return;
    }
    dock.openImport(files);
  };
  studioEl.addEventListener('dragenter', onDragEnter, {signal});
  studioEl.addEventListener('dragover', onDragOver, {signal});
  studioEl.addEventListener('dragleave', onDragLeave, {signal});
  studioEl.addEventListener('drop', onDrop, {signal});

  // Initial load
  const initialPid = ctx.params.get('project') || ctx.pickDefaultProjectId();
  loadProject(initialPid, {fit: true});

  return {
    update(kind, payload) {
      if (kind === 'theme') {
        nestCanvas.render();
        drawBom();
        if (overviewMode) drawOverview();
      } else if (kind === 'presets') {
        populatePresetDropdown(root, ctx.presets);
      } else if (kind === 'project_switched') {
        activeSheet = 1;
        loadProject(payload, {fit: true});
      } else if (kind === 'ws' && payload) {
        const evtPid = payload.project_id || payload.job?.project_id;
        if (!targetProjectId || evtPid !== targetProjectId) return;
        if (payload.kind === 'job_progress') {
          const job = payload.job || payload;
          activeJob = job;
          renderJobStrip(root, {detail, activeJob});
        } else if (payload.kind === 'job_done') {
          const job = payload.job || payload;
          activeJob = null;
          renderJobStrip(root, {detail, activeJob});
          if (job.status === 'completed') {
            lastJobDonePlanId = job.plan_id || payload.plan_id || '';
            if (payload.activated === false) {
              notify('后台求解已完成并存入历史方案（因求解期间有人工调整，未覆盖当前画布）', 'blue');
            } else {
              partialExportKey = '';
              notify('排样优化完成，已自动更新画布', 'green');
            }
            if (editScope.queued > 0) {
              editScope.needsResync = true;
            } else {
              loadProject(targetProjectId, {fit: false});
            }
          } else if (job.status === 'failed') {
            notify(`求解失败：${job.error || '请检查参数'}`, 'red');
          } else if (job.status === 'cancelled') {
            notify('求解任务已取消', 'orange');
          }
        } else if (payload.kind === 'project_updated') {
          if (payload.plan_id && payload.plan_id === lastJobDonePlanId) {
            lastJobDonePlanId = '';
            return;
          }
          if (payload.activated === false) {
            if (editScope.queued === 0) loadProject(targetProjectId, {fit: false});
            return;
          }
          if (payload.plan_id && payload.plan_id === canvasData?.plan_id) return;
          partialExportKey = '';
          if (editScope.queued > 0) {
            editScope.needsResync = true;
            return;
          }
          loadProject(targetProjectId, {fit: false});
        }
      }
    },
    destroy() {
      nestCanvas.destroy();
    },
  };
}
