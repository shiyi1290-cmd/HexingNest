/** One upload for the entire queue: clearing or removing a row also removes its quantity. */
import {icon} from '../icons.js';
import {$, key, upload, dialog, notify, busy, formError} from '../ui.js';
import {ACCEPTED_FILES, fileIssue, quantity} from './parts.js';
import {bindQuantityTable, quantityTable} from './quantities.js';

export function openImportPartsModal({detail, preloadedFiles = [], save, signal}) {
  if (!detail) return;
  const dlg = dialog('导入图纸与图片', `
    <form id="imp-form" class="parts-form">
      <p class="form-error" role="alert" hidden></p>
      <label class="file-drop" id="imp-drop">
        ${icon('upload', 22)}
        <span><strong>选择文件，或将文件拖到这里</strong>
          <small>可分次添加 · SVG、DXF、PNG、JPG、BMP、TIFF</small></span>
        <input id="imp-files" type="file" aria-label="选择图纸与图片" multiple accept="${ACCEPTED_FILES}">
      </label>
      ${quantityTable}
      <small>数量按每种零件计算。一张图若拆出 3 种，填 2 则各导入 2 件。</small>
      <details class="import-sizing">
        <summary>指定成品尺寸与图片裁切方式 <span>默认按原图 / DPI</span></summary>
        <div class="field-grid cols-3">
          <div class="field"><label for="imp-w">宽度 (mm)</label>
            <input id="imp-w" type="number" step="0.01" min="0.01" max="100000" class="input mono" placeholder="原宽"></div>
          <div class="field"><label for="imp-h">高度 (mm)</label>
            <input id="imp-h" type="number" step="0.01" min="0.01" max="100000" class="input mono" placeholder="原高"></div>
          <div class="field"><label for="imp-fit">图片比例不符时</label>
            <select id="imp-fit" class="select"><option value="contain">留白，保留完整图片</option>
              <option value="cover">居中裁切铺满</option></select></div>
        </div>
        <small>指定的宽高应用于本批全部文件。如图片缺少 DPI，请同时填入宽和高。</small>
      </details>
      <div class="modal-actions">
        <button type="button" class="btn" data-act="cancel">取消</button>
        <button type="submit" class="btn primary" disabled>${icon('upload', 13)}导入当前工程</button>
      </div>
    </form>`, 'wide');
  const form = $('#imp-form', dlg);
  const picker = $('#imp-files', form);
  const submit = $('button[type="submit"]', form);
  const caption = submit.innerHTML;
  const rows = [];
  const add = bindQuantityTable(form, rows, {files: true});
  add(preloadedFiles);
  picker.onchange = () => {
    add(picker.files);
    picker.value = '';
  };
  form.ondragover = e => {
    e.preventDefault();
    $('#imp-drop', form).classList.add('drag-over');
  };
  form.ondragleave = e => {
    if (!form.contains(e.relatedTarget)) $('#imp-drop', form).classList.remove('drag-over');
  };
  form.ondrop = e => {
    e.preventDefault();
    $('#imp-drop', form).classList.remove('drag-over');
    if (!submit.dataset.pending) add(e.dataTransfer.files);
  };
  form.addEventListener('invalid', e => {
    const details = e.target.closest('details');
    if (details) details.open = true;
  }, true);
  form.onsubmit = async e => {
    e.preventDefault();
    if (!rows.length || rows.some(r => fileIssue(r.file))) return;
    const w = $('#imp-w', form).value, h = $('#imp-h', form).value;
    if (Boolean(w) !== Boolean(h)) {
      $('.import-sizing', form).open = true;
      formError(form, '指定尺寸时，请同时填写宽度和高度。');
      return;
    }
    await busy(submit, async () => {
      try {
        const fd = new FormData();
        for (const row of rows) {
          fd.append('files', row.file);
          fd.append('quantities', String(quantity(row.qty)));
        }
        if (w && h) {
          fd.append('width_mm', w);
          fd.append('height_mm', h);
        }
        fd.append('fit', $('#imp-fit', form).value);
        form.inert = true;
        submit.textContent = `正在导入 ${rows.length} 个文件…`;
        const result = await save(() => upload(`/projects/${key(detail.id)}/parts/import`, fd, {signal}));
        if (!dlg.open || !result) return;
        dlg.close();
        notify(`已导入 ${result.added} 种零件，共 ${result.added_qty} 件`, 'green');
        if (result.warnings?.length) notify(result.warnings[0], 'orange');
      } catch (err) {
        if (dlg.open) {
          $('.import-sizing', form).open = true;
          formError(form, err);
        }
      } finally {
        form.inert = false;
        submit.innerHTML = caption;
      }
    });
  };
  return dlg;
}
