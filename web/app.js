import { v3Route } from './v3-catalog.js';
import { failureState } from './v3-states.js';
import { applyTokens } from './v3-theme.js';
import { enterWorkspace, signOut } from './local-entry.js';
import { preparation } from './ui-v2-preparation.js';
import {
  pages,
  routeKey,
  modelFor,
  api,
  items,
  pathID,
  domain,
  el,
  icon,
  btn,
  select,
  empty,
  loading,
  note,
  why,
  toast,
} from './ui-core.js';

const at = (id) => document.getElementById(id);
const collections = ['models', 'assets', 'scopes', 'scenarios', 'configs', 'results'];
const modules = {
  overview: './ui-management.js',
  jobs: './ui-jobs.js',
  seismic: './ui-spatial.js',
  units: './ui-spatial.js',
  contacts: './ui-spatial.js',
  model: './ui-spatial.js',
  reduction: './ui-analysis.js',
  simulation: './ui-analysis.js',
  history: './ui-analysis.js',
  dynamic: './ui-analysis.js',
};
let projects = [],
  capabilities = [],
  project = null,
  data = {},
  failures = {};
let selectedModel = '',
  selectedScope = '',
  loadingProject = false,
  projectLoad,
  pageLoad;
let entryPage = '',
  bootstrapSequence = 0;
let viewState = {},
  pageOptions = {},
  releases = [],
  catalog,
  catalogError,
  startError,
  registryError;
const pref = {
  get(k) {
    try {
      return sessionStorage.getItem('nodsim.ui.' + k);
    } catch {
      return null;
    }
  },
  set(k, v) {
    try {
      sessionStorage.setItem('nodsim.ui.' + k, v);
    } catch {
      /* Optional on restricted browsers. */
    }
  },
};
const go = (key) => {
  if (location.hash === '#' + key) render();
  else location.hash = key;
};
function dispose() {
  pageLoad?.abort();
  for (const fn of releases.splice(0)) {
    try {
      fn();
    } catch (err) {
      console.warn('视窗释放', err);
    }
  }
  document.querySelectorAll('dialog[open]').forEach((dialog) => dialog.close());
}
function changeModel(id) {
  selectedModel = id;
  pref.set(project.id + '.model', id);
  pageOptions = {};
  viewState = {};
  render();
}
function changeScope(id) {
  selectedScope = id;
  pref.set(project.id + '.scope', id);
  pageOptions = {};
  viewState = {};
  render();
}
function navigation(key, route) {
  document.body.classList.toggle('nodsim-v3', Boolean(route));
  if (route) {
    const group = (name, id, glyph, active) => el('a', {href:'#v3/'+id,class:'navitem',
      'aria-current':active ? 'page' : null},icon(glyph),el('span',{},name));
    const modulesV3 = [['项目概览','01','overview'],['多源数据管理','03','seismic'],['地震约束建模','09','model'],
      ['多尺度等效建模','20','reduction'],['油藏数值模拟','25','simulation'],['自动历史拟合','32','history'],['动态评价与优化','36','dynamic']];
    const main=modulesV3.map(([name,id,glyph])=>group(name,id,glyph,route.module===name));
    const caption=name=>el('div',{class:'v3-nav-caption'},name);
    at('nav').replaceChildren(el('div',{class:'v3-nav-main'},caption('项目'),main[0],caption('核心业务'),...main.slice(1)),
      el('div',{class:'v3-nav-bottom'},caption('辅助工具'),
      [['计算任务','44','jobs'],['成果管理','45','folder'],['系统设置','46','settings']].map(([name,id,glyph])=>group(name,id,glyph,route.id===id)),
      el('a',{class:'navitem',href:'#v3/46',title:'系统操作和数据说明'},icon('info'),el('span',{},'帮助')),
      el('a',{class:'navitem v3-legacy',href:'#overview'},el('span',{},'V2 工作台'))));
    return;
  }
  const nodes = [];
  let last = '';
  for (const [id, title, group, , glyph] of pages) {
    if (group !== last) nodes.push(el('div', { class: 'navgroup' }, group));
    last = group;
    nodes.push(
      el(
        'a',
        { href: '#' + id, 'aria-current': id === key ? 'page' : null, class: 'navitem', title },
        icon(glyph),
        el('span', {}, title)
      )
    );
  }
  at('nav').replaceChildren(...nodes);
}
const systemName = '节点网络油藏数值模拟系统';

