import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { mkdir, readFile } from 'node:fs/promises';
import { api, base, openBrowser, saveJSON } from './browser.mjs';
import { byId } from '../web/v3-catalog.js';

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const workspace = path.join(root, 'evidence', 'v4-r2', 'qa-workspace');
const port = '8895';
assert.equal(base, `http://127.0.0.1:${port}`);
const health = () => api('/api/v1/health');
const initial = await health();
assert.equal(path.resolve(initial.workspace), workspace, 'Run on the isolated acceptance workspace');
assert.equal(path.resolve(initial.project_root), root);
const output = process.argv[2] || 'evidence/v4-r2/project-version';
await mkdir(output, { recursive: true });
const fixture = JSON.parse(await readFile(path.join(workspace, '..', 's03-business', 'browser-run.json'), 'utf8'));
assert.equal(fixture.base, base);
const foreground = promisify(execFile);
const control = (...args) => foreground(path.join(root, 'runtime', 'python.exe'),
  ['-X', 'utf8', path.join(root, 'scripts', 'control.py'), ...args, '--workspace', workspace],
  { cwd: root, timeout: 50000, windowsHide: true });
const report = { base, workspace, checks: {}, issues: [] };
const { browser } = await openBrowser();
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 }, acceptDownloads: true });
page.setDefaultTimeout(12000);
page.on('pageerror', error => report.issues.push(error.message));
const label = name => page.getByLabel(name, { exact: true });
const button = name => page.getByRole('button', { name, exact: true });
const project = label('当前项目');
const model = label('当前模型版本');
const dock = page.locator('.v3-results');
const stage = page.locator('.v3-work-area');
const createName = `V4 R2 验收 ${new Date().toISOString()}`;
const screenshot = name => page.screenshot({ path: path.join(output, name + '.png') });
const apiModel = id => api(`/api/v1/models/${id}/scientific?project_id=yingmai`);
async function loaded(id, expectedProject = 'yingmai', expectedModel) {
  await page.waitForFunction(({ title, expectedProject, expectedModel }) => {
    const content = document.querySelector('#content');
    const selectedProject = document.querySelector('select[aria-label="当前项目"]');
    const selectedModel = document.querySelector('select[aria-label="当前模型版本"]');
    return document.querySelector('#page-title')?.textContent === title && content?.querySelector('.v3-frame') &&
      content.getAttribute('aria-busy') !== 'true' && selectedProject?.value === expectedProject &&
      (expectedModel === undefined || selectedModel?.value === expectedModel);
  }, { title: byId[id].title, expectedProject, expectedModel });
}
async function open(id, expectedProject = 'yingmai', expectedModel) {
  await page.evaluate(id => { location.hash = `#v4/${id}`; }, id);
  await loaded(id, expectedProject, expectedModel);
}
async function activeModel(expected) {
  await loaded('02', 'yingmai', expected.model.id);
  await stage.locator('canvas[data-role=webgl]').waitFor();
  await dock.getByRole('cell', { name: String(expected.model.counts.nodes), exact: true }).first().waitFor();
  const [file] = await Promise.all([page.waitForEvent('download'), button('保存视角').click()]);
  const state = JSON.parse(await readFile(await file.path(), 'utf8'));
  assert.equal(state.context.project, 'yingmai');
  assert.equal(state.context.model, expected.model.id);
  assert.equal(state.context.panels[0].model, expected.scene.model);
  assert.equal(state.context.panels[0].domain, expected.scene.domain);
  assert.deepEqual(Object.keys(state.viewers[0].layers).sort(), expected.scene.layers.map(layer => layer.name).sort());
  return state.context;
}
async function verifyEmpty(id) {
  for (const collection of ['models', 'scopes', 'configs', 'assets']) {
    assert.deepEqual((await api(`/api/v1/projects/${id}/${collection}`)).items, [], collection);
  }
  assert.deepEqual((await api(`/api/v1/jobs?project_id=${id}`)).items, []);
}

