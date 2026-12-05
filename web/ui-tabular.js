import {
  div,
  btn,
  row,
  stack,
  text,
  field,
  select,
  fmt,
  empty,
  table,
  exportCSV,
  number,
  color,
  pathID,
} from './ui-core.js';
import { chart } from './ui-plots.js';

export function readCSV(raw) {
  const rows = [];
  let fields = [],
    value = '',
    quoted = false;
  const s = raw.replace(/^\uFEFF/, '');
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (c === '"') {
      if (quoted && s[i + 1] === '"') {
        value += '"';
        i++;
      } else quoted = !quoted;
    } else if (c === ',' && !quoted) {
      fields.push(value);
      value = '';
    } else if ((c === '\n' || c === '\r') && !quoted) {
      if (c === '\r' && s[i + 1] === '\n') i++;
      fields.push(value);
      rows.push(fields);
      fields = [];
      value = '';
    } else value += c;
  }
  if (quoted) throw new Error('CSV 引号不完整。');
  if (fields.length || value) {
    fields.push(value);
    rows.push(fields);
  }
  const columns = rows.shift() || [];
  return {
    columns,
    rows: rows
      .filter((r) => r.some((v) => v !== ''))
      .map((r) =>
        Object.fromEntries(columns.map((k, i) => [k, r[i] === '' || r[i] == null ? null : r[i]]))
      ),
  };
}
// A single engineering asset stays in its own coordinate system and recorded units.
export async function engineeringPreview(ctx, asset) {
  const url = ctx.url('/assets/' + pathID(asset.id) + '/download');
  const response = await fetch(url, { signal: ctx.signal });
  if (!response.ok) throw new Error(`工程表读取失败（HTTP ${response.status}）`);
  const { columns, rows } = readCSV(await response.text());
  if (!rows.length) return empty('工程表没有数据行');
  const wells = [...new Set(rows.map((r) => r.well).filter(Boolean))];
  const samples = div('stack');
  const axes = {
    trajectory: 'md',
    completion: 'top',
    registration: 'il',
    production: 'time',
    injection: 'time',
    observation: 'time',
    schedule: 'time',
    pvt: 'pressure',
    relperm: 'sw',
    initial_state: 'node_id',
  };
  const x = axes[asset.role] || columns[0];
  const numeric = columns.filter((k) => k !== x && k !== 'well' && rows.some((r) => number(r[k]) != null));
  const yField = select(numeric, numeric[0], update, '绘图字段');
  const well = select(wells, wells[0], update, '工程井筛选');
  function update() {
    const filtered = wells.length ? rows.filter((r) => r.well === well.value) : rows;
    const validTime = filtered.find((r) => r[x] != null && Number.isFinite(Date.parse(r[x])));
    const useDates =
      x === 'time' && filtered.some((r) => r[x] != null && number(r[x]) == null) && validTime;
    const date0 = useDates ? Date.parse(validTime[x]) : 0;
    const data = filtered
      .map((r) => ({
        coord: useDates && r[x] != null ? (Date.parse(r[x]) - date0) / 86400000 : number(r[x]),
        value: number(r[yField.value]),
      }))
      .filter((r) => r.coord != null && Number.isFinite(r.coord))
      .sort((a, b) => a.coord - b.coord);
    // Bound SVG complexity without substituting a mean for any input row.
    const step = Math.max(1, Math.ceil(data.length / 600));
    const sample = data.filter(
      (_, i) =>
        i % step === 0 ||
        i === data.length - 1 ||
        (data[i].value == null && i > 0 && data[i - 1].value != null)
    );
    const graph = numeric.length
      ? chart(
          '工程表字段预览',
          sample,
          [{ key: 'value', label: yField.value, color: color.blue, dots: true }],
          { x: 'coord', xLabel: useDates ? '距 ' + validTime[x] + ' 的天数' : x, yLabel: yField.value }
        )
      : null;
    samples.replaceChildren(
      ...[
        graph,
        text(
          `单位登记 ${asset.unit || '—'} · 当前筛选 ${fmt(filtered.length)} 行 · 表格显示前 ${Math.min(15, filtered.length)} 行`
        ),
        table(
          columns,
          filtered.slice(0, 15).map((r) => columns.map((c) => r[c])),
          { compact: true }
        ),
        btn(
          '导出筛选后的原记录',
          () =>
            exportCSV(
              asset.name + '-筛选',
              columns,
              filtered.map((r) => columns.map((c) => r[c]))
            ),
          { kind: 'mini', glyph: 'download' }
        ),
      ].filter(Boolean)
    );
  }
  update();
  return stack(
    row(wells.length ? field('井号', well) : null, numeric.length ? field('数值字段', yField) : null),
    samples
  );
}
