import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

import {
  pointInRing,
  pointInPlacement,
  computeBbox,
  niceStep,
  sameKey,
  evaluateDragHint,
  visibleGridBounds,
  visibleHatchRange,
  getSheetNumbers,
  pickActiveSheet,
} from '../../web/canvas/geometry.js';
import {parseAnglesText} from '../../web/ui.js';
import {NestCanvas} from '../../web/canvas.js';
import {focusCamera, wheelFactor} from '../../web/canvas/geometry.js';
import {bindQuantityTable} from '../../web/studio/quantities.js';
import {
  filterParts, selectionInfo, copiesOf, quantity, fileIssue, batchQuantities, pasteQuantities,
} from '../../web/studio/parts.js';
import {renderSelectionInspector} from '../../web/studio/inspector.js';
import {openExportPlanModal} from '../../web/compare/modals.js';
import {mountStudio} from '../../web/studio.js';
import {
  ANGLE_PRESETS,
  EXPORT_FORMATS,
  buildStudioShell,
} from '../../web/studio/template.js';
import {
  deltaFmt,
  wasteDeltaCm2,
  evaluateR07Comparison,
  computeSheetBarSegments,
} from '../../web/compare/metrics.js';
import {
  MAX_PHOTO_CACHE,
  getPhotoImage,
  unsubscribePhotoOwner,
  _photoCacheSizeForTest,
  _resetPhotoCacheForTest,
} from '../../web/canvas/photo.js';
import {
  VALID_TABS,
  buildSheetsShell,
} from '../../web/sheets/template.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const WEB_DIR = path.resolve(__dirname, '../../web');

function walkJsFiles(dir) {
  const results = [];
  for (const entry of fs.readdirSync(dir, {withFileTypes: true})) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...walkJsFiles(full));
    } else if (entry.isFile() && entry.name.endsWith('.js')) {
      results.push(full);
    }
  }
  return results;
}

