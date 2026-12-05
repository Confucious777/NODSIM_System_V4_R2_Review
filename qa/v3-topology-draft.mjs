import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, writeFile } from 'node:fs/promises';
import { base, openBrowser } from './browser.mjs';

if (process.env.NODSIM_V3_WRITE_QA !== '1') throw Error('Run against the isolated QA workspace.');
const out = process.argv[2] || 'evidence/v3-r1/topology-draft';
await mkdir(out, { recursive:true });
const { browser } = await openBrowser();
const page = await browser.newPage({ viewport:{width:1600,height:1000} });
page.setDefaultTimeout(12000);
const report = { base, checks:{}, issues:[] };
page.on('pageerror', error => report.issues.push(error.message));
const dialog = page.getByRole('dialog',{name:'模型手工编辑',exact:true});
const button = (root,name) => root.getByRole('button',{name,exact:true});
const model = page.getByLabel('当前模型版本',{exact:true});
const dock = page.locator('.v3-results');
const query = 'project_id=yingmai';
async function read(endpoint) {
  const response = await page.request.get(`${base}/api/v1${endpoint}`);
  assert.ok(response.ok(), await response.text());
  return response.json();
}
async function submit(name, endpoint) {
  const [response] = await Promise.all([
    page.waitForResponse(item=>item.request().method()==='POST' && endpoint.test(new URL(item.url()).pathname)),
    button(dialog,name).click(),
  ]);
  assert.ok(response.ok(), await response.text());
  return response.json();
}
try {
  await page.goto(`${base}/?project_id=yingmai#v3/17`);
  const login = page.getByRole('button',{name:/登\s*录/});
  if (await login.isVisible()) await login.click();
  const origin = await read(`/models/yingmai-static/edit-source?${query}`);
  const parent = origin.head_model_id;
  const namespace = origin.namespace;
  await model.selectOption(parent);
  const first = await read(`/data/node?${query}&model_version_id=${parent}&model=${namespace}&id=1`);
  const state = first.status === 'candidate' ? 'active' : 'candidate';
  await page.locator('#v2-edit-model').click();
  const draft = await submit('创建编辑草稿',/\/models\/[^/]+\/edit-drafts$/);
  assert.equal(draft.base_model_id,parent);
  await dialog.getByLabel('节点 ID',{exact:true}).fill('1');
  await dialog.getByLabel('目标状态',{exact:true}).selectOption(state);
  await dialog.getByLabel('编辑原因',{exact:true}).fill('独立工作区拓扑草稿续编验收');
  await dialog.getByLabel('编辑证据',{exact:true}).fill('使用已登记原生索引网络的节点 1');
  await button(dialog,'添加操作').click();
  await button(dialog,'关闭').click();
  await page.reload();
  await page.locator('#v2-edit-model').click();
  assert.equal(await dialog.getByLabel('已有编辑草稿 ID',{exact:true}).inputValue(),draft.id);
  await button(dialog,'载入编辑草稿').click();
  await dialog.getByText('独立工作区拓扑草稿续编验收',{exact:true}).waitFor();
  assert.equal(await button(dialog,'提交模型版本').isDisabled(),true);
  await button(dialog,'移除操作 1').click();
  assert.equal(await button(dialog,'预览编辑').isDisabled(),true);
  await button(dialog,'撤销').click();
  assert.equal(await button(dialog,'预览编辑').isEnabled(),true);
  await button(dialog,'重做').click();
  assert.equal(await button(dialog,'预览编辑').isDisabled(),true);
  await button(dialog,'撤销').click();
  await page.screenshot({path:path.join(out,'17_resumed_queue.png')});
  const preview = await submit('预览编辑',/\/edit-drafts\/[^/]+\/preview$/);
  assert.equal(preview.operations[0].status,state);
  await button(dialog,'关闭').click();
  await page.reload();
  await page.locator('#v2-edit-model').click();
  await button(dialog,'载入编辑草稿').click();
  await dialog.getByText(preview.expected_hash,{exact:true}).waitFor();
  const committed = await submit('提交模型版本',/\/edit-drafts\/[^/]+\/commit$/);
  assert.equal(committed.model.parent_id,parent);
  await button(dialog,'选择新版本').click();
  await page.waitForFunction(id=>document.querySelector('[aria-label="当前模型版本"]')?.value===id,committed.child_model_id);
  const child = await read(`/data/node?${query}&model_version_id=${committed.child_model_id}&model=${namespace}&id=1`);
  const unchanged = await read(`/data/node?${query}&model_version_id=${parent}&model=${namespace}&id=1`);
  assert.equal(child.status,state);
  assert.equal(unchanged.status,first.status);
  await page.evaluate(()=>{location.hash='#v3/24';});
  await dock.getByRole('tab',{name:'映射记录',exact:true}).click();
  await dock.getByRole('columnheader',{name:'重叠体素',exact:true}).waitFor();
  await page.screenshot({path:path.join(out,'24_lineage.png')});
  const mappings=await read(`/models/${committed.child_model_id}/mappings?${query}&child_id=1&limit=1`);
  assert.equal(mappings.parent_model_id,parent);
  assert.ok(mappings.total>0);
  report.checks.resume={draft:draft.id,nativeNamespace:namespace,parent,child:committed.child_model_id,previewHash:preview.expected_hash,nodeState:state,mappings:mappings.total};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(out,'topology-draft.json'),JSON.stringify(report,null,2));
  await browser.close();
}
