/**
 * Modal dialogs owned by the Compare Lab view.
 */

import {$, esc, key, post, triggerDownloadUrl, dialog, confirmBox, notify, busy, formError} from '../ui.js';

export function openReviewModal({pid, plan, onSaved}) {
  const dlg = dialog(`方案复核 · ${plan.label || '未命名方案'}`, `
    <form id="rev-form" style="display:flex;flex-direction:column;gap:11px">
      <p class="form-error" hidden></p>
      <div class="field">
        <label for="rev-status">复核结论</label>
        <select id="rev-status" class="select">
          <option value="approved" ${plan.review_status === 'approved' ? 'selected' : ''}>推荐采用 (approved)</option>
          <option value="unreviewed" ${plan.review_status === 'unreviewed' ? 'selected' : ''}>未复核 (unreviewed)</option>
          <option value="rejected" ${plan.review_status === 'rejected' ? 'selected' : ''}>已弃用 (rejected)</option>
        </select>
      </div>
      <div class="field">
        <label for="rev-note">工艺复核批注（可选）</label>
        <textarea id="rev-note" class="textarea" placeholder="记录板材余料评价、切割工艺意见或弃用原因…">${esc(plan.review_note || '')}</textarea>
      </div>
      <div class="modal-actions">
        <button type="button" class="btn" data-act="cancel">取消</button>
        <button type="submit" class="btn primary">保存复核结果</button>
      </div>
    </form>`, 'compact');

  $('#rev-form', dlg).onsubmit = async e => {
    e.preventDefault();
    const form = e.currentTarget;
    const body = {
      review_status: $('#rev-status', form).value,
      review_note: $('#rev-note', form).value.trim(),
    };
    await busy($('button[type="submit"]', form), async () => {
      try {
        await post(`/projects/${key(pid)}/plans/${key(plan.id)}/review`, body);
        dlg.close();
        notify('方案复核状态已更新', 'green');
        await onSaved?.();
      } catch (err) { formError(form, err); }
    });
  };
}

export function openExportPlanModal({pid, plan, hasImages = false, signal = null}) {
  const unplacedCount = plan.metrics?.unplaced ?? 0;
  const hasUnplaced = unplacedCount > 0;
  const dxfTitle = hasImages
    ? '含位图零件的工程仅支持 PDF / SVG 导出，不支持 DXF'
    : '导出 DXF（激光/CNC）';
  const dlg = dialog(`导出方案图纸 · ${plan.label || '方案'}`, `
    <div style="display:flex;flex-direction:column;gap:11px">
      ${hasUnplaced ? `<label class="check-label" style="color:var(--copper)">
        <input type="checkbox" id="exp-plan-partial">
        <span>该方案含 ${unplacedCount} 件未排，导出时附带缺件清单 CSV</span>
      </label>` : ''}
      <div class="export-grid">
        <button type="button" class="export-btn" data-pfmt="pdf"><strong>PDF</strong><small>1:1 打印</small></button>
        <button type="button" class="export-btn" data-pfmt="svg"><strong>SVG</strong><small>矢量图</small></button>
        <button type="button" class="export-btn" data-pfmt="dxf" ${hasImages ? 'disabled' : ''} title="${esc(dxfTitle)}"><strong>DXF</strong><small>激光/CNC</small></button>
        <button type="button" class="export-btn" data-pfmt="csv"><strong>CSV</strong><small>坐标清单</small></button>
        <button type="button" class="export-btn" data-pfmt="nest"><strong>NEST</strong><small>工程归档</small></button>
        <button type="button" class="export-btn" data-pfmt="bundle"><strong>ZIP全套</strong><small>含校验清单</small></button>
      </div>
      ${hasImages ? '<div style="font-size:11px;color:var(--ink-muted)">提示：当前工程包含照片/位图，请使用 1:1 PDF 或 SVG 导出。</div>' : ''}
      <div class="modal-actions">
        <button type="button" class="btn" data-act="cancel">关闭</button>
      </div>
    </div>`, 'compact');

  if (signal) {
    const onAbort = () => {
      if (dlg.open) dlg.close();
    };
    if (signal.aborted) {
      onAbort();
      return;
    }
    signal.addEventListener('abort', onAbort, {once: true});
    dlg.addEventListener('close', () => signal.removeEventListener('abort', onAbort), {once: true});
  }

  dlg.addEventListener('click', async e => {
    const btn = e.target.closest('[data-pfmt]');
    if (!btn || btn.disabled) return;
    const fmt = btn.dataset.pfmt;
    const chk = $('#exp-plan-partial', dlg);
    let partial = fmt === 'nest' ? false : Boolean(chk?.checked);
    if (hasUnplaced && fmt !== 'nest' && !partial) {
      const ok = await confirmBox(
        '确认含未排件导出',
        `当前方案尚有 ${unplacedCount} 件未排入板材。按 R06 规范，部分排完导出将自动附带缺件清单 CSV，确认继续导出？`,
        '确认导出',
      );
      if (!ok || signal?.aborted || !dlg.open) return;
      partial = true;
      if (chk) chk.checked = true;
    }
    await busy(btn, async () => {
      if (signal?.aborted || !dlg.open) return;
      const rec = await post(`/projects/${key(pid)}/exports`, {format: fmt, plan_id: plan.id, partial});
      if (signal?.aborted || !dlg.open) return;
      triggerDownloadUrl(rec.download_url, rec.filename);
      notify(`已导出 ${fmt.toUpperCase()}（${rec.filename}）`, 'green');
      if (dlg.open) dlg.close();
    });
  });
}