try {
  const built = await apiModel(fixture.models.built);
  const edited = await apiModel(fixture.models.edited);
  assert.equal(edited.model.parent_id, built.model.id);
  await page.goto(`${base}/?project_id=yingmai#v4/01`);
  const login = page.getByRole('button', { name: /登\s*录/ });
  if (await login.isVisible()) await login.click();
  await loaded('01');
  await button('新建项目').click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('项目名称', { exact: true }).fill(createName);
  const [created] = await Promise.all([
    page.waitForResponse(response => response.ok() && response.request().method() === 'POST' &&
      new URL(response.url()).pathname === '/api/v1/projects'),
    dialog.getByRole('button', { name: '创建项目', exact: true }).click(),
  ]);
  const { id } = await created.json();
  assert.ok(id && id !== 'yingmai');
  report.createdProject = id;
  await loaded('01', id, '');
  await verifyEmpty(id);
  await label('搜索项目').fill(createName);
  assert.equal(await page.locator('.v3-project-card').count(), 1);
  await page.getByRole('heading', { name: createName, exact: true }).waitFor();
  await screenshot('01-created-project');

  await project.selectOption('yingmai');
  await open('24');
  await label('查找模型版本').fill(edited.model.id);
  await page.locator('.v3-model-versions').getByRole('button', { name: edited.model.name, exact: true }).click();
  await loaded('24', 'yingmai', edited.model.id);
  await dock.getByText(edited.model.id, { exact: true }).first().waitFor();
  await dock.getByText(built.model.id, { exact: true }).first().waitFor();
  await dock.getByRole('tab', { name: '验证记录', exact: true }).click();
  await dock.getByRole('button', { name: fixture.jobs.forward, exact: true }).waitFor();
  await screenshot('24-lineage-and-result');
  report.checks['24'] = { current: edited.model.id, parent: built.model.id, relatedJob: fixture.jobs.forward };

  await button('打开此模型').click();
  const stateEdited = await activeModel(edited);
  await model.selectOption(built.model.id);
  const stateBuilt = await activeModel(built);
  await model.selectOption(edited.model.id);
  await activeModel(edited);
  await screenshot('02-selected-model');
  report.checks['02'] = { switched: [stateEdited, stateBuilt], restored: false };

  await open('03','yingmai',edited.model.id);
  await stage.locator('canvas[data-role=webgl]').waitFor();
  await open('04','yingmai',edited.model.id);
  assert.equal(await stage.locator('.v3-slice-grid > *').count(),3);
  await open('09','yingmai',edited.model.id);
  const scopes = async () => (await api('/api/v1/projects/yingmai/scopes')).items;
  const parentScope = (await scopes()).find(scope => scope.id === 'yingmai-domain');
  await label('当前研究域').selectOption(parentScope.id);
  await loaded('09');
  const axes = ['IL 下界','IL 上界','XL 下界','XL 上界','k 下界','k 上界'];
  await label('研究区 IL 下界').fill('550');
  const boundary = await Promise.all(axes.map(async axis => Number(await label(`研究区 ${axis}`).inputValue())));
  assert.ok(boundary.every(Number.isInteger));
  assert.equal(boundary[0],550);
  const bounds = [boundary.slice(0,2),boundary.slice(2,4),boundary.slice(4,6)];
  await button('派生研究区').click();
  const scopeDialog = page.getByRole('dialog',{name:'派生研究域',exact:true});
  await scopeDialog.getByLabel('研究域名称',{exact:true}).fill(`${createName} 研究域`);
  const [submitted] = await Promise.all([
    page.waitForResponse(item => item.ok() && item.request().method() === 'POST' &&
      new URL(item.url()).pathname === '/api/v1/projects/yingmai/scopes'),
    scopeDialog.getByRole('button',{name:'保存研究域版本',exact:true}).click(),
  ]);
  const {request_id: scopeRequest, ...childScope} = await submitted.json();
  assert.ok(scopeRequest);
  assert.equal(childScope.parent_id,parentScope.id);
  assert.equal(childScope.coordinate_domain,'native_index');
  assert.deepEqual(childScope.bounds,bounds);
  assert.match(childScope.evidence,/原生 IL\/XL\/k 索引/);
  await label('当前研究域').selectOption(childScope.id);
  await loaded('09');
  await screenshot('09-derived-study-area');

  await open('46');
  await label('三维背景').selectOption('纯白');
  await label('鼠标方案').selectOption('web');
  await button('保存设置').click();
  await screenshot('46-saved');
  await open('02');
  await stage.locator('.v3-scene-grid[data-background="纯白"]').waitFor();
  assert.equal(await label('鼠标方案').inputValue(), 'web');

  const active = new Set(['queued', 'running', 'validating', 'cancel_requested']);
  assert.ok(!(await api('/api/v1/jobs')).items.some(job => active.has(job.status)), 'QA instance has an active job');
  await control('stop');
  await control('start', '--port', port, '--no-open');
  const restarted = await health();
  assert.equal(path.resolve(restarted.workspace), workspace);
  assert.notEqual(restarted.pid, initial.pid);
  await page.reload();
  await loaded('02', 'yingmai', edited.model.id);
  assert.deepEqual(await activeModel(edited), stateEdited);
  report.checks['02'].restored = true;
  assert.deepEqual((await scopes()).find(scope => scope.id === parentScope.id),parentScope);
  assert.deepEqual((await scopes()).find(scope => scope.id === childScope.id),childScope);
  await open('09');
  assert.equal(await label('当前研究域').inputValue(),childScope.id);
  assert.deepEqual(await Promise.all(axes.map(async axis => Number(await label(`研究区 ${axis}`).inputValue()))),boundary);
  report.checks['09'] = {parent:parentScope.id, child:childScope.id, bounds, originalPreserved:true, restored:true};
  await open('46');
  assert.equal(await label('三维背景').inputValue(), '纯白');
  assert.equal(await label('鼠标方案').inputValue(), 'web');
  await dock.getByRole('tab', { name: '恢复默认', exact: true }).click();
  await button('恢复默认设置').click();
  await page.reload();
  await loaded('46');
  assert.equal(await label('三维背景').inputValue(), '浅灰蓝');
  assert.equal(await label('鼠标方案').inputValue(), 'engineering');
  report.checks['46'] = { persisted: { background: '纯白', mouse: 'web' }, defaultsRestored: true };

  await open('01');
  await label('搜索项目').fill(createName);
  const card = page.locator('.v3-project-card').filter({ hasText: createName });
  await card.getByRole('button', { name: '打开项目', exact: true }).click();
  await loaded('02', id, '');
  assert.equal(await stage.locator('canvas[data-role=webgl]').count(), 0);
  await verifyEmpty(id);
  await screenshot('02-empty-project-after-restart');
  await project.selectOption('yingmai');
  await activeModel(edited);
  assert.deepEqual((await apiModel(built.model.id)).objects, built.objects, 'parent model changed');
  report.checks['01'] = { created: id, projectIsolated: true, reopenedAfterServerRestart: true, previousModelRestored: true };
  report.server = { before: initial.pid, after: restarted.pid };
  assert.deepEqual(report.issues, []);
  report.passed = true;
} catch (error) {
  report.failure = error.stack || error.message;
  throw error;
} finally {
  await saveJSON(path.join(output, 'project-version.json'), report);
  await browser.close();
}
