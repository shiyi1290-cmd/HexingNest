import {icon} from './icons.js';

export const $ = (selector, parent = document) => parent.querySelector(selector);
export const $$ = (selector, parent = document) => Array.from(parent.querySelectorAll(selector));
export const esc = value => String(value ?? '').replace(/[&<>"']/g, s =>
  ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[s]));
export const key = encodeURIComponent;
export const clamp = (v, min, max) => Math.max(min, Math.min(max, v));
export const apiRoot = '/api/v1';

const pad2 = n => String(n).padStart(2, '0');

export function num(value, digits = 0) {
  if (value == null || value === '' || !Number.isFinite(+value)) return '—';
  return (+value).toFixed(digits);
}

export function fmtMm(value, digits = 1) {
  if (value == null || !Number.isFinite(+value)) return '—';
  const v = +value;
  const s = Math.abs(v - Math.round(v)) < 1e-4 ? String(Math.round(v)) : v.toFixed(digits);
  return `${s} mm`;
}

export function fmtDim(value) {
  if (value == null || !Number.isFinite(+value)) return '—';
  const v = +value;
  return Math.abs(v - Math.round(v)) < 1e-4 ? String(Math.round(v)) : v.toFixed(1);
}

export function fmtArea(mm2) {
  if (mm2 == null || !Number.isFinite(+mm2)) return '—';
  const v = +mm2;
  if (Math.abs(v) >= 1_000_000) return `${(v / 1e6).toFixed(3)} m²`;
  return `${Math.round(v).toLocaleString('zh-CN')} mm²`;
}

export function fmtPct(ratio, digits = 1) {
  if (ratio == null || !Number.isFinite(+ratio)) return '—';
  const raw = +ratio;
  const pct = Math.abs(raw) <= 1.0001 ? raw * 100 : raw;
  return `${pct.toFixed(digits)}%`;
}

export function pctValue(ratio) {
  if (ratio == null || !Number.isFinite(+ratio)) return 0;
  const raw = +ratio;
  return Math.abs(raw) <= 1.0001 ? raw * 100 : raw;
}

export function fmtYuan(amount) {
  if (amount == null || !Number.isFinite(+amount)) return '—';
  return `¥${(+amount).toLocaleString('zh-CN', {minimumFractionDigits: 2, maximumFractionDigits: 2})}`;
}

