import {
  div,
  el,
  btn,
  stack,
  text,
  badge,
  note,
  empty,
  loading,
  panel,
  kv,
  table,
  tabs,
  tiles,
  select,
  field,
  fmt,
  domain,
  exportJSON,
  exportCSV,
  color,
  number,
  pathID,
  toast,
} from './ui-core.js';
import {
  three,
  two,
  paired,
  source,
  taskControl,
  configuration,
  input,
  writable,
  fill,
  blocker,
  gatePanel,
} from './ui-workspace.js';
import { assetBrowser, newScenario } from './ui-management.js';
import { chart } from './ui-plots.js';

import { readCSV } from './ui-tabular.js';
function runChoices(ctx, role) {
  const model = ctx.modelFor('synthetic');
  return ctx.data.results.filter(
    (a) => a.role === role && a.model_id === model?.id && a.data_kind === 'synthetic'
  );
}
async function readRun(ctx, name, role, id) {
  const found = runChoices(ctx, role).find((a) => a.id === id);
  if (id && id !== 'baseline' && !found) throw new Error('所选运行未在当前项目和合成模型中登记。');
  if (!found) return ctx.science('series', { name });
  if (found.size_bytes > 6 * 1024 * 1024)
    throw new Error('此结果超过交互表格读取上限，可从任务页下载原件。');
  const [response, manifest] = await Promise.all([
    fetch(ctx.url('/artifacts/' + pathID(found.id) + '/download'), { signal: ctx.signal }),
    ctx.get('/jobs/' + pathID(found.job_id) + '/manifest'),
  ]);
  if (!response.ok) throw new Error(`成果读取失败（HTTP ${response.status}）`);
  return {
    ...readCSV(await response.text()),
    source: found.relative_path || found.path,
    summary: manifest.metrics,
    sha256: found.sha256,
    job_id: found.job_id,
  };
}
function runSelect(ctx, role) {
  const runs = runChoices(ctx, role);
  return field(
    '成果运行',
    select(
      [['baseline', '已登记的合成基线'], ...runs.map((r) => [r.id, r.job_id])],
      ctx.options.run || 'baseline',
      (id) => ctx.update({ run: id, well: undefined, start: undefined, end: undefined, phase: 'all' }),
      '成果运行'
    )
  );
}
function ranges(ctx, rows, key) {
  const times = rows.map((r) => number(r[key])).filter((v) => v != null);
  if (!times.length) return text('源文件没有有效时刻。');
  const low = Math.min(...times),
    high = Math.max(...times);
  const start = input(ctx.options.start ?? low, 'number', {
      step: 'any',
      min: low,
      max: high,
      required: true,
    }),
    end = input(ctx.options.end ?? high, 'number', { step: 'any', min: low, max: high, required: true });
  return stack(
    div('fieldpair', field('开始（d）', start), field('结束（d）', end)),
    btn(
      '应用时间窗',
      () => {
        if (start.reportValidity() && end.reportValidity() && +start.value <= +end.value)
          ctx.update({ start: +start.value, end: +end.value });
        else toast('请选择源时段内的有序时间窗。', true);
      },
      { kind: 'mini', glyph: 'filter' }
    )
  );
}
const within = (t, o) =>
  number(t) != null && (o.start == null || +t >= o.start) && (o.end == null || +t <= o.end);
const modeName = (s) =>
  ({
    shut: '关井',
    rate: '定率',
    bhp_limit: '触及 BHP 限制',
    bhp: '定压',
    produce_oil_rate: '定油量生产',
    inject_water_rate: '定量注水',
    inject_gas_rate: '定量注气',
  })[s] || s;
