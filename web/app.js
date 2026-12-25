import {icon} from './icons.js';
import {
  $, $$, esc, api, post, dialog, notify, showError, toggleText, setHtml, fmtDim, projectStatusPill,
} from './ui.js';
import {mountStudio} from './studio.js';
import {mountCompare} from './compare.js';
import {mountLibrary} from './library.js';
import {mountSheets} from './sheets.js';

const PRIMARY_ROUTES = [
  {id: 'studio',  title: '排样画布',   glyph: 'studio',  mount: mountStudio},
  {id: 'compare', title: '方案对比',   glyph: 'compare', mount: mountCompare},
  {id: 'library', title: '工程与样件', glyph: 'library', mount: mountLibrary},
  {id: 'sheets',  title: '板材与导出', glyph: 'sheets',  mount: mountSheets},
];

const ROUTE_MAP = new Map(PRIMARY_ROUTES.map(r => [r.id, r]));

const ALIAS_MAP = {
  workbench: {route: 'studio'},
  plans:     {route: 'compare'},
  projects:  {route: 'library'},
  presets:   {route: 'sheets', defaultTab: 'presets'},
  ops:       {route: 'sheets', defaultTab: 'engine'},
};

const FETCH_PATHS = {
  projects: '/projects',
  presets:  '/presets',
  health:   '/health',
};

const root = $('#main');
let view = null;
let pageController = null;
let ws = null;
let wsTimer = null;
let wsPingTimer = null;
let wsBackoff = 1500;
let healthTimer = null;
let switcherOpen = false;
let switcherQuery = '';

// Architectural Light Drafting default; optional Graphite Dark Mode
let theme = localStorage.getItem('hx.theme') === 'dark' ? 'dark' : 'light';
const inFlight = new Map();

const ctx = {
  root,
  projects: [],
  presets: [],
  health: null,
  projectId: sessionStorage.getItem('hx.pid') || '',
  route: 'studio',
  params: new URLSearchParams(),
  online: true,
  wsConnected: false,
  getTheme() { return theme; },
  setProjectId(pid) {
    this.projectId = pid || '';
    if (pid) sessionStorage.setItem('hx.pid', pid);
    else sessionStorage.removeItem('hx.pid');
    syncTopbar();
  },
  getActiveProject() {
    return this.projects.find(p => p.id === this.projectId) || this.projects[0] || null;
  },
  pickDefaultProjectId() {
    if (this.projectId && this.projects.some(p => p.id === this.projectId)) return this.projectId;
    const preferred = this.projects.find(p => String(p.name || '').includes('实图衍生-300件'));
    return preferred?.id || this.projects[0]?.id || '';
  },
  go(route, params = {}) {
    const clean = Object.entries(params).filter(([, v]) => v !== '' && v != null);
    const q = new URLSearchParams(clean).toString();
    const hash = '#' + route + (q ? '?' + q : '');
    if (location.hash === hash) navigate();
    else location.hash = hash;
  },
  refresh,
};

function applyTheme(next) {
  theme = next === 'dark' ? 'dark' : 'light';
  document.documentElement.dataset.theme = theme;
  const meta = $('meta[name="theme-color"]');
  if (meta) meta.content = theme === 'dark' ? '#111c24' : '#132a38';
  const btn = $('#theme-toggle');
  if (btn) {
    btn.innerHTML = icon(theme === 'dark' ? 'sun' : 'moon', 15);
    const tip = theme === 'dark' ? '切换为浅色制图工作台' : '切换为深色石墨 CAD 主题';
    btn.title = tip;
    btn.setAttribute('aria-label', tip);
  }
  view?.update?.('theme', theme);
}
applyTheme(theme);

