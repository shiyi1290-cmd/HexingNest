/** Project-local BOM controls. The studio owns writes and the camera. */
import {$, $$, key, patch, del, confirmBox, notify, busy} from '../ui.js';
import {bindBomEvents, renderBomPanel, syncChecks, highlightBom} from './bom.js';
import {openBatchEditModal, openImportPartsModal, openAddParametricModal} from './modals.js';

export function mountPartsDock(root, {state, mutation, locate}, signal) {
  const list = $('#bom-list', root);
  const search = $('#bom-search', root);
  let filter = 'all', selected = new Set(), visible = [], targets = [];
  let modal, imported = '';

  function syncSelection() {
    const info = syncChecks(root, state().detail?.parts || [], visible, selected);
    selected = info.valid;
    targets = info.targets;
  }
  function render() {
    const current = state();
    visible = renderBomPanel(root, {...current, bomSearch: search.value,
      bomFilter: filter, selectedUids: selected});
    syncSelection();
    if (imported && visible.some(p => p.uid === imported)) {
      const row = $$('[data-bom-uid]', list).find(el => el.dataset.bomUid === imported);
      row?.scrollIntoView({block: 'nearest'});
      imported = '';
    }
  }
  function changeFilter(next, clearSearch = false) {
    filter = next;
    if (clearSearch) search.value = '';
    render();
    list.scrollTop = 0;
  }
  function reset() {
    if (modal?.open) modal.close();
    resetFilters();
    imported = '';
    visible = targets = [];
    list.scrollTop = 0;
    $('#bom-results', root).hidden = true;
  }
  signal.addEventListener('abort', reset, {once: true});

  function openImport(files) {
    const {detail} = state();
    if (!detail) return notify('请先打开或新建工程。', 'orange');
    modal = openImportPartsModal({detail, signal, preloadedFiles: files,
      save: mutation(result => {
        resetFilters();
        imported = result.added_uids[0];
      })});
  }
  function resetFilters() {
    filter = 'all';
    search.value = '';
    selected.clear();
  }
  function edit(uids) {
    if (!uids.length) return;
    modal = openBatchEditModal({detail: state().detail, uids, save: mutation(() => {
      for (const uid of uids) selected.delete(uid);
      if (filter === 'selected' && !selected.size) resetFilters();
    })});
  }
  async function updateQty(uid, qty, input) {
    const {detail} = state();
    const part = detail?.parts.find(p => p.uid === uid);
    if (!part || String(qty) === input.defaultValue) return;
    // Steppers and inline edits share a draft; do not add to a stale GET.
    input.defaultValue = String(qty);
    const save = mutation();
    await busy(null, async () => {
      let saved;
      try {
        saved = await save(() => patch(`/projects/${key(detail.id)}/parts/batch`, {uids: [uid], qty}));
      } finally {
        if (!saved && input.isConnected && input.defaultValue === String(qty)) {
          const confirmed = state().detail?.parts.find(p => p.uid === uid);
          input.defaultValue = input.value = String(confirmed?.qty ?? part.qty);
        }
      }
    });
  }

  $('#btn-import-parts', root).onclick = () => openImport();
  $('#btn-add-part', root).onclick = () => {
    modal = openAddParametricModal({detail: state().detail, save: mutation(resetFilters)});
  };
  bindBomEvents(root, {
    onSearch() { changeFilter(filter); },
    onFilterChange: changeFilter,
    onFirst() {
      if (visible.length) {
        search.blur();
        locate(visible[0].uid);
      }
    },
    onSelectAll(checked) {
      for (const {uid} of visible) {
        if (checked) selected.add(uid);
        else selected.delete(uid);
      }
      if (filter === 'selected') return render();
      for (const cb of $$('[data-check-uid]', list)) cb.checked = checked;
      syncSelection();
    },
    onBatchEdit() { edit(targets); },
    onBatchClear() {
      selected.clear();
      if (filter === 'selected') return changeFilter('all', true);
      for (const cb of $$('[data-check-uid]', list)) cb.checked = false;
      syncSelection();
    },
    onToggleCheck(uid, checked) {
      if (checked) selected.add(uid);
      else selected.delete(uid);
      if (filter === 'selected') render();
      else syncSelection();
    },
    onQty: updateQty,
    onEditPart(uid) { edit([uid]); },
    async onDeletePart(uid, btn) {
      const {detail} = state();
      if (!detail) return;
      const part = detail.parts.find(p => p.uid === uid);
      const save = mutation(() => selected.delete(uid));
      const ok = await confirmBox('删除零件', `确定从工程中删除「${part?.name || uid}」？修改后需要重新排样。`, '确认删除', true);
      if (!ok) return;
      await busy(btn, async () => {
        if (await save(() => del(`/projects/${key(detail.id)}/parts/${key(uid)}`))) notify('已删除零件', 'green');
      });
    },
    onHighlightPart: locate,
  }, signal);
  return {render, reset, openImport,
    focusSearch() { search.focus(); search.select(); },
    highlight(uid) { highlightBom(root, uid, true); },
  };
}