function gridByTime(rows, field) {
  const map = new Map();
  for (const r of rows) {
    const t = number(r.end_day);
    if (t == null) continue;
    if (!map.has(t)) map.set(t, { t });
    map.get(t)[r.well] = number(r[field]);
  }
  return [...map.values()].sort((a, b) => a.t - b.t);
}
export function scenarioPage(ctx, kind) {
  const list = ctx.data.scenarios.filter((s) => !kind || s.data_kind === kind);
  const target = div('stack', empty('选择方案核对目标与约束。'));
  const selectRow = (i) =>
    target.replaceChildren(
      kv([
        ['名称', list[i].name],
        ['模型', list[i].model_id],
        ['目标', list[i].objective],
        ['约束', list[i].constraints],
        ['数据种类', domain(list[i].data_kind)],
      ]),
      source(list[i].parameters, '独立参数'),
      btn('导出方案', () => exportJSON('方案-' + list[i].name, list[i]), { glyph: 'download' })
    );
  if (list.length) selectRow(0);
  return two(
    panel(
      '方案版本',
      stack(
        btn('登记新方案', () => newScenario(ctx, kind), {
          kind: 'primary',
          glyph: 'plus',
          disabled: !writable(ctx),
        }),
        table(
          ['名称', '数据种类', '创建时间'],
          list.map((s) => [s.name, domain(s.data_kind), s.created_at]),
          { onRow: selectRow }
        )
      ),
      { glyph: 'layers' }
    ),
    panel('方案详情', target)
  );
}
export async function simulation(ctx) {
  const o = ctx.options,
    tab = o.tab || 'curves';
  const menu = tabs(
    [
      ['curves', '正演与井控'],
      ['physics', '初态与物性'],
      ['schedule', '井控表'],
      ['gate', '计算状态'],
      ['scenarios', '方案设置'],
    ],
    tab,
    (v) => ctx.update({ tab: v })
  );
  if (ctx.model?.scientific_type === 's04_field_prior' && !(ctx.model.engineering_forward && tab === 'curves')) {
    const {fieldReview} = await import('./ui-field-review.js');
    return stack(menu, await fieldReview(ctx, tab));
  }
  if (tab === 'curves' && ctx.model?.scientific_type) {
    const {scienceForward} = await import('./ui-scientific.js');
    return stack(menu, await scienceForward(ctx));
  }
  if (tab === 'physics' || tab === 'schedule')
    return stack(
      menu,
      assetBrowser(
        ctx,
        tab === 'physics' ? ['pvt', 'relperm', 'initial_state'] : ['schedule', 'completion']
      )
    );
  if (tab === 'scenarios') return stack(menu, scenarioPage(ctx, 'synthetic'));
  if (tab === 'gate')
    return stack(
      menu,
      two(
        panel('工程计算条件', await gatePanel(ctx), { glyph: 'shield' }),
        panel(
          '物性与依据',
          stack(
            text('独立工程资料通过校验后可在登记簿核对。'),
            btn('打开工程物性表', () => ctx.update({ tab: 'physics' }))
          )
        )
      )
    );
  const issue = blocker(ctx, 'synthetic');
  if (issue)
    return stack(
      menu,
      three(
        panel('计算设置', taskControl(ctx, { ops: ['simulate'], kind: 'synthetic' })),
        empty('暂无合成井控结果', issue),
        panel(
          '现场资料',
          btn('打开工程计算条件', () => ctx.update({ tab: 'gate' }))
        )
      )
    );
  const series = await readRun(ctx, 'well', 'well_series', o.run),
    rows = series.rows || [],
    wells = [...new Set(rows.map((r) => r.well))],
    well = o.well || 'all';
  const visibleWells = well === 'all' ? wells : [well];
  const modes = [...new Set(rows.map((r) => r.active_mode))];
  const activeMode = o.control || 'all';
  const rangeRows = rows.filter((r) => visibleWells.includes(r.well) && within(r.end_day, o));
  const filtered = rangeRows.filter((r) => activeMode === 'all' || r.active_mode === activeMode);
  // Mask a filtered-out interval to keep separate operating periods disconnected on the curves.
  const masked = rangeRows.map((r) =>
    activeMode !== 'all' && r.active_mode !== activeMode
      ? { ...r, bhp_mpa: null, oil_sc_m3d: null, water_sc_m3d: null, gas_sc_m3d: null }
      : r
  );
  const makeWells = (metric) =>
    visibleWells.map((w, i) => ({
      key: w,
      label: '井 ' + w,
      color: metric === 'bhp' ? [color.ink, color.C][i % 2] : color.F,
    }));
  const bhpValues = masked.map((r) => number(r.bhp_mpa)).filter((v) => v != null);
  const maskedGap = masked.filter((r) => number(r.bhp_mpa) == null).length;
  const timeValues = rows.map((r) => number(r.end_day)).filter((v) => v != null);
  const summary = tiles([
    ['时段数', new Set(filtered.map((r) => r.end_day)).size, timeValues.length ? `${fmt(Math.min(...timeValues))} – ${fmt(Math.max(...timeValues))} d` : '无有效时刻', 'clock'],
    ['井数', wells.length, wells.join(' / '), 'pin'],
    ['最高 BHP', bhpValues.length ? Math.max(...bhpValues) : null, 'MPa · 全时段', 'chart'],
    ['空缺 BHP', maskedGap, '关井记录保留空缺', maskedGap ? 'warn' : 'shield', maskedGap ? 'warn' : ''],
  ]);
  const bhp = chart('井底压力 BHP', gridByTime(masked, 'bhp_mpa'), makeWells('bhp'), {
    x: 't',
    xLabel: '时间 d',
    yLabel: 'MPa',
    note: '按井断开空缺区间，不平滑插值。',
  });
  const rateWell =
    o.rateWell && visibleWells.includes(o.rateWell)
      ? o.rateWell
      : visibleWells.includes('P')
        ? 'P'
        : visibleWells[0];
  const rateRows = masked.filter((r) => r.well === rateWell);
  const tableRows = filtered.map((r) => [
    r.end_day,
    r.well,
    modeName(r.requested_mode),
    modeName(r.active_mode),
    r.bhp_mpa,
    r.max_component_balance,
  ]);
  const left = panel(
    '场景与求解设置',
    stack(
      badge('合成三相', 'info'),
      runSelect(ctx, 'well_series'),
      field(
        '井号',
        select(
          [['all', '全部井'], ...wells.map((w) => [w, w])],
          well,
          (v) => ctx.update({ well: v }),
          '筛选井'
        )
      ),
      field(
        '控制状态',
        select(
          [['all', '全部控制'], ...modes.map((m) => [m, modeName(m)])],
          activeMode,
          (v) => ctx.update({ control: v }),
          '控制状态'
        )
      ),
      ranges(ctx, rows, 'end_day'),
      taskControl(ctx, { ops: ['simulate'], kind: 'synthetic', title: '运行合成井控' }),
      configuration(ctx, 'simulation', { ...o, well, control: activeMode }, [
        'run',
        'well',
        'control',
        'rateWell',
        'start',
        'end',
      ])
    ),
    { glyph: 'simulation' }
  );
  const gate = div('stack', loading());
  fill(ctx, gate, async () => {
    const m = ctx.modelFor('field') || ctx.modelFor('real_index');
    if (!m) return empty('尚无计算状态资料');
    const g = await ctx.get('/models/' + pathID(m.id) + '/gate');
    return stack(
      badge(g.field_ready ? '现场就绪' : '现场资料阻塞', g.field_ready ? 'good' : 'warn'),
      ...(g.blockers || []).slice(0, 3).map((b) => text(b.reason)),
      btn('查看全部检查项', () => ctx.update({ tab: 'gate' }), { kind: 'mini' })
    );
  });
  return stack(
    menu,
    summary,
    three(
      left,
      panel('合成井控 · 计算序列', bhp, { glyph: 'chart' }),
      stack(
        panel(
          '运行来源',
          stack(
            kv([
              ['模型', ctx.modelFor('synthetic')?.name],
              ['数据种类', '合成三相'],
              ['时段数', new Set(filtered.map((r) => r.end_day)).size],
              ['井级记录', filtered.length],
              ['重力井控', '引擎未支持'],
              ['反向流', '引擎未支持'],
            ]),
            source({ source: series.source, sha256: series.sha256, job: series.job_id }),
            note('关井时按源记录保留空缺 BHP。')
          ),
          { glyph: 'info' }
        ),
        panel('工程正演状态', gate, { glyph: 'shield' })
      )
    ),
    panel(
      '产量对比',
      stack(
        field(
          '产量曲线井',
          select(
            visibleWells.map((w) => [w, w]),
            rateWell,
            (v) => ctx.update({ rateWell: v }),
            '产量井'
          )
        ),
        paired(
          panel(
            '地面油、水量',
            chart(
              '油水产量曲线',
              rateRows,
              [
                { key: 'oil_sc_m3d', label: '油', color: color.F },
                { key: 'water_sc_m3d', label: '水', color: color.M_v },
              ],
              { x: 'end_day', xLabel: '时间 d', yLabel: 'm³/d' }
            )
          ),
          panel(
            '地面气量',
            chart('气量曲线', rateRows, [{ key: 'gas_sc_m3d', label: '气', color: color.C }], {
              x: 'end_day',
              xLabel: '时间 d',
              yLabel: 'm³/d',
            })
          )
        )
      ),
      { glyph: 'chart' }
    ),
    panel(
      '井控事件与守恒',
      table(['时间 d', '井', '请求控制', '实际控制', 'BHP / MPa', '组分残差'], tableRows),
      {
        glyph: 'clock',
        action: btn(
          '原始 CSV',
          () => exportCSV('井控序列', series.columns, filtered.map((r) => series.columns.map((k) => r[k]))),
          { kind: 'mini' }
        ),
      }
    )
  );
}
export async function history(ctx) {
  const o = ctx.options,
    tab = o.tab || 'compare';
  const menu = tabs(
    [
      ['compare', '拟合与验证'],
      ['params', '集合参数'],
      ['obs', '观测与控制'],
      ['field', '现场拟合'],
    ],
    tab,
    (v) => ctx.update({ tab: v })
  );
  if (ctx.model?.scientific_type === 's04_field_prior') {
    const {fieldReview} = await import('./ui-field-review.js');
    return stack(menu, await fieldReview(ctx, tab, 'history_match'));
  }
  if (tab !== 'field' && ctx.model?.scientific_type) {
    const {scienceHistory} = await import('./ui-scientific.js');
    return stack(menu, await scienceHistory(ctx, tab), tab === 'obs' ? assetBrowser(ctx, ['observation', 'schedule', 'production']) : null);
  }
  if (tab === 'obs') return stack(menu, assetBrowser(ctx, ['observation', 'schedule', 'production']));
  if (tab === 'field')
    return stack(
      menu,
      two(
        panel('现场历史拟合', await gatePanel(ctx), { glyph: 'shield' }),
        panel(
          '拟合输入',
          stack(
            text('需要独立历史观测、井控及单位。'),
            btn('登记观测与控制', () => ctx.update({ tab: 'obs' }))
          )
        )
      )
    );
  const issue = blocker(ctx, 'synthetic');
  if (issue) return stack(menu, empty('尚无合成拟合成果', issue));
  const data = await readRun(ctx, 'history', 'history_series', o.run),
    rows = data.rows || [],
    s = data.summary || {};
  const phase = o.phase || 'all';
  const filtered = rows.filter((r) => (phase === 'all' || r.use === phase) && within(r.time_day, o));
  const holdout = rows.find((r) => r.use === 'holdout');
  const cols = [
    { key: 'prior_mean_prediction', label: '先验预测', color: color.F },
    { key: 'posterior_mean_prediction', label: '后验预测', color: color.C },
    { key: 'truth_pressure_drop_mpa', label: '合成参考值', color: color.ink, dots: true },
  ];
  const ensemblePanel = stack(
    kv([
      ['集合成员', s.ensemble_members],
      ['同化次数', s.alpha?.length],
      ['膨胀系数 α', s.alpha],
      ['观测误差（MPa）', s.observation_sigma_mpa],
    ]),
    taskControl(ctx, { ops: ['history_match'], kind: 'synthetic', title: '运行合成 ES-MDA' })
  );
  if (tab === 'params')
    return stack(
      menu,
      two(
        panel(
          '已运行的同化配置',
          stack(runSelect(ctx, 'history_series'), ensemblePanel, source(s, '完整同化记录')),
          { glyph: 'simulation' }
        ),
        panel(
          '参数变化',
          kv([
            ['先验乘子', s.prior_multiplier],
            ['后验乘子', s.posterior_multiplier],
            ['合成真值', s.truth_multiplier],
          ])
        )
      )
    );
  const evidence = div('stack', text('选择图上时刻或评价记录以查看误差。'));
  function pick(r) {
    evidence.replaceChildren(
      kv([
        ['时间 d', r.time_day],
        ['样本用途', r.use === 'holdout' ? '独立留出' : '拟合'],
        ['合成参考 MPa', r.truth_pressure_drop_mpa],
        ['先验 MPa', r.prior_mean_prediction],
        ['后验 MPa', r.posterior_mean_prediction],
        [
          '后验减参考 MPa',
          number(r.posterior_mean_prediction) != null && number(r.truth_pressure_drop_mpa) != null
            ? +r.posterior_mean_prediction - +r.truth_pressure_drop_mpa
            : null,
        ],
      ])
    );
  }
  if (filtered.length) pick(filtered[0]);
  const metric = (label, v) =>
    div('metric', el('small', {}, label), el('strong', {}, fmt(v, 5)), el('small', {}, 'MPa · 完整留出期'));
  const rmseBefore = number(s.holdout_rmse_before_mpa),
    rmseAfter = number(s.holdout_rmse_after_mpa);
  const improvement = rmseBefore && rmseAfter != null ? ((rmseBefore - rmseAfter) / rmseBefore) * 100 : null;
  const historySummary = tiles([
    ['评价样本', filtered.length, phase === 'holdout' ? '独立留出期' : phase === 'history' ? '拟合期' : '拟合与留出', 'table'],
    ['留出期起点', holdout?.time_day, 'd · 独立验证', 'clock'],
    ['先验 RMSE', rmseBefore, 'MPa · 完整留出期', 'chart'],
    ['后验 RMSE', rmseAfter, improvement != null ? `MPa · 较先验改善 ${improvement.toFixed(1)}%` : 'MPa · 完整留出期', 'chart'],
  ]);
  return stack(
    menu,
    historySummary,
    three(
      panel(
        '拟合配置',
        stack(
          runSelect(ctx, 'history_series'),
          field(
            '样本用途',
            select(
              [
                ['all', '拟合与留出'],
                ['history', '仅拟合期'],
                ['holdout', '仅留出期'],
              ],
              phase,
              (v) => ctx.update({ phase: v }),
              '评价时段'
            )
          ),
          ranges(ctx, rows, 'time_day'),
          ensemblePanel,
          configuration(ctx, 'history', { ...o, phase }, ['run', 'phase', 'start', 'end'])
        ),
        { glyph: 'history' }
      ),
      panel(
        '合成压力降 · 先验与后验',
        stack(
          chart('压力降随时间变化', filtered, cols, {
            x: 'time_day',
            xLabel: '时间 d',
            yLabel: 'MPa',
            shade: number(holdout?.time_day),
            onPick: pick,
          }),
          div(
            'mini-metrics',
            metric('先验 RMSE', s.holdout_rmse_before_mpa),
            metric('后验 RMSE', s.holdout_rmse_after_mpa)
          )
        ),
        { glyph: 'chart', action: badge('合成验证', 'info') }
      ),
      stack(
        panel(
          '参数与来源',
          stack(
            kv([
              ['合成模型', ctx.modelFor('synthetic')?.name],
              ['先验乘子', s.prior_multiplier],
              ['后验乘子', s.posterior_multiplier],
              ['合成真值', s.truth_multiplier],
            ]),
            source({ file: data.source, job: data.job_id, sha256: data.sha256 })
          ),
          { glyph: 'info' }
        ),
        panel('选定时刻', evidence, { glyph: 'clock' })
      )
    ),
    panel(
      '评价记录',
      table(
        ['时间 d', '用途', '参考 MPa', '先验 MPa', '后验 MPa'],
        filtered.map((r) => [
          r.time_day,
          r.use === 'holdout' ? '留出' : '拟合',
          r.truth_pressure_drop_mpa,
          r.prior_mean_prediction,
          r.posterior_mean_prediction,
        ]),
        { onRow: (i) => pick(filtered[i]) }
      )
    )
  );
}
