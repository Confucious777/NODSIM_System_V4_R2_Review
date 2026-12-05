import {
  activeJob, btn, details, domain, el, empty, exportJSON, field, items, jsonBox, kv, note, panel,
  pathID, row, select, stack, status, table, text, why,
} from './ui-core.js';
import { downloadLink, input, modal, operationName, paired, writable } from './ui-workspace.js';
import { assetPicker, blockersView } from './ui-v2-preparation.js';

const terminal = ['failed', 'cancelled', 'blocked', 'interrupted'];
const endpoint = (id, suffix) => `/workflows/${pathID(id)}${suffix ? '/' + suffix : ''}`;
const idOf = (record) => record.workflow_id || record.id;
const stateOf = (record) => record.state || record.status;
const stageOf = (template) => template.stage || template;

function submitDialog(ctx, templates, schemaVersion, savedConfigs, onSubmit) {
  const id = input('workflow-' + crypto.randomUUID(), 'text', {
    'aria-label': '工作流 ID', required: true, maxlength: 128, pattern: '[A-Za-z0-9][A-Za-z0-9_.\\-]{0,127}',
  });
  const kind = select(['real_index', 'synthetic', 'field'].map((value) => [value, domain(value)]),
    ctx.model?.data_kind || 'real_index', () => stages.forEach((stage) => stage.refreshAssets()), '工作流数据类型');
  const model = select([['', '不绑定模型'], ...ctx.data.models.map((record) => [record.id, record.name || record.id])],
    '', (id) => {
      const record = ctx.data.models.find((m) => m.id === id);
      if (record) kind.value = record.data_kind;
      kind.disabled = !!record;
      stages.forEach((stage) => stage.refreshAssets());
    }, '工作流模型版本');
  const selector = select(templates.map((template) => [stageOf(template).operation, operationName(stageOf(template).operation)]),
    stageOf(templates.find((template) => template.runnable) || templates[0]).operation, null, '工作流阶段类型');
  const stageHost = stack();
  const stages = [];
  let serial = 0;
  function updateStages() {
    stageHost.replaceChildren(...stages.map((stage, index) => {
      stage.refreshUpstream(stages.slice(0, index));
      return stage.root;
    }));
  }
  function addStage() {
    if (stages.length === 64) return;
    const template = templates.find((value) => stageOf(value).operation === selector.value);
    if (!template) return;
    const definition = stageOf(template);
    const stageID = `${definition.operation}-${++serial}`;
    const inputs = stack(), upstream = stack(), configuration = stack(), engineState = stack();
    const engines = template.engine_choices || [definition.engine_id];
    const engine = select(engines, definition.engine_id, () => stage.refreshAssets(), `阶段引擎 · ${stageID}`);
    const configVersion = select([], '', () => stage.refreshAssets(true), `阶段登记配置 · ${stageID}`);
    const requiresAsset = () => template.requires_source_asset && engine.value === definition.engine_id;
    let picker, dependencies = [];
    const getConfig = () => savedConfigs.find((record) => record.id === configVersion.value);
    const stage = {
      id: stageID, roles: definition.expected_roles,
      root: panel(operationName(definition.operation) + ' · ' + stageID, stack(
        kv([['引擎版本', definition.engine_version], ['预期输出', definition.expected_roles]]),
        field('阶段引擎', engine), engineState, configuration, upstream, inputs,
        btn(`移除阶段 ${stageID}`, () => {
          stages.splice(stages.indexOf(stage), 1);
          updateStages();
        }, { kind: 'mini' })
      )),
      refreshAssets(applyConfig = false) {
        const record = ctx.data.models.find((m) => m.id === model.value);
        const matches = savedConfigs.filter((entry) => engine.value === `reserved.${entry.kind}` &&
          entry.data_kind === kind.value && (!record || !entry.model_id || entry.model_id === record.id));
        const configId = configVersion.value;
        configVersion.replaceChildren(el('option', { value: '' }, '不引用已登记配置'), ...matches.map((entry) =>
          el('option', { value: entry.id }, entry.name + ' · ' + (entry.revision || 1))
        ));
        configVersion.value = matches.some((item) => item.id === configId) ? configId : '';
        const saved = getConfig();
        configuration.replaceChildren(...[matches.length ? field('阶段登记配置', configVersion) : null,
          saved ? kv([['登记配置 SHA-256', saved.config_hash]]) : null].filter(Boolean));
        engineState.replaceChildren(template.runnable && engine.value === definition.engine_id ? status('runnable_verified') :
          note(template.blocked_reason || '算法适配已延期。', 'warn'));
        const previous = new Set((applyConfig ? saved?.inputs : picker?.read())?.map((ref) => ref.asset_id));
        picker = assetPicker(ctx.data.assets.filter((asset) => asset.data_kind === kind.value &&
          (!asset.model_id || !record || asset.model_id === record.id) &&
          (!asset.scope_id || !record?.scope_id || asset.scope_id === record.scope_id) &&
          !(requiresAsset() && asset.storage === 'workspace' &&
            (asset.format !== 'csv' || asset.status !== 'validated'))),
        `输入资产 · ${stageID}`, [], 'v2-workflow-assets-' + stageID);
        picker.root.querySelectorAll('input').forEach((input) => { input.checked = previous.has(input.value); });
        picker.root.open = !!requiresAsset();
        inputs.replaceChildren(picker.root);
      },
      refreshUpstream(previous) {
        const selected = new Map(dependencies.map(({ parent, depend, transfer }) => [parent.id, [depend.checked, transfer.value]]));
        dependencies = previous.map((parent) => {
          const depend = el('input', { type: 'checkbox', checked: !!selected.get(parent.id)?.[0] });
          const transfer = select([['', '仅依赖状态'], ...parent.roles.map((role) => [role, role])],
            selected.get(parent.id)?.[1] || '', null, `引用 ${parent.id} 输出`);
          transfer.disabled = !depend.checked;
          depend.addEventListener('change', () => { transfer.disabled = !depend.checked; });
          return { parent, depend, transfer };
        });
        upstream.replaceChildren(...dependencies.map(({ parent, depend, transfer }) => row(
          el('label', { class: 'row' }, depend, `依赖 ${parent.id}`), transfer
        )));
      },
      read() {
        const refs = picker.read();
        if (requiresAsset() && !refs.length) throw new Error('请为 ' + stageID + ' 选择至少一个登记资产。');
        const linked = dependencies.filter(({ depend }) => depend.checked);
        const catalogAssets = refs.map((ref) => ctx.data.assets.find((asset) => asset.id === ref.asset_id));
        const saved = getConfig();
        const chosenModel = model.value || saved?.model_id || catalogAssets.find((asset) => asset.model_id)?.model_id;
        const chosenScope = catalogAssets.find((asset) => asset.scope_id)?.scope_id;
        return {
          stage_id: stageID, operation: definition.operation, engine_id: engine.value,
          engine_version: definition.engine_version, data_kind: kind.value,
          depends_on: linked.map(({ parent }) => parent.id),
          inputs: [...refs, ...linked.filter(({ transfer }) => transfer.value).map(({ parent, transfer }) => ({
            role: transfer.value, from_stage: parent.id, output_role: transfer.value,
          }))],
          config: { ...saved?.parameters, ...(chosenModel ? { model_id: chosenModel } : {}),
            ...(chosenScope ? { scope_id: chosenScope } : {}) },
          expected_roles: definition.expected_roles,
        };
      },
    };
    stages.push(stage);
    stage.refreshAssets();
    updateStages();
  }
  addStage();
  modal('提交工作流', stack(
    field('工作流 ID', id), field('工作流数据类型', kind), field('工作流模型版本', model),
    row(selector, btn('添加阶段', addStage, { glyph: 'plus' })), stageHost
  ), '运行工作流', async () => {
    if (!stages.length) throw new Error('请添加至少一个阶段。');
    const response = await ctx.write('/workflows', {
      schema_version: schemaVersion, project_id: ctx.project.id, workflow_id: id.value.trim(),
      stages: stages.map((stage) => stage.read()),
    });
    if (!ctx.signal.aborted) onSubmit(idOf(response?.workflow || response) || id.value.trim());
  });
}