test('all relative ES module imports and re-exports under web/ resolve on disk', () => {
  const files = walkJsFiles(WEB_DIR);
  assert.ok(files.length >= 12, `Expected modularized JS files under web/, got ${files.length}`);
  const specifierRe = /\b(?:import|export)\s+(?:[^'"]*?\s+from\s+)?['"](\.[^'"]+)['"]/g;
  const missing = [];
  for (const file of files) {
    const content = fs.readFileSync(file, 'utf8');
    let match;
    while ((match = specifierRe.exec(content)) !== null) {
      const target = path.resolve(path.dirname(file), match[1]);
      if (!fs.existsSync(target) || !fs.statSync(target).isFile()) {
        missing.push(`${path.relative(WEB_DIR, file)} -> ${match[1]}`);
      }
    }
  }
  assert.deepEqual(missing, [], `Broken relative module specifiers: ${missing.join(', ')}`);
});

test('pointInRing handles convex and concave polygons', () => {
  const square = [[0, 0], [10, 0], [10, 10], [0, 10]];
  assert.equal(pointInRing(5, 5, square), true);
  assert.equal(pointInRing(15, 5, square), false);
  assert.equal(pointInRing(-1, 5, square), false);

  // L-shape matching docs: outer (0,0)-(60,0)-(60,40)-(30,40)-(30,80)-(0,80)
  const lShape = [[0, 0], [60, 0], [60, 40], [30, 40], [30, 80], [0, 80]];
  assert.equal(pointInRing(15, 60, lShape), true);
  assert.equal(pointInRing(45, 20, lShape), true);
  assert.equal(pointInRing(45, 60, lShape), false);
});

test('pointInPlacement respects bbox fast-reject and excludes inner holes', () => {
  const frame = {
    outer: [[0, 0], [100, 0], [100, 80], [0, 80]],
    holes: [[[20, 20], [80, 20], [80, 60], [20, 60]]],
    _bbox: [0, 0, 100, 80],
  };
  assert.equal(pointInPlacement(10, 10, frame), true);
  assert.equal(pointInPlacement(50, 40, frame), false); // inside hole
  assert.equal(pointInPlacement(120, 40, frame), false); // outside bbox
  assert.equal(pointInPlacement(10, 10, {...frame, _bbox: null}), false);
  assert.equal(pointInPlacement(10, 10, {...frame, outer: [[0, 0], [10, 0]]}), false);
});

test('computeBbox, niceStep, and sameKey behave deterministically', () => {
  assert.deepEqual(computeBbox([[5, 10], [-2, 4], [20, 3], [7, 15]]), [-2, 3, 20, 15]);

  assert.equal(niceStep(0), 10);
  assert.equal(niceStep(-5), 10);
  assert.equal(niceStep(Number.NaN), 10);
  assert.equal(niceStep(Number.POSITIVE_INFINITY), 10);
  assert.equal(niceStep(11), 10);
  assert.equal(niceStep(18), 20);
  assert.equal(niceStep(40), 50);
  assert.equal(niceStep(80), 100);
  assert.equal(pointInRing(0, 0, null), false);
  assert.equal(pointInRing(Number.NaN, 0, [[0, 0], [10, 0], [10, 10]]), false);

  // Viewport clipping keeps grid & hatch iteration bounded at 40x zoom and large stock
  const gBounds = visibleGridBounds(100_000, 10, 5025, 5110);
  assert.deepEqual(gBounds, {start: 5030, end: 5110});
  const countLines = Math.ceil((gBounds.end - gBounds.start) / 10);
  assert.ok(countLines <= 10, `Expected bounded grid lines, got ${countLines}`);
  assert.deepEqual(visibleGridBounds(100_000, Number.NaN, 0, 100), {start: 0, end: 0});

  const hatch = visibleHatchRange(-5000, -4000, 12000, 10000, 1200, 800, 12);
  assert.ok(hatch && hatch.start < hatch.end);
  assert.ok((hatch.end - hatch.start) / 12 < 300, 'Expected bounded hatch lines');
  // Phase must match original d = -rh + 12 * k sequence
  assert.equal(Math.abs(((hatch.start + 10000) % 12)), 0);
  assert.equal(visibleHatchRange(2000, 0, 500, 500, 1200, 800, 12), null);

  const a = {uid: 'p1', copy: 2, sheet: 1};
  const b = {uid: 'p1', copy: 2, sheet: 1};
  const c = {uid: 'p1', copy: 2, sheet: 2};
  assert.equal(sameKey(a, b), true);
  assert.equal(sameKey(a, c), false);
  assert.equal(sameKey(a, null), false);

  const stock = {width: 200, height: 100, margin: 5, gap: 2};
  const dragBox = [20, 20, 50, 40];
  const neighbor = [54, 20, 80, 40];
  const clearHint = evaluateDragHint(dragBox, 0, 0, [neighbor], stock);
  assert.equal(clearHint.status, 'clear');

  // Shifting right by 3mm puts right edge at 53 > 54 - gap(2)=52 -> snap hint & guide
  const snapHint = evaluateDragHint(dragBox, 3, 0, [neighbor], stock);
  assert.equal(snapHint.status, 'snap');
  assert.ok(snapHint.guides.some(g => g.axis === 'x'));

  // Shifting left past margin(5) -> out hint with margin guide
  const outHint = evaluateDragHint(dragBox, -18, 0, [neighbor], stock);
  assert.equal(outHint.status, 'out');
  assert.ok(outHint.guides.some(g => g.axis === 'x' && g.pos === 5));
});

test('studio template exports presets, formats, and required shell DOM IDs', () => {
  assert.ok(Array.isArray(ANGLE_PRESETS) && ANGLE_PRESETS.length >= 4);
  for (const preset of ANGLE_PRESETS) {
    assert.ok(preset.label && preset.value);
  }

  assert.deepEqual(
    EXPORT_FORMATS.map(f => f.fmt),
    ['pdf', 'svg', 'dxf', 'csv', 'nest', 'bundle'],
  );

  const html = buildStudioShell();
  const requiredIds = [
    'studio-root',
    'bom-count',
    'bom-search',
    'bom-filter-pills',
    'bom-select-all',
    'bom-batch-bar',
    'bom-list',
    'sheet-strip',
    'tool-select',
    'tool-measure',
    'layers-popover',
    'stale-ribbon',
    'job-strip',
    'canvas-host',
    'studio-canvas',
    'cursor-hud',
    'measure-hud',
    'canvas-tip',
    'sel-inspector',
    'overview-wrap',
    'metrics-strip',
    'p-preset',
    'stock-form',
    'lock-count',
    'btn-solve',
    'geos-badge',
    'geos-body',
    'export-body',
    'studio-drop-overlay',
  ];
  for (const id of requiredIds) {
    assert.ok(html.includes(`id="${id}"`), `Missing shell container id="${id}"`);
  }
});

test('compare metrics helpers and R07 savings rules enforce compliance strictly', () => {
  assert.deepEqual(deltaFmt(null, ' 张', 0), {text: '—', cls: ''});
  assert.deepEqual(deltaFmt(0, ' 张', 0), {text: '0 张', cls: ''});
  assert.deepEqual(deltaFmt(-1, ' 张', 0, true), {text: '-1 张', cls: 'better'});
  assert.deepEqual(deltaFmt(2, ' 张', 0, true), {text: '+2 张', cls: 'worse'});
  assert.deepEqual(deltaFmt(3.45, '%', 1, false), {text: '+3.5%', cls: 'better'});

  const stock = {width: 1000, height: 500, margin: 10, gap: 2, sheets_limit: 5, allow_hole_nesting: true};
  const planA = {project_id: 'p1', revision: 3, stale: false, metrics: {unplaced: 0, material_cost: 60}};
  const planB = {project_id: 'p1', revision: 3, stale: false, metrics: {unplaced: 0, material_cost: 48}};
  const cvA = {project_id: 'p1', stale: false, stock};
  const cvB = {project_id: 'p1', stale: false, stock};

  const cheaper = evaluateR07Comparison(planA, planB, cvA, cvB);
  assert.equal(cheaper.eligible, true);
  assert.equal(cheaper.status, 'cheaper');
  assert.equal(cheaper.saved, 12);

  const pricier = evaluateR07Comparison(planB, planA, cvB, cvA);
  assert.equal(pricier.eligible, true);
  assert.equal(pricier.status, 'pricier');
  assert.equal(pricier.saved, -12);

  const equal = evaluateR07Comparison(planA, {...planA}, cvA, cvB);
  assert.equal(equal.eligible, true);
  assert.equal(equal.status, 'equal');

  const unplaced = evaluateR07Comparison(planA, {...planB, metrics: {unplaced: 1, material_cost: 48}}, cvA, cvB);
  assert.equal(unplaced.eligible, false);
  assert.ok(unplaced.reasons.some(r => r.includes('未排件')));

  const stale = evaluateR07Comparison(planA, {...planB, stale: true}, cvA, cvB);
  assert.equal(stale.eligible, false);
  assert.ok(stale.reasons.some(r => r.includes('过期')));

  const diffStock = evaluateR07Comparison(planA, planB, cvA, {stale: false, stock: {...stock, gap: 5}});
  assert.equal(diffStock.eligible, false);
  assert.ok(diffStock.reasons.some(r => r.includes('约束不一致')));

  const incomplete = evaluateR07Comparison(planA, null, cvA, null);
  assert.equal(incomplete.status, 'incomplete');

  const seg = computeSheetBarSegments({usage: 0.4, right_free_mm: 200}, {width: 1000, height: 500, margin: 0});
  assert.ok(Math.abs(seg.usedPct - 40) < 1e-6);
  assert.ok(Math.abs(seg.remPct - 20) < 1e-6);
  assert.deepEqual(computeSheetBarSegments(null, stock), {usedPct: 0, remPct: 0});

  // M4: waste delta converts mm^2 to cm^2 using / 100 (not / 1000)
  assert.equal(wasteDeltaCm2(0, 1000), 10);
  assert.equal(wasteDeltaCm2(500, 200), -3);

  // M3: strict R07 edge cases
  const diffProj = evaluateR07Comparison(
    {...planA, project_id: 'p1'},
    {...planB, project_id: 'p2'},
    cvA,
    cvB,
  );
  assert.equal(diffProj.eligible, false);
  assert.ok(diffProj.reasons.some(r => r.includes('所属工程或方案身份不一致')));

  const missingUnplaced = evaluateR07Comparison(
    {...planA, metrics: {material_cost: 60}},
    planB,
    cvA,
    cvB,
  );
  assert.equal(missingUnplaced.eligible, false);
  assert.ok(missingUnplaced.reasons.some(r => r.includes('缺少未排件数量')));

  const missingRev = evaluateR07Comparison(
    {...planA, revision: null},
    {...planB, revision: null},
    cvA,
    cvB,
  );
  assert.equal(missingRev.eligible, false);
  assert.ok(missingRev.reasons.some(r => r.includes('修订版本')));

  const nanCost = evaluateR07Comparison(
    {...planA, metrics: {unplaced: 0, material_cost: Number.NaN}},
    planB,
    cvA,
    cvB,
  );
  assert.equal(nanCost.eligible, false);
  assert.ok(nanCost.reasons.some(r => r.includes('材料费用')));

  const tinyDiff = evaluateR07Comparison(
    planA,
    {...planB, metrics: {unplaced: 0, material_cost: 59.996}},
    cvA,
    cvB,
  );
  assert.equal(tinyDiff.eligible, true);
  assert.equal(tinyDiff.status, 'equal');

  const canvasStale = evaluateR07Comparison(planA, planB, cvA, {...cvB, stale: true});
  assert.equal(canvasStale.eligible, false);

  // Non-zero margin, negative free remnant, and >100% usage clamping
  const marginSeg = computeSheetBarSegments({usage: 0.5, right_free_mm: 200}, {width: 1000, height: 500, margin: 50});
  assert.ok(Math.abs(marginSeg.usedPct - 50) < 1e-6);
  assert.ok(Math.abs(marginSeg.remPct - 16) < 1e-6); // 200 * 400 / 500000
  assert.deepEqual(
    computeSheetBarSegments({usage: 120, right_free_mm: 500}, {width: 1000, height: 500, margin: 0}),
    {usedPct: 100, remPct: 0},
  );
  assert.deepEqual(
    computeSheetBarSegments({usage: 1.2, right_free_mm: 500}, {width: 1000, height: 500, margin: 0}),
    {usedPct: 1.2, remPct: 50},
  );
  assert.deepEqual(
    computeSheetBarSegments({usage: 0.3, right_free_mm: -20}, {width: 1000, height: 500, margin: 0}),
    {usedPct: 30, remPct: 0},
  );
});

test('photo cache deduplicates listeners per owner, supports unsubscribe, and caps cache size', () => {
  const OriginalImage = globalThis.Image;
  const instances = [];
  class MockImage {
    constructor() {
      this.src = '';
      this.onload = null;
      this.onerror = null;
      instances.push(this);
    }
  }
  globalThis.Image = MockImage;
  _resetPhotoCacheForTest();
  try {
    const ownerA = {id: 'a'};
    const ownerB = {id: 'b'};
    let callsA = 0;
    let callsB = 0;

    // Repeated draws with the same owner must only invoke the latest callback once
    getPhotoImage('/img/1.png', () => { callsA += 100; }, ownerA);
    getPhotoImage('/img/1.png', () => { callsA += 1; }, ownerA);
    getPhotoImage('/img/1.png', () => { callsB += 1; }, ownerB);
    unsubscribePhotoOwner(ownerB);

    instances[0].onload();
    assert.equal(callsA, 1);
    assert.equal(callsB, 0);

    // LRU cap prevents unbounded memory growth
    for (let i = 0; i < MAX_PHOTO_CACHE + 15; i++) {
      getPhotoImage(`/img/lru-${i}.png`, null);
      instances[instances.length - 1].onload();
    }
    assert.equal(_photoCacheSizeForTest(), MAX_PHOTO_CACHE);
  } finally {
    _resetPhotoCacheForTest();
    globalThis.Image = OriginalImage;
  }
});

test('direct ES module imports expose expected runtime symbols', async () => {
  const geom = await import('../../web/canvas/geometry.js');
  const photo = await import('../../web/canvas/photo.js');
  const metrics = await import('../../web/compare/metrics.js');
  const studioTpl = await import('../../web/studio/template.js');
  const sheetsTpl = await import('../../web/sheets/template.js');
  assert.equal(typeof geom.pointInPlacement, 'function');
  assert.equal(typeof photo.unsubscribePhotoOwner, 'function');
  assert.equal(typeof metrics.wasteDeltaCm2, 'function');
  assert.equal(typeof studioTpl.buildStudioShell, 'function');
  assert.equal(typeof sheetsTpl.buildSheetsShell, 'function');
});

test('sheets template exports valid tabs and required shell DOM IDs', () => {
  assert.deepEqual([...VALID_TABS].sort(), ['engine', 'exports', 'presets']);

  const html = buildSheetsShell();
  const requiredIds = [
    'sheets-head-acts',
    'presets-tbody',
    'exp-proj-filter',
    'exports-tbody',
    'engine-alerts',
    'health-grid',
    'jobs-tbody',
    'audit-details',
    'audit-search',
    'audit-tbody',
  ];
  for (const id of requiredIds) {
    assert.ok(html.includes(`id="${id}"`), `Missing sheets container id="${id}"`);
  }
});

test('M03: getSheetNumbers and pickActiveSheet handle non-contiguous sheet numbers', () => {
  assert.deepEqual(getSheetNumbers(null), [1]);
  assert.deepEqual(getSheetNumbers({per_sheet: []}), [1]);
  assert.deepEqual(getSheetNumbers({per_sheet: [{sheet: 2}]}), [2]);
  assert.deepEqual(getSheetNumbers({per_sheet: [{sheet: 3}, {sheet: 1}, {sheet: 3}]}), [1, 3]);
  assert.deepEqual(getSheetNumbers({placements: [{sheet: 4}, {sheet: 2}]}), [2, 4]);
  assert.equal(pickActiveSheet(1, {per_sheet: [{sheet: 2}]}), 2);
  assert.equal(pickActiveSheet(3, {per_sheet: [{sheet: 1}, {sheet: 3}]}), 3);
  assert.equal(pickActiveSheet(2, {per_sheet: [{sheet: 1}, {sheet: 3}]}), 1);
});

test('L01: parseAnglesText accepts valid angles and rejects invalid tokens loudly', () => {
  assert.deepEqual(parseAnglesText(''), [0, 90, 180, 270]);
  assert.deepEqual(parseAnglesText('0, 90, 180'), [0, 90, 180]);
  assert.deepEqual(parseAnglesText('90° / 0° / 90'), [0, 90]);
  for (const bad of ['-30', '90, 22.5', '360', 'abc', ',,,']) {
    assert.throws(() => parseAnglesText(bad), /角度/);
  }
});

test('H01 & L02: R07 rejects missing project_id or constraint mismatch and prefers canvas current cost', () => {
  const stock = {width: 500, height: 400, margin: 5, gap: 2, sheets_limit: 2, allow_hole_nesting: true};
  const planA = {project_id: 'p1', revision: 1, stale: false, metrics: {unplaced: 0, material_cost: 20}};
  const planB = {project_id: 'p1', revision: 1, stale: false, metrics: {unplaced: 0, material_cost: 10}};
  const cvA = {project_id: 'p1', stale: false, stock, metrics: {material_cost: 10}};
  const cvB = {project_id: 'p1', stale: false, stock, metrics: {material_cost: 10}};

  const currentPriceCmp = evaluateR07Comparison(planA, planB, cvA, cvB);
  assert.equal(currentPriceCmp.eligible, true);
  assert.equal(currentPriceCmp.status, 'equal');
  assert.equal(currentPriceCmp.saved, 0);

  const missingPid = evaluateR07Comparison(
    {revision: 1, stale: false, metrics: {unplaced: 0, material_cost: 10}},
    {revision: 1, stale: false, metrics: {unplaced: 0, material_cost: 10}},
    {stale: false, stock},
    {stale: false, stock},
  );
  assert.equal(missingPid.eligible, false);
  assert.ok(missingPid.reasons.some(r => r.includes('所属工程')));

  const diffHole = evaluateR07Comparison(
    planA, planB, cvA, {...cvB, stock: {...stock, allow_hole_nesting: false}},
  );
  assert.equal(diffHole.eligible, false);
  assert.ok(diffHole.reasons.some(r => r.includes('约束不一致')));

  const diffLimit = evaluateR07Comparison(
    planA, planB, cvA, {...cvB, stock: {...stock, sheets_limit: 3}},
  );
  assert.equal(diffLimit.eligible, false);
  assert.ok(diffLimit.reasons.some(r => r.includes('约束不一致')));
});

test('M06: NestCanvas discards drag on pointercancel and commits on pointerup', () => {
  const origWindow = globalThis.window;
  const origDoc = globalThis.document;
  const origRO = globalThis.ResizeObserver;
  const origRAF = globalThis.requestAnimationFrame;
  const origCAF = globalThis.cancelAnimationFrame;
  const origPath2D = globalThis.Path2D;

  const noop = () => {};
  const listeners = new Map();
  const mockCtx = new Proxy({}, {
    get(_, prop) {
      if (prop === 'createPattern') return () => ({});
      if (prop === 'measureText') return () => ({width: 10});
      return noop;
    },
  });
  const mockCanvas = {
    width: 600,
    height: 400,
    style: {},
    parentElement: {
      clientWidth: 600,
      clientHeight: 400,
      getBoundingClientRect: () => ({left: 0, top: 0, width: 600, height: 400}),
    },
    getContext: () => mockCtx,
    getBoundingClientRect: () => ({left: 0, top: 0, width: 600, height: 400}),
    addEventListener: (type, fn) => listeners.set(type, fn),
    removeEventListener: type => listeners.delete(type),
    setPointerCapture: noop,
    releasePointerCapture: noop,
  };
  globalThis.window = {devicePixelRatio: 1, addEventListener: noop, removeEventListener: noop};
  globalThis.document = {
    documentElement: {dataset: {theme: 'light'}, getAttribute: () => 'light'},
    createElement: () => ({width: 0, height: 0, getContext: () => mockCtx}),
  };
  globalThis.ResizeObserver = class { observe() {} disconnect() {} };
  globalThis.requestAnimationFrame = () => 1;
  globalThis.cancelAnimationFrame = noop;
  globalThis.Path2D = class {
    moveTo() {}
    lineTo() {}
    closePath() {}
  };

  try {
    const calls = [];
    const nc = new NestCanvas(mockCanvas, {onTransform: payload => calls.push(payload)});
    const payload = {
      stock: {width: 200, height: 100, margin: 5, gap: 2},
      parts: {u: {name: 'part', width: 40, height: 20}},
      placements: [{
        uid: 'u', copy: 1, sheet: 1, x: 20, y: 20, angle: 0, locked: false,
        outer: [[20, 20], [60, 20], [60, 40], [20, 40]], holes: [],
      }],
      locks: [],
      per_sheet: [{sheet: 1, density: 0.1}],
    };
    nc.setData(payload, 1, {fit: true});
    const [sx, sy] = nc.worldToScreen(40, 30);

    listeners.get('pointerdown')({pointerId: 1, button: 0, clientX: sx, clientY: sy});
    listeners.get('pointermove')({pointerId: 1, clientX: sx + 20 * nc.scale, clientY: sy - 10 * nc.scale, shiftKey: false, altKey: false});
    listeners.get('pointercancel')({pointerId: 1, clientX: sx + 20 * nc.scale, clientY: sy - 10 * nc.scale, altKey: false});
    assert.equal(calls.length, 0, 'pointercancel must not submit onTransform');
    assert.equal(nc._dragMode, '');
    assert.equal(nc._dragItem, null);

    listeners.get('pointerdown')({pointerId: 2, button: 0, clientX: sx, clientY: sy});
    listeners.get('pointermove')({pointerId: 2, clientX: sx + 12 * nc.scale, clientY: sy - 8 * nc.scale, shiftKey: false, altKey: false});
    listeners.get('pointerup')({pointerId: 2, clientX: sx + 12 * nc.scale, clientY: sy - 8 * nc.scale, altKey: false});
    assert.equal(calls.length, 1, 'pointerup must submit onTransform');
    assert.equal(calls[0].uid, 'u');
    assert.equal(calls[0].snap, true);
    nc.destroy();
  } finally {
    globalThis.window = origWindow;
    globalThis.document = origDoc;
    globalThis.ResizeObserver = origRO;
    globalThis.requestAnimationFrame = origRAF;
    globalThis.cancelAnimationFrame = origCAF;
    globalThis.Path2D = origPath2D;
  }
});

test('O03: renderSelectionInspector disables edits when locked while keeping unlock enabled', () => {
  const box = {hidden: true, innerHTML: ''};
  const root = {querySelector: sel => (sel === '#sel-inspector' ? box : null)};
  renderSelectionInspector(root, {
    detail: {parts: [{uid: 'u1', name: 'A', angles: [0, 90, 180, 270]}]},
    canvasData: {
      stale: false,
      locks: [['u1', 1]],
      placements: [{uid: 'u1', copy: 1, sheet: 1, x: 10, y: 20, angle: 0, locked: true}],
    },
    selectedPlacement: {uid: 'u1', copy: 1, sheet: 1},
    overviewMode: false,
    nudgeStep: 1,
  });
  assert.equal(box.hidden, false);
  assert.match(box.innerHTML, /id="sel-x"[^>]*disabled/);
  assert.match(box.innerHTML, /id="sel-y"[^>]*disabled/);
  assert.match(box.innerHTML, /data-sel-angle="90"[^>]*disabled/);
  assert.match(box.innerHTML, /data-nudge="-1,0"[^>]*disabled/);
  assert.match(box.innerHTML, /data-nudge-step="1"[^>]*disabled/);
  assert.match(box.innerHTML, /<button type="submit"[^>]*disabled>定位<\/button>/);
  assert.match(box.innerHTML, /data-sel-lock="1"\s*>/);
  assert.ok(box.innerHTML.includes('已物理锁定'));
});

test('L03: openExportPlanModal leaves partial unchecked and disables DXF for image projects', () => {
  const origDoc = globalThis.document;
  let captured = null;
  globalThis.document = {
    body: {append: el => { captured = el; }},
    createElement: () => {
      const el = {
        className: '',
        innerHTML: '',
        returnValue: '',
        open: true,
        setAttribute() {},
        addEventListener() {},
        showModal() {},
        close() { this.open = false; },
        remove() {},
      };
      return el;
    },
  };
  try {
    openExportPlanModal({
      pid: 'p1',
      plan: {id: 'pl1', label: '方案1', metrics: {unplaced: 2}},
      hasImages: true,
    });
    assert.ok(captured);
    assert.match(captured.innerHTML, /id="exp-plan-partial">/);
    assert.doesNotMatch(captured.innerHTML, /id="exp-plan-partial"[^>]*checked/);
    assert.match(captured.innerHTML, /data-pfmt="dxf"[^>]*disabled/);
  } finally {
    globalThis.document = origDoc;
  }
});

test('M1: R07 rejects empty stock, canvas mismatches, mixed price sources, and unit_price_m2 mismatch', () => {
  const stock = {width: 500, height: 400, margin: 5, gap: 2, sheets_limit: 2, allow_hole_nesting: true};
  const planA = {id: 'pa', project_id: 'p1', revision: 1, stale: false, metrics: {unplaced: 0, material_cost: 20}};
  const planB = {id: 'pb', project_id: 'p1', revision: 1, stale: false, metrics: {unplaced: 0, material_cost: 15}};
  const cvA = {project_id: 'p1', plan_id: 'pa', stale: false, stock, metrics: {unplaced: 0, material_cost: 10}, unplaced: []};
  const cvB = {project_id: 'p1', plan_id: 'pb', stale: false, stock, metrics: {unplaced: 0, material_cost: 10}, unplaced: []};

  assert.equal(evaluateR07Comparison(planA, planB, {...cvA, stock: {}}, {...cvB, stock: {}}).eligible, false);
  assert.equal(evaluateR07Comparison(planA, planB, cvA, {...cvB, project_id: 'p2'}).eligible, false);
  assert.equal(evaluateR07Comparison(planA, planB, cvA, {...cvB, unplaced: [{uid: 'x'}]}).eligible, false);
  assert.equal(evaluateR07Comparison(planA, planB, cvA, {...cvB, metrics: {unplaced: 0}}).eligible, false);
  assert.equal(evaluateR07Comparison(
    planA, planB,
    {...cvA, stock: {...stock, unit_price_m2: 100}},
    {...cvB, stock: {...stock, unit_price_m2: 200}},
  ).eligible, false);
});

test('M5 & L2: openExportPlanModal sends partial:false for nest and aborts after parent closes', async () => {
  const origDoc = globalThis.document;
  const origFetch = globalThis.fetch;
  const dialogs = [];
  const calls = [];
  const toastHost = {
    children: [],
    get firstElementChild() { return this.children[0]; },
    append(n) { this.children.push(n); },
  };
  const makeEl = () => {
    const handlers = new Map();
    const el = {
      className: '',
      innerHTML: '',
      returnValue: '',
      open: false,
      checked: false,
      disabled: false,
      dataset: {},
      setAttribute() {},
      removeAttribute() {},
      click() {},
      addEventListener(type, fn) {
        if (!handlers.has(type)) handlers.set(type, []);
        handlers.get(type).push(fn);
      },
      removeEventListener() {},
      emit(type, evt = {}) {
        for (const fn of (handlers.get(type) || [])) fn(evt);
      },
      showModal() { this.open = true; },
      close(val = '') {
        this.returnValue = val;
        this.open = false;
        this.emit('close');
      },
      remove() {
        const idx = toastHost.children.indexOf(this);
        if (idx >= 0) toastHost.children.splice(idx, 1);
      },
      querySelector(sel) {
        if (sel === '[data-act="confirm"]') return this._confirmBtn;
        if (sel === '#exp-plan-partial') return this._chk;
        return null;
      },
      _chk: {checked: true},
      _confirmBtn: {onclick: null},
    };
    return el;
  };
  globalThis.document = {
    body: {
      append: el => {
        if (String(el.className || '').includes('modal')) dialogs.push(el);
      },
    },
    querySelector: sel => (sel === '#toasts' ? toastHost : null),
    createElement: () => makeEl(),
  };
  globalThis.fetch = async (url, init) => {
    calls.push({url: String(url), body: init?.body ? JSON.parse(init.body) : null});
    return {ok: true, status: 200, headers: {get: () => 'application/json'}, json: async () => ({download_url: '/dl', filename: 'f'})};
  };
  try {
    const makeBtn = dataset => ({
      disabled: false,
      dataset,
      setAttribute() {},
      removeAttribute() {},
    });
    // L2: nest always sends partial: false even when checkbox is checked
    const ac = new AbortController();
    openExportPlanModal({pid: 'p1', plan: {id: 'pl1', label: 'A', metrics: {unplaced: 2}}, signal: ac.signal});
    const dlg1 = dialogs[0];
    dlg1._chk.checked = true;
    await dlg1.emit('click', {target: {closest: sel => sel === '[data-pfmt]' ? makeBtn({pfmt: 'nest'}) : null}});
    await new Promise(r => setImmediate(r));
    assert.equal(calls.length, 1);
    assert.equal(calls[0].body.partial, false);

    // M5: closing parent dialog while confirmBox is open cancels POST
    openExportPlanModal({pid: 'p1', plan: {id: 'pl2', label: 'B', metrics: {unplaced: 2}}, signal: ac.signal});
    const dlg2 = dialogs[1];
    dlg2._chk.checked = false;
    dlg2.emit('click', {target: {closest: sel => sel === '[data-pfmt]' ? makeBtn({pfmt: 'pdf'}) : null}});
    await new Promise(r => setImmediate(r));
    const confirmDlg = dialogs[2];
    assert.ok(confirmDlg, 'expected confirmBox dialog');
    dlg2.close();
    confirmDlg._confirmBtn.onclick();
    await new Promise(r => setImmediate(r));
    assert.equal(calls.length, 1, 'must not POST export after parent modal closed');
  } finally {
    globalThis.document = origDoc;
    globalThis.fetch = origFetch;
  }
});

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return {promise, resolve, reject};
}