function header(key, route) {
  const [, title, group, description] = route ? ['', route.title, route.module, route.description] : pages.find((p) => p[0] === key);
  document.title = `${title} · ${systemName}`;
  at('page-title').textContent = title;
  at('page-description').textContent = description;
  at('page-group').textContent = group;
  at('workspace').dataset.page = key;
  at('crumb').replaceChildren(
    el('a', { href: route ? '#v3/01' : '#overview', class: 'crumb-product' }, systemName),
    el('i', { 'aria-hidden': 'true' }, '/'),
    el('span', { class: 'crumb-group' }, group),
    el('i', { 'aria-hidden': 'true', class: 'crumb-group' }, '/'),
    el('span', { 'aria-current': 'page', class: 'crumb-active' }, title)
  );
  const projectSelect = select(
    projects.map((p) => [p.id, p.name]),
    project?.id,
    (id) => loadProject(id, true),
    '当前项目'
  );
  const modelSelect = select(
    (data.models || []).map((m) => [m.id, m.name]),
    selectedModel,
    changeModel,
    '当前模型版本'
  );
  const scopeSelect = select(
    (data.scopes || []).map((s) => [s.id, s.name]),
    selectedScope,
    changeScope,
    '当前研究域'
  );
  at('context').replaceChildren(
    ...[
      ['项目', projectSelect],
      ['研究域', scopeSelect],
      ['模型', modelSelect],
    ].map(([label, control]) => el('label', {}, el('small', {}, label), control))
  );
  const projectActions=route?[]:[btn('新建项目',newProject,{glyph:'plus'}),btn('导入项目 ZIP',importProjectArchive,{glyph:'folder'})];
  at('headtools').replaceChildren(...projectActions,btn('刷新',refresh,{glyph:'refresh'}));
  at('footer').replaceChildren(
    el('span', {}, route ? 'NODSIM · UI V4.0 R2' : `${systemName} · V2.0`),
    el(
      'span',
      {},
      project
        ? [project.name, domain(data.models?.find((x) => x.id === selectedModel)?.data_kind)].join('  /  ')
        : '本地服务'
    )
  );
}
async function importProjectArchive() {
  try {
    const {importProject}=await import('./ui-management.js');
    importProject((id,isOpen)=>bootstrap(id,isOpen));
  } catch(error) {
    toast(why(error),true);
  }
}
async function newProject() {
  try {
    const m = await import('./ui-management.js');
    m.createProject(async (id) => {
      await bootstrap(id);
    });
  } catch (err) {
    toast(why(err), true);
  }
}
async function bootstrap(requested, isCurrent = () => true) {
  const sequence = ++bootstrapSequence;
  try {
    const [p, c] = await Promise.allSettled([api('/projects'), api('/capabilities')]);
    if (sequence !== bootstrapSequence || !isCurrent()) return false;
    if (p.status === 'rejected') throw p.reason;
    projects = items(p.value);
    capabilities = c.status === 'fulfilled' ? items(c.value) : [];
    registryError = c.status === 'rejected' ? why(c.reason) : '';
    startError = null;
    const forceProject = v3Route(location.hash)?.id !== '01';
    const id = [requested, pref.get('project'), ...(forceProject ? [projects[0]?.id] : [])].find((v) =>
      projects.some((x) => x.id === v)
    );
    if (id) {
      await loadProject(id, project?.id !== id);
      return project?.id === id && (!requested || requested === id);
    } else {
      project = null;
      data = {};
      dispose();
      await render();
    }
  } catch (err) {
    if (!isCurrent()) return false;
    startError = err;
    await render();
  }
  return false;
}
async function loadProject(id, reset = false, pickedVersion) {
  ++bootstrapSequence;
  projectLoad?.abort();
  dispose();
  const control = new AbortController();
  projectLoad = control;
  const oldModel = selectedModel,
    oldScope = selectedScope;
  project = projects.find((p) => p.id === id);
  if (!project) return;
  const address = new URL(location.href);
  if (address.searchParams.has('project_id')) {
    address.searchParams.set('project_id', id);
    history.replaceState(null, '', address);
  }
  pref.set('project', id);
  loadingProject = true;
  startError = null;
  data = {};
  failures = {};
  catalog = null;
  catalogError = null;
  if (reset) {
    entryPage = '';
    viewState = {};
    pageOptions = {};
    selectedModel = '';
    selectedScope = '';
  }
  render();
  const read = (endpoint, params) => api(endpoint, { params, signal: control.signal });
  const keys = [...collections, 'jobs', 'catalog'];
  const results = await Promise.allSettled([
    ...collections.map((k) => read(`/projects/${pathID(id)}/${k}`)),
    read('/jobs', { project_id: id }),
    read('/data/catalog', { project_id: id }),
  ]);
  if (control.signal.aborted) return;
  results.forEach((result, i) => {
    const key = keys[i];
    if (key === 'catalog') {
      if (result.status === 'fulfilled') catalog = result.value;
      else catalogError = result.reason;
      return;
    }
    if (result.status === 'fulfilled')
      data[key] = items(result.value).filter((x) => !x.project_id || x.project_id === id);
    else {
      data[key] = [];
      failures[key] = why(result.reason);
    }
  });
  const desiredModel = pickedVersion || (reset ? pref.get(id + '.model') : oldModel);
  selectedModel =
    (
      data.models.find((m) => m.id === desiredModel) ||
      modelFor(data.models, 'real_index') ||
      data.models[0]
    )?.id || '';
  if (pickedVersion && selectedModel === pickedVersion) pref.set(id + '.model', selectedModel);
  const desiredScope = (pickedVersion && data.models.find((m) => m.id === pickedVersion)?.scope_id) ||
    (reset ? pref.get(id + '.scope') : oldScope);
  if (pickedVersion && selectedModel !== pickedVersion) toast('模型版本未在当前项目清单中找到', true);
  selectedScope = (data.scopes.find((s) => s.id === desiredScope) || data.scopes[0])?.id || '';
  loadingProject = false;
  await render();
}
const refresh = () => bootstrap(project?.id);
function pageContext(key, signal) {
  const currentProject = project;
  const pid = currentProject.id;
  const options = (pageOptions[key] ||= {});
  const get = (endpoint, params, requestSignal) => api(endpoint, {
    params, signal:requestSignal ? AbortSignal.any([signal,requestSignal]) : signal,
  });
  return {
    key,
    capture: new Map(),
    project: currentProject,
    data,
    capabilities,
    registryError,
    failures,
    catalog,
    catalogError,
    signal,
    options,
    model: data.models.find((m) => m.id === selectedModel),
    scope: data.scopes.find((s) => s.id === selectedScope),
    modelFor: (kind) => modelFor(data.models, kind, selectedModel),
    selectModel: changeModel,
    pickVersion: (id) => {
      if (signal.aborted) return;
      if (data.models.some((m) => m.id === id)) return changeModel(id);
      pageOptions = {};
      viewState = {};
      return loadProject(pid, false, id);
    },
    selectScope: changeScope,
    openModelResult: (modelId, page, options) => {
      if (signal.aborted || !data.models.some(model => model.id === modelId)) return;
      selectedModel = modelId;
      pref.set(pid + '.model', modelId);
      const destination = v3Route('#' + page)?.id ?? page;
      pageOptions = {[destination]: options};
      viewState = {};
      go(page);
    },
    get,
    science: (name, params) =>
      get('/data/' + name, {
        model_version_id: modelFor(
          data.models,
          name === 'series' && ['well', 'history'].includes(params?.name) ? 'synthetic' : 'real_index',
          selectedModel
        )?.id,
        ...params,
        project_id: pid,
      }),
    write: (endpoint, body, method, params) => api(endpoint, { body, method, params, signal }),
    projectPath: (collection) => `/projects/${pathID(pid)}/${collection}`,
    url: (endpoint, params) => {
      const u = new URL('/api/v1' + endpoint, location.origin);
      for (const [k, v] of Object.entries(params || {})) if (v != null) u.searchParams.set(k, v);
      return u.href;
    },
    update: (patch) => {
      if (signal.aborted) return;
      Object.assign(options, patch);
      render();
    },
    next: (page, patch = {}) => {
      if (signal.aborted) return;
      const nextKey = v3Route('#' + page)?.id ?? page;
      Object.assign((pageOptions[nextKey] ||= {}), patch);
      go(page);
    },
    refresh,
    go,
    onDispose: (fn) => {
      if (signal.aborted) fn();
      else releases.push(fn);
    },
    state: (key) => viewState[key],
    saveState: (key, val) => {
      if (!signal.aborted) viewState[key] = val;
    },
    newProject,
    notify: toast,
    reload: render,
  };
}
async function render() {
  dispose();
  const control = new AbortController();
  pageLoad = control;
  const route = v3Route(location.hash);
  const key = route?.id || routeKey(location.hash);
  if (!route && project && !loadingProject && entryPage !== key) {
    const kind = ['simulation', 'history'].includes(key)
      ? 'synthetic'
      : key === 'jobs'
        ? null
        : 'real_index';
    const previous = data.models?.find((m) => m.id === selectedModel);
    if (
      kind &&
      previous &&
      !previous.parent_id &&
      previous.data_kind !== 'field' &&
      previous.data_kind !== kind
    ) {
      const compatible = modelFor(data.models, kind);
      if (compatible) {
        selectedModel = compatible.id;
        pref.set(project.id + '.model', selectedModel);
      }
    }
    entryPage = key;
  }
  navigation(key, route);
  header(key, route);
  const content = at('content');
  content.setAttribute('aria-busy', 'true');
  if(route)content.dataset.v3State='loading';
  else delete content.dataset.v3State;
  if (startError) {
    if(route)content.dataset.v3State='failed';
    content.replaceChildren(
      empty('项目服务未连接', why(startError)),
      btn('重新连接', refresh, { glyph: 'refresh' })
    );
    content.removeAttribute('aria-busy');
    return;
  }
  if (route && !loadingProject) {
    content.replaceChildren(loading());
    try {
      const {renderScenario} = await import('./v3-workbench.js');
      const ctx = project ? pageContext(key, control.signal) : null;
      if (ctx) ctx.openProject = async (id) => { await loadProject(id, true); go('v3/02'); };
      const view = await renderScenario(route, ctx, {projects, newProject, importProject:importProjectArchive, available: Boolean(project),
        openProject: async id => { await loadProject(id, true); go('v3/02'); }});
      if (!control.signal.aborted) {
        content.dataset.v3State=view.querySelector('.v3-work-area')?.dataset.v3State??'ready';
        content.replaceChildren(view);
      }
    } catch (error) {
      if (!control.signal.aborted) {
        const outcome=failureState(error);
        content.dataset.v3State=outcome.state;
        content.replaceChildren(empty(outcome.title,why(error)),btn('重试读取',render));
      }
    } finally { if (!control.signal.aborted) content.removeAttribute('aria-busy'); }
    return;
  }
  if (loadingProject || !project) {
    content.replaceChildren(
      loadingProject ? loading('正在读取项目记录…') : empty('尚无项目', '新建空白项目或导入英买基线。')
    );
    content.removeAttribute('aria-busy');
    return;
  }
  const ctx = pageContext(key, control.signal);
  content.replaceChildren(loading());
  try {
    const mod = await import(modules[key]);
    if (control.signal.aborted) return;
    const result = await mod[key](ctx);
    if (control.signal.aborted) return;
    const errNotes = Object.entries(failures).map(([k, v]) =>
      note(`项目记录 ${k} 读取失败 · ${v}`, 'warn')
    );
    if (registryError) errNotes.push(note('能力注册表读取失败 · ' + registryError, 'warn'));
    content.replaceChildren(...errNotes, result, preparation(ctx));
    if (result.querySelector('.rail')) {
      const toggle = btn(
        '',
        () => {
          const hidden = document.body.classList.toggle('rail-hidden');
          pref.set('rail', hidden ? '1' : '0');
          toggle.setAttribute('aria-expanded', String(!hidden));
          toggle.title = hidden ? '展开属性栏' : '收起属性栏';
          toggle.setAttribute('aria-label', toggle.title);
        },
        {
          glyph: 'eye',
          title: document.body.classList.contains('rail-hidden') ? '展开属性栏' : '收起属性栏',
        }
      );
      toggle.setAttribute('aria-label', toggle.title);
      toggle.setAttribute('aria-expanded', String(!document.body.classList.contains('rail-hidden')));
      at('headtools').append(toggle);
    }
  } catch (err) {
    if (!control.signal.aborted)
      content.replaceChildren(note(why(err), 'warn'), btn('重试读取', render, { glyph: 'refresh' }));
  } finally {
    if (!control.signal.aborted) content.removeAttribute('aria-busy');
  }
}
if (enterWorkspace()) {
  at('skip').onclick = (event) => {
    event.preventDefault();
    at('workspace').focus();
  };
  const collapse = at('collapse');
  collapse.onclick = () => {
    const collapsed = document.body.classList.toggle('nav-small');
    collapse.setAttribute('aria-expanded', String(!collapsed));
    pref.set('nav', collapsed ? '1' : '0');
  };
  at('logout').onclick = () => {
    dispose();
    signOut();
  };
  if (pref.get('rail') === '1') document.body.classList.add('rail-hidden');
  if (pref.get('nav') === '1') {
    document.body.classList.add('nav-small');
    collapse.setAttribute('aria-expanded', 'false');
  }
  window.addEventListener('hashchange', () => {
    at('workspace').scrollTo(0, 0);
    render();
  });
  applyTokens();
  if (!location.hash) history.replaceState(null, '', '#v4/01');
  const initialRoute = v3Route(location.hash);
  navigation(initialRoute?.id || routeKey(location.hash), initialRoute);
  header(initialRoute?.id || routeKey(location.hash), initialRoute);
  bootstrap(new URLSearchParams(location.search).get('project_id'));
}
