import {clamp, partColor} from './ui.js';

// Shared bitmap asset cache across all canvas instances (Studio, Compare, Mini Overview)
const photoCache = new Map();

function getPhotoImage(url, onReady) {
  if (!url) return null;
  let entry = photoCache.get(url);
  if (!entry) {
    const img = new Image();
    entry = {img, status: 'loading', listeners: new Set()};
    photoCache.set(url, entry);
    img.onload = () => {
      entry.status = 'loaded';
      for (const fn of entry.listeners) fn();
      entry.listeners.clear();
    };
    img.onerror = () => {
      entry.status = 'error';
      entry.listeners.clear();
    };
    img.src = url;
  }
  if (entry.status === 'loaded') return entry.img;
  if (entry.status === 'loading' && onReady) entry.listeners.add(onReady);
  return null;
}

function pointInRing(px, py, ring) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const xi = ring[i][0], yi = ring[i][1];
    const xj = ring[j][0], yj = ring[j][1];
    if (((yi > py) !== (yj > py)) && px < ((xj - xi) * (py - yi)) / (yj - yi) + xi) {
      inside = !inside;
    }
  }
  return inside;
}

function pointInPlacement(wx, wy, pl) {
  const b = pl._bbox;
  if (!b || wx < b[0] || wx > b[2] || wy < b[1] || wy > b[3]) return false;
  if (!pl.outer || pl.outer.length < 3) return false;
  if (!pointInRing(wx, wy, pl.outer)) return false;
  if (pl.holes && pl.holes.length) {
    for (const hole of pl.holes) {
      if (hole.length >= 3 && pointInRing(wx, wy, hole)) return false;
    }
  }
  return true;
}

function computeBbox(outer) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const pt of outer) {
    if (pt[0] < x0) x0 = pt[0];
    if (pt[1] < y0) y0 = pt[1];
    if (pt[0] > x1) x1 = pt[0];
    if (pt[1] > y1) y1 = pt[1];
  }
  return [x0, y0, x1, y1];
}

function niceStep(rawMm) {
  if (rawMm <= 0) return 10;
  const pow = 10 ** Math.floor(Math.log10(rawMm));
  const norm = rawMm / pow;
  if (norm <= 1.2) return 1 * pow;
  if (norm <= 2.5) return 2 * pow;
  if (norm <= 5.5) return 5 * pow;
  return 10 * pow;
}

function sameKey(a, b) {
  return !!a && !!b && a.uid === b.uid && a.copy === b.copy && a.sheet === b.sheet;
}

function drawClippedPhoto(ctx, item, partMeta, H, onReady, isLight) {
  const img = getPhotoImage(partMeta.asset_url, onReady);
  ctx.save();
  ctx.clip(item._path, 'evenodd');
  ctx.fillStyle = img ? '#ffffff' : (isLight ? '#e9f0f6' : '#303945');
  ctx.fill(item._path, 'evenodd');
  if (img && img.naturalWidth > 0 && img.naturalHeight > 0) {
    const [x0, y0, x1, y1] = item._bbox;
    const cx = (x0 + x1) * 0.5;
    const cy = H - (y0 + y1) * 0.5;
    const pw = Number(partMeta.width) || (x1 - x0);
    const ph = Number(partMeta.height) || (y1 - y0);
    ctx.translate(cx, cy);
    // Engineering Y-up CCW angle maps to Canvas Y-down rotation by -angle
    ctx.rotate((-(item.angle || 0) * Math.PI) / 180);
    const imgRatio = img.naturalWidth / img.naturalHeight;
    const partRatio = pw / Math.max(1e-6, ph);
    let dw = pw, dh = ph;
    if (partMeta.fit === 'cover') {
      if (imgRatio > partRatio) { dh = ph; dw = ph * imgRatio; }
      else { dw = pw; dh = pw / imgRatio; }
    } else {
      if (imgRatio > partRatio) { dw = pw; dh = pw / imgRatio; }
      else { dh = ph; dw = ph * imgRatio; }
    }
    ctx.drawImage(img, -dw * 0.5, -dh * 0.5, dw, dh);
  }
  ctx.restore();
}

/**
 * Lightweight miniature plate renderer for the "全板总览" All-Sheets Overview Grid.
 */
export function renderSheetMiniCanvas(canvas, payload, sheetNo, isLight = true) {
  const host = canvas.parentElement || canvas;
  const rect = host.getBoundingClientRect();
  const w = Math.max(120, Math.round(rect.width));
  const h = Math.max(90, Math.round(rect.height));
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext('2d');
  if (!ctx) return;

  ctx.save();
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = isLight ? '#e6edf3' : '#131619';
  ctx.fillRect(0, 0, w, h);

  const stock = payload?.stock;
  if (!stock || !stock.width || !stock.height) {
    ctx.restore();
    return;
  }
  const W = stock.width;
  const H = stock.height;
  const pad = 12;
  const s = Math.min((w - pad * 2) / W, (h - pad * 2) / H);
  const ox = (w - W * s) * 0.5;
  const oy = (h - H * s) * 0.5;

  ctx.fillStyle = isLight ? '#ffffff' : '#2a3038';
  ctx.fillRect(ox, oy, W * s, H * s);
  ctx.strokeStyle = isLight ? '#8fa3b5' : '#4a5562';
  ctx.lineWidth = 1;
  ctx.strokeRect(ox, oy, W * s, H * s);

  const placements = (payload.placements || []).filter(p => p.sheet === sheetNo);
  const sorted = [...placements].sort((a, b) => (a.hole_nested ? 1 : 0) - (b.hole_nested ? 1 : 0));

  ctx.translate(ox, oy);
  ctx.scale(s, s);
  const inv = 1 / s;

  for (const raw of sorted) {
    if (!Array.isArray(raw.outer) || raw.outer.length < 3) continue;
    const path = new Path2D();
    path.moveTo(raw.outer[0][0], H - raw.outer[0][1]);
    for (let i = 1; i < raw.outer.length; i++) path.lineTo(raw.outer[i][0], H - raw.outer[i][1]);
    path.closePath();
    if (Array.isArray(raw.holes)) {
      for (const ring of raw.holes) {
        if (!ring || ring.length < 3) continue;
        path.moveTo(ring[0][0], H - ring[0][1]);
        for (let i = 1; i < ring.length; i++) path.lineTo(ring[i][0], H - ring[i][1]);
        path.closePath();
      }
    }
    const partMeta = payload.parts?.[raw.uid];
    const bbox = Array.isArray(raw.bbox) && raw.bbox.length === 4 ? raw.bbox : computeBbox(raw.outer);
    if (partMeta?.asset_url) {
      drawClippedPhoto(ctx, {_path: path, _bbox: bbox, angle: raw.angle}, partMeta, H,
        () => renderSheetMiniCanvas(canvas, payload, sheetNo, isLight), isLight);
      ctx.strokeStyle = isLight ? '#5c7388' : '#7f93a8';
      ctx.lineWidth = 0.7 * inv;
      ctx.stroke(path);
    } else {
      const pal = partColor(raw.uid, isLight);
      ctx.fillStyle = raw.hole_nested ? (isLight ? '#fae4b5' : '#634b1e') : pal.fill;
      ctx.fill(path, 'evenodd');
      ctx.strokeStyle = raw.hole_nested ? '#d99a1e' : pal.stroke;
      ctx.lineWidth = (raw.hole_nested ? 1.1 : 0.7) * inv;
      ctx.stroke(path);
    }
  }
  ctx.restore();
}