function makeStudioHarness(fetchImpl) {
  const origWindow = globalThis.window;
  const origDoc = globalThis.document;
  const origFetch = globalThis.fetch;
  const origRO = globalThis.ResizeObserver;
  const origRAF = globalThis.requestAnimationFrame;
  const origCAF = globalThis.cancelAnimationFrame;
  const origPath2D = globalThis.Path2D;
  const origSetTimeout = globalThis.setTimeout;
  const origClearTimeout = globalThis.clearTimeout;

  const noop = () => {};
  const mockCtx = new Proxy({}, {
    get(_, prop) {
      if (prop === 'createPattern') return () => ({});
      if (prop === 'measureText') return () => ({width: 10});
      return noop;
    },
  });

  const nodes = new Map();
  const docListeners = new Map();
  const winListeners = new Map();
  const notices = [];
  const dialogs = [];
  const fetchCalls = [];
  let currentProjectId = '';

  const makeNode = (id = '') => {
    const handlers = new Map();
    const classes = new Set();
    const el = {
      id,
      hidden: false,
      disabled: false,
      checked: false,
      value: '',
      textContent: '',
      innerHTML: '',
      className: '',
      dataset: {},
      style: {},
      open: false,
      returnValue: '',
      parentElement: {clientWidth: 800, clientHeight: 600, getBoundingClientRect: () => ({left: 0, top: 0, width: 800, height: 600})},
      classList: {
        add: c => classes.add(c),
        remove: c => classes.delete(c),
        toggle(c, force) {
          const on = force === undefined ? !classes.has(c) : Boolean(force);
          if (on) classes.add(c); else classes.delete(c);
          return on;
        },
        contains: c => classes.has(c),
      },
      setAttribute() {},
      removeAttribute() {},
      click() {},
      append() {},
      remove() {
        const idx = toastHost.children.indexOf(this);
        if (idx >= 0) toastHost.children.splice(idx, 1);
      },
      getContext: () => mockCtx,
      getBoundingClientRect: () => ({left: 0, top: 0, width: 800, height: 600}),
      setPointerCapture: noop,
      releasePointerCapture: noop,
      showModal() { this.open = true; },
      close(val = '') {
        this.returnValue = val;
        this.open = false;
        this.emit('close');
      },
      addEventListener(type, fn) {
        if (!handlers.has(type)) handlers.set(type, []);
        handlers.get(type).push(fn);
      },
      removeEventListener(type, fn) {
        const list = handlers.get(type);
        if (!list) return;
        const idx = list.indexOf(fn);
        if (idx >= 0) list.splice(idx, 1);
      },
      emit(type, evt = {}) {
        for (const fn of [...(handlers.get(type) || [])]) fn(evt);
      },
      listener(type) {
        return (handlers.get(type) || [])[0];
      },
      querySelector(sel) {
        if (sel.startsWith('#')) return getNode(sel);
        if (sel === '[data-act="confirm"]') return this._confirmBtn;
        return null;
      },
      querySelectorAll() { return []; },
      _confirmBtn: {onclick: null},
    };
    return el;
  };

  const getNode = sel => {
    if (!nodes.has(sel)) nodes.set(sel, makeNode(sel.replace(/^#/, '')));
    return nodes.get(sel);
  };

  const root = makeNode('root');
  root.querySelector = sel => getNode(sel);
  root.querySelectorAll = () => [];

  globalThis.window = {
    devicePixelRatio: 1,
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, []);
      winListeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const list = winListeners.get(type);
      if (!list) return;
      const idx = list.indexOf(fn);
      if (idx >= 0) list.splice(idx, 1);
    },
    dispatchKey(keyName) {
      for (const fn of [...(winListeners.get('keydown') || [])]) {
        fn({key: keyName, preventDefault: noop, metaKey: false, ctrlKey: false, altKey: false, target: {closest: () => null}});
      }
    },
  };
  const toastHost = {
    children: [],
    get firstElementChild() { return this.children[0]; },
    append(node) {
      this.children.push(node);
      notices.push(node.innerHTML || node.textContent || '');
    },
  };
  globalThis.document = {
    documentElement: {dataset: {theme: 'light'}, getAttribute: () => 'light'},
    querySelector: sel => (sel === '#toasts' ? toastHost : null),
    body: {
      append(el) {
        if (String(el.className || '').includes('modal')) dialogs.push(el);
        else if (el.innerHTML) notices.push(el.innerHTML);
      },
    },
    createElement(tag) {
      const el = makeNode(tag);
      return el;
    },
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, []);
      docListeners.get(type).push(fn);
    },
    removeEventListener() {},
  };
  globalThis.ResizeObserver = class { observe() {} disconnect() {} };
  globalThis.requestAnimationFrame = () => 1;
  globalThis.cancelAnimationFrame = noop;
  globalThis.Path2D = class { moveTo() {} lineTo() {} closePath() {} };
  globalThis.setTimeout = (fn, ms) => (ms >= 1000 ? 0 : origSetTimeout(fn, ms));
  globalThis.clearTimeout = noop;
  globalThis.fetch = async (url, init = {}) => {
    const req = {
      url: String(url),
      method: init.method || 'GET',
      body: init.body ? JSON.parse(init.body) : null,
    };
    fetchCalls.push(req);
    const res = await fetchImpl(req);
    const status = res.status ?? 200;
    return {
      ok: status >= 200 && status < 300,
      status,
      headers: {get: () => 'application/json'},
      json: async () => res.data,
    };
  };

  const ac = new AbortController();
  const ctx = {
    root,
    params: new URLSearchParams('project=A'),
    presets: [],
    getTheme: () => 'light',
    pickDefaultProjectId: () => 'A',
    setProjectId(pid) { currentProjectId = pid; },
    async refresh() {},
  };
  const studio = mountStudio(ctx, ac.signal);

  const flush = async (n = 4) => {
    for (let i = 0; i < n; i++) await new Promise(r => setImmediate(r));
  };
  const restore = () => {
    ac.abort();
    studio.destroy();
    globalThis.window = origWindow;
    globalThis.document = origDoc;
    globalThis.fetch = origFetch;
    globalThis.ResizeObserver = origRO;
    globalThis.requestAnimationFrame = origRAF;
    globalThis.cancelAnimationFrame = origCAF;
    globalThis.Path2D = origPath2D;
    globalThis.setTimeout = origSetTimeout;
    globalThis.clearTimeout = origClearTimeout;
  };
  return {studio, root, getNode, notices, dialogs, fetchCalls, window: globalThis.window, flush, restore, getCurrentPid: () => currentProjectId};
}