export function fmtDuration(seconds) {
  if (seconds == null || !Number.isFinite(+seconds)) return '—';
  const s = Math.max(0, +seconds);
  if (s < 10) return `${s.toFixed(1)}s`;
  if (s < 60) return `${Math.round(s)}s`;
  const m = Math.floor(s / 60);
  const rem = Math.round(s % 60);
  if (m < 60) return `${m}m ${rem}s`;
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m`;
}

export function fmtUptime(seconds) {
  if (seconds == null || !Number.isFinite(+seconds)) return '—';
  const total = Math.max(0, Math.floor(+seconds));
  const d = Math.floor(total / 86400);
  const h = Math.floor((total % 86400) / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (d > 0) return `${d}天 ${h}小时`;
  if (h > 0) return `${h}小时 ${m}分`;
  if (m > 0) return `${m}分 ${s}秒`;
  return `${s}秒`;
}

export function fmtBytes(bytes) {
  if (bytes == null || !Number.isFinite(+bytes)) return '—';
  const b = +bytes;
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  if (b < 1024 ** 3) return `${(b / (1024 * 1024)).toFixed(2)} MB`;
  return `${(b / (1024 ** 3)).toFixed(2)} GB`;
}

export function dateTime(value, fmt = 'short') {
  if (!value) return '—';
  const d = new Date(value);
  if (!Number.isFinite(+d)) return String(value);
  const ymd = `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
  const hms = `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
  if (fmt === 'time') return hms;
  if (fmt === 'date') return ymd;
  if (fmt === 'short') return `${ymd.slice(5)} ${hms}`;
  return `${ymd} ${hms}`;
}

// Deterministic architectural CAD fill + crisp darker stroke palettes
const LIGHT_PALETTE = [
  ['#c5e8e3', '#0f6b63'],
  ['#c9e1f6', '#1c5a99'],
  ['#d4e0f5', '#345591'],
  ['#c6ebd9', '#167052'],
  ['#dbd5f7', '#4b4194'],
  ['#f3e4bc', '#8a661a'],
  ['#f3d5ca', '#944a34'],
  ['#c5e6df', '#156e62'],
  ['#d3e9ce', '#376c2d'],
  ['#edd6e8', '#7a3e70'],
  ['#cbe3f0', '#216182'],
  ['#e4eac8', '#5a6523'],
];

const DARK_PALETTE = [
  ['#255d61', '#5ed3cb'],
  ['#284d73', '#70b4f2'],
  ['#374c75', '#92b0e8'],
  ['#245d4d', '#5fd4b0'],
  ['#4b4575', '#aba2eb'],
  ['#61522e', '#d9be73'],
  ['#69463a', '#e0a089'],
  ['#2a5e56', '#6cd1c2'],
  ['#3d5c38', '#90c785'],
  ['#5f415a', '#cf98c4'],
  ['#2f566b', '#7fbede'],
  ['#505832', '#b3c278'],
];

export function hashStr(str) {
  let h = 2166136261;
  const s = String(str || '');
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return Math.abs(h);
}

export function partColor(uid, isLight = true) {
  const pal = isLight ? LIGHT_PALETTE : DARK_PALETTE;
  const [fill, stroke] = pal[hashStr(uid) % pal.length];
  return {fill, stroke};
}

// Safe SVG thumbnail renderer (renders via data:image/svg+xml inside <img> — zero script execution)
const UNSAFE_SVG_RE = /<\s*(?:script|foreignObject|iframe|object|embed)\b|\bon[a-z]+\s*=|javascript:/i;

export function safeThumbImg(svgText, alt = '') {
  const raw = typeof svgText === 'string' ? svgText.trim() : '';
  if (!raw || !raw.startsWith('<svg') || !raw.endsWith('</svg>') || UNSAFE_SVG_RE.test(raw)) {
    return `<div class="thumb-empty">${icon('studio', 22)}</div>`;
  }
  const uri = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(raw);
  return `<img src="${uri}" alt="${esc(alt)}" loading="lazy">`;
}

// Safe inline silhouette SVG for BOM parts using strictly numeric path sanitization
const SAFE_PATH_RE = /[^0-9eE.+\-,MLHVZmlhvz\s]/g;

export function partSilhouetteSvg(part, isLight = true) {
  const w = Math.max(0.1, Number(part?.width) || 10);
  const h = Math.max(0.1, Number(part?.height) || 10);
  const pad = Math.max(w, h) * 0.08;
  const outer = String(part?.outer_svg_path || '').replace(SAFE_PATH_RE, '');
  if (!outer) return icon('shapes', 18);
  const holes = Array.isArray(part?.holes_svg_paths)
    ? part.holes_svg_paths.map(d => String(d || '').replace(SAFE_PATH_RE, '')).join(' ')
    : '';
  const {fill, stroke} = partColor(part.uid, isLight);
  const sw = Math.max(w, h) / 28;
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${(-pad).toFixed(2)} ${(-pad).toFixed(2)} ${(w + pad * 2).toFixed(2)} ${(h + pad * 2).toFixed(2)}" aria-hidden="true">
    <g transform="translate(0 ${h.toFixed(2)}) scale(1 -1)">
      <path d="${outer} ${holes}" fill="${fill}" stroke="${stroke}" stroke-width="${sw.toFixed(2)}" fill-rule="evenodd" stroke-linejoin="round"/>
    </g>
  </svg>`;
}

export const pill = (text, tone = 'gray') => `<span class="pill ${esc(tone)}">${esc(text)}</span>`;

export function projectStatusInfo(status) {
  const s = String(status || 'draft').toLowerCase();
  if (s === 'solved') return {label: '已排完', tone: 'green'};
  if (s === 'partial') return {label: '有未排', tone: 'copper'};
  return {label: '草稿', tone: 'gray'};
}

export const projectStatusPill = status => {
  const info = projectStatusInfo(status);
  return pill(info.label, info.tone);
};

export function reviewStatusInfo(status) {
  const s = String(status || 'unreviewed').toLowerCase();
  if (s === 'approved') return {label: '推荐采用', tone: 'green'};
  if (s === 'rejected') return {label: '已弃用', tone: 'red'};
  return {label: '未复核', tone: 'gray'};
}

export const reviewPill = status => {
  const info = reviewStatusInfo(status);
  return pill(info.label, info.tone);
};

export function jobStatusInfo(status) {
  const s = String(status || '').toLowerCase();
  const map = {
    queued: {label: '排队中', tone: 'steel'},
    running: {label: '求解中', tone: 'emerald'},
    completed: {label: '已完成', tone: 'green'},
    failed: {label: '失败', tone: 'red'},
    cancelled: {label: '已取消', tone: 'gray'},
  };
  return map[s] || {label: status || '未知', tone: 'gray'};
}

export const jobPill = status => {
  const info = jobStatusInfo(status);
  return pill(info.label, info.tone);
};

