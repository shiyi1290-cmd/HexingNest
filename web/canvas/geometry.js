/**
 * Pure 2D CAD geometry helpers (no DOM/Canvas dependency).
 * Coordinates follow engineering Y-up mm convention.
 */

export function pointInRing(px, py, ring) {
  if (!Array.isArray(ring) || ring.length < 3 || !Number.isFinite(px) || !Number.isFinite(py)) {
    return false;
  }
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

export function pointInPlacement(wx, wy, pl) {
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

export function computeBbox(outer) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const pt of outer) {
    if (pt[0] < x0) x0 = pt[0];
    if (pt[1] < y0) y0 = pt[1];
    if (pt[0] > x1) x1 = pt[0];
    if (pt[1] > y1) y1 = pt[1];
  }
  return [x0, y0, x1, y1];
}

export function niceStep(rawMm) {
  if (!Number.isFinite(rawMm) || rawMm <= 0) return 10;
  const pow = 10 ** Math.floor(Math.log10(rawMm));
  const norm = rawMm / pow;
  if (norm <= 1.2) return 1 * pow;
  if (norm <= 2.5) return 2 * pow;
  if (norm <= 5.5) return 5 * pow;
  return 10 * pow;
}

export function sameKey(a, b) {
  return !!a && !!b && a.uid === b.uid && a.copy === b.copy && a.sheet === b.sheet;
}

/**
 * Evaluate live drag feedback against stock margins and neighbor bounding boxes.
 * Returns status ('clear' | 'snap' | 'out') and up to two closest alignment guide lines.
 */
export function evaluateDragHint(dragBbox, dx, dy, otherBboxes, stock) {
  if (!dragBbox || !stock) return {status: 'clear', guides: []};
  const x0 = dragBbox[0] + dx;
  const y0 = dragBbox[1] + dy;
  const x1 = dragBbox[2] + dx;
  const y1 = dragBbox[3] + dy;
  const m = stock.margin || 0;
  const g = stock.gap || 0;

  const outOfMargin = x0 < m - 1e-4 || y0 < m - 1e-4
    || x1 > stock.width - m + 1e-4 || y1 > stock.height - m + 1e-4;

  const guideTol = 4.0;
  let bestX = null;
  let bestY = null;
  const considerX = pos => {
    const d0 = Math.abs(x0 - pos);
    const d1 = Math.abs(x1 - pos);
    const d = Math.min(d0, d1);
    if (d <= guideTol && (!bestX || d < bestX.dist)) {
      bestX = {axis: 'x', pos, dist: d};
    }
  };
  const considerY = pos => {
    const d0 = Math.abs(y0 - pos);
    const d1 = Math.abs(y1 - pos);
    const d = Math.min(d0, d1);
    if (d <= guideTol && (!bestY || d < bestY.dist)) {
      bestY = {axis: 'y', pos, dist: d};
    }
  };

  considerX(m);
  considerX(stock.width - m);
  considerY(m);
  considerY(stock.height - m);

  let nearObstacle = false;
  if (Array.isArray(otherBboxes)) {
    for (const ob of otherBboxes) {
      if (!ob) continue;
      if (x0 < ob[2] + g && x1 > ob[0] - g && y0 < ob[3] + g && y1 > ob[1] - g) {
        nearObstacle = true;
      }
      // Consider guide lines only for nearby neighbors
      if (x0 < ob[2] + 40 && x1 > ob[0] - 40 && y0 < ob[3] + 40 && y1 > ob[1] - 40) {
        considerX(ob[0]);
        considerX(ob[2]);
        considerX(ob[0] - g);
        considerX(ob[2] + g);
        considerY(ob[1]);
        considerY(ob[3]);
        considerY(ob[1] - g);
        considerY(ob[3] + g);
      }
    }
  }

  const guides = [];
  if (bestX) guides.push({axis: 'x', pos: bestX.pos});
  if (bestY) guides.push({axis: 'y', pos: bestY.pos});
  const status = outOfMargin ? 'out' : (nearObstacle ? 'snap' : 'clear');
  return {status, guides};
}