function makeProjectData(pid, planId, {unplaced = [], locks = [], sheet = 1, x = 20} = {}) {
  const detail = {
    id: pid,
    name: `Project ${pid}`,
    width: 200,
    height: 100,
    margin: 5,
    gap: 2,
    sheets: 3,
    unit_price_m2: 100,
    allow_hole_nesting: true,
    active_job: null,
    parts: [{uid: 'u', name: 'Part U', width: 40, height: 20, area: 800, qty: 1, angles: [0, 90, 180, 270], holes_count: 0, asset: ''}],
  };
  const cv = {
    project_id: pid,
    plan_id: planId,
    revision: 1,
    stale: false,
    valid: true,
    errors: [],
    stock: {width: 200, height: 100, margin: 5, gap: 2, sheets_limit: 3, allow_hole_nesting: true},
    metrics: {sheets: 1, placed: 1, unplaced: unplaced.length, density: 0.2, usage: 0.1, waste: 100, hole_nested: 0, min_gap_mm: 2, material_cost: 2},
    per_sheet: [{sheet, count: 1, density: 0.2, usage: 0.1, right_free_mm: 50}],
    parts: {u: {name: 'Part U', width: 40, height: 20, asset_url: null}},
    placements: [{
      uid: 'u', copy: 1, sheet, x, y: 20, angle: 0, locked: locks.some(([u, c]) => u === 'u' && c === 1),
      outer: [[x, 20], [x + 40, 20], [x + 40, 40], [x, 40]], holes: [],
    }],
    unplaced,
    locks,
  };
  return {detail, cv};
}

