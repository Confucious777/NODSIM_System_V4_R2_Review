import { tokens } from './v3-tokens.js';

export const palette = Object.freeze([...tokens.categoricalSharedLineBar]);
export const historyStyle = tokens.history;
export const chartSemantic = tokens.chartSemantic;
export const schemeColor = id => {
  const exact = /^(?:(?:方案|scheme)[ _-]?)?([A-J])$/i.exec(String(id ?? ''));
  if (exact) return palette[exact[1].toUpperCase().charCodeAt(0) - 65];
  let hash = 2166136261;
  for (const char of String(id ?? '')) hash = Math.imul(hash ^ char.codePointAt(0), 16777619);
  return palette[(hash >>> 0) % palette.length];
};

export function applyTokens() {
  const values = { ...tokens.ui, ...Object.fromEntries(Object.entries(tokens.layout_px).map(([k, v]) => [k, `${v}px`])) };
  for (const [k,v] of Object.entries(values)) document.documentElement.style.setProperty(`--v3-${k}`, v);
}

// These are the persisted IDs of the three plans in the S04 research record.
export function researchSeriesId(record) {
  return record.id ?? ({'产液目标 75%':'A','产液目标 100%':'B','产液目标 115%':'C'})[record.name] ?? record.name;
}
