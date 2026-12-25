/**
 * Screen-space overlays for NestCanvas:
 * - Two-point vertex-snap measure caliper
 * - Engineering millimeter X/Y rulers (origin at bottom-left)
 */

import {clamp} from '../ui.js';
import {niceStep} from './geometry.js';

export function drawMeasureOverlay(ctx, {measurePts, measureHover, worldToScreen, cssW, cssH, isLight}) {
  // Draw vertex snap reticle under hover cursor
  if (measureHover) {
    const [hx, hy] = worldToScreen(measureHover.wx, measureHover.wy);
    ctx.save();
    ctx.strokeStyle = measureHover.snapped ? '#c26322' : (isLight ? '#0f766e' : '#2dd4bf');
    ctx.lineWidth = measureHover.snapped ? 2 : 1.25;
    ctx.beginPath();
    ctx.arc(hx, hy, measureHover.snapped ? 6 : 4, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();
  }

  if (measurePts.length === 0) return;
  const p1 = measurePts[0];
  const p2 = measurePts.length >= 2
    ? measurePts[1]
    : (measureHover ? [measureHover.wx, measureHover.wy] : null);
  if (!p2) return;

  const [ax, ay] = worldToScreen(p1[0], p1[1]);
  const [bx, by] = worldToScreen(p2[0], p2[1]);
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
  const mx = clamp((ax + bx) * 0.5 - tw * 0.5, 8, cssW - tw - 8);
  const my = clamp((ay + by) * 0.5 - 28, 8, cssH - 28);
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

export function drawRulersOverlay(ctx, {W, H, s, ox, oy, cssW, cssH, isLight}) {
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
    if (px >= -20 && px <= cssW + 20) {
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
    if (py >= -20 && py <= cssH + 20) {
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