export function sourceKindInfo(kind) {
  const k = String(kind || 'user').toLowerCase();
  if (k === 'demo') return {label: '示例', tone: 'steel'};
  if (k === 'import') return {label: '导入', tone: 'copper'};
  return {label: '自建', tone: 'gray'};
}

export function formatAngles(angles) {
  if (!Array.isArray(angles) || !angles.length) return '0°';
  const sorted = [...angles].sort((a, b) => a - b);
  if (sorted.length === 4 && sorted.join(',') === '0,90,180,270') return '0°/90°/180°/270°';
  if (sorted.length === 2 && sorted.join(',') === '0,180') return '0°/180°';
  if (sorted.length > 6) return `${sorted.length} 个角度`;
  return sorted.map(a => `${a}°`).join('/');
}

export function parseAnglesText(str) {
  const raw = String(str ?? '').trim();
  if (!raw) return [0, 90, 180, 270];
  const tokens = raw.split(/[\s,，、/°]+/).filter(Boolean);
  if (!tokens.length) {
    throw new Error('请输入至少一个 0–359 之间的整数旋转角度。');
  }
  const nums = tokens.map(tok => {
    if (!/^\d+$/.test(tok)) {
      throw new Error(`无效的旋转角度「${tok}」：请输入 0–359 之间的整数角度（逗号分隔）。`);
    }
    const n = Number(tok);
    if (!Number.isInteger(n) || n < 0 || n >= 360) {
      throw new Error(`无效的旋转角度「${tok}」：请输入 0–359 之间的整数角度（逗号分隔）。`);
    }
    return n;
  });
  return Array.from(new Set(nums)).sort((a, b) => a - b);
}

export const iconButton = (action, glyph, text, cls = '', attr = '') =>
  `<button class="btn icon-only ${cls}" type="button" data-act="${esc(action)}" aria-label="${esc(text)}" title="${esc(text)}" ${attr}>${icon(glyph, cls.includes('xs') ? 13 : 15)}</button>`;

export const empty = (glyph, title, detail = '', cta = '') =>
  `<div class="empty"><span class="empty-icon">${icon(glyph, 22)}</span><strong>${esc(title)}</strong>${detail ? `<span>${esc(detail)}</span>` : ''}${cta}</div>`;

export const spinner = (text = '正在加载…') =>
  `<div class="loader"><i class="spin"></i><span>${esc(text)}</span></div>`;

export class ApiError extends Error {
  constructor(status, detail) {
    super(detail || `请求未完成（${status}）`);
    this.status = status;
  }
}

export async function api(path, {method = 'GET', data, signal, timeout = 20000} = {}) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (signal?.aborted) abort();
  signal?.addEventListener('abort', abort, {once: true});
  const timer = setTimeout(abort, timeout);
  try {
    const response = await fetch(apiRoot + path, {
      method,
      cache: 'no-store',
      credentials: 'same-origin',
      signal: controller.signal,
      headers: data == null ? {} : {'Content-Type': 'application/json'},
      body: data == null ? undefined : JSON.stringify(data),
    });
    if (response.status === 204) return null;
    const body = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = typeof body?.detail === 'string'
        ? body.detail
        : Array.isArray(body?.detail)
          ? body.detail.map(d => d?.msg || String(d)).join('；')
          : '操作未完成，请核对参数后重试。';
      throw new ApiError(response.status, detail);
    }
    if (body == null) throw new ApiError(response.status, '服务返回了无法解析的数据。');
    return body;
  } catch (err) {
    if (err.name === 'AbortError' && !signal?.aborted) {
      throw new ApiError(0, '服务响应超时，请稍后重试。');
    }
    if (err instanceof TypeError) {
      throw new ApiError(0, '无法连接合形排样本机服务。');
    }
    throw err;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener('abort', abort);
  }
}

export const post = (path, data = {}, timeout) => api(path, {method: 'POST', data, timeout});
export const patch = (path, data = {}, timeout) => api(path, {method: 'PATCH', data, timeout});
export const del = (path, timeout) => api(path, {method: 'DELETE', timeout});

export async function upload(path, formData, {timeout = 60000, signal} = {}) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (signal?.aborted) abort();
  signal?.addEventListener('abort', abort, {once: true});
  const timer = setTimeout(abort, timeout);
  try {
    const response = await fetch(apiRoot + path, {
      method: 'POST',
      cache: 'no-store',
      credentials: 'same-origin',
      signal: controller.signal,
      body: formData,
    });
    const body = await response.json().catch(() => null);
    if (!response.ok) {
      throw new ApiError(response.status, typeof body?.detail === 'string' ? body.detail : '文件上传或解析失败。');
    }
    return body;
  } catch (err) {
    if (err.name === 'AbortError' && !signal?.aborted) throw new ApiError(0, '上传响应超时。');
    if (err instanceof TypeError) throw new ApiError(0, '无法连接本机服务。');
    throw err;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener('abort', abort);
  }
}