function syncTopbar() {
  const proj = ctx.getActiveProject();
  const chipName = $('#top-proj-name');
  const chipSpec = $('#top-proj-spec');
  if (chipName) toggleText(chipName, proj ? proj.name : '未选择工程');
  if (chipSpec) {
    toggleText(chipSpec, proj && proj.width && proj.height
      ? `${fmtDim(proj.width)}×${fmtDim(proj.height)}`
      : '');
  }

  // Engine / WebSocket live status pill
  const engPill = $('#top-engine');
  if (engPill) {
    const job = ctx.health?.active_job;
    const running = job && (job.status === 'running' || job.status === 'queued');
    let cls = 'engine-pill';
    let dotCls = 'status-dot';
    let text = '引擎就绪';
    let cancelHtml = '';

    if (!ctx.online) {
      cls += ' warn';
      dotCls += ' err';
      text = '连接断开';
    } else if (running) {
      cls += ' running';
      dotCls += ' running';
      const progressText = job.total > 0
        ? `${job.trial || 0}/${job.total}`
        : `${Math.round((job.progress || 0) * 100)}%`;
      text = `求解中 ${progressText}`;
      cancelHtml = `<button type="button" class="engine-cancel-btn" data-cancel-job="${esc(job.job_id || job.id)}" title="取消当前求解任务" aria-label="取消当前求解任务">${icon('x', 11)}</button>`;
    } else if (!ctx.wsConnected) {
      cls += ' warn';
      dotCls += ' warn';
      text = '重连中';
    }

    engPill.className = cls;
    setHtml(engPill, `<i class="${dotCls}"></i><span class="mono">${esc(text)}</span>${cancelHtml}`);
  }

  const warnBar = $('#connection-warning');
  if (warnBar) {
    warnBar.hidden = ctx.online;
    if (!ctx.online) {
      setHtml(warnBar, `${icon('warn', 15)}<span>与本机合形排样引擎的连接已中断，服务恢复后将自动重连。</span>`);
    }
  }

  if (switcherOpen) renderSwitcherMenu();
}

function renderSwitcherMenu() {
  const menu = $('#proj-menu');
  if (!menu) return;
  const q = switcherQuery.trim().toLowerCase();
  const list = ctx.projects.filter(p =>
    !q || `${p.name || ''} ${p.code || ''} ${p.material || ''}`.toLowerCase().includes(q)
  );
  const itemsHtml = list.length
    ? list.slice(0, 30).map(p => `
        <button type="button" class="proj-menu-item ${p.id === ctx.projectId ? 'active' : ''}" data-pick-pid="${esc(p.id)}">
          <div class="proj-menu-item-main">
            <strong>${esc(p.name)}</strong>
            <small>${fmtDim(p.width)}×${fmtDim(p.height)} mm · ${esc(p.material || '标准板')} · ${p.parts_count ?? 0}件</small>
          </div>
          ${projectStatusPill(p.status)}
        </button>`).join('')
    : '<div style="padding:14px;text-align:center;color:var(--ink-muted);font-size:12px">未找到匹配工程</div>';
  setHtml($('#proj-menu-list', menu), itemsHtml);
}

function setSwitcher(open) {
  switcherOpen = open;
  const menu = $('#proj-menu');
  const btn = $('#proj-chip');
  if (!menu || !btn) return;
  menu.hidden = !open;
  btn.setAttribute('aria-expanded', String(open));
  if (open) {
    switcherQuery = '';
    const inp = $('#proj-menu-search', menu);
    if (inp) { inp.value = ''; setTimeout(() => inp.focus(), 0); }
    renderSwitcherMenu();
  }
}

async function fetchOne(kind) {
  const existing = inFlight.get(kind);
  if (existing) return existing;
  const p = api(FETCH_PATHS[kind], {timeout: 15000}).then(out => {
    ctx.online = true;
    if (kind === 'projects') {
      ctx.projects = out.items || [];
      if (!ctx.projectId || !ctx.projects.some(x => x.id === ctx.projectId)) {
        ctx.projectId = ctx.pickDefaultProjectId();
        if (ctx.projectId) sessionStorage.setItem('hx.pid', ctx.projectId);
      }
    } else if (kind === 'presets') {
      ctx.presets = out.items || [];
    } else if (kind === 'health') {
      ctx.health = out;
    }
    syncTopbar();
    view?.update?.(kind);
    return out;
  }).catch(err => {
    if (kind === 'health') {
      ctx.online = false;
      syncTopbar();
    }
    throw err;
  }).finally(() => {
    if (inFlight.get(kind) === p) inFlight.delete(kind);
  });
  inFlight.set(kind, p);
  return p;
}