/**
 * Precision 2D CAD Drafting Canvas for HexingNest.
 * Features:
 * - Synchronous first-frame rendering (never flashes blank on headless/fast loads)
 * - Y-up engineering mm coordinates, scale-adaptive grid, millimeter rulers
 * - Real upright embedded bitmap/photo rendering clipped to polygon (contain/cover)
 * - Display layers: grid, rulers, margin frame, envelope/remnant hatch, hole-nested gold,
 *   locked blueprint steel, part labels
 * - Interactive tools: Select/Drag move (0.5mm / Shift 0.1mm), Two-Point Vertex-Snap Measure Caliper
 * - Camera sync API for Compare Lab dual-sheet synchronized panning & zooming
 */
export class NestCanvas {
  constructor(canvas, options = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.readOnly = !!options.readOnly;
    this.onSelect = options.onSelect || null;
    this.onHover = options.onHover || null;
    this.onTransform = options.onTransform || null;
    this.onZoomChange = options.onZoomChange || null;
    this.onCameraChange = options.onCameraChange || null;
    this.onCursorMove = options.onCursorMove || null;
    this.onMeasureChange = options.onMeasureChange || null;

    this.payload = null;
    this.sheet = 1;
    this.items = [];
    this.selected = null; // {uid, copy, sheet}
    this.highlightUid = '';
    this.hovered = null;

    // Display layer flags
    this.showGrid = options.showGrid ?? true;
    this.showRulers = options.showRulers ?? true;
    this.showMargin = options.showMargin ?? true;
    this.showRemnant = options.showRemnant ?? true;
    this.showHoleHighlight = options.showHoleHighlight ?? true;
    this.showLockHighlight = options.showLockHighlight ?? true;
    this.showLabels = options.showLabels ?? true;

    // Tool mode: 'select' | 'measure'
    this.mode = 'select';
    this._measurePts = []; // [[wx, wy], ...] up to 2 points
    this._measureHover = null; // {wx, wy, snapped: bool}

    // Camera state: screenX = ox + worldX * scale, screenY = oy + (stockH - worldY) * scale
    this.scale = 1;
    this.ox = 48;
    this.oy = 48;
    this.cssW = 600;
    this.cssH = 400;
    this.dpr = window.devicePixelRatio || 1;
    this._needsFit = true;
    this._raf = 0;

    // Pointer interaction state
    this._dragMode = ''; // 'pan' | 'move'
    this._pointerId = null;
    this._downX = 0;
    this._downY = 0;
    this._lastX = 0;
    this._lastY = 0;
    this._moved = false;
    this._dragItem = null;
    this._dragDxMm = 0;
    this._dragDyMm = 0;
    this._spaceDown = false;

    this._onWheel = this._handleWheel.bind(this);
    this._onPointerDown = this._handlePointerDown.bind(this);
    this._onPointerMove = this._handlePointerMove.bind(this);
    this._onPointerUp = this._handlePointerUp.bind(this);
    this._onPointerLeave = this._handlePointerLeave.bind(this);
    this._onKeyDown = this._handleKeyDown.bind(this);
    this._onKeyUp = this._handleKeyUp.bind(this);

    canvas.addEventListener('wheel', this._onWheel, {passive: false});
    canvas.addEventListener('pointerdown', this._onPointerDown);
    canvas.addEventListener('pointermove', this._onPointerMove);
    canvas.addEventListener('pointerup', this._onPointerUp);
    canvas.addEventListener('pointercancel', this._onPointerUp);
    canvas.addEventListener('pointerleave', this._onPointerLeave);
    window.addEventListener('keydown', this._onKeyDown);
    window.addEventListener('keyup', this._onKeyUp);

    this._ro = new ResizeObserver(() => this.resize());
    this._ro.observe(canvas.parentElement || canvas);
    this.resize({skipRender: true});
  }

  destroy() {
    cancelAnimationFrame(this._raf);
    this._ro?.disconnect();
    this.canvas.removeEventListener('wheel', this._onWheel);
    this.canvas.removeEventListener('pointerdown', this._onPointerDown);
    this.canvas.removeEventListener('pointermove', this._onPointerMove);
    this.canvas.removeEventListener('pointerup', this._onPointerUp);
    this.canvas.removeEventListener('pointercancel', this._onPointerUp);
    this.canvas.removeEventListener('pointerleave', this._onPointerLeave);
    window.removeEventListener('keydown', this._onKeyDown);
    window.removeEventListener('keyup', this._onKeyUp);
  }

  setOptions(opts) {
    Object.assign(this, opts);
    this.invalidate();
  }

  setMode(mode) {
    this.mode = mode === 'measure' ? 'measure' : 'select';
    this._measurePts = [];
    this._measureHover = null;
    this.canvas.style.cursor = this.mode === 'measure' ? 'crosshair' : 'default';
    this.onMeasureChange?.(null);
    this.invalidate();
  }

  clearMeasure() {
    this._measurePts = [];
    this._measureHover = null;
    this.onMeasureChange?.(null);
    this.invalidate();
  }