export function triggerDownloadUrl(url, fallbackName = '') {
  const a = document.createElement('a');
  a.href = url.startsWith('/api') ? url : apiRoot + url;
  if (fallbackName) a.download = fallbackName;
  a.rel = 'noopener';
  document.body.append(a);
  a.click();
  a.remove();
}

export async function downloadPostBlob(path, fallbackName = 'hexing.sqlite3') {
  const response = await fetch(apiRoot + path, {method: 'POST', credentials: 'same-origin'});
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(response.status, body?.detail || '备份下载失败。');
  }
  const cd = response.headers.get('Content-Disposition') || '';
  const m = cd.match(/filename\*?=(?:UTF-8'')?["']?([^"';]+)["']?/i);
  const name = m ? decodeURIComponent(m[1]) : fallbackName;
  const blob = await response.blob();
  const objUrl = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = objUrl;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(objUrl), 4000);
  return name;
}

export async function copyText(text, okMsg = '已复制到剪贴板') {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.append(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
    }
    notify(okMsg, 'green');
  } catch {
    notify('复制失败，请手动选择文本。', 'orange');
  }
}

export function notify(message, tone = 'green', link = '', linkText = '查看') {
  const container = $('#toasts');
  if (!container) return;
  const node = document.createElement('div');
  node.className = 'toast ' + tone;
  const glyph = tone === 'red' ? 'warn' : tone === 'green' ? 'ok' : 'info';
  node.innerHTML = icon(glyph, 16)
    + '<span class="grow">' + esc(message) + '</span>'
    + (link ? `<a href="${esc(link)}">${esc(linkText)}</a>` : '')
    + iconButton('dismiss', 'x', '关闭提示', 'ghost xs');
  container.append(node);
  const close = () => { clearTimeout(node._timer); node.remove(); };
  node.addEventListener('click', e => {
    if (e.target.closest('a') || e.target.closest('[data-act="dismiss"]')) close();
  });
  const ttl = tone === 'red' ? 6000 : tone === 'orange' ? 4500 : 3200;
  node._timer = setTimeout(close, ttl);
  while (container.children.length > 3) {
    container.firstElementChild.remove();
  }
}

export function showError(err) {
  if (err?.name === 'AbortError') return;
  notify(err?.message || '操作失败，请稍后重试。', 'red');
}

export async function busy(button, task) {
  if (button?.dataset.pending || button?.disabled) return;
  if (button) {
    button.dataset.pending = '1';
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
  }
  try {
    return await task();
  } catch (err) {
    showError(err);
  } finally {
    if (button) {
      delete button.dataset.pending;
      button.disabled = false;
      button.removeAttribute('aria-busy');
    }
  }
}

export function dialog(title, html, cls = '') {
  const el = document.createElement('dialog');
  el.className = 'modal ' + cls;
  el.setAttribute('aria-label', title);
  el.innerHTML = `<div class="modal-head"><h2>${esc(title)}</h2>${iconButton('cancel', 'x', '关闭窗口', 'ghost sm')}</div>
    <div class="modal-body">${html}</div>`;
  document.body.append(el);
  el.addEventListener('click', e => {
    if (e.target.closest('[data-act="cancel"]')) el.close();
  });
  el.addEventListener('close', () => el.remove(), {once: true});
  el.showModal();
  return el;
}

export function confirmBox(title, text, ok = '确认', danger = false) {
  return new Promise(resolve => {
    const dlg = dialog(title, `<p class="confirm-copy">${esc(text)}</p><div class="modal-actions">
      <button type="button" class="btn" data-act="cancel">取消</button>
      <button type="button" class="btn ${danger ? 'danger' : 'primary'}" data-act="confirm">${esc(ok)}</button>
    </div>`, 'compact');
    $('[data-act="confirm"]', dlg).onclick = () => dlg.close('yes');
    dlg.addEventListener('close', () => resolve(dlg.returnValue === 'yes'), {once: true});
  });
}

export function formError(form, err) {
  const node = $('.form-error', form);
  if (!node) {
    showError(err);
    return;
  }
  node.textContent = err?.message || String(err || '');
  node.hidden = !node.textContent;
}

export function toggleText(element, changed) {
  if (element && element.textContent !== String(changed)) element.textContent = changed;
}

export function setHtml(el, html) {
  if (el && el._html !== html) {
    el.innerHTML = html;
    el._html = html;
  }
}

export function isTyping(e) {
  return typeof e.target?.closest === 'function'
    && !!e.target.closest('input,select,textarea,[contenteditable],dialog');
}