test('file queue and quantity column reject bad cells without partial updates', () => {
  for (const name of ['a.SvG', 'b.dxf', 'c.Jpeg', 'd.Tiff']) assert.equal(fileIssue({name, size: 10}), '');
  assert.ok(fileIssue({name: 'a.svg', size: 0}));
  assert.ok(fileIssue({name: 'b.svg.zip', size: 10}));
  assert.ok(fileIssue({name: '.svg', size: 10}));
  for (const invalid of ['', 0, -2, true, '1.5', '2e3', '100001']) assert.throws(() => quantity(invalid));
  const rows = [{uid: 'b', qty: 2}, {uid: 'a', qty: 2}, {uid: 'c', qty: 2}];
  assert.throws(() => pasteQuantities(rows, 0, '5\n0\n10'));
  assert.throws(() => pasteQuantities(rows, 0, '5\n\n10'));
  assert.throws(() => pasteQuantities(rows, 0, '\n15'));
  assert.throws(() => pasteQuantities(rows, 0, '5\t4'));
  assert.throws(() => pasteQuantities(rows, 2, '5\n6'));
  assert.deepEqual(batchQuantities(rows), {qty: 2});
  pasteQuantities(rows, 1, '5\r\n100000\r\n');
  assert.deepEqual(batchQuantities(rows), {quantities: {b: 2, a: 5, c: 100000}});
});

test('appending drawings with an invalid uniform draft keeps the queue and reports the error', () => {
  const fields = new Map();
  const form = {querySelector: key => {
    if (!fields.has(key)) fields.set(key, {
      value: '', validity: {valid: true}, reportValidity() { return this.validity.valid; },
      setCustomValidity(msg) { this.validity.valid = !msg; },
    });
    return fields.get(key);
  }};
  const rows = [];
  const append = bindQuantityTable(form, rows, {files: true});
  append([{name: 'a.svg', size: 20}]);
  const fill = form.querySelector('#qty-all');
  fill.value = '1e2';
  fill.oninput();
  append([{name: 'b.svg', size: 32}]);
  assert.equal(fill.validity.valid, false);
  assert.deepEqual(rows.map(v => v.qty), [1, 1]);
  fill.value = '100';
  fill.oninput();
  assert.equal(fill.validity.valid, true);
  assert.deepEqual(rows.map(v => v.qty), [100, 100]);
});

test('mixed order search supports ids, dimension separators, reverse orientation and safe selection', () => {
  const parts = [
    {uid: 'A-100', name: '侧板', width: 80, height: 40, holes_count: 2},
    {uid: 'T02', name: '侧板 B', width: 50.55, height: 66, asset: 'b.jpg'},
    {uid: 'U03', name: '50 mm 垫片', width: 80, height: 400},
  ];
  const picked = new Set(['A-100', 'T02', 'removed']);
  const find = (s, f = 'all') => filterParts(parts, s, f, new Map([['U03', 1]]), picked);
  for (const s of ['a-100', '侧板 Ａ-100', '40 X 80', '80×40 mm', '80*40']) {
    assert.deepEqual(find(s), [parts[0]]);
  }
  assert.deepEqual(find('侧板', 'holes'), [parts[0]]);
  assert.deepEqual(find('', 'image'), [parts[1]]);
  assert.deepEqual(find('50.55×66'), [parts[1]]);
  assert.deepEqual(find('50 mm 垫片'), [parts[2]]);
  assert.deepEqual(find('', 'unplaced'), [parts[2]]);
  const visible = find('侧板 b');
  const {valid, hidden, targets} = selectionInfo(parts, visible, picked);
  assert.equal(hidden, 1);
  assert.deepEqual([...valid], ['A-100', 'T02']);
  assert.deepEqual(targets, ['T02']);
  assert.deepEqual(find('', 'selected'), parts.slice(0, 2));
});

test('focus stays above or beside inspector, Y-up, with proportional wheel deltas', () => {
  for (const [w, h] of [[550, 640], [1100, 420]]) {
    const {ox, oy, scale} = focusCamera([400, 20, 600, 130], {height: 800}, w, h, {width: 288, height: 292});
    const x = ox + 400 * scale, y = oy + (800 - 20) * scale;
    assert.ok(x > 40 && ox + 600 * scale < w);
    assert.ok(y < h && oy + (800 - 130) * scale > 25);
    assert.ok(x > 300 || y < h - 304);
  }
  assert.equal(wheelFactor(0, 0), 1);
  assert.ok(wheelFactor(-100, 0) > wheelFactor(-2, 0));
  assert.ok(Math.abs(wheelFactor(2, 1) * wheelFactor(-64, 0) - 1) < 1e-10);
});

