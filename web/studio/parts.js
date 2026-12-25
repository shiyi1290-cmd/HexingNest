/** Order-preserving helpers shared by the import queue and parts dock. */
export const MAX_PART_QTY = 100000;
export const ACCEPTED_FILES = '.svg,.dxf,.png,.jpg,.jpeg,.bmp,.tif,.tiff';
const formats = new Set(ACCEPTED_FILES.split(','));

export function fileIssue(file) {
  const dot = file.name.lastIndexOf('.');
  if (dot <= 0 || !formats.has(file.name.slice(dot).toLowerCase())) return '格式不支持';
  return file.size === 0 ? '空文件' : '';
}

export function quantity(text) {
  const s = String(text).trim();
  const n = Number(s);
  if (!/^\d+$/.test(s) || n < 1 || n > MAX_PART_QTY) {
    throw new Error(`数量须为 1–${MAX_PART_QTY} 的整数。`);
  }
  return n;
}

// Apply only after validating every pasted cell, including the last one.
export function pasteQuantities(rows, index, text) {
  // Excel adds one trailing line break. Leading/interior blanks are still
  // cells: trimming them would silently assign counts to the wrong parts.
  const cells = text.replace(/\r?\n$/, '').split(/\r?\n/);
  if (text.includes('\t')) throw new Error('请只复制一列数量。');
  if (cells.length + index > rows.length) throw new Error('粘贴数量超过剩余行数，请核对起始行。');
  const values = cells.map(quantity);
  values.forEach((value, i) => { rows[index + i].qty = value; });
}

export function batchQuantities(rows) {
  const entries = rows.map(r => [r.uid, quantity(r.qty)]);
  if (entries.every(([, n]) => n === entries[0][1])) return {qty: entries[0][1]};
  return {quantities: Object.fromEntries(entries)};
}

function normalized(value) {
  return String(value ?? '').normalize('NFKC').toLowerCase().trim()
    .replace(/(\d)\s*[×x*]\s*(?=\d)/g, '$1×')
    .replace(/(\d)\s+mm\b/g, '$1mm');
}

export function filterParts(parts, text, filter, unplaced, selected) {
  const tokens = normalized(text).split(/\s+/).filter(Boolean);
  return parts.filter(p => {
    if (filter === 'holes' && !(p.holes_count > 0)) return false;
    if (filter === 'image' && !p.asset) return false;
    if (filter === 'unplaced' && !unplaced.has(p.uid)) return false;
    if (filter === 'selected' && !selected.has(p.uid)) return false;
    if (!tokens.length) return true;
    const name = normalized(`${p.name} ${p.uid}`);
    const dimensions = [p.width, p.height].map(Number);
    return tokens.every(token => {
      const pair = /^(\d+(?:\.\d+)?)×(\d+(?:\.\d+)?)(?:mm)?$/.exec(token);
      if (name.includes(token)) return true;
      if (!pair) return dimensions.some(n => String(n) === token);
      const x = Number(pair[1]), y = Number(pair[2]);
      const matches = (d, value) => d === value || Number(d.toFixed(1)) === value;
      return (matches(dimensions[0], x) && matches(dimensions[1], y))
        || (matches(dimensions[1], x) && matches(dimensions[0], y));
    });
  });
}

export function selectionInfo(parts, visible, selected) {
  const valid = new Set(parts.filter(p => selected.has(p.uid)).map(p => p.uid));
  const targets = visible.filter(p => valid.has(p.uid)).map(p => p.uid);
  return {valid, targets, hidden: valid.size - targets.length};
}

export function copiesOf(placements, uid) {
  return placements.filter(p => p.uid === uid).sort((a, b) => a.sheet - b.sheet || a.copy - b.copy);
}