async function refresh(...keys) {
  const list = keys.length ? keys : ['projects', 'presets', 'health'];
  await Promise.all(list.map(fetchOne));
}

function connectSocket() {
  if (wsTimer) { clearTimeout(wsTimer); wsTimer = null; }
  if (wsPingTimer) { clearInterval(wsPingTimer); wsPingTimer = null; }
  if (ws) {
    try { ws.close(); } catch { /* ignore */ }
    ws = null;
  }
  if (!window.WebSocket) return;
  const proto = location.protocol === 'https:' ? 'wss://' : 'ws://';
  try {
    const sock = new WebSocket(proto + location.host + '/api/v1/ws');
    ws = sock;
    sock.onopen = () => {
      ctx.wsConnected = true;
      ctx.online = true;
      wsBackoff = 1500;
      syncTopbar();
      wsPingTimer = setInterval(() => {
        if (ws === sock && sock.readyState === WebSocket.OPEN) {
          try { sock.send('ping'); } catch { /* ignore */ }
        }
      }, 25000);
    };
    sock.onmessage = ev => {
      if (ev.data === 'pong') return;
      try {
        const msg = JSON.parse(ev.data);
        if (!msg || !msg.kind || msg.kind === 'pong' || msg.kind === 'hello') return;
        if (msg.kind === 'job_done') {
          if (ctx.health) ctx.health.active_job = null;
          refresh('projects', 'health').catch(() => {});
        } else if (msg.kind === 'project_updated') {
          refresh('projects').catch(() => {});
        } else if (msg.kind === 'job_progress') {
          if (ctx.health) ctx.health.active_job = msg.job || msg;
          syncTopbar();
        }
        view?.update?.('ws', msg);
      } catch { /* ignore malformed frame */ }
    };
    sock.onclose = () => {
      ctx.wsConnected = false;
      if (wsPingTimer) { clearInterval(wsPingTimer); wsPingTimer = null; }
      if (ws === sock) ws = null;
      syncTopbar();
      wsTimer = setTimeout(connectSocket, wsBackoff);
      wsBackoff = Math.min(8000, Math.round(wsBackoff * 1.6));
    };
    sock.onerror = () => { /* handled by onclose */ };
  } catch {
    ctx.wsConnected = false;
    wsTimer = setTimeout(connectSocket, wsBackoff);
  }
}