  setData(payload, sheet = 1, {fit = false} = {}) {
    const prevStock = this.payload?.stock;
    const nextStock = payload?.stock;
    const stockChanged = !prevStock || !nextStock
      || prevStock.width !== nextStock.width
      || prevStock.height !== nextStock.height;
    this.payload = payload || null;
    this.sheet = sheet;
    this._rebuildSheetItems();
    if (this.selected) {
      const still = this.items.find(it => sameKey(it, this.selected));
      if (!still) this.selected = null;
    }
    this.resize({skipRender: true});
    if (fit || stockChanged || this._needsFit) {
      this._needsFit = false;
      this.fitToView({immediate: true});
    }
    if (this._raf) {
      cancelAnimationFrame(this._raf);
      this._raf = 0;
    }
    this.render();
  }

  setSheet(sheet, {fit = false} = {}) {
    this.sheet = sheet;
    this._rebuildSheetItems();
    this.hovered = null;
    this._measurePts = [];
    this._measureHover = null;
    if (this.selected && this.selected.sheet !== sheet) {
      this.selected = null;
    }
    if (fit) this.fitToView({immediate: true});
    if (this._raf) {
      cancelAnimationFrame(this._raf);
      this._raf = 0;
    }
    this.render();
  }

  setSelected(sel) {
    this.selected = sel ? {uid: sel.uid, copy: sel.copy, sheet: sel.sheet} : null;
    this.invalidate();
  }

  setHighlightUid(uid) {
    this.highlightUid = uid || '';
    this.invalidate();
  }

  clearGhost() {
    this._dragMode = '';
    this._dragItem = null;
    this._dragDxMm = 0;
    this._dragDyMm = 0;
    this.invalidate();
  }

  getCamera() {
    return {scale: this.scale, ox: this.ox, oy: this.oy};
  }

  setCamera(cam) {
    if (!cam) return;
    this.scale = cam.scale;
    this.ox = cam.ox;
    this.oy = cam.oy;
    this._emitZoom();
    this.invalidate();
  }

