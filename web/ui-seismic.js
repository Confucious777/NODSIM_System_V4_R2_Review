import {
  div,
  el,
  details,
  jsonBox,
  btn,
  row,
  stack,
  text,
  badge,
  note,
  empty,
  loading,
  panel,
  kv,
  table,
  tiles,
  tabs,
  picks,
  select,
  field,
  fmt,
  exportJSON,
  color,
  toast,
} from './ui-core.js';
import {
  workbench,
  two,
  source,
  sceneView,
  configuration,
  input,
  fill,
  blocker,
  onExpand,
  offers,
  downloadLink,
} from './ui-workspace.js';
import { chart, sliceFigure } from './ui-plots.js';
import { assetBrowser } from './ui-management.js';
import {importButton, importedSeismic} from './ui-rc.js';
const axes = ['inline', 'crossline', 'horizontal'];
const names = ['Inline', 'Crossline', '水平 k'];
const assetGroups = {
  wells: ['trajectory', 'completion'],
  production: ['production', 'injection', 'schedule', 'observation'],
  physics: ['pvt', 'relperm', 'initial_state'],
  registration: ['registration'],
};
function sourcesPage(ctx) {
  const query = input('', 'search', { placeholder: '按档案名或源路径筛选', 'aria-label': '检索数据来源' }),
    body = div('stack'),
    detail = div('stack', empty('选择登记文件以查看来源'));
  let offset = 0;
  function read() {
    fill(ctx, body, async () => {
      const r = await ctx.science('sources', { search: query.value.trim(), offset, limit: 20 });
      const rows = r.items || [];
      return stack(
        table(
          ['源编号', '大小（字节）', '可用性'],
          rows.map((s) => [s.id, s.size_bytes, s.available === false ? '尚缺本地原件' : '已登记']),
          {
            onRow: (i) => {
              const s = rows[i];
              detail.replaceChildren(
                kv([
                  ['来源', s.id],
                  ['文件', s.path || s.member || s.name],
                  ['字节数', s.size_bytes],
                  ['SHA-256', s.sha256],
                ]),
                source(s),
                row(
                  btn('导出来源记录', () => exportJSON('数据来源', s), { glyph: 'download' }),
                  s.available && s.size_bytes <= 8 * 1024 ** 2
                    ? downloadLink(
                        ctx,
                        '下载源文件',
                        '/data/export',
                        { project_id: ctx.project.id, id: s.id },
                        (s.member || s.id).split('/').at(-1)
                      )
                    : null
                )
              );
            },
          }
        ),
        row(
          btn(
            '上一页',
            () => {
              offset = Math.max(0, offset - 20);
              read();
            },
            { disabled: offset === 0 }
          ),
          text(`${offset + 1}–${Math.min(offset + 20, r.total)} / ${fmt(r.total)}`),
          btn(
            '下一页',
            () => {
              offset += 20;
              read();
            },
            { disabled: offset + 20 >= r.total }
          )
        )
      );
    });
  }
  query.onkeydown = (e) => {
    if (e.key === 'Enter') {
      offset = 0;
      read();
    }
  };
  read();
  return two(
    panel(
      '科研源文件登记簿',
      stack(
        div(
          'filterbar source-filter',
          query,
          btn(
            '查询',
            () => {
              offset = 0;
              read();
            },
            { glyph: 'search' }
          )
        ),
        body
      )
    ),
    panel('来源详情', detail)
  );
}
export function seismic(ctx) {
  const opts = ctx.options,
    tab = opts.tab || 'slices';
  const menu = tabs(
    [
      ['slices', '地震属性'],
      ['wells', '井轨迹与完井'],
      ['production', '注采动态'],
      ['physics', '物性表'],
      ['registration', '配准'],
      ['qc', '数据质控'],
      ['sources', '源文件'],
    ],
    tab,
    (v) => ctx.update({ tab: v })
  );
  if (!ctx.project.dataset || ctx.model?.scientific_type === 'rc_network')
    return stack(menu, panel('项目地震与井资料',stack(importButton(ctx), assetBrowser(ctx))),
      ctx.model?.artifact_bindings?.cache_fracture && tab==='slices' ? importedSeismic(ctx) : null);
  if (tab === 'sources') return stack(menu, sourcesPage(ctx));
  if (tab !== 'slices')
    return stack(
      menu,
      tab === 'registration' ? note('登记独立控制点、物理坐标及其单位后，才能复核井震配准。') : null,
      assetBrowser(ctx, assetGroups[tab])
    );
  const issue = blocker(ctx);
  if (issue)
    return stack(
      menu,
      empty('尚无已绑定的地震属性', issue),
      btn('查看登记资产', () => ctx.update({ tab: 'qc' }))
    );
  const attrs = ctx.catalog.attributes || [];
  const a = attrs.find((x) => x.id === opts.attr) || attrs.find((x) => x.id === 'F') || attrs[0];
  if (!a) return stack(menu, empty('项目未登记属性体'));
  const fixed = a.fixed || {},
    indices = axes.map((ax, i) =>
      opts.customAxis === ax && opts.index != null ? Number(opts.index) : fixed[ax]
    );
  const chosenAxis = opts.customAxis || 'inline',
    axisNum = axes.indexOf(chosenAxis);
  const ai = select(
    axes.map((v, i) => [v, names[i]]),
    chosenAxis,
    null,
    '切片方向'
  );
  const idx = input(indices[axisNum], 'number', { step: 1 });
  function updateIndex() {
    const i = axes.indexOf(ai.value);
    idx.min = a.origin[i];
    idx.max = a.origin[i] + a.shape[i] - 1;
    idx.value = indices[i];
    idx.disabled = !a.arbitrary;
  }
  ai.onchange = updateIndex;
  updateIndex();
  const heat = div('minigrid'),
    inspect = div('stack', text('点击二维切片或三维剖面取样。')),
    hist = div('stack', loading());
  const min = opts.lo ?? a.range?.[0] ?? 0,
    max = opts.hi ?? a.range?.[1] ?? 1;
  const low = input(min, 'number', { step: 'any' }),
    high = input(max, 'number', { step: 'any' });
  const pointInputs = ['il', 'xl', 'k'].map((ax, i) =>
    input(indices[i], 'number', {
      step: 1,
      min: a.origin[i],
      max: a.origin[i] + a.shape[i] - 1,
      'aria-label': '取样 ' + ax,
    })
  );
  let view;
  function sample(il, xl, k, from2D = false) {
    pointInputs.forEach((v, i) => (v.value = [il, xl, k][i]));
    fill(ctx, inspect, async () => {
      const p = await ctx.science('point', { attr: a.id, il, xl, k });
      return stack(
        kv([
          ['IL / XL / k', [p.il, p.xl, p.k]],
          ['属性原值', p.value],
          ['质控', { valid: '有效', suspect_negative: '负异常', missing: '缺测' }[p.qc] || p.qc],
          ['原始单位', p.attribute_unit ?? '待标定'],
        ]),
        source({ source: p.source, sha256: p.native_sha256 }),
        row(
          btn(
            '定位到三维',
            () => {
              view.viewer?.setState({ camera: { target: [p.xl, p.il, p.k] } });
            },
            { kind: 'mini' }
          ),
          btn('导出样点', () => exportJSON(`${a.id}-样点`, p), { kind: 'mini' })
        )
      );
    });
    if (from2D) view?.viewer?.setState({ camera: { target: [xl, il, k] } });
  }
  view = sceneView(
    ctx,
    'seismic',
    { attr: a.id, ...(opts.customAxis ? { axis: chosenAxis, index: indices[axisNum] } : {}) },
    {
      onPick: (hit) => {
        const pt = String(hit.id).split(',').map(Number);
        if (pt.length === 3 && pt.every(Number.isInteger)) sample(...pt);
      },
    }
  );
  const planes = [];
  axes.forEach((axis, i) => {
    const slot = div('stack', loading());
    heat.append(slot);
    fill(ctx, slot, async () => {
      const s = await ctx.science('slice', { attr: a.id, axis, index: indices[i], rows: 82, cols: 120 });
      planes[i] = s;
      return sliceFigure(s, `${names[i]} ${fmt(s.index)}`, min, max, (r, c) => {
        const d = { [s.row_axis]: r, [s.col_axis]: c, [['IL', 'XL', 'k'][i]]: s.index };
        sample(d.IL, d.XL, d.k, true);
      });
    });
  });
  fill(ctx, hist, async () => {
    const h = await ctx.science('histogram', { attr: a.id });
    return stack(
      chart('全体原始直方图', h.bins, [{ key: 'count', label: '样本数', color: color.M_v }], {
        x: 'left_edge',
        xLabel: '属性原值（组下界）',
        yLabel: '样本数 · 对数刻度 log₁₀(1+n)',
        bars: true,
        small: true,
        category: true,
        logY: true,
      }),
      source(h.source)
    );
  });
  const attrList = picks(
    attrs.map((v) => [v.id, v.name.replace(/\.sgy$/i, ''), v.id]),
    a.id,
    (v) => ctx.update({ attr: v, customAxis: undefined, index: undefined, lo: undefined, hi: undefined })
  );
  const controls = panel(
    '属性体',
    stack(
      attrList,
      div('divider'),
      field('切片方向', ai),
      field('原生索引', idx, a.arbitrary ? '本机完整数据可读' : '仅可读取已登记固定剖面'),
      row(
        btn('定位剖面', () => {
          if (idx.reportValidity()) ctx.update({ customAxis: ai.value, index: Number(idx.value) });
        }),
        btn('三向', () => ctx.update({ customAxis: undefined, index: undefined }))
      ),
      configuration(ctx, 'seismic', { ...opts, attr: a.id }, ['attr', 'customAxis', 'index', 'lo', 'hi'])
    ),
    { glyph: 'layers' }
  );
  const center = panel('三向地震剖面', view.root, {
    glyph: 'seismic',
    action: badge(a.arbitrary ? '原生体可读' : '固定切片缓存', 'info'),
  });
  const slices = panel(
    '二维切片',
    stack(
      heat,
      row(
        btn('导出显示采样', () => exportJSON(a.id + '-三向切片', planes.filter(Boolean)), {
          glyph: 'download',
        }),
        text('切片按原生行列坐标采样，k 增大向下。')
      )
    ),
    { glyph: 'seismic' }
  );
  const scaleEditor = details(
    '调整二维显示范围',
    stack(
      div('fieldpair', field('二维下限', low), field('二维上限', high)),
      btn(
        '应用二维色标',
        () => {
          if (low.value !== '' && high.value !== '' && Number(low.value) < Number(high.value))
            ctx.update({ lo: Number(low.value), hi: Number(high.value) });
          else toast('色标上限应大于下限。', true);
        },
        { kind: 'mini' }
      )
    )
  );
  const readouts = details(
    '输入原生坐标',
    stack(
      div(
        'fieldpair',
        pointInputs.map((n, i) => field(['IL', 'XL', 'k'][i], n))
      ),
      btn(
        '查询原值',
        () => {
          if (pointInputs.every((n) => n.reportValidity() && n.value !== ''))
            sample(...pointInputs.map((n) => Number(n.value)));
        },
        { glyph: 'search' }
      )
    )
  );
  const headerAudit = onExpand('道头与配准记录', () => {
    const host = div('stack', loading());
    fill(ctx, host, async () => {
      if (!(await offers('/data/attribute')))
        return stack(source(a, '现有属性元数据'), text('完整道头审计见源文件登记簿。'));
      const rec = await ctx.science('attribute', { attr: a.id });
      return stack(
        source(rec.metadata_source),
        jsonBox(rec.metadata),
        details('索引映射审计', jsonBox(rec.registration))
      );
    });
    return host;
  });
  const right = stack(
    panel(
      '属性与色标',
      stack(
        kv([
          ['原生维度', a.shape],
          ['坐标原点', a.origin],
          ['最大值', a.stats?.max],
          ['P95', a.stats?.P95],
        ]),
        div(
          'scale-legend',
          div('swatchbar'),
          div('swatch-labels', el('span', {}, fmt(min)), el('span', {}, a.name.replace(/\.sgy$/i, '')), el('span', {}, fmt(max)))
        ),
        scaleEditor
      ),
      { glyph: 'filter' }
    ),
    panel('原值查询', stack(inspect, readouts), { glyph: 'pin' }),
    panel(
      '数据来源',
      stack(
        source({ file: a.source, sha256: a.native_sha256, available: a.available_sources }, '源文件与摘要'),
        headerAudit
      ),
      { glyph: 'file' }
    )
  );
  const seismicSummary = tiles([
    ['当前属性体', a.id, a.name.replace(/\.sgy$/i, ''), 'seismic'],
    ['原生维度', Array.isArray(a.shape) ? a.shape.join(' × ') : a.shape, 'Inline × Crossline × k', 'layers'],
    ['最大值', a.stats?.max, '全体原始采样', 'chart'],
    ['P95', a.stats?.P95, '95% 分位原值', 'filter'],
  ]);
  return stack(menu, seismicSummary, workbench(controls, center, right, slices, panel('数值分布', hist, { glyph: 'chart' })));
}
