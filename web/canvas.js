import {clamp, partColor} from './ui.js';
import {
  pointInPlacement,
  computeBbox,
  niceStep,
  sameKey,
  focusCamera,
  wheelFactor,
  evaluateDragHint,
  visibleGridBounds,
  visibleHatchRange,
} from './canvas/geometry.js';
import {drawClippedPhoto, unsubscribePhotoOwner} from './canvas/photo.js';
import {drawMeasureOverlay, drawRulersOverlay} from './canvas/overlays.js';

export {renderSheetMiniCanvas} from './canvas/mini.js';

/**
 * Precision 2D CAD Drafting Canvas for HexingNest.
 * Features:
 * - Synchronous first-frame rendering (never flashes blank on headless/fast loads)
 * - Y-up engineering mm coordinates, cached dot backdrop pattern, scale-adaptive grid, mm rulers
 * - Offscreen static snapshot during drag for 60–120 FPS smooth dragging even on 300+ part sheets
 * - Optimistic pending drop preview so released parts never flicker back to the old slot
 * - Drag auto-snap hint guides (Alt temporarily disables auto-snap); drag never auto-locks
 * - Real upright embedded bitmap/photo rendering clipped to polygon (contain/cover)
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
    this._otherBboxes = [];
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

    // Pointer interaction & fast drag snapshot state
    this._dragMode = ''; // 'pan' | 'move'
    this._pointerId = null;
    this._downX = 0;
    this._downY = 0;
    this._lastX = 0;
    this._lastY = 0;
    this._moved = false;
    this._dragItem = null;
    this._dragContext = null;
    this._dragDxMm = 0;
    this._dragDyMm = 0;
    this._dragHint = null;
    this._dragAltDown = false;
    this._dragBaseCanvas = null;
    this._dragBaseKey = '';
    this._pendingMove = null; // {token, item, dx, dy, hint, snap}
    this._pendingToken = 0;
    this._dotPatternCache = new Map();
    this._spaceDown = false;
    this._onPhotoReady = () => {
      this._invalidateDragBase();
      this.invalidate();
    };

    this._onWheel = this._handleWheel.bind(this);
    this._onPointerDown = this._handlePointerDown.bind(this);
    this._onPointerMove = this._handlePointerMove.bind(this);
    this._onPointerUp = this._handlePointerUp.bind(this);
    this._onPointerCancel = this._handlePointerCancel.bind(this);
    this._onPointerLeave = this._handlePointerLeave.bind(this);
    this._onKeyDown = this._handleKeyDown.bind(this);
    this._onKeyUp = this._handleKeyUp.bind(this);
    this._onBlur = () => {
      this._spaceDown = false;
      if (this._pointerId != null) this.cancelDrag();
    };

    canvas.addEventListener('wheel', this._onWheel, {passive: false});
    canvas.addEventListener('pointerdown', this._onPointerDown);
    canvas.addEventListener('pointermove', this._onPointerMove);
    canvas.addEventListener('pointerup', this._onPointerUp);
    canvas.addEventListener('pointercancel', this._onPointerCancel);
    canvas.addEventListener('pointerleave', this._onPointerLeave);
    window.addEventListener('keydown', this._onKeyDown);
    window.addEventListener('keyup', this._onKeyUp);
    window.addEventListener('blur', this._onBlur);

    this._ro = new ResizeObserver(() => this.resize());
    this._ro.observe(canvas.parentElement || canvas);
    this.resize({skipRender: true});
  }

  destroy() {
    cancelAnimationFrame(this._raf);
    unsubscribePhotoOwner(this);
    this._invalidateDragBase();
    this._dotPatternCache.clear();
    this._ro?.disconnect();
    this.canvas.removeEventListener('wheel', this._onWheel);
    this.canvas.removeEventListener('pointerdown', this._onPointerDown);
    this.canvas.removeEventListener('pointermove', this._onPointerMove);
    this.canvas.removeEventListener('pointerup', this._onPointerUp);
    this.canvas.removeEventListener('pointercancel', this._onPointerCancel);
    this.canvas.removeEventListener('pointerleave', this._onPointerLeave);
    window.removeEventListener('keydown', this._onKeyDown);
    window.removeEventListener('keyup', this._onKeyUp);
    window.removeEventListener('blur', this._onBlur);
  }

  _invalidateDragBase() {
    this._dragBaseKey = '';
  }

  _getDotPattern(ctx, isLight) {
    const key = isLight ? 'light' : 'dark';
    if (this._dotPatternCache.has(key)) return this._dotPatternCache.get(key);
    const tile = document.createElement('canvas');
    tile.width = 22;
    tile.height = 22;
    const tctx = tile.getContext('2d');
    if (tctx) {
      tctx.fillStyle = isLight ? 'rgba(19, 42, 56, 0.11)' : 'rgba(173, 184, 196, 0.09)';
      tctx.fillRect(0, 0, 1.2, 1.2);
    }
    const pat = ctx.createPattern(tile, 'repeat');
    this._dotPatternCache.set(key, pat);
    return pat;
  }

  setOptions(opts) {
    Object.assign(this, opts);
    this._invalidateDragBase();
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

  setData(payload, sheet = 1, {fit = false, clearPending = true, settledToken = null, source = 'external'} = {}) {
    const prevStock = this.payload?.stock;
    const nextStock = payload?.stock;
    const stockChanged = !prevStock || !nextStock
      || prevStock.width !== nextStock.width
      || prevStock.height !== nextStock.height;
    this.payload = payload || null;
    this.sheet = sheet;
    if (settledToken != null) {
      if (this._pendingMove && this._pendingMove.token <= settledToken) {
        this._pendingMove = null;
      }
    } else if (clearPending) {
      this._pendingMove = null;
    }
    this._invalidateDragBase();
    this._rebuildSheetItems();
    if (this._dragMode === 'move' && this._dragContext) {
      const ctx = this._dragContext;
      const cur = this.items.find(it => it.uid === ctx.uid && it.copy === ctx.copy && it.sheet === ctx.sheet);
      const samePlan = (this.payload?.plan_id || '') === ctx.planId;
      const validDrag = (this.payload?.project_id || '') === ctx.projectId
        && this.sheet === ctx.sheet
        && !this.payload?.stale
        && (samePlan || source === 'local_edit')
        && cur && !cur.locked
        && this._dragItem
        && cur.x === this._dragItem.x
        && cur.y === this._dragItem.y
        && cur.angle === this._dragItem.angle;
      if (validDrag) {
        this._dragItem = cur;
        if (source === 'local_edit') {
          this._dragContext = {...ctx, planId: this.payload?.plan_id || ''};
        }
        this._otherBboxes = this.items.filter(it => !sameKey(it, cur)).map(it => it._bbox);
      } else {
        this.cancelDrag();
      }
    }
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
    if (this._dragMode === 'move' && sheet !== this._dragContext?.sheet) {
      this.cancelDrag();
    }
    this.sheet = sheet;
    this._pendingMove = null;
    this._invalidateDragBase();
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
    this._invalidateDragBase();
    this.invalidate();
  }

  setHighlightUid(uid) {
    this.highlightUid = uid || '';
    this._invalidateDragBase();
    this.invalidate();
  }

  cancelDrag() {
    if (this._pointerId == null) return false;
    try { this.canvas.releasePointerCapture(this._pointerId); } catch { /* ignore */ }
    this._pointerId = null;
    this._dragMode = '';
    this._dragItem = null;
    this._dragContext = null;
    this._moved = false;
    this._dragDxMm = 0;
    this._dragDyMm = 0;
    this._dragHint = null;
    this._dragAltDown = false;
    this._axisDrag = false;
    this.canvas.style.cursor = this.mode === 'measure' ? 'crosshair' : 'default';
    this._invalidateDragBase();
    this.invalidate();
    return true;
  }

  clearPendingMove(token = null) {
    if (token == null || this._pendingMove?.token === token) {
      this._pendingMove = null;
      this._invalidateDragBase();
      this.invalidate();
    }
  }

  clearGhost(token = null) {
    this.clearPendingMove(token);
  }

  getCamera() {
    return {scale: this.scale, ox: this.ox, oy: this.oy};
  }

  setCamera(cam) {
    if (!cam) return;
    this.scale = cam.scale;
    this.ox = cam.ox;
    this.oy = cam.oy;
    this._invalidateDragBase();
    this._emitZoom();
    this.invalidate();
  }

  _rebuildSheetItems() {
    this.items = [];
    this._otherBboxes = [];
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
    this._invalidateDragBase();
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
    this.scale = Math.min(availW / stock.width, availH / stock.height, 40);
    this.ox = padL + (availW - stock.width * this.scale) * 0.5;
    this.oy = padT + (availH - stock.height * this.scale) * 0.5;
    this._invalidateDragBase();
    this._emitZoom();
    if (!immediate) {
      this._emitCamera();
      this.invalidate();
    }
  }

  focusSelected(inspector) {
    const item = this.items.find(it => sameKey(it, this.selected));
    if (!item || this._dragMode) return;
    const view = focusCamera(item._bbox, this.payload.stock, this.cssW, this.cssH, inspector);
    if (!view) return;
    this.setCamera(view);
    this._emitCamera();
  }

  resetOneToOne() {
    const stock = this.payload?.stock;
    if (!stock) return;
    this.scale = 1;
    this.ox = (this.cssW - stock.width * this.scale) * 0.5;
    this.oy = (this.cssH - stock.height * this.scale) * 0.5;
    this._invalidateDragBase();
    this._emitZoom();
    this._emitCamera();
    this.invalidate();
  }

  zoomBy(factor, cx = this.cssW * 0.5, cy = this.cssH * 0.5) {
    const prev = this.scale;
    const stock = this.payload?.stock;
    const min = stock ? Math.min(0.04, Math.max(20, this.cssW - 80) / stock.width,
      Math.max(20, this.cssH - 70) / stock.height) : 0.04;
    const next = clamp(prev * factor, min, 40);
    if (next === prev) return;
    const wx = (cx - this.ox) / prev;
    const sy = (cy - this.oy) / prev;
    this.scale = next;
    this.ox = cx - wx * next;
    this.oy = cy - sy * next;
    this._invalidateDragBase();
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
    if (e.key === 'Alt') {
      this._dragAltDown = true;
      if (this._dragMode === 'move' && this._moved) this.invalidate();
    }
  }

  _handleKeyUp(e) {
    if (e.code === 'Space') this._spaceDown = false;
    if (e.key === 'Alt') {
      this._dragAltDown = false;
      if (this._dragMode === 'move' && this._moved) this.invalidate();
    }
  }

  _handleWheel(e) {
    e.preventDefault();
    if (this._dragMode) return;
    const rect = this.canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const factor = wheelFactor(e.deltaY, e.deltaMode);
    this.zoomBy(factor, sx, sy);
  }

  _handlePointerDown(e) {
    if (this._pointerId != null || (e.button !== 0 && e.button !== 1)) return;
    const rect = this.canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    this._pointerId = e.pointerId;
    this._downX = this._lastX = sx;
    this._downY = this._lastY = sy;
    this._moved = false;
    this._axisDrag = false;
    this._dragAltDown = Boolean(e.altKey);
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
    if (this.readOnly || !hit || this.payload?.stale || hit.locked) {
      if (hit && hit.locked && !this.readOnly) {
        this.selected = {uid: hit.uid, copy: hit.copy, sheet: hit.sheet};
        this.onSelect?.(hit);
      }
      this._dragMode = 'pan';
      this._dragItem = null;
      this.canvas.style.cursor = 'grabbing';
      if (hit && hit.locked) this.invalidate();
    } else {
      this._dragMode = 'move';
      this._dragItem = hit;
      this._dragContext = {
        projectId: this.payload?.project_id || '',
        planId: this.payload?.plan_id || '',
        sheet: this.sheet,
        uid: hit.uid,
        copy: hit.copy,
      };
      this._dragDxMm = 0;
      this._dragDyMm = 0;
      this._dragHint = {status: 'clear', guides: []};
      this._otherBboxes = this.items.filter(it => !sameKey(it, hit)).map(it => it._bbox);
      this._invalidateDragBase();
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
        this._invalidateDragBase();
        this._emitCamera();
        this.invalidate();
      } else if (this._dragMode === 'move' && this._dragItem && this._moved) {
        const rawDx = (sx - this._downX) / this.scale;
        const rawDy = -(sy - this._downY) / this.scale;
        const step = e.shiftKey ? 0.1 : 0.5;
        this._dragDxMm = Math.round(rawDx / step) * step;
        this._dragDyMm = Math.round(rawDy / step) * step;
        this._axisDrag = Boolean(e.ctrlKey);
        if (this._axisDrag) {
          if (Math.abs(rawDx) >= Math.abs(rawDy)) this._dragDyMm = 0;
          else this._dragDxMm = 0;
        }
        this._dragAltDown = Boolean(e.altKey);
        this._dragHint = evaluateDragHint(
          this._dragItem._bbox,
          this._dragDxMm,
          this._dragDyMm,
          this._otherBboxes,
          this.payload?.stock,
        );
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
      ? (this.readOnly || this.payload?.stale || hit.locked ? 'pointer' : 'grab')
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
    const dragCtx = this._dragContext;
    const moved = this._moved;
    const dx = this._dragDxMm;
    const dy = this._dragDyMm;
    const hint = this._dragHint;
    // A free snap could move a constrained drop off its chosen axis.
    const snap = !e.altKey && !this._axisDrag;

    this._pointerId = null;
    this._dragMode = '';
    this._dragItem = null;
    this._dragContext = null;
    this._moved = false;
    this._dragDxMm = 0;
    this._dragDyMm = 0;
    this._dragHint = null;
    this._dragAltDown = Boolean(e.altKey);
    this.canvas.style.cursor = this.mode === 'measure' ? 'crosshair' : 'default';

    if (mode === 'pan' && !moved && this.mode === 'select') {
      const hit = this.hitTest(sx, sy);
      this.selected = hit ? {uid: hit.uid, copy: hit.copy, sheet: hit.sheet} : null;
      this.onSelect?.(hit);
      this.invalidate();
      return;
    }

    if (mode === 'move' && item && moved && (Math.abs(dx) >= 0.05 || Math.abs(dy) >= 0.05)) {
      const cur = this.items.find(it => sameKey(it, item));
      const sameTarget = dragCtx
        && (this.payload?.project_id || '') === dragCtx.projectId
        && (this.payload?.plan_id || '') === dragCtx.planId
        && this.sheet === dragCtx.sheet
        && !this.payload?.stale
        && cur && !cur.locked;
      if (this.onTransform && sameTarget) {
        const cleanDx = Number(dx.toFixed(2));
        const cleanDy = Number(dy.toFixed(2));
        const token = ++this._pendingToken;
        // Keep the released part visually at the drop slot until the backend confirms or rejects.
        this._pendingMove = {token, item, dx: cleanDx, dy: cleanDy, hint, snap};
        this.invalidate();
        this.onTransform({
          uid: item.uid,
          copy: Math.round(item.copy),
          sheet: Math.round(item.sheet),
          dx: cleanDx,
          dy: cleanDy,
          angle: Math.round(item.angle),
          snap,
        }, {context: dragCtx, token});
      } else {
        this._invalidateDragBase();
        this.invalidate();
      }
    } else {
      this._invalidateDragBase();
      this.invalidate();
    }
  }

  _handlePointerCancel(e) {
    if (this._pointerId !== e.pointerId) return;
    this.cancelDrag();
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

  _ensureDragBaseCanvas(activeItem, isLight) {
    const w = this.cssW;
    const h = this.cssH;
    const dpr = this.dpr;
    const snapKey = `${w}x${h}@${dpr}|${this.scale}|${this.ox}|${this.oy}|${isLight}|${activeItem.uid}#${activeItem.copy}#${activeItem.sheet}`;
    if (this._dragBaseCanvas && this._dragBaseKey === snapKey) {
      return this._dragBaseCanvas;
    }
    if (!this._dragBaseCanvas) {
      this._dragBaseCanvas = document.createElement('canvas');
    }
    const targetW = Math.round(w * dpr);
    const targetH = Math.round(h * dpr);
    if (this._dragBaseCanvas.width !== targetW) this._dragBaseCanvas.width = targetW;
    if (this._dragBaseCanvas.height !== targetH) this._dragBaseCanvas.height = targetH;
    const bctx = this._dragBaseCanvas.getContext('2d');
    if (bctx) {
      this._renderScene(bctx, {excludeItem: activeItem, isLight});
      this._dragBaseKey = snapKey;
    }
    return this._dragBaseCanvas;
  }

  _renderScene(ctx, {excludeItem = null, isLight}) {
    const w = this.cssW;
    const h = this.cssH;
    const dpr = this.dpr;

    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    // Architectural drafting backdrop
    ctx.fillStyle = isLight ? '#e6edf3' : '#131619';
    ctx.fillRect(0, 0, w, h);

    // Cached engineering graph-paper backdrop dot pattern (single GPU fill)
    if (this.showGrid) {
      const pattern = this._getDotPattern(ctx, isLight);
      if (pattern) {
        const spacing = 22;
        const offX = ((this.ox % spacing) + spacing) % spacing;
        const offY = ((this.oy % spacing) + spacing) % spacing;
        ctx.save();
        ctx.translate(offX, offY);
        ctx.fillStyle = pattern;
        ctx.fillRect(-offX, -offY, w + spacing, h + spacing);
        ctx.restore();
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

    // Scale-adaptive drafting grid inside sheet (clipped to visible viewport)
    if (this.showGrid) {
      const gridStep = niceStep(64 / s);
      const visX0 = -ox / s;
      const visX1 = (this.cssW - ox) / s;
      const visY0 = H - (this.cssH - oy) / s;
      const visY1 = H + oy / s;
      const xRange = visibleGridBounds(W, gridStep, visX0, visX1);
      const yRange = visibleGridBounds(H, gridStep, visY0, visY1);
      ctx.save();
      ctx.beginPath();
      ctx.rect(ox, oy, W * s, H * s);
      ctx.clip();
      ctx.strokeStyle = isLight ? 'rgba(19, 42, 56, 0.065)' : 'rgba(200, 214, 229, 0.06)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let x = xRange.start; x < xRange.end; x += gridStep) {
        const px = Math.round(ox + x * s) + 0.5;
        ctx.moveTo(px, oy);
        ctx.lineTo(px, oy + H * s);
      }
      for (let y = yRange.start; y < yRange.end; y += gridStep) {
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
        // Subtle 45° architectural drafting hatch (clipped to visible viewport)
        const hatch = visibleHatchRange(rx, ry, rw, rh, this.cssW, this.cssH, 12);
        if (hatch) {
          ctx.strokeStyle = isLight ? 'rgba(15, 118, 110, 0.14)' : 'rgba(45, 212, 191, 0.14)';
          ctx.lineWidth = 1;
          ctx.beginPath();
          for (let d = hatch.start; d < hatch.end; d += 12) {
            ctx.moveTo(rx + d, ry + rh);
            ctx.lineTo(rx + d + rh, ry);
          }
          ctx.stroke();
        }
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
      if (excludeItem && sameKey(item, excludeItem)) {
        // Leave a faint dashed outline at the original pocket slot.
        ctx.save();
        ctx.setLineDash([4 * invScale, 3 * invScale]);
        ctx.strokeStyle = isLight ? 'rgba(15, 118, 110, 0.35)' : 'rgba(45, 212, 191, 0.35)';
        ctx.lineWidth = 1.1 * invScale;
        ctx.stroke(item._path);
        ctx.restore();
        continue;
      }

      const isSelected = sameKey(item, this.selected);
      const isHovered = sameKey(item, this.hovered);
      const isUidHi = this.highlightUid && item.uid === this.highlightUid;
      const isHoleNested = item.hole_nested && this.showHoleHighlight;
      const isLocked = item.locked && this.showLockHighlight;
      const pal = partColor(item.uid, isLight);

      if (item._part?.asset_url) {
        drawClippedPhoto(ctx, item, item._part, H, this._onPhotoReady, isLight, this);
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

      // LOD optimization: skip tiny inner hole outlines when zoomed far out
      const sw = (item._bbox[2] - item._bbox[0]) * s;
      const sh = (item._bbox[3] - item._bbox[1]) * s;
      if (item._holePaths.length && (sw >= 12 || sh >= 12)) {
        ctx.strokeStyle = isLight ? 'rgba(19, 42, 56, 0.42)' : 'rgba(230, 237, 243, 0.42)';
        ctx.lineWidth = 0.85 * invScale;
        for (const hp of item._holePaths) ctx.stroke(hp);
      }
    }

    ctx.restore(); // exit world transform

    // Screen-space dimension guides for selected part (when not dragging it)
    if (this.selected && (!excludeItem || !sameKey(this.selected, excludeItem))) {
      const selItem = this.items.find(it => sameKey(it, this.selected));
      if (selItem) {
        const [x0, y0, x1, y1] = selItem._bbox;
        const sx0 = ox + x0 * s;
        const sy1 = oy + (H - y0) * s;
        const sy0 = oy + (H - y1) * s;
        ctx.save();
        ctx.setLineDash([3, 3]);
        ctx.strokeStyle = isLight ? 'rgba(15, 118, 110, 0.5)' : 'rgba(45, 212, 191, 0.55)';
        ctx.lineWidth = 1;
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
      if (excludeItem && sameKey(item, excludeItem)) continue;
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

      // Crisp part label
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

    ctx.restore();
  }

  _drawFloatingDrag(ctx, active, isLight) {
    const stock = this.payload?.stock;
    if (!stock) return;
    const W = stock.width;
    const H = stock.height;
    const s = this.scale;
    const ox = this.ox;
    const oy = this.oy;
    const invScale = 1 / s;
    const {item, dx, dy, pending, hint} = active;
    const snapEnabled = pending ? active.snap : !this._dragAltDown && !this._axisDrag;
    const status = hint?.status || 'clear';

    let strokeColor = isLight ? '#0f766e' : '#2dd4bf';
    let fillColor = isLight ? 'rgba(15, 118, 110, 0.24)' : 'rgba(45, 212, 191, 0.28)';
    let pillBorder = '#14b8a6';
    let pillText = '#5eead4';
    let hintSuffix = '';

    if (pending) {
      strokeColor = isLight ? '#0f766e' : '#2dd4bf';
      fillColor = isLight ? 'rgba(15, 118, 110, 0.30)' : 'rgba(45, 212, 191, 0.34)';
      hintSuffix = snapEnabled ? ' · 对齐提交中…' : ' · 提交中…';
    } else if (status === 'snap' || status === 'out') {
      if (snapEnabled) {
        strokeColor = '#d97706';
        fillColor = 'rgba(245, 158, 11, 0.24)';
        pillBorder = '#f59e0b';
        pillText = '#fde68a';
        hintSuffix = status === 'out' ? ' · 松手夹回板边' : ' · 松手自动贴合空位';
      } else {
        strokeColor = '#dc2626';
        fillColor = 'rgba(220, 38, 38, 0.22)';
        pillBorder = '#ef4444';
        pillText = '#fecaca';
        hintSuffix = ' · 位置待校验';
      }
    }

    // Alignment guide lines
    if (hint?.guides?.length) {
      ctx.save();
      ctx.setLineDash([4, 3]);
      ctx.strokeStyle = status === 'clear'
        ? (isLight ? 'rgba(15, 118, 110, 0.55)' : 'rgba(45, 212, 191, 0.55)')
        : 'rgba(217, 119, 6, 0.7)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (const guide of hint.guides) {
        if (guide.axis === 'x') {
          const px = ox + guide.pos * s;
          ctx.moveTo(px, oy);
          ctx.lineTo(px, oy + H * s);
        } else {
          const py = oy + (H - guide.pos) * s;
          ctx.moveTo(ox, py);
          ctx.lineTo(ox + W * s, py);
        }
      }
      ctx.stroke();
      ctx.restore();
    }

    // Floating dragged contour in world space
    ctx.save();
    ctx.translate(ox, oy);
    ctx.scale(s, s);
    ctx.translate(dx, -dy);
    ctx.fillStyle = fillColor;
    ctx.strokeStyle = strokeColor;
    ctx.lineWidth = 2.0 * invScale;
    ctx.setLineDash(pending ? [] : [6 * invScale, 4 * invScale]);
    ctx.fill(item._path, 'evenodd');
    ctx.stroke(item._path);
    ctx.restore();

    // Drag offset & snap hint readout pill
    if (!pending && this._axisDrag) hintSuffix += ' · 直线';
    if (!pending) hintSuffix += ' · Esc 取消';
    const text = `ΔX ${dx >= 0 ? '+' : ''}${dx.toFixed(1)}  ΔY ${dy >= 0 ? '+' : ''}${dy.toFixed(1)} mm${hintSuffix}`;
    ctx.save();
    ctx.font = '600 11px "Cascadia Mono", Consolas, monospace';
    const tw = ctx.measureText(text).width + 16;
    const anchorX = pending ? ox + (item._bbox[2] + dx) * s : this._lastX;
    const anchorY = pending ? oy + (H - (item._bbox[3] + dy)) * s : this._lastY;
    const bx = clamp(anchorX + 14, 10, this.cssW - tw - 10);
    const by = clamp(anchorY - 30, 10, this.cssH - 30);
    ctx.fillStyle = '#132a38';
    ctx.strokeStyle = pillBorder;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.roundRect(bx, by, tw, 22, 5);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = pillText;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillText(text, bx + 8, by + 11);
    ctx.restore();
  }

  render() {
    const ctx = this.ctx;
    if (!ctx) return;
    const isLight = document.documentElement.dataset.theme !== 'dark';
    const stock = this.payload?.stock;

    const active = this._pendingMove
      ? {...this._pendingMove, pending: true}
      : (this._dragMode === 'move' && this._dragItem && this._moved
        ? {item: this._dragItem, dx: this._dragDxMm, dy: this._dragDyMm, pending: false, hint: this._dragHint}
        : null);

    if (active && stock && stock.width && stock.height) {
      // Ultra-fast drag path: blit cached offscreen background + draw only the floating part.
      const base = this._ensureDragBaseCanvas(active.item, isLight);
      ctx.save();
      ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      ctx.drawImage(base, 0, 0, this.cssW, this.cssH);
      this._drawFloatingDrag(ctx, active, isLight);
      if (this.showRulers) {
        drawRulersOverlay(ctx, {W: stock.width, H: stock.height, s: this.scale, ox: this.ox, oy: this.oy, cssW: this.cssW, cssH: this.cssH, isLight});
      }
      ctx.restore();
      return;
    }

    this._renderScene(ctx, {excludeItem: null, isLight});

    if (stock && stock.width && stock.height) {
      ctx.save();
      ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      if (this.mode === 'measure') {
        drawMeasureOverlay(ctx, {
          measurePts: this._measurePts,
          measureHover: this._measureHover,
          worldToScreen: (wx, wy) => this.worldToScreen(wx, wy),
          cssW: this.cssW,
          cssH: this.cssH,
          isLight,
        });
      }
      if (this.showRulers) {
        drawRulersOverlay(ctx, {W: stock.width, H: stock.height, s: this.scale, ox: this.ox, oy: this.oy, cssW: this.cssW, cssH: this.cssH, isLight});
      }
      ctx.restore();
    }
  }
}