function stagePageLink(ctx, stage) {
  const page = {
    inspect_data: 'seismic', build_network: 'units', graph_inspect: 'model',
    refine_connectivity: 'contacts', reduce_network: 'reduction', parameterize: 'simulation',
    simulate: 'simulation', history_match: 'history', optimize: 'dynamic',
  }[stage.operation];
  return page && btn(operationName(stage.operation), () => ctx.go(page), { kind: 'link' });
}

export function workflows(ctx) {
  const filters = row(), list = stack(), inspection = stack(), artifacts = stack(), feedback = stack();
  const eventList = stack(), resultBody = stack();
  const root = stack(panel('工作流运行', stack(filters, feedback, list), { glyph: 'jobs' }),
    paired(panel('阶段依赖与运行记录', stack(inspection, details('工作流事件', eventList)), { glyph: 'contacts' }),
      panel('已登记工作流成果', stack(artifacts, resultBody), { glyph: 'folder' })));
  root.id = 'v2-workflows';
  let selected = ctx.options.workflow || '', generation = 0, signature = '', artifactSignature = '', known = '',
    templates = [], schemaVersion = '2.0-workflow', running = false, busy = false;
  let after = 0, events = [], resultGeneration = 0;
  const scoped = { project_id: ctx.project.id };
  const submit = btn('提交工作流', async () => {
    submit.disabled = true;
    let configs = [];
    try { configs = items(await ctx.get(ctx.projectPath('v2-configs'))); }
    catch (err) {
      if (!ctx.signal.aborted) feedback.replaceChildren(note('读取登记配置失败 · ' + why(err), 'warn'));
    } finally { submit.disabled = false; }
    if (ctx.signal.aborted) return;
    submitDialog(ctx, templates, schemaVersion, configs, (id) => {
      choose(id);
      ctx.notify('工作流已提交');
    });
  }, { kind: 'primary', glyph: 'plus', disabled: true });
  filters.append(submit, btn('刷新工作流', () => poll(), { glyph: 'refresh' }));
  ctx.get('/workflows/templates', scoped).then((response) => {
    if (ctx.signal.aborted) return;
    templates = response.templates || items(response);
    schemaVersion = response.schema_version || schemaVersion;
    submit.disabled = !writable(ctx) || !templates.length;
  }).catch((err) => {
    if (!ctx.signal.aborted) filters.append(note('读取工作流模板失败 · ' + why(err), 'warn'));
  });
  function choose(id) {
    selected = id;
    ctx.options.workflow = id;
    generation++;
    signature = '';
    artifactSignature = '';
    inspection.replaceChildren(text('正在读取运行记录…'));
    artifacts.replaceChildren();
    resultBody.replaceChildren();
    eventList.replaceChildren();
    after = 0;
    events = [];
    resultGeneration++;
    poll();
  }
  function command(id, action) {
    return async () => {
      if (busy) return;
      busy = true;
      feedback.replaceChildren();
      try {
        await ctx.write(endpoint(id, action), {}, 'POST', scoped);
        if (!ctx.signal.aborted) {
          ctx.notify(action === 'cancel' ? '已请求取消工作流' : '已创建新的阶段运行尝试');
          if (selected === id) choose(id);
          else poll();
        }
      } catch (err) {
        if (!ctx.signal.aborted) feedback.replaceChildren(note(why(err), 'warn'));
      } finally { busy = false; }
    };
  }
  function showWorkflow(workflow) {
    const id = idOf(workflow), state = stateOf(workflow), stages = workflow.stages || [];
    const now = JSON.stringify(workflow);
    if (signature === now) return;
    signature = now;
    inspection.replaceChildren(
      kv([['工作流 ID', id], ['状态', status(state)], ['配置 SHA-256', workflow.config_hash || workflow.request_hash],
        ['软件版本', workflow.software_version], ['创建时间', workflow.created_at || workflow.created]]),
      row(btn('取消工作流', command(id, 'cancel'), {
        disabled: !writable(ctx) || !activeJob(state) || ['cancelling', 'cancel_requested'].includes(state),
      }), btn('重试工作流', command(id, 'resume'), { disabled: !writable(ctx) || !terminal.includes(state) ||
          !stages.some((stage) => ['failed', 'cancelled', 'interrupted'].includes(stateOf(stage))), glyph: 'refresh' })),
      table(['阶段', '操作', '依赖', '状态', '尝试'], stages.map((stage) => [
        stage.stage_id, stagePageLink(ctx, stage) || operationName(stage.operation),
        (stage.depends_on || []).join('、'), status(stateOf(stage)), stage.attempt || stage.attempt_number || stage.job_id,
      ]), { compact: true }),
      ...stages.map((stage) => details(`阶段记录 · ${stage.stage_id}`, stack(
        blockersView(stage), stage.error ? note(typeof stage.error === 'string' ? stage.error : JSON.stringify(stage.error), 'warn') : null,
        details('阶段输入、输出与尝试', jsonBox(stage), true)
      ))),
      details('工作流定义', jsonBox(workflow.request || workflow.definition || workflow))
    );
  }
  async function exportResult(workflowID, record) {
    const stamp = ++resultGeneration;
    try {
      const response = await ctx.get(endpoint(workflowID, 'export'), scoped);
      if (ctx.signal.aborted || workflowID !== selected || stamp !== resultGeneration) return;
      if (!record) {
        exportJSON(`${workflowID}-workflow`, response);
        return;
      }
      const saved = response.results.find((value) => value.id === record.id);
      if (!saved) throw new Error('已登记成果缺少对应内容。');
      resultBody.replaceChildren(
        kv([['结果角色', saved.role], ['SHA-256', saved.sha256]]),
        details('已核验成果内容', jsonBox(saved.content), true)
      );
    } catch (err) {
      if (!ctx.signal.aborted && workflowID === selected && stamp === resultGeneration)
        resultBody.replaceChildren(note('读取成果失败 · ' + why(err), 'warn'));
    }
  }
  function showArtifacts(workflow) {
    const id = idOf(workflow);
    const records = (workflow.stages || []).flatMap((stage) => (stage.attempts || [stage])
      .flatMap((attempt) => (attempt.outputs || []).map((output) => ({
        ...output, stage_id: stage.stage_id, attempt: attempt.attempt,
      }))));
    const now = JSON.stringify([id, stateOf(workflow), records]);
    if (artifactSignature === now) return;
    artifactSignature = now;
    artifacts.replaceChildren(
      btn('导出工作流记录', () => exportResult(id), { glyph: 'download' }),
      table(['阶段', '尝试', '角色', 'SHA-256', '文件'], records.map((record) => [
        record.stage_id, record.attempt, record.role, record.sha256,
        row(btn(`查看成果 ${record.role}`, () => exportResult(id, record), { kind: 'mini' }),
          downloadLink(ctx, `下载成果 ${record.role}`, endpoint(id, `artifacts/${pathID(record.id)}/download`),
            scoped, record.role + '.json')),
      ]), { compact: true, message: activeJob(stateOf(workflow)) ? '运行中，尚无已发布成果' : '本次工作流没有登记成果' })
    );
  }
  async function showEvents(id, stamp) {
    try {
      const response = await ctx.get(endpoint(id, 'events'), { ...scoped, after_seq: after });
      if (ctx.signal.aborted || stamp !== generation) return;
      const batch = items(response);
      after = response.next_after_seq ?? after;
      if (batch.length || !events.length) {
        events = [...events, ...batch].slice(-200);
        eventList.replaceChildren(table(['序号', '时间', '阶段', '状态', '事件'], events.map((event) => [
          event.seq, event.time, event.stage_id, status(stateOf(event)), event.error?.message || event.kind,
        ]), { compact: true, message: '当前工作流暂无事件' }));
      }
    } catch (err) {
      if (!ctx.signal.aborted && stamp === generation) eventList.replaceChildren(note('读取工作流事件失败 · ' + why(err), 'warn'));
    }
  }
  async function poll() {
    if (running || ctx.signal.aborted) return;
    running = true;
    let stamp = generation;
    try {
      const response = await ctx.get('/workflows', scoped);
      if (ctx.signal.aborted) return;
      const records = items(response).filter((record) => !record.project_id || record.project_id === ctx.project.id);
      if (!records.some((record) => idOf(record) === selected) && stamp === generation) selected = idOf(records[0] || {}) || '';
      const next = JSON.stringify([selected, records]);
      if (known !== next) {
        known = next;
        list.replaceChildren(table(['工作流 ID', '状态', '创建时间'], records.map((record) => [
          btn(idOf(record), () => choose(idOf(record)), { kind: 'mini' }), status(stateOf(record)), record.created_at || record.created,
        ]), { compact: true, message: '当前项目暂无工作流' }));
      }
      if (!selected) {
        inspection.replaceChildren(empty('尚未选中工作流'));
        artifacts.replaceChildren(empty('暂无已发布成果'));
        return;
      }
      const id = selected;
      stamp = generation;
      const value = await ctx.get(endpoint(id), scoped);
      if (ctx.signal.aborted || stamp !== generation) return;
      const workflow = value.workflow || value;
      showWorkflow(workflow);
      showArtifacts(workflow);
      await showEvents(id, stamp);
    } catch (err) {
      if (!ctx.signal.aborted && stamp === generation) list.replaceChildren(note('读取工作流失败 · ' + why(err), 'warn'));
      known = '';
    } finally { running = false; }
  }
  const timer = setInterval(poll, 1800);
  ctx.onDispose(() => clearInterval(timer));
  poll();
  return root;
}