test('studio copy navigation and sheet buttons follow physical sheets and restore camera', async () => {
  const {detail, cv} = makeProjectData('A', 'p1');
  const copy = {...cv.placements[0], copy: 2, sheet: 3, locked: true};
  cv.per_sheet.push({...cv.per_sheet[0], sheet: 3});
  cv.placements.unshift(copy);
  cv.locks = [['u', 2]];
  detail.parts[0].qty = 2;
  assert.deepEqual(copiesOf(cv.placements, 'u').map(v => v.sheet), [1, 3]);
  assert.equal(cv.placements[0].sheet, 3);
  const h = makeStudioHarness(async req => ({data: req.url.endsWith('/canvas') ? cv : detail}));
  try {
    await h.flush();
    const label = h.getNode('#btn-zoom-fit');
    const full = label.textContent;
    h.getNode('#btn-zoom-in').onclick();
    const zoom = label.textContent;
    assert.notEqual(zoom, full);
    h.window.dispatchKey('PageDown');
    assert.equal(label.textContent, full);
    assert.equal(h.getNode('#btn-sheet-next').disabled, true);
    h.getNode('#btn-sheet-prev').onclick();
    assert.equal(label.textContent, zoom);
    h.getNode('#bom-list').emit('click', {target: {closest: s => s === '[data-bom-uid]' ? {dataset: {bomUid: 'u'}} : null}});
    const box = h.getNode('#sel-inspector');
    assert.match(box.innerHTML, /Part U #1/);
    box.emit('click', {target: {closest: s => s === '[data-sel-copy]' ? {dataset: {selCopy: '1'}} : null}});
    assert.match(box.innerHTML, /Part U #2/);
    assert.match(box.innerHTML, /已锁定/);
    assert.match(box.innerHTML, /id="sel-x"[^>]*disabled/);
    assert.ok(h.fetchCalls.every(r => r.method === 'GET'));
  } finally { h.restore(); }
});

test('quantity step uses pending inline value, not the old project quantity', async () => {
  const {detail, cv} = makeProjectData('A', 'p1');
  const first = deferred();
  const h = makeStudioHarness(async req => {
    if (req.method === 'PATCH') {
      if (req.body.qty === 15) await first.promise;
      detail.parts[0].qty = req.body.qty;
    }
    return {data: req.url.endsWith('/canvas') ? cv : detail};
  });
  try {
    await h.flush();
    const list = h.getNode('#bom-list');
    const input = {
      value: '15', defaultValue: '1', dataset: {qtyInput: 'u'},
      reportValidity: () => true, closest: s => s === '[data-qty-input]' ? input : null,
    };
    const step = {dataset: {qtyDelta: '1'}, closest: s => {
      if (s === '[data-qty-uid]') return {querySelector: () => input};
      return s === '[data-qty-delta]' ? step : null;
    }};
    list.emit('change', {target: input});
    list.emit('click', {target: step, stopPropagation() {}});
    await h.flush();
    const writes = () => h.fetchCalls.filter(r => r.method === 'PATCH').map(r => r.body.qty);
    assert.deepEqual(writes(), [15]);
    first.resolve();
    await h.flush();
    assert.deepEqual(writes(), [15, 16]);
    assert.equal(h.getNode('#bom-count').textContent, '1 种 · 16 件');
  } finally { h.restore(); }
});

test('two failed inline saves restore the confirmed count and allow retry', async () => {
  const {detail, cv} = makeProjectData('A', 'p1');
  const attempts = [];
  const h = makeStudioHarness(async req => {
    if (req.method === 'PATCH') {
      attempts.push(req.body.qty);
      if (attempts.length <= 2) return {status: 422, data: {detail: '未保存'}};
      detail.parts[0].qty = req.body.qty;
    }
    return {data: req.url.endsWith('/canvas') ? cv : detail};
  });
  try {
    await h.flush();
    const input = {
      value: '1', defaultValue: '1', dataset: {qtyInput: 'u'}, isConnected: true,
      reportValidity: () => true, closest: s => s === '[data-qty-input]' ? input : null,
    };
    function send(value) {
      input.value = value;
      h.getNode('#bom-list').emit('change', {target: input});
    }
    send('5');
    send('6');
    await h.flush(8);
    assert.deepEqual([input.value, input.defaultValue], ['1', '1']);
    send('5');
    await h.flush();
    assert.deepEqual(attempts, [5, 6, 5]);
    assert.equal(h.getNode('#bom-count').textContent, '1 种 · 5 件');
  } finally { h.restore(); }
});

test('studio Escape cancels before pointerup and Ctrl drag only moves along one axis', async () => {
  const {detail, cv} = makeProjectData('A', 'p1');
  const h = makeStudioHarness(async req => ({data: req.url.endsWith('/A') ? detail : cv}));
  try {
    await h.flush();
    const el = h.getNode('#studio-canvas');
    const point = {pointerId: 1, clientX: 198, clientY: 377, button: 0};
    const move = {...point, clientX: 222, clientY: 384, ctrlKey: true};
    el.emit('pointerdown', point);
    el.emit('pointermove', move);
    h.window.dispatchKey('Escape');
    el.emit('pointerup', move);
    await h.flush();
    const writes = () => h.fetchCalls.filter(v => v.url.endsWith('/transform'));
    assert.equal(writes().length, 0);
    el.emit('pointerdown', point);
    el.emit('pointermove', move);
    el.emit('pointerup', move);
    await h.flush();
    assert.equal(writes().length, 1);
    assert.equal(writes()[0].body.dy, 0);
    assert.ok(writes()[0].body.dx > 0);
    assert.equal(writes()[0].body.snap, false);
  } finally { h.restore(); }
});

test('H1 & H2 & L3: mountStudio blocks stale project export/WS, clears confirmation on plan change, and deduplicates job_done WS', async () => {
  const bDet = deferred();
  const bCv = deferred();
  let curA = makeProjectData('A', 'P0', {unplaced: [{uid: 'u', copy: 2, reason: 'full'}]});
  const curB = makeProjectData('B', 'PB');
  const h = makeStudioHarness(async req => {
    if (req.url === '/api/v1/projects/A') return {data: curA.detail};
    if (req.url === '/api/v1/projects/A/canvas') return {data: curA.cv};
    if (req.url === '/api/v1/projects/B') return {data: await bDet.promise};
    if (req.url === '/api/v1/projects/B/canvas') return {data: await bCv.promise};
    if (req.url === '/api/v1/projects/A/placements/transform') {
      curA = makeProjectData('A', 'P1', {unplaced: [{uid: 'u', copy: 2, reason: 'full'}], x: 30});
      return {data: curA.cv};
    }
    if (req.url.endsWith('/exports')) return {data: {download_url: '/dl', filename: 'x.pdf', sha256: '0123456789'}};
    throw new Error(`unexpected fetch: ${req.url}`);
  });
  const makeBtn = dataset => ({
    disabled: false,
    dataset,
    setAttribute() {},
    removeAttribute() {},
  });
  try {
    await h.flush();
    // Confirm partial export on A/P0
    h.getNode('#export-body').emit('change', {target: {id: 'chk-partial-export', checked: true}});
    // H2: rotate to P1 then switch back to P0 -> confirmation must NOT resurrect
    const canvas = h.getNode('#studio-canvas');
    // Select item at world (40,30) -> screen (198,377) on 800x600 host
    canvas.emit('pointerdown', {pointerId: 1, button: 0, clientX: 198, clientY: 377});
    canvas.emit('pointerup', {pointerId: 1, clientX: 198, clientY: 377});
    h.getNode('#sel-inspector').emit('click', {target: {closest: sel => sel === '[data-sel-angle]' ? makeBtn({selAngle: '90'}) : null}});
    await h.flush();
    // Switch back to P0 via WS project_updated
    curA = makeProjectData('A', 'P0', {unplaced: [{uid: 'u', copy: 2, reason: 'full'}]});
    h.studio.update('ws', {kind: 'project_updated', project_id: 'A', plan_id: 'P0'});
    await h.flush();
    // Click PDF export -> must pop confirmBox instead of exporting directly
    h.getNode('#export-body').emit('click', {target: {closest: sel => sel === '[data-export-fmt]' ? makeBtn({exportFmt: 'pdf'}) : null}});
    await h.flush();
    assert.equal(h.fetchCalls.filter(c => c.url.endsWith('/exports')).length, 0);
    assert.equal(h.dialogs.length, 1, 'P0 confirmation must not resurrect after P0 -> P1 -> P0');
    h.dialogs[0].close('');
    await h.flush();

    // Re-confirm on P0, then switch to B while B is still loading (H1)
    h.getNode('#export-body').emit('change', {target: {id: 'chk-partial-export', checked: true}});
    h.studio.update('project_switched', 'B');
    const callsBefore = h.fetchCalls.length;
    h.studio.update('ws', {kind: 'project_updated', project_id: 'A', plan_id: 'P99'});
    h.getNode('#export-body').emit('click', {target: {closest: sel => sel === '[data-export-fmt]' ? makeBtn({exportFmt: 'pdf'}) : null}});
    await h.flush();
    assert.equal(h.fetchCalls.length, callsBefore, 'must ignore A WS and block A export while B loads');

    // Finish loading B, test L3 job_done(activated:false) deduplication
    bDet.resolve(curB.detail);
    bCv.resolve(curB.cv);
    await h.flush();
    const callsBeforeJob = h.fetchCalls.length;
    h.studio.update('ws', {kind: 'job_done', project_id: 'B', plan_id: 'PB_NEW', activated: false, job: {project_id: 'B', status: 'completed', plan_id: 'PB_NEW'}});
    h.studio.update('ws', {kind: 'project_updated', project_id: 'B', plan_id: 'PB_NEW', activated: false});
    await h.flush();
    assert.equal(h.fetchCalls.length - callsBeforeJob, 2, 'must reload B only once for job_done + duplicate project_updated');
    assert.ok(h.notices.some(n => n.includes('未覆盖当前画布')));
  } finally {
    h.restore();
  }
});

test('H3 & H4 & M2 & M3: mountStudio serializes edits, blocks mid-drag lock submit, keeps sheet switch, and clears removed selection', async () => {
  const move1 = deferred();
  let curA = makeProjectData('A', 'P0', {sheet: 1, x: 20});
  curA.cv.per_sheet = [{sheet: 1, count: 1, density: 0.2, usage: 0.1, right_free_mm: 50}, {sheet: 3, count: 0, density: 0, usage: 0, right_free_mm: 190}];
  let transformCount = 0;
  const h = makeStudioHarness(async req => {
    if (req.url === '/api/v1/projects/A') return {data: curA.detail};
    if (req.url === '/api/v1/projects/A/canvas') return {data: curA.cv};
    if (req.url === '/api/v1/projects/A/placements/transform') {
      transformCount += 1;
      if (transformCount === 1) return move1.promise;
      return {status: 422, data: {detail: '旋转失败'}};
    }
    if (req.url === '/api/v1/projects/A/locks') {
      return {data: {locks: [['u', 1]]}};
    }
    throw new Error(`unexpected fetch: ${req.url}`);
  });
  try {
    await h.flush();
    const canvas = h.getNode('#studio-canvas');
    // Select item on sheet 1 at world (40,30) -> screen (198,377) on 800x600 host
    canvas.emit('pointerdown', {pointerId: 1, button: 0, clientX: 198, clientY: 377});
    canvas.emit('pointerup', {pointerId: 1, clientX: 198, clientY: 377});

    // H3: start edit 1 (slow) and queue edit 2 (fails) -> error MUST be surfaced
    h.getNode('#sel-inspector').emit('click', {target: {closest: sel => sel === '[data-sel-angle]' ? {dataset: {selAngle: '90'}} : null}});
    h.getNode('#sel-inspector').emit('click', {target: {closest: sel => sel === '[data-sel-angle]' ? {dataset: {selAngle: '180'}} : null}});
    // M2: switch to sheet 3 while edit 1 is in flight
    h.getNode('#sheet-strip').emit('click', {target: {closest: sel => sel === '[data-sheet]' ? {dataset: {sheet: '3'}} : null}});
    const p1 = makeProjectData('A', 'P1', {sheet: 1, x: 30});
    p1.cv.per_sheet = curA.cv.per_sheet;
    curA = p1;
    move1.resolve({data: p1.cv});
    await h.flush();
    assert.ok(h.notices.some(n => n.includes('旋转失败')), 'queued failing edit must surface error');
    assert.ok(h.getNode('#sheet-strip').innerHTML.includes('active" data-sheet="3"'), 'must preserve user sheet 3 switch');

    // M3: placement no longer on sheet 3 -> pressing L must NOT send lock toggle
    const lockCallsBefore = h.fetchCalls.filter(c => c.url.endsWith('/locks')).length;
    h.window.dispatchKey('l');
    await h.flush();
    assert.equal(h.fetchCalls.filter(c => c.url.endsWith('/locks')).length, lockCallsBefore, 'L must not toggle hidden removed selection');

    // H4: start drag on sheet 1, lock via L mid-drag, then pointerup -> must NOT submit transform
    h.getNode('#sheet-strip').emit('click', {target: {closest: sel => sel === '[data-sheet]' ? {dataset: {sheet: '1'}} : null}});
    canvas.emit('pointerdown', {pointerId: 5, button: 0, clientX: 198, clientY: 377});
    h.window.dispatchKey('l');
    await h.flush();
    assert.ok(h.fetchCalls.some(c => c.url.endsWith('/locks')), 'part must be locked mid-drag before pointerup');
    const transformsBefore = h.fetchCalls.filter(c => c.url.endsWith('/placements/transform')).length;
    canvas.emit('pointermove', {pointerId: 5, clientX: 258, clientY: 377, shiftKey: false, altKey: false});
    canvas.emit('pointerup', {pointerId: 5, clientX: 258, clientY: 377, altKey: false});
    await h.flush();
    assert.equal(h.fetchCalls.filter(c => c.url.endsWith('/placements/transform')).length, transformsBefore, 'mid-drag lock must prevent transform submit');
  } finally {
    h.restore();
  }
});

test('Final review: M1 strict canvas identity/unplaced and M5 suppresses download after dialog closes', async () => {
  const stock = {width: 500, height: 400, margin: 5, gap: 2, sheets_limit: 2, allow_hole_nesting: true, unit_price_m2: 100};
  const planA = {id: 'pa', project_id: 'p1', revision: 1, stale: false, metrics: {unplaced: 0, material_cost: 20}};
  const planB = {id: 'pb', project_id: 'p1', revision: 1, stale: false, metrics: {unplaced: 0, material_cost: 20}};
  const cvA = {project_id: 'p1', plan_id: 'pa', stale: false, stock, metrics: {unplaced: 0, material_cost: 20}, unplaced: []};
  const cvB = {project_id: 'p1', plan_id: 'pb', stale: false, stock, metrics: {unplaced: 0, material_cost: 20}, unplaced: []};

  assert.equal(evaluateR07Comparison(planA, planB, cvA, {...cvB, plan_id: null}).eligible, false);
  const cvBNoPlan = {...cvB};
  delete cvBNoPlan.plan_id;
  assert.equal(evaluateR07Comparison(planA, planB, cvA, cvBNoPlan).eligible, false);
  assert.equal(evaluateR07Comparison(planA, planB, cvA, {...cvB, metrics: {unplaced: '1', material_cost: 20}}).eligible, false);
  assert.equal(evaluateR07Comparison(planA, planB, cvA, {...cvB, unplaced: 'bad'}).eligible, false);

  // M5: closing export modal while POST is in flight suppresses download
  const origDoc = globalThis.document;
  const origFetch = globalThis.fetch;
  const origSetTimeout = globalThis.setTimeout;
  const origClearTimeout = globalThis.clearTimeout;
  const postDef = deferred();
  const dialogs = [];
  let downloadClicks = 0;
  const toastHost = {children: [], get firstElementChild() { return this.children[0]; }, append(n) { this.children.push(n); }};
  globalThis.setTimeout = (fn, ms) => (ms >= 1000 ? 0 : origSetTimeout(fn, ms));
  globalThis.clearTimeout = () => {};
  globalThis.document = {
    body: {append(el) { if (String(el.className || '').includes('modal')) dialogs.push(el); }},
    querySelector: sel => (sel === '#toasts' ? toastHost : null),
    createElement(tag) {
      const handlers = new Map();
      return {
        className: '', innerHTML: '', returnValue: '', open: false, dataset: {},
        setAttribute() {}, removeAttribute() {},
        click() { if (tag === 'a') downloadClicks += 1; },
        addEventListener(t, fn) { if (!handlers.has(t)) handlers.set(t, []); handlers.get(t).push(fn); },
        removeEventListener() {},
        emit(t, e = {}) { for (const fn of (handlers.get(t) || [])) fn(e); },
        showModal() { this.open = true; },
        close() { this.open = false; this.emit('close'); },
        remove() {},
        querySelector() { return null; },
      };
    },
  };
  globalThis.fetch = async () => {
    const data = await postDef.promise;
    return {ok: true, status: 200, headers: {get: () => 'application/json'}, json: async () => data};
  };
  try {
    openExportPlanModal({pid: 'p1', plan: {id: 'pl1', label: 'A', metrics: {unplaced: 0}}});
    const dlg = dialogs[0];
    const btn = {disabled: false, dataset: {pfmt: 'pdf'}, setAttribute() {}, removeAttribute() {}};
    dlg.emit('click', {target: {closest: sel => (sel === '[data-pfmt]' ? btn : null)}});
    await new Promise(r => setImmediate(r));
    dlg.close();
    postDef.resolve({download_url: '/dl', filename: 'x.pdf'});
    await new Promise(r => setImmediate(r));
    await new Promise(r => setImmediate(r));
    assert.equal(downloadClicks, 0, 'must not trigger download after export modal closed');
  } finally {
    globalThis.document = origDoc;
    globalThis.fetch = origFetch;
    globalThis.setTimeout = origSetTimeout;
    globalThis.clearTimeout = origClearTimeout;
  }
});

test('Final review: H3 NestCanvas preserves newer pendingMove token when older edit settles', () => {
  const origWindow = globalThis.window;
  const origDoc = globalThis.document;
  const origRO = globalThis.ResizeObserver;
  const origRAF = globalThis.requestAnimationFrame;
  const origCAF = globalThis.cancelAnimationFrame;
  const origPath2D = globalThis.Path2D;
  const noop = () => {};
  const listeners = new Map();
  const mockCtx = new Proxy({}, {
    get(_, prop) {
      if (prop === 'createPattern') return () => ({});
      if (prop === 'measureText') return () => ({width: 10});
      return noop;
    },
  });
  const mockCanvas = {
    width: 600, height: 400, style: {},
    parentElement: {clientWidth: 600, clientHeight: 400, getBoundingClientRect: () => ({left: 0, top: 0, width: 600, height: 400})},
    getContext: () => mockCtx,
    getBoundingClientRect: () => ({left: 0, top: 0, width: 600, height: 400}),
    addEventListener: (t, fn) => listeners.set(t, fn),
    removeEventListener: t => listeners.delete(t),
    setPointerCapture: noop, releasePointerCapture: noop,
  };
  globalThis.window = {devicePixelRatio: 1, addEventListener: noop, removeEventListener: noop};
  globalThis.document = {
    documentElement: {dataset: {theme: 'light'}, getAttribute: () => 'light'},
    createElement: () => ({width: 0, height: 0, getContext: () => mockCtx}),
  };
  globalThis.ResizeObserver = class { observe() {} disconnect() {} };
  globalThis.requestAnimationFrame = () => 1;
  globalThis.cancelAnimationFrame = noop;
  globalThis.Path2D = class { moveTo() {} lineTo() {} closePath() {} };
  try {
    const metas = [];
    const nc = new NestCanvas(mockCanvas, {onTransform: (_p, m) => metas.push(m)});
    const payload = {
      project_id: 'A', plan_id: 'P0',
      stock: {width: 200, height: 100, margin: 5, gap: 2},
      parts: {u: {name: 'part', width: 40, height: 20}},
      placements: [{uid: 'u', copy: 1, sheet: 1, x: 20, y: 20, angle: 0, locked: false, outer: [[20, 20], [60, 20], [60, 40], [20, 40]], holes: []}],
      locks: [], per_sheet: [{sheet: 1, density: 0.1}],
    };
    nc.setData(payload, 1, {fit: true});
    const [sx, sy] = nc.worldToScreen(40, 30);
    listeners.get('pointerdown')({pointerId: 1, button: 0, clientX: sx, clientY: sy});
    listeners.get('pointermove')({pointerId: 1, clientX: sx + 10 * nc.scale, clientY: sy, shiftKey: false, altKey: false});
    listeners.get('pointerup')({pointerId: 1, clientX: sx + 10 * nc.scale, clientY: sy, altKey: false});
    listeners.get('pointerdown')({pointerId: 2, button: 0, clientX: sx, clientY: sy});
    listeners.get('pointermove')({pointerId: 2, clientX: sx + 20 * nc.scale, clientY: sy, shiftKey: false, altKey: false});
    listeners.get('pointerup')({pointerId: 2, clientX: sx + 20 * nc.scale, clientY: sy, altKey: false});
    assert.deepEqual(metas.map(m => m.token), [1, 2]);
    assert.equal(nc._pendingMove?.token, 2);
    nc.setData({...payload, plan_id: 'P1'}, 1, {settledToken: 1, source: 'local_edit'});
    assert.equal(nc._pendingMove?.token, 2, 'settling token 1 must preserve pending move token 2');
    nc.setData({...payload, plan_id: 'P2'}, 1, {settledToken: 2, source: 'local_edit'});
    assert.equal(nc._pendingMove, null, 'settling token 2 must clear pending move');
    nc.destroy();
  } finally {
    globalThis.window = origWindow;
    globalThis.document = origDoc;
    globalThis.ResizeObserver = origRO;
    globalThis.requestAnimationFrame = origRAF;
    globalThis.cancelAnimationFrame = origCAF;
    globalThis.Path2D = origPath2D;
  }
});

test('Final review: H4 cancels drag on external same-pose plan switch and double-tap R sends [90, 180]', async () => {
  const rot1 = deferred();
  let curA = makeProjectData('A', 'P0', {sheet: 1, x: 20});
  const anglesSent = [];
  const h = makeStudioHarness(async req => {
    if (req.url === '/api/v1/projects/A') return {data: curA.detail};
    if (req.url === '/api/v1/projects/A/canvas') return {data: curA.cv};
    if (req.url === '/api/v1/projects/A/placements/transform') {
      anglesSent.push(req.body.angle);
      if (anglesSent.length === 1) return rot1.promise;
      const p2 = makeProjectData('A', 'P3', {sheet: 1, x: 20});
      p2.cv.placements[0].angle = req.body.angle;
      curA = p2;
      return {data: p2.cv};
    }
    throw new Error(`unexpected fetch: ${req.url}`);
  });
  try {
    await h.flush();
    const canvas = h.getNode('#studio-canvas');
    // H4: start drag on P0, receive external WS switch to P1 with identical pose -> must cancel drag
    canvas.emit('pointerdown', {pointerId: 1, button: 0, clientX: 198, clientY: 377});
    curA = makeProjectData('A', 'P1', {sheet: 1, x: 20});
    h.studio.update('ws', {kind: 'project_updated', project_id: 'A', plan_id: 'P1'});
    await h.flush();
    canvas.emit('pointermove', {pointerId: 1, clientX: 258, clientY: 377, shiftKey: false, altKey: false});
    canvas.emit('pointerup', {pointerId: 1, clientX: 258, clientY: 377, altKey: false});
    await h.flush();
    assert.equal(anglesSent.length, 0, 'external plan switch with same pose must cancel active drag');

    // H3: select item and press R twice rapidly -> must send [90, 180] sequentially
    canvas.emit('pointerdown', {pointerId: 2, button: 0, clientX: 198, clientY: 377});
    canvas.emit('pointerup', {pointerId: 2, clientX: 198, clientY: 377});
    h.window.dispatchKey('r');
    h.window.dispatchKey('r');
    await h.flush();
    const p2 = makeProjectData('A', 'P2', {sheet: 1, x: 20});
    p2.cv.placements[0].angle = 90;
    curA = p2;
    rot1.resolve({data: p2.cv});
    await h.flush();
    assert.deepEqual(anglesSent, [90, 180], 'rapid double-tap R must compute second angle from updated plan');
  } finally {
    h.restore();
  }
});

test('Final review: H2 rapid P0->P1->P0 clears confirmation, H3 isolates project editScope, and H1 ignores late solve response', async () => {
  const moveA = deferred();
  const solveA = deferred();
  let curA = makeProjectData('A', 'P0', {unplaced: [{uid: 'u', copy: 2, reason: 'full'}]});
  let curB = makeProjectData('B', 'PB0');
  curB.detail.active_job = {id: 'jB', job_id: 'jB', project_id: 'B', status: 'running', progress: 0.4, stage: '运行中', elapsed_s: 1};
  let bCanvasFetches = 0;
  const h = makeStudioHarness(async req => {
    if (req.url === '/api/v1/projects/A') return {data: curA.detail};
    if (req.url === '/api/v1/projects/A/canvas') return {data: curA.cv};
    if (req.url === '/api/v1/projects/A/placements/transform') return moveA.promise;
    if (req.url === '/api/v1/projects/A/solve') return solveA.promise;
    if (req.url === '/api/v1/projects/B') return {data: curB.detail};
    if (req.url === '/api/v1/projects/B/canvas') { bCanvasFetches += 1; return {data: curB.cv}; }
    if (req.url.endsWith('/exports')) return {data: {download_url: '/dl', filename: 'x.pdf', sha256: '0123456789'}};
    throw new Error(`unexpected fetch: ${req.url}`);
  });
  const makeBtn = dataset => ({disabled: false, dataset, setAttribute() {}, removeAttribute() {}});
  try {
    await h.flush();
    // H2: confirm partial export on P0, fire rapid WS P1 then P0 -> confirmation must be invalidated
    h.getNode('#export-body').emit('change', {target: {id: 'chk-partial-export', checked: true}});
    h.studio.update('ws', {kind: 'project_updated', project_id: 'A', plan_id: 'P1'});
    h.studio.update('ws', {kind: 'project_updated', project_id: 'A', plan_id: 'P0'});
    await h.flush();
    h.getNode('#export-body').emit('click', {target: {closest: sel => (sel === '[data-export-fmt]' ? makeBtn({exportFmt: 'pdf'}) : null)}});
    await h.flush();
    assert.equal(h.fetchCalls.filter(c => c.url.endsWith('/exports')).length, 0);
    assert.equal(h.dialogs.length, 1, 'rapid P0->P1->P0 must clear confirmation and prompt again');
    h.dialogs[0].close('');
    await h.flush();

    // Queue slow edit AND slow solve on Project A, then switch to Project B
    const canvas = h.getNode('#studio-canvas');
    canvas.emit('pointerdown', {pointerId: 1, button: 0, clientX: 198, clientY: 377});
    canvas.emit('pointerup', {pointerId: 1, clientX: 198, clientY: 377});
    h.getNode('#sel-inspector').emit('click', {target: {closest: sel => (sel === '[data-sel-angle]' ? makeBtn({selAngle: '90'}) : null)}});
    h.getNode('#btn-solve').onclick({currentTarget: makeBtn({})});
    h.studio.update('project_switched', 'B');
    await h.flush();
    assert.equal(h.getNode('#job-strip').hidden, false);
    assert.equal(h.getNode('#job-stage').textContent, '运行中');

    // H3: B1 WS update must reload B immediately even though A's edit is still in flight
    const beforeB = bCanvasFetches;
    curB = makeProjectData('B', 'PB1');
    curB.detail.active_job = {id: 'jB', job_id: 'jB', project_id: 'B', status: 'running', progress: 0.4, stage: '运行中', elapsed_s: 1};
    h.studio.update('ws', {kind: 'project_updated', project_id: 'B', plan_id: 'PB1'});
    await h.flush();
    assert.equal(bCanvasFetches, beforeB + 1, 'A edit queue must not swallow B WS update');

    // H1: late solve & transform responses from A must not overwrite B's active job
    solveA.resolve({data: {id: 'jA', job_id: 'jA', project_id: 'A', status: 'queued', progress: 0, stage: '排队中', elapsed_s: 0}});
    moveA.resolve({data: makeProjectData('A', 'P2').cv});
    await h.flush();
    assert.equal(h.getNode('#job-strip').hidden, false, 'late A solve response must not hide B job strip');
    assert.equal(h.getNode('#job-stage').textContent, '运行中', 'late A solve response must not overwrite B job stage');
  } finally {
    h.restore();
  }
});