function openShortcutsModal() {
  dialog('合形排样 · 快捷键与 CAD 操作说明', `
    <div class="callout accent">
      ${icon('info', 15)}
      <span>以下快捷键在「排样画布」页面生效（聚焦输入框或弹窗时自动屏蔽）。坐标采用工程毫米制（原点位于板材左下角，Y 轴向上）。</span>
    </div>
    <div class="shortcut-grid">
      <div class="shortcut-row"><span>选择 / 拖拽微调模式</span><kbd class="kbd">V</kbd></div>
      <div class="shortcut-row"><span>两点测距标尺（顶点吸附）</span><kbd class="kbd">M</kbd></div>
      <div class="shortcut-row"><span>旋转选中件至下一允许角度</span><kbd class="kbd">R</kbd></div>
      <div class="shortcut-row"><span>锁定 / 解锁选中件</span><kbd class="kbd">L</kbd></div>
      <div class="shortcut-row"><span>板材适应画布视图</span><kbd class="kbd">F</kbd></div>
      <div class="shortcut-row"><span>取消拖动 / 取消选中 / 退出测距</span><kbd class="kbd">Esc</kbd></div>
      <div class="shortcut-row"><span>搜索名称、编号、尺寸（回车定位）</span><kbd class="kbd">/</kbd></div>
      <div class="shortcut-row"><span>放大选中件</span><kbd class="kbd">Z / 双击零件</kbd></div>
      <div class="shortcut-row"><span>上一张 / 下一张实际用板</span><kbd class="kbd">PgUp / PgDn</kbd></div>
      <div class="shortcut-row"><span>光标中心无级缩放</span><kbd class="kbd">鼠标滚轮</kbd></div>
      <div class="shortcut-row"><span>平移画布</span><kbd class="kbd">空白拖拽 / Space</kbd></div>
      <div class="shortcut-row"><span>零件位置微调（0.5mm 步进）</span><kbd class="kbd">左键拖拽零件</kbd></div>
      <div class="shortcut-row"><span>高精度微调（0.1mm 步进）</span><kbd class="kbd">Shift + 拖拽</kbd></div>
      <div class="shortcut-row"><span>沿水平或垂直方向移动，不吸附</span><kbd class="kbd">Ctrl + 拖拽</kbd></div>
      <div class="shortcut-row"><span>临时关闭自动贴合</span><kbd class="kbd">Alt + 拖拽</kbd></div>
    </div>
    <div class="help-cards">
      <div class="help-card">
        <strong>${icon('hole', 14)} 孔内套料与锁定标识</strong>
        <p>画布中<b>暖金色边框与「孔」角标</b>表示嵌入父件内孔的子零件；<b>蓝钢色边框与锁标</b>表示人工锁定件，再次求解时勾选「保留已锁定件」即可原地不动。</p>
      </div>
      <div class="help-card">
        <strong>${icon('shield', 14)} 独立 GEOS 几何校验</strong>
        <p>求解与人工拖拽后均在 0.01 mm 整数精度上独立校验边距、净距与重叠；修改尺寸或数量后旧方案将标为过期，防止误导出旧图纸。</p>
      </div>
    </div>
    <div class="modal-actions">
      <button type="button" class="btn primary" data-act="cancel">知道了</button>
    </div>`, 'wide');
}

function buildTopbar() {
  const ver = ctx.health?.version ? `v${ctx.health.version}` : 'v0.6.1';
  $('#topbar').innerHTML = `
    <div class="topbar-left">
      <a class="brand-link" href="#studio" title="合形排样 · 二维排样优化工作室">
        <img src="./brand.svg" alt="合形排样">
        <span class="brand-wordmark">
          <strong>合形排样</strong>
          <span class="brand-ver">${esc(ver)}</span>
        </span>
      </a>
      <nav class="top-nav" aria-label="主功能导航">
        ${PRIMARY_ROUTES.map(r => `
          <a href="#${r.id}" class="nav-tab" data-route="${r.id}">
            ${icon(r.glyph, 15)}
            <span>${esc(r.title)}</span>
          </a>`).join('')}
      </nav>
    </div>
    <div class="topbar-right">
      <div class="proj-switcher-wrap">
        <button type="button" class="proj-chip" id="proj-chip" aria-haspopup="listbox" aria-expanded="false" title="切换当前工程">
          <span class="proj-chip-name" id="top-proj-name">加载中…</span>
          <span class="proj-chip-spec" id="top-proj-spec"></span>
          ${icon('chevronDown', 13)}
        </button>
        <div class="proj-menu" id="proj-menu" hidden>
          <div class="proj-menu-head">
            <div class="search-box">
              ${icon('search', 13)}
              <input type="search" id="proj-menu-search" class="input sm" placeholder="筛选工程名称、编号或材质…">
            </div>
          </div>
          <div class="proj-menu-list" id="proj-menu-list"></div>
          <div class="proj-menu-foot">
            <span style="color:var(--ink-muted)">共 <b class="mono" id="proj-menu-count">${ctx.projects.length}</b> 个工程</span>
            <a href="#library" id="proj-menu-all">管理全部工程 →</a>
          </div>
        </div>
      </div>

      <div class="engine-pill" id="top-engine" role="status" title="点击查看求解队列与引擎状态" style="cursor:pointer">
        <i class="status-dot"></i>
        <span class="mono">引擎就绪</span>
      </div>

      <button type="button" class="top-icon-btn" id="theme-toggle" title="切换深浅色主题" aria-label="切换深浅色主题">
        ${icon(theme === 'dark' ? 'sun' : 'moon', 15)}
      </button>
      <button type="button" class="top-icon-btn" id="help-btn" title="快捷键与操作指引" aria-label="快捷键与操作指引">
        ${icon('help', 15)}
      </button>
    </div>`;

  $('#proj-chip').onclick = e => {
    e.stopPropagation();
    setSwitcher(!switcherOpen);
    const cnt = $('#proj-menu-count');
    if (cnt) cnt.textContent = String(ctx.projects.length);
  };

  $('#proj-menu-search').addEventListener('input', e => {
    switcherQuery = e.target.value;
    renderSwitcherMenu();
  });

  $('#proj-menu').addEventListener('click', e => {
    const pick = e.target.closest('[data-pick-pid]');
    if (pick) {
      const pid = pick.dataset.pickPid;
      ctx.setProjectId(pid);
      setSwitcher(false);
      if (ctx.route === 'studio' || ctx.route === 'compare') {
        view?.update?.('project_switched', pid);
      } else {
        ctx.go('studio', {project: pid});
      }
      return;
    }
    if (e.target.closest('#proj-menu-all')) {
      setSwitcher(false);
    }
  });

  document.addEventListener('click', e => {
    if (switcherOpen && !e.target.closest('.proj-switcher-wrap')) {
      setSwitcher(false);
    }
  });

  $('#top-engine').addEventListener('click', async e => {
    const cancelBtn = e.target.closest('[data-cancel-job]');
    if (cancelBtn) {
      e.stopPropagation();
      const jid = cancelBtn.dataset.cancelJob;
      try {
        await post(`/jobs/${encodeURIComponent(jid)}/cancel`, {});
        notify('已发送取消求解指令', 'orange');
        refresh('health').catch(() => {});
      } catch (err) {
        showError(err);
      }
      return;
    }
    ctx.go('sheets', {tab: 'engine'});
  });

  $('#theme-toggle').onclick = () => {
    const next = theme === 'dark' ? 'light' : 'dark';
    localStorage.setItem('hx.theme', next);
    applyTheme(next);
  };

  $('#help-btn').onclick = openShortcutsModal;

  applyTheme(theme);
  syncTopbar();
}

