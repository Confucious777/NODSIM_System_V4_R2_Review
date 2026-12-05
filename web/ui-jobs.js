import {
  div,
  el,
  btn,
  row,
  stack,
  text,
  status,
  note,
  empty,
  loading,
  panel,
  tiles,
  kv,
  table,
  tabs,
  select,
  items,
  pathID,
  activeJob,
  stateLabel,
  domain,
  fmt,
  details,
  jsonBox,
  exportJSON,
  exportCSV,
  why,
  toast,
  saveFile,
} from './ui-core.js';
import {
  two,
  paired,
  source,
  taskControl,
  operationName,
  downloadLink,
  input,
  writable,
  modal,
  fill,
} from './ui-workspace.js';

import { workflows } from './ui-workflows.js';

const terminal = ['succeeded', 'failed', 'cancelled', 'blocked', 'interrupted'];
const columns = ['id', 'job_id', 'model_id', 'role', 'relative_path', 'size_bytes', 'sha256', 'data_kind'];
function resultTable(ctx, records, focus) {
  return table(
    ['成果文件', '用途', '数据种类', '字节', '下载'],
    records.map((r) => [
      r.relative_path || r.path || r.name,
      r.role,
      domain(r.data_kind),
      r.size_bytes,
      downloadLink(
        ctx,
        '下载',
        '/artifacts/' + pathID(r.id) + '/download',
        null,
        (r.relative_path || r.path || r.id).split('/').at(-1)
      ),
    ]),
    { onRow: focus ? (i) => focus(records[i]) : undefined, message: '当前筛选下没有已发布成果' }
  );
}
function manifest(ctx, job, host) {
  host.dataset.job = job.id;
  fill(ctx, host, async () => {
    const [m, arts] = await Promise.all([
      ctx.get('/jobs/' + pathID(job.id) + '/manifest'),
      ctx.get('/jobs/' + pathID(job.id) + '/artifacts'),
    ]);
    if (host.dataset.job !== job.id) return null;
    if (m.job_id !== job.id || m.model_version_id !== job.model_id || m.status !== 'succeeded')
      throw Error('成果清单与当前任务或模型版本不一致。');
    const results = items(arts).filter(
      (r) => r.job_id === job.id && (!r.project_id || r.project_id === ctx.project.id)
    );
    const scientificModel = ctx.data.models.find(model => model.id === job.model_id && model.scientific_type);
    const scientificRoute = job.operation === 'history_match' ? 'history' : 'simulation';
    let generated = null;
    try {
      const registered = await ctx.get(ctx.projectPath('models'));
      if (ctx.signal.aborted || host.dataset.job !== job.id) return null;
      const versions = items(registered).filter(model =>
        model.project_id === ctx.project.id && model.source_job_id === job.id
      );
      if (versions.length) generated = table(['生成模型', '模型编号', '父版本', '打开'], versions.map(model => [
        model.name, model.id, model.parent_id,
        btn('查看生成模型', () => {
          if (ctx.signal.aborted || host.dataset.job !== job.id) return;
          if (!ctx.data.models.some(item => item.id === model.id)) ctx.data.models.push(model);
          ctx.openModelResult(model.id, 'v4/24', {});
        }, { kind: 'mini' })
      ]));
    } catch (error) {
      if (ctx.signal.aborted || host.dataset.job !== job.id) return null;
      generated = note('生成模型登记读取失败 · ' + why(error), 'warn');
    }
    return stack(
      scientificModel && results.some(result => result.role === 'solver_axes') ? btn('恢复本轮业务结果', () => {
        ctx.openModelResult(scientificModel.id, scientificRoute,
          {tab: scientificRoute === 'history' ? 'compare' : 'curves', scienceJob: job.id});
      }, {glyph: 'arrow'}) : null,
      el(
        'a',
        {
          class: 'btn primary',
          href: '/result.html?job=' + pathID(job.id),
          target: '_blank',
          rel: 'noopener',
        },
        '打开计算结果'
      ),
      kv([
        ['模型版本', m.model_version_id],
        ['引擎版本', m.engine_version],
        ['数据种类', domain(m.data_kind)],
        ['成果件数', results.length],
      ]),
      generated,
      source(m.metrics, '任务指标'),
      resultTable(ctx, results),
      details('完整成果清单', jsonBox(m)),
      btn('导出清单 JSON', () => exportJSON('成果清单-' + job.id, m), { glyph: 'download' })
    );
  });
}
function resultsPage(ctx) {
  const list = ctx.data.results;
  const grid = div('stack'),
    record = div('stack', empty('选择成果查看文件和计算来源'));
  const q = input('', 'search', { 'aria-label': '成果筛选', placeholder: '任务编号、文件或用途' }),
    models = select(
      [['', '全部模型'], ...ctx.data.models.map((m) => [m.id, m.name])],
      ctx.options.resultModel || '',
      null,
      '成果模型'
    );
  const roles = select(
    [['', '全部用途'], ...Array.from(new Set(list.map((r) => r.role).filter(Boolean))).map((s) => [s, s])],
    '',
    null,
    '成果用途'
  );
  let filtered = [];
  function inspect(r) {
    record.replaceChildren(
      kv([
        ['文件', r.relative_path || r.path],
        ['用途', r.role],
        ['模型 ID', r.model_id],
        ['数据种类', domain(r.data_kind)],
        ['坐标域', domain(r.coordinate_domain)],
        ['单位', r.units],
        ['字节数', r.size_bytes],
        ['SHA-256', r.sha256],
      ]),
      btn('查看来源任务', () => ctx.update({ tab: 'list', job: r.job_id, status: 'all' }), {
        glyph: 'arrow',
      }),
      source(r, '登记记录')
    );
  }
  function draw() {
    const term = q.value.trim().toLowerCase();
    filtered = list.filter(
      (r) =>
        (!models.value || r.model_id === models.value) &&
        (!roles.value || r.role === roles.value) &&
        [r.job_id, r.role, r.relative_path || r.path, r.sha256].join(' ').toLowerCase().includes(term)
    );
    grid.replaceChildren(resultTable(ctx, filtered, inspect));
    if (filtered.length) inspect(filtered[0]);
    else record.replaceChildren(empty('尚无匹配成果'));
  }
  q.oninput = draw;
  models.onchange = draw;
  roles.onchange = draw;
  draw();
  return two(
    panel(
      '已发布成果',
      stack(
        div(
          'filterbar results-filter',
          q,
          models,
          roles,
          btn(
            '导出索引',
            () =>
              exportCSV(
                '成果索引',
                columns,
                filtered.map((r) => columns.map((c) => r[c]))
              ),
            { glyph: 'download' }
          )
        ),
        grid
      ),
      { glyph: 'file' }
    ),
    panel('文件来源', record, { glyph: 'pin' })
  );
}
export async function jobs(ctx) {
  const tab = ctx.options.tab || 'list';
  const menus = tabs(
    [
      ['list', '后台任务'],
      ['results', '成果档案'],
      ['export', '项目导出'],
      ['workflows', '工作流'],
    ],
    tab,
    (v) => ctx.update({ tab: v })
  );
  if (tab === 'workflows') return stack(menus, workflows(ctx));
  if (tab === 'results') return stack(menus, resultsPage(ctx));
  if (tab === 'export')
    return stack(
      menus,
      two(
        panel(
          '项目快照 ZIP',
          stack(
            kv([
              ['项目', ctx.project.name],
              ['模型版本', ctx.data.models.length],
              ['登记资产', ctx.data.assets.length],
              ['运行记录', ctx.data.jobs.length],
              ['已发布文件', ctx.data.results.length],
            ]),
            row(
              downloadLink(ctx, '下载项目 ZIP', ctx.projectPath('export'), null, ctx.project.name + '.zip'),
              downloadLink(ctx, '下载 V2 项目 ZIP', ctx.projectPath('v2-export'), null, ctx.project.name + '-V2.zip')
            )
          ),
          { glyph: 'download' }
        ),
        panel(
          '导出内容',
          text('工程表、任务输入与日志、已发布成果和摘要随项目导出。大型只读源档案保留相对路径与 SHA-256。')
        )
      )
    );
  const storageKey = `nodsim.v4.tasks:${ctx.project.id}`;
  let saved = {};
  let lastSaved;
  try {
    lastSaved = sessionStorage.getItem(storageKey);
    saved = JSON.parse(lastSaved) ?? {};
  } catch { /* The task list remains usable without session storage. */ }
  const requestedJob = ctx.options.job || saved.job;
  const useSavedFilters = !ctx.options.job || ctx.options.job === saved.job;
  if (requestedJob && !ctx.data.jobs.some((job) => job.id === requestedJob)) {
    ctx.data.jobs = items(await ctx.get('/jobs', { project_id: ctx.project.id })).filter(
      (job) => job.project_id === ctx.project.id
    );
  }
  let jobs = ctx.data.jobs,
    selected = jobs.find((job) => job.id === requestedJob)?.id ?? jobs[0]?.id,
    localEvents = [],
    after = 0,
    seenJob = '',
    generation = 0,
    busy = false,
    dirty = false,
    artifactCount = ctx.data.results.length;
  const cards = div('stack'),
    list = div('stack'),
    detail = div('stack'),
    logs = div('stack'),
    published = div('stack'),
    connection = div('errslot');
  const filter = select(
    [
      ['all', '全部状态'],
      ...[
        'running',
        'queued',
        'validating',
        'succeeded',
        'failed',
        'cancelled',
        'blocked',
        'interrupted',
        'cancel_requested',
      ].map((s) => [s, stateLabel(s)]),
    ],
    useSavedFilters ? (ctx.options.status || saved.status || 'all') : 'all',
    null,
    '任务状态'
  );
  const savedQuery = useSavedFilters && typeof saved.query === 'string' ? saved.query : '';
  const query = input(savedQuery, 'search', { placeholder: '按引擎或任务编号查找', 'aria-label': '筛选任务' });
  function rememberSelection() {
    ctx.options.job = selected || null;
    ctx.options.status = filter.value;
    const state = JSON.stringify({ job: selected || null, status: filter.value, query: query.value });
    if (state === lastSaved) return;
    try {
      sessionStorage.setItem(storageKey, state);
      lastSaved = state;
    } catch { /* The task list remains usable without session storage. */ }
  }
  function clearSelection() {
    published.dataset.job = '';
    selected = '';
    seenJob = '';
    localEvents = [];
    after = 0;
    generation++;
    detail.replaceChildren(empty('未选中任务'));
    ctx.onJobDetails?.(null);
    logs.replaceChildren(empty('暂无任务日志'));
    published.replaceChildren();
  }
  function choose(id) {
    if (id === selected) return;
    selected = id;
    published.dataset.job = id;
    ctx.options.job = id;
    generation++;
    drawList();
    detail.replaceChildren(loading());
    logs.replaceChildren(loading());
    published.replaceChildren();
    poll();
  }
  function drawList() {
    const found = jobs.filter(
      (j) =>
        (filter.value === 'all' || j.status === filter.value) &&
        [j.id, j.engine_id, operationName(j.operation)]
          .join(' ')
          .toLowerCase()
          .includes(query.value.toLowerCase())
    );
    if (!found.some((j) => j.id === selected)) {
      if (found.length) {
        selected = found[0].id;
        generation++;
      } else clearSelection();
    }
    rememberSelection();
    list.replaceChildren(
      table(
        ['任务 / 引擎', '状态', '阶段', '提交时间'],
        found.map((j) => [
          stack(el('strong', {}, operationName(j.operation)), el('small', {}, j.engine_id)),
          status(j.status),
          j.phase,
          j.created_at,
        ]),
        {
          onRow: (i) => choose(found[i].id),
          select: found.findIndex((j) => j.id === selected),
          message: '没有符合条件的任务',
        }
      )
    );
    cards.replaceChildren(
      tiles([
        ['项目任务', jobs.length, '后台运行记录', 'jobs'],
        ['进行中', jobs.filter((j) => activeJob(j.status)).length, '含排队与校验', 'clock'],
        ['已完成', jobs.filter((j) => j.status === 'succeeded').length, '已发布计算成果', 'shield'],
        ['成果文件', artifactCount, '已登记文件', 'file'],
      ])
    );
  }
  function changeFilters() {
    drawList();
    poll();
  }
  filter.onchange = changeFilters;
  query.oninput = changeFilters;
  function command(job, action) {
    modal(
      action === 'retry' ? '重试任务' : '取消任务',
      stack(
        kv([
          ['任务', job.id],
          ['引擎', job.engine_id],
          ['当前状态', status(job.status)],
        ]),
        text(
          action === 'retry'
            ? '使用原请求创建独立任务，并保留本次日志。'
            : '停止此任务的执行，已写入的诊断日志保留。'
        )
      ),
      action === 'retry' ? '创建重试任务' : '确认取消',
      async () => {
        const result = await ctx.write('/jobs/' + pathID(job.id) + '/' + action, {});
        if (ctx.signal.aborted) return;
        selected = result.job_id || result.id || job.id;
        ctx.options.job = selected;
        query.value = '';
        filter.value = 'all';
        ctx.options.status = 'all';
        generation++;
        toast(action === 'retry' ? '已创建重试任务' : '取消请求已提交');
        poll();
      }
    );
  }
  let rendered = '',
    shownManifest = '';
  async function poll() {
    if (ctx.signal.aborted) return;
    if (busy) {
      dirty = true;
      return;
    }
    busy = true;
    try {
      const fetched = items(await ctx.get('/jobs', { project_id: ctx.project.id })).filter(
        (j) => !j.project_id || j.project_id === ctx.project.id
      );
      if (ctx.signal.aborted) return;
      const finalChanged = fetched.some(
        (j) => terminal.includes(j.status) && !jobs.some((k) => k.id === j.id && k.status === j.status)
      );
      jobs = fetched;
      ctx.data.jobs = jobs;
      if (finalChanged || !rendered) {
        const a = await ctx.get(ctx.projectPath('results'));
        if (ctx.signal.aborted) return;
        ctx.data.results = items(a).filter((r) => !r.project_id || r.project_id === ctx.project.id);
        artifactCount = ctx.data.results.length;
      }
      drawList();
      if (!selected) return;
      const id = selected;
      const stamp = generation;
      if (seenJob !== id) {
        published.dataset.job = id;
        localEvents = [];
        after = 0;
        rendered = '';
        shownManifest = '';
        published.replaceChildren();
        seenJob = id;
      }
      const [job, events] = await Promise.all([
        ctx.get('/jobs/' + pathID(id)),
        ctx.get('/jobs/' + pathID(id) + '/events', { after_seq: after }),
      ]);
      if (
        ctx.signal.aborted ||
        id !== selected ||
        generation !== stamp ||
        job.project_id !== ctx.project.id
      )
        return;
      const newEvents = items(events).filter((e) => e.seq > after && (!e.job_id || e.job_id === id));
      localEvents.push(...newEvents);
      if (newEvents.length) after = newEvents.at(-1).seq;
      if (newEvents.length === 500) dirty = true;
      const signature = JSON.stringify([id, job.status, job.phase, job.progress, job.error, after]);
      if (rendered !== signature) {
        rendered = signature;
        ctx.onJobDetails?.(job,localEvents);
        const info = [
          ['任务 ID', job.id],
          ['任务状态', status(job.status)],
          ['引擎', job.engine_id],
          ['模型', job.model_id],
          ['阶段', job.phase],
          ['进度', job.progress != null ? fmt(job.progress * 100) + '%' : '引擎未报告百分比'],
          ['提交', job.created_at],
          ['完成', job.finished_at],
          ['父任务', job.parent_job_id],
          ['输入 SHA-256', job.request_hash],
        ];
        detail.replaceChildren(
          kv(info),
          job.error ? note(fmt(job.error), 'warn') : document.createTextNode(''),
          details('输入与参数快照', jsonBox(job.request || {})),
          row(
            btn('取消任务', () => command(job, 'cancel'), {
              disabled: !writable(ctx) || !activeJob(job.status) || job.status === 'cancel_requested',
            }),
            btn('重试', () => command(job, 'retry'), {
              disabled: !writable(ctx) || !terminal.includes(job.status),
              glyph: 'refresh',
            })
          )
        );
        const logText = localEvents
          .map(
            (v) =>
              `${v.seq}\t${v.time || v.created_at || ''}\t[${v.kind || v.phase || ''}] ${v.message || ''}`
          )
          .join('\n');
        logs.replaceChildren(
          localEvents.length ? el('pre', { class: 'log' }, logText) : empty('服务端尚无日志'),
          row(
            btn('导出日志', () => saveFile(id + '.log', logText, 'text/plain;charset=utf-8'), {
              disabled: !localEvents.length,
              glyph: 'download',
            }),
            btn(
              '复制日志',
              async () => {
                try {
                  await navigator.clipboard.writeText(logText);
                  toast('日志已复制');
                } catch {
                  toast('浏览器未允许复制，可导出日志。', true);
                }
              },
              { disabled: !localEvents.length }
            )
          )
        );
      }
      if (job.status === 'succeeded' && shownManifest !== id) {
        shownManifest = id;
        manifest(ctx, job, published);
      } else if (job.status !== 'succeeded') {
        published.replaceChildren(text('成果将于任务成功并通过文件校验后登记。'));
      }
      connection.replaceChildren();
    } catch (err) {
      if (!ctx.signal.aborted) connection.replaceChildren(note('任务刷新失败 · ' + why(err), 'warn'));
    } finally {
      busy = false;
      if (dirty && !ctx.signal.aborted) {
        dirty = false;
        queueMicrotask(poll);
      }
    }
  }
  drawList();
  poll();
  const timer = setInterval(() => {
    if (!document.hidden) poll();
  }, 2200);
  ctx.onDispose(() => clearInterval(timer));
  return stack(
    menus,
    cards,
    connection,
    two(
      panel('任务列表', stack(div('filterbar task-filter', filter, query, btn('刷新任务', poll, { glyph: 'refresh' })), list), {
        glyph: 'jobs',
      }),
      stack(
        panel('提交计算', taskControl(ctx), { glyph: 'play' }),
        panel('任务详情', detail, { glyph: 'info' })
      )
    ),
    paired(
      panel('运行日志', logs, { glyph: 'file' }),
      panel('任务成果与清单', published, { glyph: 'folder' })
    )
  );
}
