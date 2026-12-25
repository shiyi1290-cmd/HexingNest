/**
 * Lightweight miniature plate renderer for the "全板总览" All-Sheets Overview Grid.
 * Uses a per-canvas WeakMap to coalesce photo-triggered redraws into one animation frame.
 */

import {partColor} from '../ui.js';
import {computeBbox} from './geometry.js';
import {drawClippedPhoto} from './photo.js';

const pendingMiniFrames = new WeakMap();

function scheduleMiniRedraw(canvas, payload, sheetNo, isLight) {
  if (pendingMiniFrames.has(canvas)) return;
  const raf = requestAnimationFrame(() => {
    pendingMiniFrames.delete(canvas);
    if (!canvas.isConnected) return;
    renderSheetMiniCanvas(canvas, payload, sheetNo, isLight);
  });
  pendingMiniFrames.set(canvas, raf);
}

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
  const onPhotoReady = () => scheduleMiniRedraw(canvas, payload, sheetNo, isLight);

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
        onPhotoReady, isLight, canvas);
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