/**
 * Clamp sheet grid coordinates to [step, limit) intersected with the visible world span.
 */
export function visibleGridBounds(limit, step, visMin, visMax) {
  if (!Number.isFinite(limit) || !Number.isFinite(step) || step <= 0
      || !Number.isFinite(visMin) || !Number.isFinite(visMax)) {
    return {start: 0, end: 0};
  }
  const lo = Math.max(0, visMin);
  const start = Math.max(step, Math.ceil(lo / step) * step);
  const end = Math.min(limit, visMax);
  return {start, end};
}

/**
 * Restrict 45-degree remnant hatch offsets to diagonals intersecting the viewport.
 * Preserves the exact phase of the original d = -rh + k * step loop.
 */
export function visibleHatchRange(rx, ry, rw, rh, viewW, viewH, step = 12) {
  if (!Number.isFinite(rx) || !Number.isFinite(ry) || !Number.isFinite(rw) || !Number.isFinite(rh)
      || !Number.isFinite(viewW) || !Number.isFinite(viewH) || !Number.isFinite(step)
      || rw <= 0 || rh <= 0 || viewW <= 0 || viewH <= 0 || step <= 0) {
    return null;
  }
  const vx0 = Math.max(rx, 0);
  const vx1 = Math.min(rx + rw, viewW);
  const vy0 = Math.max(ry, 0);
  const vy1 = Math.min(ry + rh, viewH);
  if (vx0 >= vx1 || vy0 >= vy1) return null;
  const dMin = Math.max(-rh, (vx0 - rx) + (vy0 - ry) - rh);
  const dMax = Math.min(rw + rh, (vx1 - rx) + (vy1 - ry) - rh);
  const start = Math.floor((dMin + rh) / step) * step - rh;
  if (start >= dMax) return null;
  return {start, end: dMax};
}

/**
 * Return sorted, deduplicated positive sheet numbers present in canvasData.
 * Falls back to [1] when no placements exist yet.
 */
export function getSheetNumbers(canvasData) {
  const nums = new Set();
  for (const s of (canvasData?.per_sheet || [])) {
    if (Number.isInteger(s?.sheet) && s.sheet >= 1) nums.add(s.sheet);
  }
  if (!nums.size) {
    for (const p of (canvasData?.placements || [])) {
      if (Number.isInteger(p?.sheet) && p.sheet >= 1) nums.add(p.sheet);
    }
  }
  if (!nums.size) return [1];
  return Array.from(nums).sort((a, b) => a - b);
}

export function pickActiveSheet(currentSheet, canvasData) {
  const sheets = getSheetNumbers(canvasData);
  return sheets.includes(currentSheet) ? currentSheet : sheets[0];
}

// Use whichever rectangle beside or above the bottom-left inspector is larger
// for this particular part. The world origin stays at the bottom left.
export function focusCamera(bbox, stock, width, height, inspector = {}) {
  const [x0, y0, x1, y1] = bbox;
  const w = x1 - x0, h = y1 - y0;
  const left = 54, top = 40, right = width - 20, bottom = height - 20;
  const views = [
    [Math.max(left, (inspector.width || 0) + 24), bottom],
    [left, Math.min(bottom, height - (inspector.height || 0) - 24)],
  ];
  const fit = ([x, y]) => Math.min((right - x) / w, (y - top) / h);
  const view = fit(views[0]) > fit(views[1]) ? views[0] : views[1];
  const scale = Math.min(40, fit(view) * 0.72);
  if (!(scale > 0)) return null;
  return {
    scale,
    ox: (view[0] + right - (x0 + x1) * scale) / 2,
    oy: (top + view[1] - (2 * stock.height - y0 - y1) * scale) / 2,
  };
}

export function wheelFactor(delta, mode) {
  // Normalize lines, pages and high-frequency trackpad pixel deltas.
  const pixels = delta * (mode === 1 ? 32 : mode === 2 ? 240 : 1);
  return Math.exp(-Math.max(-240, Math.min(240, pixels)) * 0.0017);
}