function resolveHash() {
  const rawHash = (location.hash || '#studio').replace(/^#/, '');
  const [rawRoute, rawQuery = ''] = rawHash.split('?');
  const params = new URLSearchParams(rawQuery);
  if (ROUTE_MAP.has(rawRoute)) {
    return {route: rawRoute, params};
  }
  const alias = ALIAS_MAP[rawRoute];
  if (alias) {
    if (alias.defaultTab && !params.has('tab')) params.set('tab', alias.defaultTab);
    return {route: alias.route, params};
  }
  return {route: 'studio', params};
}

function navigate() {
  setSwitcher(false);
  const {route, params} = resolveHash();
  ctx.route = route;
  ctx.params = params;

  const pidParam = params.get('project');
  if (pidParam && ctx.projects.some(p => p.id === pidParam)) {
    ctx.setProjectId(pidParam);
  }

  if (pageController) pageController.abort();
  pageController = new AbortController();
  view?.destroy?.();
  view = null;
  root.innerHTML = '';

  const entry = ROUTE_MAP.get(route);
  document.title = `${entry.title} · 合形排样 HexingNest`;

  for (const a of $$('.top-nav .nav-tab')) {
    a.classList.toggle('active', a.dataset.route === route);
  }

  view = entry.mount(ctx, pageController.signal);
}

async function boot() {
  const statusEl = $('#boot-status');
  try {
    statusEl.textContent = '正在加载本机排样引擎与工程目录…';
    await refresh('projects', 'presets', 'health').catch(() => {});
    buildTopbar();
    $('#boot').hidden = true;
    $('#shell').hidden = false;
    window.addEventListener('hashchange', navigate);
    navigate();
    connectSocket();
    healthTimer = setInterval(() => {
      if (!document.hidden) fetchOne('health').catch(() => {});
    }, 8000);
  } catch (err) {
    statusEl.textContent = `启动失败：${err?.message || '无法连接本机排样服务，请刷新重试。'}`;
  }
}

boot();
