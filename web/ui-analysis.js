import { researchSeriesId } from './v3-theme.js';
import {
  div,
  el,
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
  tabs,
  tiles,
  select,
  field,
  fmt,
  exportJSON,
  exportCSV,
  color,
  number,
  toast,
} from './ui-core.js';
import {
  workbench,
  two,
  paired,
  source,
  sceneView,
  taskControl,
  configuration,
  input,
  fill,
  blocker,
  offers,
  onExpand,
} from './ui-workspace.js';
import { chart } from './ui-plots.js';
import { scenarioPage } from './ui-series.js';
export { simulation, history } from './ui-series.js';
const roiNames = { central: '中央区', fault_track: '断裂带', cave_peak: '洞穴峰区' };
const nameROI = (id) => `${roiNames[id] || id} · ${id}`;
const methodName = (s) =>
  ({
    face_count: '共享面数',
    half_distance: '法向半距',
    schur: 'Schur 消元',
    voxel_reference: '细体素基准',
  })[s] || s;
const roisFor = (ctx) => (ctx.catalog?.rois || []).filter((r) => !ctx.scope?.roi || ctx.scope.roi === r);
export async function reduction(ctx) {
  const o = ctx.options,
    tab = o.tab || 'views';
  const menus = tabs(
    [
      ['views', '同域模型对比'],
      ['tests', '单相试验'],
      ['future', '物理降阶'],
    ],
    tab,
    (v) => ctx.update({ tab: v })
  );
  const issue = blocker(ctx);
  if (issue) return stack(menus, empty('尚无同域对照模型', issue));
  const rois = roisFor(ctx);
  const roi = rois.includes(o.roi) ? o.roi : rois.includes('fault_track') ? 'fault_track' : rois[0];
  if (!roi) return stack(menus, empty('所选研究域没有成对模型'));
  const roiSelect = select(
    rois.map((r) => [r, nameROI(r)]),
    roi,
    (v) => ctx.update({ roi: v }),
    '同域 ROI'
  );
  const axis = o.axis || 'k',
    block = o.block || 16,
    mode = o.mode || 'steady';
  const settings = div(
    'filterbar reduction-filter',
    field('研究域', roiSelect),
    field(
      '试验轴',
      select(['IL', 'XL', 'k'], axis, (v) => ctx.update({ axis: v }), '试验轴')
    ),
    field(
      '试验工况',
      select(
        [
          ['steady', '稳态'],
          ['transient', '瞬态'],
        ],
        mode,
        (v) => ctx.update({ mode: v }),
        '试验工况'
      )
    ),
    field(
      '试验分块',
      select(
        [
          [8, '8³'],
          [16, '16³'],
        ],
        block,
        (v) => ctx.update({ block: Number(v) }),
        '试验分块'
      )
    ),
    configuration(ctx, 'reduction', { roi, axis, block, mode }, ['roi', 'axis', 'block', 'mode'])
  );
  if (tab === 'future')
    return stack(
      menus,
      two(
        panel(
          '物理快速降阶',
          stack(
            badge('接口预留', 'warn'),
            text('需要固定边界与参考场、端口与内部状态映射，以及同工况的误差和耗时记录。'),
            btn('登记方案参数', () => ctx.next('dynamic', { tab: 'plans' }))
          )
        ),
        panel(
          '现有验证',
          taskControl(ctx, {
            ops: ['reduce_network'],
            kind: 'real_index',
            parameters: { roi, axis, block, mode },
            title: '运行单相 Schur 试验',
          })
        )
      )
    );
  const q = { roi, block, axis, mode };
  const [errors, schur, comparisons] = await Promise.all([
    ctx.science('measurements', { name: 'errors' }),
    ctx.science('measurements', { name: 'schur', ...q, limit: 500 }),
    ctx.science('measurements', { name: 'comparison', ...q, limit: 1000 }),
  ]);
  const schRows = schur.rows || [];
  const ratios = [...new Set(schRows.map((r) => r.exchange_trial_ratio))];
  const ratio = ratios.find((r) => String(r) === String(o.ratio)) ?? ratios[0];
  const timings = schRows.filter((r) => r.exchange_trial_ratio === ratio);
  const same = (comparisons.rows || []).filter((r) => r.exchange_trial_ratio === ratio);
  const data = timings.at(-1),
    controls = settings;
  ctx.onReductionDetails?.({roi,block,axis,mode,ratio,timings,comparisons:same,source:comparisons.source});
  if (ratios.length)
    controls.append(
      field(
        '交换试验比',
        select(
          ratios.map((v) => [v, fmt(v)]),
          ratio,
          (v) => ctx.update({ ratio: Number(v) }),
          '交换试验比'
        )
      )
    );
  const headers = [
    '时刻 t*',
    '活动未知数',
    '界面未知数',
    '内部消元',
    'Schur / s',
    '直接解 / s',
    '场差最大值',
  ];
  const values = timings.map((r) => [
    r.time_star,
    r.n_active,
    r.n_interface,
    r.internal_eliminated,
    r.elapsed_all_steps_s,
    r.reference_all_steps_s,
    r.max_field_difference,
  ]);
  const perf = panel(
    '同工况未知数与实测耗时',
    stack(table(headers, values, { compact: true }), source(schur.source)),
    {
      glyph: 'clock',
      action: btn(
        'CSV',
        () =>
          exportCSV(
            roi + '-Schur',
            schur.columns,
            timings.map((r) => schur.columns.map((k) => r[k]))
          ),
        { kind: 'mini' }
      ),
    }
  );
  if (tab === 'tests')
    return stack(
      menus,
      controls,
      paired(
        perf,
        panel(
          '单相试验任务',
          stack(
            kv([
              ['来源研究域', roi],
              ['对照轴', axis],
              ['试验时态', mode],
              ['交换比', ratio],
            ]),
            taskControl(ctx, {
              ops: ['reduce_network'],
              kind: 'real_index',
              parameters: { roi, block, axis, mode, exchange_ratio: ratio },
              title: '运行同域试验',
            })
          ),
          { glyph: 'play' }
        )
      ),
      panel(
        '出口通量逐记录对照',
        stack(
          text('有符号相对误差为 100 × (出口 q* − 基准 q*) / 基准 q*。基准 q* ≤ 1×10⁻⁸ 时留空。'),
          table(
            ['时刻 t*', '方法', '出口 q*', '基准 q*', '有符号相对误差 (%)'],
            same.map((r) => [
              r.time_star,
              methodName(r.model),
              r.q_out_star,
              r.reference_q_out_star,
              r.relative_q_error_pct,
            ])
          )
        ),
        {
          glyph: 'table',
          action: btn(
            '导出原值',
            () =>
              exportCSV(
                '同工况对照',
                comparisons.columns,
                same.map((r) => comparisons.columns.map((k) => r[k]))
              ),
            { kind: 'mini' }
          ),
        }
      )
    );
  const pair = ctx.catalog.models.filter((m) => m.roi === roi).sort((a, b) => a.block - b.block);
  const picks = div('viewer-meta');
  const view = sceneView(
    ctx,
    'fine',
    { roi, limit: 4800 },
    {
      cls: 'dual',
      second: { view: 'coarse', roi, limit: 4800 },
      state: { split: true },
      onPick: (hit, s) => {
        fill(ctx, picks, async () => {
          const v = await ctx.science(hit.primitive === 'lines' ? 'edge' : 'node', {
            model: hit.namespace,
            id: hit.id,
          });
          const info = kv([
            ['所选模型', v.model],
            ['对象 ID', v.id],
            ['类别', v.kind],
            ['体素 / 共面数', v.voxel_count ?? v.face_total],
          ]);
          if (hit.primitive !== 'points') return info;
          const other = pair.find((m) => m.id !== v.model)?.id;
          if (!other) return info;
          return stack(
            info,
            onExpand('同址标签交集 · ' + other, () => {
              const box = div('stack', loading());
              fill(ctx, box, async () => {
                if (!(await offers('/data/ownership')))
                  return note('当前服务已提供同域几何，需载入标签映射接口查询交集。');
                const ownership = await ctx.science('ownership', {
                  model: v.model,
                  id: v.id,
                  other,
                  limit: 1,
                });
                return stack(
                  table(
                    ['对照标签 ID', '重合体素'],
                    ownership.overlap.items.map((r) => [r.label, r.voxels])
                  ),
                  source(ownership.overlap.source)
                );
              });
              return box;
            })
          );
        });
      },
    }
  );
  const wide = Array.from(new Set(errors.rows.map((r) => r.model))).map((m) => {
    const out = { name: methodName(m) };
    for (const r of errors.rows.filter((r) => r.model === m))
      out['b' + r.block] = r.median_abs_relative_pct;
    return out;
  });
  const reductionSummary = tiles([
    ['对照模型', pair.length, pair.map((m) => m.block + '³').join(' / '), 'layers'],
    ['计时记录', schRows.length, `交换比 ${fmt(ratio)}`, 'clock'],
    ['误差汇总', errors.rows.length, '贯通工况逐记录', 'chart'],
    ['最大场差', data?.max_field_difference, data ? `${roi} · ${axis} · ${mode === 'steady' ? '稳态' : '瞬态'}` : '无计时记录', 'shield'],
  ]);
  return stack(
    menus,
    controls,
    reductionSummary,
    panel(
      '同一研究域 · 同步三维对照',
      stack(
        div(
          'equal',
          pair.map((m) =>
            div(
              'comparelabel',
              badge(m.block + '³', 'info'),
              el('strong', {}, m.block === 8 ? '基准模型' : '几何分块'),
              el('small', {}, `${fmt(m.counts.nodes)} 节点 / ${fmt(m.counts.edges)} 边`)
            )
          )
        ),
        view.root,
        picks
      ),
      { glyph: 'reduction', action: badge('相机同步', 'info') }
    ),
    paired(
      panel(
        '贯通工况 · 全部试验汇总',
        stack(
          chart(
            '出口流量相对误差中位数',
            wide,
            [
              { key: 'b8', label: '8³ 基准', color: color.ink },
              { key: 'b16', label: '16³ 分块', color: color.F },
            ],
            { x: 'name', bars: true, category: true, yLabel: '% · 对数刻度 log₁₀(1+误差)', logY: true }
          ),
          source(errors.source)
        ),
        { glyph: 'chart' }
      ),
      perf
    ),
    panel(
      '求解核验',
      data
        ? kv([
            ['工况', `${roi} / ${axis} / ${mode}`],
            ['出口流量绝对误差', data.absolute_q_error],
            ['最大场差', data.max_field_difference],
            ['时间口径', '所选工况全部时步'],
          ])
        : empty('所选工况没有计时记录')
    )
  );
}
export async function dynamic(ctx) {
  const o = ctx.options,
    tab = o.tab || 'state';
  const menus = tabs(
    [
      ['state', '压力与通量'],
      ['plans', '方案设计'],
      ['allocation', '井间分配'],
      ['optimize', '敏感性与优化'],
    ],
    tab,
    (v) => ctx.update({ tab: v })
  );
  if (tab === 'state' && ctx.model?.scientific_type) {
    const {scienceDynamic} = await import('./ui-scientific.js');
    return stack(menus, await scienceDynamic(ctx));
  }
  const rc = tab === 'plans' || tab === 'optimize' ? await (await import('./ui-rc.js')).planWorkspace(ctx,tab) : null;
  if (ctx.model?.engineering_forward && (tab === 'optimize' || tab === 'plans')) {
    const research = await ctx.get(`/models/${encodeURIComponent(ctx.model.id)}/research`, {project_id:ctx.project.id});
    if (research.available) {
      const colors = ['#497BA5','#198C76','#C47722'];
      const time = [...new Set(research.series.flatMap(s=>s.days))].sort((a,b)=>a-b);
      const combined = time.map(day => ({day, ...Object.fromEntries(research.series.flatMap((s, i) => {
        const k=s.days.indexOf(day);
        return k<0?[]:[[`oil${i}`,s.oil_sm3[k]],[`pressure${i}`,s.mean_pressure_MPa[k]]];
      }))}));
      const series = key => research.series.map((s,i)=>({key:key+i,label:s.name,seriesId:researchSeriesId(s),color:colors[i%colors.length]}));
      const compare = panel('英买 90 天研究方案', stack(
        kv([['历史截止',research.history_end_date],['候选方案',research.trials.length],['累计产油最高的可行方案',research.selected_plan]]),
        table(['方案','累计产油 (sm³)','累计注水 (sm³)','累计注气 (sm³)','末期压力范围 (MPa)','约束检查'],
          research.trials.map(t=>[t.name,fmt(t.produced_sm3?.oil),fmt(t.injected_sm3?.water),fmt(t.injected_sm3?.gas),
            t.pressure_end_range_MPa?.map(x=>fmt(x)).join(' – ') ?? '—', t.feasible ? '通过' : '未通过'])),
        chart('方案累计产油',combined,series('oil'),{x:'day',xLabel:'预测时间 (d)',yLabel:'sm³'}),
        chart('节点孔隙体积加权平均压力',combined,series('pressure'),{x:'day',xLabel:'预测时间 (d)',yLabel:'MPa'}),
        btn('导出方案对比',()=>exportJSON('英买研究方案对比.json',research))));
      return stack(menus,rc,compare);
    }
  }
  if (rc) return stack(menus, rc);
  if (tab === 'plans') return stack(menus, scenarioPage(ctx));
  if (tab === 'allocation' || tab === 'optimize')
    return stack(
      menus,
      two(
        panel(
          tab === 'allocation' ? '井间来源分配' : '开发优化',
          stack(
            badge('能力预留', 'warn'),
            text(
              tab === 'allocation'
                ? '井间分配需要已验证的示踪或来源跟踪结果、井对和时段。'
                : '可登记独立方案的开发目标和约束，待优化引擎注册后计算。'
            ),
            btn('打开方案设计', () => ctx.update({ tab: 'plans' }))
          )
        ),
        panel(
          '注册状态',
          kv(
            ctx.capabilities
              .filter((c) =>
                tab === 'allocation' ? c.operation === 'source_tracking' : c.operation === 'optimize'
              )
              .map((c) => [c.engine_id, c.reason || c.availability])
          )
        )
      )
    );
  const issue = blocker(ctx);
  if (issue) return stack(menus, empty('项目尚无单相状态数组', issue));
  const runs = (ctx.catalog.dynamic || []).filter((d) => !ctx.scope?.roi || d.roi === ctx.scope.roi);
  const rois = [...new Set(runs.map((d) => d.roi))];
  const roi = rois.includes(o.roi) ? o.roi : rois.includes('fault_track') ? 'fault_track' : rois[0];
  const byROI = runs.filter((r) => r.roi === roi);
  const run = byROI.find((r) => r.case === (o.case || 'transient')) || byROI[0];
  if (!run?.times?.length) return stack(menus, empty('研究域没有登记动态时步'));
  const times = run.times;
  let step = Math.max(0, Math.min(times.length - 1, Number(o.step) || 0)),
    mode = o.variable || 'both',
    target = o.target || null,
    frameVersion = 0,
    playing = false,
    timer,
    frameBusy = false;
  const props = div('stack', loading()),
    current = div('stack'),
    curve = div('stack', loading()),
    timeline = div('timebar');
  const slider = input(step, 'range', {
      min: 0,
      max: times.length - 1,
      step: 1,
      'aria-label': '实际时间步',
    }),
    clock = badge('', 'info'),
    play = btn('播放', () => toggle(), { disabled: times.length < 2 });
  const query = input(target?.id || '', 'text', {
    'aria-label': '动态对象编号',
    placeholder: '节点号或 flow:编号',
  });
  const base = { roi, case: run.case };
  let view;
  function displayMode() {
    if (!view?.viewer || !view.scene) return;
    const layers = {};
    for (const l of view.scene.layers)
      layers[l.name] = {
        visible: mode === 'both' || (mode === 'p' ? l.primitive === 'points' : l.primitive === 'lines'),
      };
    view.viewer.setState({ layers });
  }
  function markStep() {
    clock.textContent = `t* = ${fmt(times[step])}`;
    slider.value = step;
    slider.setAttribute('aria-valuetext', clock.textContent);
    o.step = step;
  }
  function toggle() {
    playing = !playing;
    play.textContent = playing ? '暂停' : '播放';
    clearInterval(timer);
    if (playing)
      timer = setInterval(() => {
        if (!frameBusy && !document.hidden) {
          if (step >= times.length - 1) {
            toggle();
            return;
          }
          setStep(step + 1);
        }
      }, 950);
  }
  ctx.onDispose(() => clearInterval(timer));
  function inspect(t) {
    target = t;
    o.target = t;
    query.value = t?.id || '';
    pickCurve();
    loadValues();
  }
  function loadValues() {
    if (!target) {
      props.replaceChildren(text('点选三维节点或边，或输入对象编号。'));
      return;
    }
    const t = { ...target },
      index = step;
    fill(ctx, props, async () => {
      const series = await ctx.science('dynamic', { ...base, [t.type]: t.id });
      const values = t.type === 'node' ? series.node_pressure_star : series.edge_flux_star;
      const v = values?.[index];
      return stack(
        kv([
          ['来源模型', series.model],
          ['对象编号', t.id],
          ['时刻 t*', times[index]],
          [t.type === 'node' ? '压力 p*' : '有符号通量 q*', v],
          ...(t.type === 'edge'
            ? [
                ['src / dst', series.edge_endpoints],
                ['通量方向', v == null ? '—' : v === 0 ? '零通量' : v > 0 ? 'src → dst' : 'dst → src'],
              ]
            : []),
        ]),
        btn('导出对象时序', () => exportJSON(`${roi}-${t.id}`, series), { glyph: 'download', kind: 'mini' })
      );
    });
  }
  let aggregate;
  function pickCurve() {
    const t = target ? { ...target } : null;
    fill(ctx, curve, async () => {
      let rows, title, y, label, shade;
      if (t) {
        const s = await ctx.science('dynamic', { ...base, [t.type]: t.id });
        const values = t.type === 'node' ? s.node_pressure_star : s.edge_flux_star;
        rows = s.times.map((time, i) => ({ time, value: values[i] }));
        title = `${t.type === 'node' ? '节点' : '连接'} ${t.id} · 状态历程`;
        y = t.type === 'node' ? 'p*' : 'q*';
        label = t.type === 'node' ? '压力' : '有符号通量';
        shade = t.type === 'node' ? color.ink : color.C;
      } else {
        if (!aggregate)
          aggregate = Promise.all(
            times.map(async (time, i) => {
              const s = await ctx.science('dynamic', { ...base, step: i });
              const values = s.edge_flux_star.filter((v) => number(v) != null);
              return {
                time,
                value: values.length ? values.reduce((max, v) => Math.max(max, Math.abs(v)), 0) : null,
              };
            })
          );
        rows = await aggregate;
        title = '各时步最大绝对边通量';
        y = '|q*|';
        label = '全边最大值';
        shade = color.C;
      }
      return chart(title, rows, [{ key: 'value', label, color: shade }], {
        x: 'time',
        xLabel: '无量纲时刻 t*',
        yLabel: y,
        selectX: times[step],
        onPick: (r) => setStep(times.indexOf(r.time)),
      });
    });
  }
  function setStep(next) {
    if (!Number.isInteger(next) || next < 0 || next >= times.length) return;
    step = next;
    o.step = step;
    markStep();
    loadValues();
    pickCurve();
    const stamp = ++frameVersion;
    frameBusy = true;
    ctx
      .science('scene', { view: 'dynamic', ...base, step, limit: 6000 })
      .then((scene) => {
        if (ctx.signal.aborted || stamp !== frameVersion) return;
        scene.roi = roi;
        if (view.viewer?.setScene) {
          view.viewer.setScene(scene);
          view.scene = scene;
          displayMode();
          current.replaceChildren(
            kv([
              ['时刻 t*', scene.time_star],
              ['固定压力色标 p*', scene.p_range],
              ['固定通量色标 q*', scene.q_range],
            ])
          );
        } else if (view.viewer) {
          ctx.update({ step });
        }
      })
      .catch((err) => {
        if (!ctx.signal.aborted && stamp === frameVersion)
          current.replaceChildren(note(err.message, 'warn'));
      })
      .finally(() => {
        if (stamp === frameVersion) frameBusy = false;
      });
  }
  function sceneStats(s) {
    current.replaceChildren(
      kv([
        ['时刻 t*', s.time_star],
        ['固定压力色标 p*', s.p_range],
        ['固定通量色标 q*', s.q_range],
      ])
    );
  }
  view = sceneView(
    ctx,
    'dynamic',
    { ...base, step, limit: 6000 },
    {
      onScene: (scene) => {
        scene.roi = roi;
        sceneStats(scene);
      },
      onReady: () => {
        displayMode();
        if (view.scene.step !== step) setStep(step);
      },
      onPick: (hit) => inspect({ type: hit.primitive === 'lines' ? 'edge' : 'node', id: hit.id }),
    }
  );
  slider.oninput = () => setStep(Number(slider.value));
  markStep();
  timeline.append(play, slider, clock);
  loadValues();
  pickCurve();
  const validate = () => {
    const s = query.value.trim();
    if (/^[1-9]\d*$/.test(s)) inspect({ type: 'node', id: Number(s) });
    else if (/^(flow|exchange):[1-9]\d*$/.test(s)) inspect({ type: 'edge', id: s });
    else toast('请输入正整数节点号或 flow:编号 / exchange:编号。', true);
  };
  query.onkeydown = (e) => {
    if (e.key === 'Enter') validate();
  };
  const cfg = [
    field(
      '研究域',
      select(
        rois.map((r) => [r, nameROI(r)]),
        roi,
        (v) => ctx.update({ roi: v, target: null, step: 0 }),
        '动态研究域'
      )
    ),
    field(
      '工况',
      select(
        byROI.map((d) => [d.case, d.case === 'transient' ? '瞬态' : '稳态']),
        run.case,
        (v) => ctx.update({ case: v, target: null, step: 0 }),
        '动态工况'
      )
    ),
    field(
      '显示字段',
      select(
        [
          ['both', '节点压力与边通量'],
          ['p', '节点压力 p*'],
          ['q', '边通量 q*'],
        ],
        mode,
        (v) => {
          mode = v;
          o.variable = v;
          displayMode();
        },
        '状态字段'
      )
    ),
  ];
  return stack(
    menus,
    workbench(
      panel(
        '场景与结果变量',
        stack(
          ...cfg,
          kv([
            ['数组模型', run.model],
            ['时间状态', times.length],
            ['物理单位', '无量纲'],
          ]),
          taskControl(ctx, {
            ops: ['simulate'],
            kind: 'real_index',
            title: '运行单相试验',
            parameters: { roi, mode: run.case, block: 16 },
          }),
          configuration(ctx, 'dynamic', o, ['roi', 'case', 'variable', 'step'])
        ),
        { glyph: 'filter' }
      ),
      panel('单相状态 · 三维网络', stack(view.root, timeline), {
        glyph: 'dynamic',
        action: badge('真实几何 · 单相试验', 'info'),
      }),
      stack(
        panel('状态与来源', stack(current, source(run.source)), { glyph: 'info' }),
        panel(
          '节点 / 边查询',
          stack(
            div('query', query, btn('查询', validate, { kind: 'mini' })),
            props,
            btn('查看全边汇总', () => inspect(null), { kind: 'mini' })
          ),
          { glyph: 'pin' }
        )
      ),
      panel('动态曲线', curve, { glyph: 'chart' })
    )
  );
}
