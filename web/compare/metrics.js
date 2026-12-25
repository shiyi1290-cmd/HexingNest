/**
 * Pure comparison math and R07 savings eligibility rules.
 * Zero DOM dependency so it can be unit-tested directly in Node.
 */

export function ratioToPct(ratio) {
  if (ratio == null || !Number.isFinite(+ratio)) return 0;
  const raw = +ratio;
  return Math.abs(raw) <= 1.0001 ? raw * 100 : raw;
}

export function deltaFmt(val, unit = '', digits = 1, invertGood = false) {
  if (val == null || !Number.isFinite(val)) return {text: '—', cls: ''};
  if (Math.abs(val) < 1e-4) return {text: `0${unit}`, cls: ''};
  const sign = val > 0 ? '+' : '';
  const str = digits === 0 ? `${sign}${Math.round(val)}${unit}` : `${sign}${val.toFixed(digits)}${unit}`;
  const isGood = invertGood ? val < 0 : val > 0;
  return {text: str, cls: isGood ? 'better' : 'worse'};
}

export function wasteDeltaCm2(wasteA, wasteB) {
  return ((wasteB ?? 0) - (wasteA ?? 0)) / 100;
}

function isValidStock(stock) {
  return Boolean(stock
    && typeof stock.width === 'number' && Number.isFinite(stock.width) && stock.width > 0
    && typeof stock.height === 'number' && Number.isFinite(stock.height) && stock.height > 0
    && typeof stock.margin === 'number' && Number.isFinite(stock.margin) && stock.margin >= 0
    && typeof stock.gap === 'number' && Number.isFinite(stock.gap) && stock.gap >= 0
    && Number.isInteger(stock.sheets_limit) && stock.sheets_limit >= 1
    && typeof stock.allow_hole_nesting === 'boolean');
}