  _rebuildSheetItems() {
    this.items = [];
    if (!this.payload?.placements) return;
    const H = this.payload.stock?.height || 0;
    const hasLockList = Array.isArray(this.payload.locks);
    const locks = new Set((this.payload.locks || []).map(([u, c]) => `${u}#${c}`));
    for (const raw of this.payload.placements) {
      if (raw.sheet !== this.sheet) continue;
      if (!Array.isArray(raw.outer) || raw.outer.length < 3) continue;
      const bbox = Array.isArray(raw.bbox) && raw.bbox.length === 4 ? raw.bbox : computeBbox(raw.outer);
      const areaApprox = Math.max(0.01, (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]));
      const path = new Path2D();
      path.moveTo(raw.outer[0][0], H - raw.outer[0][1]);
      for (let i = 1; i < raw.outer.length; i++) {
        path.lineTo(raw.outer[i][0], H - raw.outer[i][1]);
      }
      path.closePath();

      const holePaths = [];
      if (Array.isArray(raw.holes)) {
        for (const ring of raw.holes) {
          if (!ring || ring.length < 3) continue;
          const hp = new Path2D();
          hp.moveTo(ring[0][0], H - ring[0][1]);
          path.moveTo(ring[0][0], H - ring[0][1]);
          for (let i = 1; i < ring.length; i++) {
            hp.lineTo(ring[i][0], H - ring[i][1]);
            path.lineTo(ring[i][0], H - ring[i][1]);
          }
          hp.closePath();
          path.closePath();
          holePaths.push(hp);
        }
      }

      const partInfo = this.payload.parts?.[raw.uid] || {};
      this.items.push({
        ...raw,
        locked: hasLockList ? locks.has(`${raw.uid}#${raw.copy}`) : Boolean(raw.locked),
        name: partInfo.name || raw.uid,
        _part: partInfo,
        _bbox: bbox,
        _areaApprox: areaApprox,
        _path: path,
        _holePaths: holePaths,
      });
    }
    // Parent / larger parts first, hole-nested sub-parts on top
    this.items.sort((a, b) => (a.hole_nested ? 1 : 0) - (b.hole_nested ? 1 : 0) || b._areaApprox - a._areaApprox);
  }

  resize({skipRender = false} = {}) {
    const host = this.canvas.parentElement || this.canvas;
    const rect = host.getBoundingClientRect();
    const w = Math.max(100, Math.round(rect.width));
    const h = Math.max(100, Math.round(rect.height));
    const dpr = window.devicePixelRatio || 1;
    if (w === this.cssW && h === this.cssH && dpr === this.dpr && this.canvas.width > 0) return;
    this.cssW = w;
    this.cssH = h;
    this.dpr = dpr;
    this.canvas.width = Math.round(w * dpr);
    this.canvas.height = Math.round(h * dpr);
    if (this._needsFit && this.payload?.stock) {
      this._needsFit = false;
      this.fitToView({immediate: true});
    }
    if (!skipRender) {
      if (this._raf) {
        cancelAnimationFrame(this._raf);
        this._raf = 0;
      }
      this.render();
    }
  }

  fitToView({immediate = false} = {}) {
    const stock = this.payload?.stock;
    if (!stock || !stock.width || !stock.height) {
      if (!immediate) this.invalidate();
      return;
    }
    const padL = this.showRulers ? 54 : 22;
    const padT = this.showRulers ? 40 : 22;
    const padR = 26;
    const padB = 30;
    const availW = Math.max(40, this.cssW - padL - padR);
    const availH = Math.max(40, this.cssH - padT - padB);
    this.scale = clamp(Math.min(availW / stock.width, availH / stock.height), 0.04, 40);
    this.ox = padL + (availW - stock.width * this.scale) * 0.5;
    this.oy = padT + (availH - stock.height * this.scale) * 0.5;
    this._emitZoom();
    if (!immediate) {
      this._emitCamera();
      this.invalidate();
    }
  }

  resetOneToOne() {
    const stock = this.payload?.stock;
    if (!stock) return;
    this.scale = 1;
    this.ox = (this.cssW - stock.width * this.scale) * 0.5;
    this.oy = (this.cssH - stock.height * this.scale) * 0.5;
    this._emitZoom();
    this._emitCamera();
    this.invalidate();
  }

  zoomBy(factor, cx = this.cssW * 0.5, cy = this.cssH * 0.5) {
    const prev = this.scale;
    const next = clamp(prev * factor, 0.04, 40);
    if (next === prev) return;
    const wx = (cx - this.ox) / prev;
    const sy = (cy - this.oy) / prev;
    this.scale = next;
    this.ox = cx - wx * next;
    this.oy = cy - sy * next;
    this._emitZoom();
    this._emitCamera();
    this.invalidate();
  }

  _emitZoom() {
    this.onZoomChange?.(this.scale);
  }

  _emitCamera() {
    this.onCameraChange?.(this.getCamera());
  }

  screenToWorld(sx, sy) {
    const H = this.payload?.stock?.height || 0;
    const wx = (sx - this.ox) / this.scale;
    const wy = H - (sy - this.oy) / this.scale;
    return [wx, wy];
  }

  worldToScreen(wx, wy) {
    const H = this.payload?.stock?.height || 0;
    return [this.ox + wx * this.scale, this.oy + (H - wy) * this.scale];
  }

  _snapPoint(sx, sy) {
    const [wx, wy] = this.screenToWorld(sx, sy);
    const tolPx = 11;
    let bestDist = tolPx;
    let best = null;
    const testPt = (px, py) => {
      const [qx, qy] = this.worldToScreen(px, py);
      const d = Math.hypot(qx - sx, qy - sy);
      if (d < bestDist) {
        bestDist = d;
        best = [px, py];
      }
    };

    const stock = this.payload?.stock;
    if (stock) {
      testPt(0, 0);
      testPt(stock.width, 0);
      testPt(stock.width, stock.height);
      testPt(0, stock.height);
      if (stock.margin > 0) {
        const m = stock.margin;
        testPt(m, m);
        testPt(stock.width - m, m);
        testPt(stock.width - m, stock.height - m);
        testPt(m, stock.height - m);
      }
    }
    for (const item of this.items) {
      for (const pt of item.outer) testPt(pt[0], pt[1]);
      if (item.holes) {
        for (const ring of item.holes) {
          for (const pt of ring) testPt(pt[0], pt[1]);
        }
      }
    }
    if (best) return {wx: best[0], wy: best[1], snapped: true};
    return {wx: Math.round(wx * 100) / 100, wy: Math.round(wy * 100) / 100, snapped: false};
  }

  hitTest(sx, sy) {
    const [wx, wy] = this.screenToWorld(sx, sy);
    for (let i = this.items.length - 1; i >= 0; i--) {
      if (pointInPlacement(wx, wy, this.items[i])) return this.items[i];
    }
    return null;
  }

  invalidate() {
    if (this._raf) return;
    this._raf = requestAnimationFrame(() => {
      this._raf = 0;
      this.render();
    });
  }

  _handleKeyDown(e) {
    if (e.code === 'Space' && !(typeof e.target?.closest === 'function' && e.target.closest('input,textarea,select,[contenteditable]'))) {
      this._spaceDown = true;
    }
  }

  _handleKeyUp(e) {
    if (e.code === 'Space') this._spaceDown = false;
  }

  _handleWheel(e) {
    e.preventDefault();
    const rect = this.canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const factor = e.deltaY < 0 ? 1.16 : 1 / 1.16;
    this.zoomBy(factor, sx, sy);
  }

  _handlePointerDown(e) {
    if (e.button !== 0 && e.button !== 1) return;
    const rect = this.canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    this._pointerId = e.pointerId;
    this._downX = this._lastX = sx;
    this._downY = this._lastY = sy;
    this._moved = false;
    try { this.canvas.setPointerCapture(e.pointerId); } catch { /* ignore */ }

    if (e.button === 1 || this._spaceDown) {
      this._dragMode = 'pan';
      this._dragItem = null;
      this.canvas.style.cursor = 'grabbing';
      return;
    }

    if (this.mode === 'measure' && e.button === 0) {
      const snapped = this._snapPoint(sx, sy);
      if (this._measurePts.length >= 2) this._measurePts = [];
      this._measurePts.push([snapped.wx, snapped.wy]);
      this._measureHover = snapped;
      if (this._measurePts.length === 2) {
        const [a, b] = this._measurePts;
        const dx = b[0] - a[0];
        const dy = b[1] - a[1];
        this.onMeasureChange?.({a, b, dx, dy, dist: Math.hypot(dx, dy)});
      } else {
        this.onMeasureChange?.(null);
      }
      this.invalidate();
      return;
    }

    const hit = this.hitTest(sx, sy);
    if (this.readOnly || !hit || this.payload?.stale) {
      this._dragMode = 'pan';
      this._dragItem = null;
      this.canvas.style.cursor = 'grabbing';
    } else {
      this._dragMode = 'move';
      this._dragItem = hit;
      this._dragDxMm = 0;
      this._dragDyMm = 0;
      this.selected = {uid: hit.uid, copy: hit.copy, sheet: hit.sheet};
      this.onSelect?.(hit);
      this.invalidate();
    }
  }

  _handlePointerMove(e) {
    const rect = this.canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;

    // Emit live world coordinates
    if (this.payload?.stock && this.onCursorMove) {
      const [wx, wy] = this.screenToWorld(sx, sy);
      const st = this.payload.stock;
      if (wx >= 0 && wx <= st.width && wy >= 0 && wy <= st.height) {
        this.onCursorMove([wx, wy]);
      } else {
        this.onCursorMove(null);
      }
    }

    if (this._pointerId === e.pointerId && this._dragMode) {
      const dxPx = sx - this._lastX;
      const dyPx = sy - this._lastY;
      this._lastX = sx;
      this._lastY = sy;
      if (Math.hypot(sx - this._downX, sy - this._downY) > 4) this._moved = true;

      if (this._dragMode === 'pan') {
        this.ox += dxPx;
        this.oy += dyPx;
        this._emitCamera();
        this.invalidate();
      } else if (this._dragMode === 'move' && this._dragItem && this._moved) {
        const rawDx = (sx - this._downX) / this.scale;
        const rawDy = -(sy - this._downY) / this.scale;
        const step = e.shiftKey ? 0.1 : 0.5;
        this._dragDxMm = Math.round(rawDx / step) * step;
        this._dragDyMm = Math.round(rawDy / step) * step;
        this.canvas.style.cursor = 'move';
        this.invalidate();
      }
      return;
    }

    if (this.mode === 'measure') {
      this._measureHover = this._snapPoint(sx, sy);
      this.canvas.style.cursor = 'crosshair';
      this.invalidate();
      return;
    }

    const hit = this.hitTest(sx, sy);
    if (!sameKey(hit, this.hovered)) {
      this.hovered = hit;
      this.invalidate();
    }
    this.canvas.style.cursor = hit
      ? (this.readOnly || this.payload?.stale ? 'pointer' : 'grab')
      : (this._spaceDown ? 'grab' : 'default');
    this.onHover?.(hit, {x: sx, y: sy});
  }

  _handlePointerUp(e) {
    if (this._pointerId !== e.pointerId) return;
    try { this.canvas.releasePointerCapture(e.pointerId); } catch { /* ignore */ }
    const rect = this.canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;

    const mode = this._dragMode;
    const item = this._dragItem;
    const moved = this._moved;
    const dx = this._dragDxMm;
    const dy = this._dragDyMm;

    this._pointerId = null;
    this._dragMode = '';
    this._dragItem = null;
    this.canvas.style.cursor = this.mode === 'measure' ? 'crosshair' : 'default';

    if (mode === 'pan' && !moved && this.mode === 'select') {
      const hit = this.hitTest(sx, sy);
      this.selected = hit ? {uid: hit.uid, copy: hit.copy, sheet: hit.sheet} : null;
      this.onSelect?.(hit);
      this.invalidate();
      return;
    }

    if (mode === 'move' && item && moved && (Math.abs(dx) >= 0.05 || Math.abs(dy) >= 0.05)) {
      if (this.onTransform) {
        Promise.resolve(this.onTransform({
          uid: item.uid,
          copy: Math.round(item.copy),
          sheet: Math.round(item.sheet),
          dx: Number(dx.toFixed(2)),
          dy: Number(dy.toFixed(2)),
          angle: Math.round(item.angle),
          lock_after: true,
        })).finally(() => {
          this._dragDxMm = 0;
          this._dragDyMm = 0;
          this.invalidate();
        });
      } else {
        this._dragDxMm = 0;
        this._dragDyMm = 0;
        this.invalidate();
      }
    } else {
      this._dragDxMm = 0;
      this._dragDyMm = 0;
      this.invalidate();
    }
  }

  _handlePointerLeave() {
    this.onCursorMove?.(null);
    if (this._dragMode) return;
    if (this.hovered) {
      this.hovered = null;
      this.invalidate();
    }
    if (this._measureHover && this._measurePts.length !== 1) {
      this._measureHover = null;
      this.invalidate();
    }
    this.onHover?.(null, null);
  }

  render() {
    const ctx = this.ctx;
    if (!ctx) return;
    const w = this.cssW;
    const h = this.cssH;
    const dpr = this.dpr;
    const isLight = document.documentElement.dataset.theme !== 'dark';

    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    // Architectural drafting backdrop
    ctx.fillStyle = isLight ? '#e6edf3' : '#131619';
    ctx.fillRect(0, 0, w, h);

    // Fine engineering graph-paper backdrop dots
    if (this.showGrid) {
      ctx.fillStyle = isLight ? 'rgba(19, 42, 56, 0.11)' : 'rgba(173, 184, 196, 0.09)';
      const spacing = 22;
      const offX = ((this.ox % spacing) + spacing) % spacing;
      const offY = ((this.oy % spacing) + spacing) % spacing;
      for (let gx = offX; gx < w; gx += spacing) {
        for (let gy = offY; gy < h; gy += spacing) {
          ctx.fillRect(gx, gy, 1.2, 1.2);
        }
      }
    }

    const stock = this.payload?.stock;
    if (!stock || !stock.width || !stock.height) {
      ctx.restore();
      return;
    }

    const W = stock.width;
    const H = stock.height;
    const M = stock.margin || 0;
    const s = this.scale;
    const ox = this.ox;
    const oy = this.oy;

    // Sheet Plate elevation shadow
    ctx.save();
    ctx.shadowColor = isLight ? 'rgba(19, 42, 56, 0.14)' : 'rgba(0, 0, 0, 0.5)';
    ctx.shadowBlur = 16;
    ctx.shadowOffsetY = 3;
    ctx.fillStyle = isLight ? '#ffffff' : '#2a3038';
    ctx.fillRect(ox, oy, W * s, H * s);
    ctx.restore();

    // Sheet crisp hairline border
    ctx.strokeStyle = isLight ? '#8fa3b5' : '#4a5562';
    ctx.lineWidth = 1.2;
    ctx.strokeRect(ox, oy, W * s, H * s);

    // Scale-adaptive drafting grid inside sheet
    if (this.showGrid) {
      const gridStep = niceStep(64 / s);
      ctx.save();
      ctx.beginPath();
      ctx.rect(ox, oy, W * s, H * s);
      ctx.clip();
      ctx.strokeStyle = isLight ? 'rgba(19, 42, 56, 0.065)' : 'rgba(200, 214, 229, 0.06)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let x = gridStep; x < W; x += gridStep) {
        const px = Math.round(ox + x * s) + 0.5;
        ctx.moveTo(px, oy);
        ctx.lineTo(px, oy + H * s);
      }
      for (let y = gridStep; y < H; y += gridStep) {
        const py = Math.round(oy + (H - y) * s) + 0.5;
        ctx.moveTo(ox, py);
        ctx.lineTo(ox + W * s, py);
      }
      ctx.stroke();
      ctx.restore();
    }

    // Margin inner dashed frame
    if (this.showMargin && M > 0 && W > 2 * M && H > 2 * M) {
      ctx.save();
      ctx.setLineDash([5, 4]);
      ctx.strokeStyle = isLight ? 'rgba(15, 118, 110, 0.42)' : 'rgba(45, 212, 191, 0.42)';
      ctx.lineWidth = 1;
      ctx.strokeRect(ox + M * s, oy + M * s, (W - 2 * M) * s, (H - 2 * M) * s);
      ctx.restore();
    }

    // Bounding envelope + right-side reusable remnant hatch zone
    const sheetMeta = (this.payload.per_sheet || []).find(ps => ps.sheet === this.sheet);
    if (this.showRemnant && this.items.length > 0) {
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (const it of this.items) {
        if (it._bbox[0] < minX) minX = it._bbox[0];
        if (it._bbox[1] < minY) minY = it._bbox[1];
        if (it._bbox[2] > maxX) maxX = it._bbox[2];
        if (it._bbox[3] > maxY) maxY = it._bbox[3];
      }
      ctx.save();
      ctx.setLineDash([4, 3]);
      ctx.strokeStyle = isLight ? 'rgba(194, 99, 34, 0.52)' : 'rgba(229, 138, 73, 0.5)';
      ctx.lineWidth = 1;
      ctx.strokeRect(ox + minX * s, oy + (H - maxY) * s, (maxX - minX) * s, (maxY - minY) * s);
      ctx.restore();

      const rightEdge = W - M;
      const rightFree = sheetMeta?.right_free_mm ?? Math.max(0, rightEdge - maxX);
      if (rightFree > 2 && rightEdge > maxX) {
        const rx = ox + maxX * s;
        const ry = oy + M * s;
        const rw = (rightEdge - maxX) * s;
        const rh = (H - 2 * M) * s;
        ctx.save();
        ctx.beginPath();
        ctx.rect(rx, ry, rw, rh);
        ctx.clip();
        ctx.fillStyle = isLight ? 'rgba(15, 118, 110, 0.065)' : 'rgba(20, 184, 166, 0.08)';
        ctx.fillRect(rx, ry, rw, rh);
        // Subtle 45° architectural drafting hatch
        ctx.strokeStyle = isLight ? 'rgba(15, 118, 110, 0.14)' : 'rgba(45, 212, 191, 0.14)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        for (let d = -rh; d < rw + rh; d += 12) {
          ctx.moveTo(rx + d, ry + rh);
          ctx.lineTo(rx + d + rh, ry);
        }
        ctx.stroke();
        ctx.restore();

        ctx.save();
        ctx.strokeStyle = isLight ? 'rgba(15, 118, 110, 0.38)' : 'rgba(45, 212, 191, 0.36)';
        ctx.lineWidth = 1;
        ctx.strokeRect(rx, ry, rw, rh);
        if (rw >= 46 && rh >= 24) {
          const txt = `余料区 ${Math.round(rightFree)} mm`;
          ctx.font = '600 11px "Cascadia Mono", Consolas, monospace';
          const tw = ctx.measureText(txt).width + 12;
          if (rw >= tw + 6) {
            ctx.fillStyle = isLight ? 'rgba(255,255,255,0.88)' : 'rgba(26,29,33,0.86)';
            ctx.beginPath();
            ctx.roundRect(rx + (rw - tw) * 0.5, ry + rh * 0.5 - 10, tw, 20, 4);
            ctx.fill();
            ctx.fillStyle = isLight ? '#0f766e' : '#5eead4';
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            ctx.fillText(txt, rx + rw * 0.5, ry + rh * 0.5);
          }
        }
        ctx.restore();
      }
    }

    // Empty sheet drafting guidance
    if (this.items.length === 0 && W * s > 150 && H * s > 80) {
      ctx.save();
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      const hasParts = Object.keys(this.payload.parts || {}).length > 0;
      ctx.font = '600 13.5px "Segoe UI", "Microsoft YaHei UI", sans-serif';
      ctx.fillStyle = isLight ? '#526b7f' : '#8d9baa';
      ctx.fillText(hasParts ? '本板暂无排入零件' : '导入 CAD 图纸 / 照片或添加参数化零件', ox + W * s * 0.5, oy + H * s * 0.5 - 10);
      ctx.font = '12px "Segoe UI", "Microsoft YaHei UI", sans-serif';
      ctx.fillStyle = isLight ? '#7c93a5' : '#6c7987';
      ctx.fillText(hasParts ? '可切换板号，或在右侧点击「开始优化排样」' : '支持拖放 SVG / DXF / PNG / JPG / .nest 文件', ox + W * s * 0.5, oy + H * s * 0.5 + 12);
      ctx.restore();
    }

    // Draw Parts in World Sheet Space (Y flipped to H - y)
    ctx.save();
    ctx.translate(ox, oy);
    ctx.scale(s, s);
    const invScale = 1 / s;
    const baseLineW = clamp(1.1 * invScale, 0.35 * invScale, 2.0 * invScale);

    for (const item of this.items) {
      const isSelected = sameKey(item, this.selected);
      const isHovered = sameKey(item, this.hovered);
      const isUidHi = this.highlightUid && item.uid === this.highlightUid;
      const isHoleNested = item.hole_nested && this.showHoleHighlight;
      const isLocked = item.locked && this.showLockHighlight;
      const pal = partColor(item.uid, isLight);

      if (item._part?.asset_url) {
        drawClippedPhoto(ctx, item, item._part, H, () => this.invalidate(), isLight);
      } else {
        ctx.fillStyle = isHoleNested
          ? (isLight ? '#fdf0cf' : '#5e491c')
          : pal.fill;
        ctx.globalAlpha = isSelected ? 0.98 : isHovered ? 0.94 : isUidHi ? 0.92 : 0.84;
        ctx.fill(item._path, 'evenodd');
        ctx.globalAlpha = 1;
      }

      // Selected soft emerald halo
      if (isSelected) {
        ctx.save();
        ctx.strokeStyle = isLight ? 'rgba(15, 118, 110, 0.28)' : 'rgba(45, 212, 191, 0.34)';
        ctx.lineWidth = 5.2 * invScale;
        ctx.lineJoin = 'round';
        ctx.stroke(item._path);
        ctx.restore();
      }

      // Contour stroke priority: Selected > Hover > Hole-nested Gold > Locked Steel > Highlight > Default
      ctx.lineJoin = 'round';
      if (isSelected) {
        ctx.strokeStyle = isLight ? '#0f766e' : '#2dd4bf';
        ctx.lineWidth = 2.2 * invScale;
      } else if (isHovered) {
        ctx.strokeStyle = isLight ? '#132a38' : '#ffffff';
        ctx.lineWidth = 1.75 * invScale;
      } else if (isHoleNested) {
        ctx.strokeStyle = isLight ? '#d99a1e' : '#eab338';
        ctx.lineWidth = 1.85 * invScale;
      } else if (isLocked) {
        ctx.strokeStyle = isLight ? '#1d4ed8' : '#38bdf8';
        ctx.lineWidth = 1.75 * invScale;
      } else if (isUidHi) {
        ctx.strokeStyle = isLight ? '#0f766e' : '#2dd4bf';
        ctx.lineWidth = 1.75 * invScale;
      } else {
        ctx.strokeStyle = item._part?.asset_url
          ? (isLight ? 'rgba(19, 42, 56, 0.35)' : 'rgba(230, 237, 243, 0.35)')
          : pal.stroke;
        ctx.lineWidth = baseLineW;
      }
      ctx.stroke(item._path);

      // Emphasize inner holes slightly for precision clarity
      if (item._holePaths.length) {
        ctx.strokeStyle = isLight ? 'rgba(19, 42, 56, 0.42)' : 'rgba(230, 237, 243, 0.42)';
        ctx.lineWidth = 0.85 * invScale;
        for (const hp of item._holePaths) ctx.stroke(hp);
      }
    }

    // Drag move ghost contour in world space
    if (this._dragMode === 'move' && this._dragItem && this._moved) {
      ctx.save();
      ctx.translate(this._dragDxMm, -this._dragDyMm);
      ctx.fillStyle = isLight ? 'rgba(15, 118, 110, 0.22)' : 'rgba(45, 212, 191, 0.26)';
      ctx.strokeStyle = isLight ? '#0f766e' : '#2dd4bf';
      ctx.lineWidth = 1.9 * invScale;
      ctx.setLineDash([6 * invScale, 4 * invScale]);
      ctx.fill(this._dragItem._path, 'evenodd');
      ctx.stroke(this._dragItem._path);
      ctx.restore();
    }

    ctx.restore(); // exit world transform

    // Screen-space dimension guides for selected part
    if (this.selected) {
      const selItem = this.items.find(it => sameKey(it, this.selected));
      if (selItem) {
        const [x0, y0, x1, y1] = selItem._bbox;
        const sx0 = ox + x0 * s;
        const sy1 = oy + (H - y0) * s; // bottom edge (y0)
        const sy0 = oy + (H - y1) * s; // top edge (y1)
        ctx.save();
        ctx.setLineDash([3, 3]);
        ctx.strokeStyle = isLight ? 'rgba(15, 118, 110, 0.5)' : 'rgba(45, 212, 191, 0.55)';
        ctx.lineWidth = 1;
        // Project X to top edge and Y to left edge
        ctx.beginPath();
        ctx.moveTo(sx0, sy0);
        ctx.lineTo(sx0, oy);
        ctx.moveTo(sx0, sy1);
        ctx.lineTo(ox, sy1);
        ctx.stroke();
        ctx.restore();
      }
    }

    // Screen-space crisp labels, gold hole-nested badges, and steel lock pins
    ctx.save();
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    for (const item of this.items) {
      const [x0, y0, x1, y1] = item._bbox;
      const sx0 = ox + x0 * s;
      const sy0 = oy + (H - y1) * s;
      const sw = (x1 - x0) * s;
      const sh = (y1 - y0) * s;
      if (sx0 + sw < 0 || sy0 + sh < 0 || sx0 > w || sy0 > h) continue;

      const cx = sx0 + sw * 0.5;
      const cy = sy0 + sh * 0.5;

      // Hole-nested gold badge
      if (item.hole_nested && this.showHoleHighlight && sw >= 14 && sh >= 14) {
        const bx = sx0 + sw - 8;
        const by = sy0 + 8;
        ctx.fillStyle = '#d99a1e';
        ctx.beginPath();
        ctx.roundRect(bx - 6, by - 6, 12, 12, 3);
        ctx.fill();
        ctx.fillStyle = '#ffffff';
        ctx.font = '700 8.5px "Segoe UI", "Microsoft YaHei UI", sans-serif';
        ctx.fillText('孔', bx, by + 0.5);
      }

      // Locked Blueprint Steel pin badge
      if (item.locked && this.showLockHighlight && sw >= 14 && sh >= 14) {
        const lx = sx0 + 8;
        const ly = sy0 + 8;
        ctx.fillStyle = isLight ? '#1d4ed8' : '#0284c7';
        ctx.beginPath();
        ctx.roundRect(lx - 6, ly - 6, 12, 12, 3);
        ctx.fill();
        ctx.strokeStyle = '#ffffff';
        ctx.lineWidth = 1.25;
        ctx.strokeRect(lx - 3, ly - 0.5, 6, 4.2);
        ctx.beginPath();
        ctx.arc(lx, ly - 1.5, 2, Math.PI, 0);
        ctx.stroke();
      }

      // Crisp part label (suppress on photo parts unless selected; measure real width so CJK never overflows)
      const isPhoto = Boolean(item._part?.asset_url);
      const isSel = sameKey(item, this.selected);
      const isHov = sameKey(item, this.hovered);
      if (this.showLabels && (!isPhoto || isSel) && (isSel || isHov || (!item.hole_nested && sw >= 64 && sh >= 24) || (item.hole_nested && sw >= 76 && sh >= 28))) {
        const tag = `${item.name} #${item.copy}`;
        const sub = item.angle ? `${item.angle}°` : '';
        ctx.font = '600 10.5px "Segoe UI", "Microsoft YaHei UI", sans-serif';
        const availW = sw - 10;
        let clipped = tag;
        if (ctx.measureText(clipped).width > availW) {
          let lo = 0, hi = tag.length;
          while (lo < hi) {
            const mid = (lo + hi + 1) >> 1;
            const cand = tag.slice(0, mid) + '…';
            if (ctx.measureText(cand).width <= availW) lo = mid;
            else hi = mid - 1;
          }
          clipped = lo >= 2 ? tag.slice(0, lo) + '…' : '';
        }
        if (clipped) {
          if (isPhoto) {
            const tw = ctx.measureText(clipped).width + 10;
            ctx.fillStyle = 'rgba(19, 42, 56, 0.78)';
            ctx.beginPath();
            ctx.roundRect(cx - tw * 0.5, cy - 9, tw, 18, 4);
            ctx.fill();
            ctx.fillStyle = '#ffffff';
            ctx.fillText(clipped, cx, cy);
          } else {
            ctx.fillStyle = isLight ? '#132533' : '#edf4fa';
            ctx.fillText(clipped, cx, sh >= 34 && sub ? cy - 5.5 : cy);
            if (sh >= 34 && sub) {
              ctx.font = '500 9.5px "Cascadia Mono", Consolas, monospace';
              ctx.fillStyle = isLight ? '#43596b' : '#b7c7d6';
              ctx.fillText(sub, cx, cy + 6.5);
            }
          }
        }
      }
    }

    // Drag offset readout pill
    if (this._dragMode === 'move' && this._dragItem && this._moved) {
      const text = `ΔX ${this._dragDxMm >= 0 ? '+' : ''}${this._dragDxMm.toFixed(1)}  ΔY ${this._dragDyMm >= 0 ? '+' : ''}${this._dragDyMm.toFixed(1)} mm`;
      ctx.font = '600 11px "Cascadia Mono", Consolas, monospace';
      const tw = ctx.measureText(text).width + 16;
      const bx = clamp(this._lastX + 14, 10, w - tw - 10);
      const by = clamp(this._lastY - 30, 10, h - 30);
      ctx.fillStyle = '#132a38';
      ctx.strokeStyle = '#14b8a6';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.roundRect(bx, by, tw, 22, 5);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = '#5eead4';
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillText(text, bx + 8, by + 11);
    }

    // Measure Caliper Overlay
    if (this.mode === 'measure') {
      this._drawMeasure(ctx, isLight);
    }

    ctx.restore();

    // Engineering Millimeter Rulers
    if (this.showRulers) {
      this._drawRulers(ctx, W, H, s, ox, oy, isLight);
    }

    ctx.restore();
  }

  _drawMeasure(ctx, isLight) {
    // Draw vertex snap reticle under hover cursor
    if (this._measureHover) {
      const [hx, hy] = this.worldToScreen(this._measureHover.wx, this._measureHover.wy);
      ctx.save();
      ctx.strokeStyle = this._measureHover.snapped ? '#c26322' : (isLight ? '#0f766e' : '#2dd4bf');
      ctx.lineWidth = this._measureHover.snapped ? 2 : 1.25;
      ctx.beginPath();
      ctx.arc(hx, hy, this._measureHover.snapped ? 6 : 4, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }

    if (this._measurePts.length === 0) return;
    const p1 = this._measurePts[0];
    const p2 = this._measurePts.length >= 2
      ? this._measurePts[1]
      : (this._measureHover ? [this._measureHover.wx, this._measureHover.wy] : null);
    if (!p2) return;

    const [ax, ay] = this.worldToScreen(p1[0], p1[1]);
    const [bx, by] = this.worldToScreen(p2[0], p2[1]);
    const dx = p2[0] - p1[0];
    const dy = p2[1] - p1[1];
    const dist = Math.hypot(dx, dy);

    ctx.save();
    // Orthogonal ΔX / ΔY guide legs
    if (Math.abs(bx - ax) > 6 && Math.abs(by - ay) > 6) {
      ctx.setLineDash([4, 3]);
      ctx.strokeStyle = 'rgba(194, 99, 34, 0.55)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(ax, ay);
      ctx.lineTo(bx, ay);
      ctx.lineTo(bx, by);
      ctx.stroke();
    }

    // Main caliper line
    ctx.setLineDash([]);
    ctx.strokeStyle = '#c26322';
    ctx.lineWidth = 1.8;
    ctx.beginPath();
    ctx.moveTo(ax, ay);
    ctx.lineTo(bx, by);
    ctx.stroke();

    // Endpoints
    for (const [px, py] of [[ax, ay], [bx, by]]) {
      ctx.fillStyle = '#ffffff';
      ctx.strokeStyle = '#c26322';
      ctx.lineWidth = 1.8;
      ctx.beginPath();
      ctx.arc(px, py, 3.8, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }

    // Caliper distance readout pill
    const label = `${dist.toFixed(2)} mm  (ΔX ${Math.abs(dx).toFixed(1)}, ΔY ${Math.abs(dy).toFixed(1)})`;
    ctx.font = '600 11px "Cascadia Mono", Consolas, monospace';
    const tw = ctx.measureText(label).width + 16;
    const mx = clamp((ax + bx) * 0.5 - tw * 0.5, 8, this.cssW - tw - 8);
    const my = clamp((ay + by) * 0.5 - 28, 8, this.cssH - 28);
    ctx.fillStyle = '#132a38';
    ctx.strokeStyle = '#d97736';
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.roundRect(mx, my, tw, 22, 5);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = '#fde68a';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(label, mx + tw * 0.5, my + 11);
    ctx.restore();
  }

  _drawRulers(ctx, W, H, s, ox, oy, isLight) {
    const tickMm = niceStep(74 / s);
    ctx.save();
    ctx.font = '500 10px "Cascadia Mono", Consolas, monospace';
    ctx.fillStyle = isLight ? '#51697d' : '#8596a8';
    ctx.strokeStyle = isLight ? '#9eb2c4' : '#3d4753';
    ctx.lineWidth = 1;

    // Top X-axis ruler
    const topY = oy - 6;
    ctx.beginPath();
    ctx.moveTo(ox, topY);
    ctx.lineTo(ox + W * s, topY);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'bottom';
    for (let x = 0; x <= W + 1e-6; x += tickMm) {
      const px = ox + x * s;
      if (px >= -20 && px <= this.cssW + 20) {
        ctx.moveTo(px, topY);
        ctx.lineTo(px, topY - 5);
        ctx.fillText(String(Math.round(x)), px, topY - 7);
      }
    }
    const endPx = ox + W * s;
    ctx.moveTo(endPx, topY);
    ctx.lineTo(endPx, topY - 6);
    if (W % tickMm > tickMm * 0.28) {
      ctx.fillText(String(Math.round(W)), endPx, topY - 7);
    }
    ctx.stroke();

    // Left Y-axis ruler (0 at engineering bottom-left)
    const leftX = ox - 6;
    ctx.beginPath();
    ctx.moveTo(leftX, oy);
    ctx.lineTo(leftX, oy + H * s);
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    for (let y = 0; y <= H + 1e-6; y += tickMm) {
      const py = oy + (H - y) * s;
      if (py >= -20 && py <= this.cssH + 20) {
        ctx.moveTo(leftX, py);
        ctx.lineTo(leftX - 5, py);
        ctx.fillText(String(Math.round(y)), leftX - 8, py);
      }
    }
    const topPy = oy;
    ctx.moveTo(leftX, topPy);
    ctx.lineTo(leftX - 6, topPy);
    if (H % tickMm > tickMm * 0.28) {
      ctx.fillText(String(Math.round(H)), leftX - 8, topPy);
    }
    ctx.stroke();

    // Subtle unit badge near origin
    ctx.fillStyle = isLight ? '#6c8294' : '#748394';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'top';
    ctx.fillText('mm', leftX - 4, oy + H * s + 4);
    ctx.restore();
  }
}
