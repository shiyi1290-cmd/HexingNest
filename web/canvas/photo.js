/**
 * Shared bitmap asset cache and polygon-clipped photo drawing
 * across Studio, Compare, and Mini Overview canvases.
 *
 * Listeners are keyed by `owner` so repeated redraws from the same canvas
 * replace its slot instead of accumulating duplicate callbacks.
 */

export const MAX_PHOTO_CACHE = 64;

const photoCache = new Map();

function touchCache(url, entry) {
  photoCache.delete(url);
  photoCache.set(url, entry);
}

function evictOverflow() {
  while (photoCache.size > MAX_PHOTO_CACHE) {
    let victimKey = null;
    for (const [k, entry] of photoCache) {
      if (entry.status !== 'loading') {
        victimKey = k;
        break;
      }
    }
    if (victimKey === null) {
      victimKey = photoCache.keys().next().value;
    }
    if (victimKey === undefined) break;
    photoCache.delete(victimKey);
  }
}

export function getPhotoImage(url, onReady, owner = onReady) {
  if (!url) return null;
  let entry = photoCache.get(url);
  if (!entry) {
    const img = new Image();
    entry = {img, status: 'loading', listeners: new Map()};
    photoCache.set(url, entry);
    evictOverflow();
    img.onload = () => {
      entry.status = 'loaded';
      const callbacks = Array.from(entry.listeners.values());
      entry.listeners.clear();
      for (const fn of callbacks) fn();
    };
    img.onerror = () => {
      entry.status = 'error';
      entry.listeners.clear();
    };
    img.src = url;
  } else {
    touchCache(url, entry);
  }
  if (entry.status === 'loaded') return entry.img;
  if (entry.status === 'loading' && onReady) {
    entry.listeners.set(owner, onReady);
  }
  return null;
}

export function unsubscribePhotoOwner(owner) {
  if (owner == null) return;
  for (const entry of photoCache.values()) {
    entry.listeners.delete(owner);
  }
}

export function _photoCacheSizeForTest() {
  return photoCache.size;
}

export function _resetPhotoCacheForTest() {
  photoCache.clear();
}

export function drawClippedPhoto(ctx, item, partMeta, H, onReady, isLight, owner = onReady) {
  const img = getPhotoImage(partMeta.asset_url, onReady, owner);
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