export function evaluateR07Comparison(planA, planB, canvasDataA, canvasDataB) {
  const mA = planA?.metrics || null;
  const mB = planB?.metrics || null;
  if (!planA || !planB || !mA || !mB) {
    return {eligible: false, status: 'incomplete', saved: null, costA: null, costB: null, revision: null, reasons: []};
  }

  const pidMismatchA = Boolean(planA.project_id && canvasDataA?.project_id && planA.project_id !== canvasDataA.project_id);
  const pidMismatchB = Boolean(planB.project_id && canvasDataB?.project_id && planB.project_id !== canvasDataB.project_id);
  const planIdMismatchA = Boolean(planA.id && canvasDataA?.plan_id && planA.id !== canvasDataA.plan_id);
  const planIdMismatchB = Boolean(planB.id && canvasDataB?.plan_id && planB.id !== canvasDataB.plan_id);
  const missingCanvasIdA = Boolean(canvasDataA && (!canvasDataA.project_id || (('plan_id' in canvasDataA || planA.id) && !canvasDataA.plan_id)));
  const missingCanvasIdB = Boolean(canvasDataB && (!canvasDataB.project_id || (('plan_id' in canvasDataB || planB.id) && !canvasDataB.plan_id)));
  const pidA = planA.project_id || canvasDataA?.project_id || '';
  const pidB = planB.project_id || canvasDataB?.project_id || '';
  const sameProject = Boolean(pidA && pidB && pidA === pidB
    && !pidMismatchA && !pidMismatchB && !planIdMismatchA && !planIdMismatchB
    && !missingCanvasIdA && !missingCanvasIdB);

  const hasUnplacedCounts = Number.isInteger(mA.unplaced) && Number.isInteger(mB.unplaced);
  const invalidCvUnplacedA = Boolean(canvasDataA?.metrics && 'unplaced' in canvasDataA.metrics
    && (!Number.isInteger(canvasDataA.metrics.unplaced) || canvasDataA.metrics.unplaced !== mA.unplaced));
  const invalidCvListA = Boolean(canvasDataA && 'unplaced' in canvasDataA
    && (!Array.isArray(canvasDataA.unplaced) || canvasDataA.unplaced.length !== mA.unplaced));
  const invalidCvUnplacedB = Boolean(canvasDataB?.metrics && 'unplaced' in canvasDataB.metrics
    && (!Number.isInteger(canvasDataB.metrics.unplaced) || canvasDataB.metrics.unplaced !== mB.unplaced));
  const invalidCvListB = Boolean(canvasDataB && 'unplaced' in canvasDataB
    && (!Array.isArray(canvasDataB.unplaced) || canvasDataB.unplaced.length !== mB.unplaced));
  const unplacedMismatchA = hasUnplacedCounts && (invalidCvUnplacedA || invalidCvListA);
  const unplacedMismatchB = hasUnplacedCounts && (invalidCvUnplacedB || invalidCvListB);
  const unpA = hasUnplacedCounts ? mA.unplaced : null;
  const unpB = hasUnplacedCounts ? mB.unplaced : null;
  const zeroUnplaced = hasUnplacedCounts && !unplacedMismatchA && !unplacedMismatchB && unpA === 0 && unpB === 0;
  const staleA = Boolean(planA.stale || canvasDataA?.stale);
  const staleB = Boolean(planB.stale || canvasDataB?.stale);
  const sA = canvasDataA?.stock;
  const sB = canvasDataB?.stock;
  const sameStock = isValidStock(sA) && isValidStock(sB)
    && sA.width === sB.width && sA.height === sB.height
    && sA.margin === sB.margin && sA.gap === sB.gap
    && sA.sheets_limit === sB.sheets_limit
    && sA.allow_hole_nesting === sB.allow_hole_nesting;
  const hasRevs = planA.revision != null && planB.revision != null;
  const sameRev = hasRevs && planA.revision === planB.revision;

  const hasCvCostA = typeof canvasDataA?.metrics?.material_cost === 'number' && Number.isFinite(canvasDataA.metrics.material_cost);
  const hasCvCostB = typeof canvasDataB?.metrics?.material_cost === 'number' && Number.isFinite(canvasDataB.metrics.material_cost);
  const mixedPriceSource = hasCvCostA !== hasCvCostB;
  const rawCostA = hasCvCostA && hasCvCostB ? canvasDataA.metrics.material_cost : mA.material_cost;
  const rawCostB = hasCvCostA && hasCvCostB ? canvasDataB.metrics.material_cost : mB.material_cost;
  const validCosts = !mixedPriceSource
    && typeof rawCostA === 'number' && Number.isFinite(rawCostA)
    && typeof rawCostB === 'number' && Number.isFinite(rawCostB);

  const unitPriceA = canvasDataA?.stock?.unit_price_m2 ?? canvasDataA?.metrics?.unit_price_m2 ?? mA.unit_price_m2;
  const unitPriceB = canvasDataB?.stock?.unit_price_m2 ?? canvasDataB?.metrics?.unit_price_m2 ?? mB.unit_price_m2;
  const sameUnitPrice = (unitPriceA == null && unitPriceB == null)
    || (typeof unitPriceA === 'number' && Number.isFinite(unitPriceA)
      && typeof unitPriceB === 'number' && Number.isFinite(unitPriceB)
      && unitPriceA === unitPriceB);

  const eligible = sameProject && zeroUnplaced && !staleA && !staleB
    && sameRev && sameStock && validCosts && sameUnitPrice;

  if (eligible) {
    const costA = rawCostA;
    const costB = rawCostB;
    const saved = costA - costB;
    const status = saved > 0.005 ? 'cheaper' : (saved < -0.005 ? 'pricier' : 'equal');
    return {eligible: true, status, saved, costA, costB, revision: planA.revision, reasons: []};
  }

  const reasons = [];
  if (!sameProject) reasons.push('所属工程或方案身份不一致');
  if (!hasUnplacedCounts) reasons.push('缺少未排件数量');
  else if (unplacedMismatchA || unplacedMismatchB) reasons.push('方案摘要与画布未排件数量不一致');
  else if (unpA > 0 || unpB > 0) reasons.push(`存在未排件（A:${unpA} / B:${unpB}）`);
  if (staleA || staleB) reasons.push('存在参数变更过期方案');
  if (!sameRev || !sameStock) reasons.push('修订版本或板材约束不一致');
  if (mixedPriceSource) reasons.push('两侧计价来源不一致');
  else if (!validCosts) reasons.push('缺少有效材料费用');
  if (!sameUnitPrice) reasons.push('两侧材料单价不一致');
  return {eligible: false, status: 'ineligible', saved: null, costA: rawCostA ?? null, costB: rawCostB ?? null, revision: null, reasons};
}

export function computeSheetBarSegments(ps, stock) {
  if (!ps || !stock || !(stock.width > 0) || !(stock.height > 0)) {
    return {usedPct: 0, remPct: 0};
  }
  const stockArea = Math.max(1, stock.width * stock.height);
  const usedPct = Math.min(100, Math.max(0, ratioToPct(ps.usage)));
  const remArea = Math.max(0, (ps.right_free_mm || 0) * Math.max(0, stock.height - 2 * (stock.margin || 0)));
  const remPct = Math.min(100 - usedPct, (remArea / stockArea) * 100);
  return {usedPct, remPct};
}
