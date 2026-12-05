import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir } from 'node:fs/promises';
import { api, base, openBrowser, saveJSON } from './browser.mjs';

const output=process.argv[2]??'evidence/v4-r2/topology-edits';
const expected=process.env.NODSIM_EXPECTED_QA_WORKSPACE;
if(!expected)throw Error('Set the isolated topology-edit workspace explicitly');
const health=await api('/api/v1/health');
assert.equal(path.resolve(health.workspace),path.resolve(expected));
assert.match(path.basename(path.resolve(health.workspace)),/^topology-edit-qa-workspace/);
await mkdir(output,{recursive:true});
const root='yingmai-static';
const namespace='fault_track__baseline';
const params=new URLSearchParams({project_id:'yingmai',namespace});
const source=await api(`/api/v1/models/${root}/edit-source?${params}`);
assert.equal(source.head_model_id,root,'Use a new workspace for an immutable baseline');
assert.equal(source.editable,true);
async function owners(id,version) {
  const query=new URLSearchParams({project_id:'yingmai',id,model:namespace,limit:'2048'});
  if(version)query.set('model_version_id',version);
  return api(`/api/v1/data/ownership?${query}`);
}
const first=await owners('2');
const second=await owners('5');
const original=[...first.items,...second.items].sort((a,b)=>a[0]-b[0]||a[1]-b[1]||a[2]-b[2]);
assert.equal(original.length,first.total+second.total);
const report={base,root,namespace,checks:{},issues:[],passed:false};
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
page.on('pageerror',error=>report.issues.push(error.message));
const dialog=page.getByRole('dialog',{name:'模型手工编辑',exact:true});
const button=name=>dialog.getByRole('button',{name,exact:true});
const field=name=>dialog.getByLabel(name,{exact:true});
async function submit(control,suffix) {
  const [response]=await Promise.all([
    page.waitForResponse(item=>item.request().method()==='POST'&&new URL(item.url()).pathname.endsWith(suffix)),
    control.click(),
  ]);
  assert.ok(response.ok(),await response.text());
  return response.json();
}
async function draft(model) {
  const selected=page.getByLabel('当前模型版本',{exact:true});
  await selected.waitFor();
  if(await selected.inputValue()!==model)await selected.selectOption(model);
  await page.getByRole('button',{name:'编辑模型',exact:true}).click();
  const selector=field('编辑空间命名空间');
  await selector.waitFor();
  if(await selector.inputValue()!==namespace)await selector.selectOption(namespace);
  await field('编辑操作者').fill('R2 归档拓扑验收');
  const created=await submit(button('创建编辑草稿'),'/edit-drafts');
  assert.equal(created.base_model_id,model);
  await field('编辑操作').waitFor();
}
async function queue(operation,fields) {
  await field('编辑操作').selectOption(operation);
  for(const [name,value] of fields)await field(name).fill(String(value));
  await field('编辑原因').fill('核对原生体素归属和版本链');
  await field('编辑证据').fill(namespace+' 的已归档原始标签');
  await button('添加操作').click();
}
async function commit(preview) {
  assert.equal(await button('提交模型版本').isEnabled(),true);
  const saved=await submit(button('提交模型版本'),'/commit');
  assert.equal(saved.model.manifest.parent_hash,preview.base_hash);
  await button('选择新版本').click();
  await dialog.waitFor({state:'hidden',timeout:4500});
  await page.waitForFunction(id=>{
    const node=document.querySelector('[aria-label="当前模型版本"]');
    return node?.value===id;
  },saved.child_model_id);
  return saved;
}
try {
  await page.goto(`${base}/?project_id=yingmai#v4/17`);
  const login=page.getByRole('button',{name:/^登\s*录$/});
  await login.or(page.getByLabel('当前模型版本',{exact:true})).first().waitFor();
  if(await login.isVisible())await login.click();
  await draft(root);
  await queue('merge',[['待合并节点 ID（逗号分隔）','2,5']]);
  await button('撤销').click();
  assert.equal(await button('预览编辑').isDisabled(),true);
  await button('重做').click();
  const merged=await submit(button('预览编辑'),'/preview');
  assert.equal(merged.after.assigned,merged.before.assigned);
  assert.deepEqual(merged.after.class_voxels,merged.before.class_voxels);
  assert.equal(merged.after.nodes,merged.before.nodes-1);
  await page.screenshot({path:path.join(output,'17_合并预览.png')});
  const parent=await commit(merged);
  const mergedId=merged.events[0].after.node_ids[0];
  assert.deepEqual((await owners(mergedId,parent.child_model_id)).items,original);
  report.checks.merge={version:parent.child_model_id,node:mergedId,voxels:original.length,undoRedo:true};

  await draft(parent.child_model_id);
  const k=Math.max(...original.map(point=>point[2]));
  await queue('split',[['节点 ID',mergedId],['拆分索引',k]]);
  const split=await submit(button('预览编辑'),'/preview');
  assert.equal(split.before.assigned,split.after.assigned);
  assert.deepEqual(split.before.class_voxels,split.after.class_voxels);
  assert.equal(split.after.nodes,split.before.nodes+1);
  await page.screenshot({path:path.join(output,'17_拆分预览.png')});
  const child=await commit(split);
  assert.equal(child.model.parent_id,parent.child_model_id);
  const ids=split.events[0].after.node_ids;
  const [left,right]=await Promise.all(ids.map(id=>owners(id,child.child_model_id)));
  assert.deepEqual(left.items,original.filter(point=>point[2]<k));
  assert.deepEqual(right.items,original.filter(point=>point[2]>=k));
  assert.deepEqual((await owners('2')).items,first.items);
  assert.deepEqual((await owners('5')).items,second.items);
  const history=await api(`/api/v1/models/${child.child_model_id}/edit-history?${params}`);
  assert.deepEqual(history.items.map(record=>record.child_model_id),[parent.child_model_id,child.child_model_id]);
  report.checks.split={version:child.child_model_id,parent:parent.child_model_id,branches:[left.total,right.total],originalIntact:true};
  const work=page.locator('.v3-work-area');
  await work.locator('canvas[data-role="webgl"]').waitFor();
  const dock=page.locator('.v3-results');
  const tab=name=>dock.getByRole('tab',{name,exact:true});
  await tab('对象列表').click();
  await dock.getByRole('columnheader',{name:'节点编号',exact:true}).waitFor();
  assert.ok(await dock.locator('tbody tr').count()>0);
  await tab('编辑记录').click();
  await dock.getByText(child.child_model_id,{exact:true}).waitFor();
  await dock.getByText(parent.child_model_id,{exact:true}).first().waitFor();
  await tab('拓扑检查').click();
  await dock.getByText('已归属体素',{exact:true}).waitFor();
  const formatted=new Intl.NumberFormat('zh-CN').format(split.after.assigned);
  await dock.getByText(formatted,{exact:true}).waitFor();
  report.checks.split.resultTabs=true;
  await page.screenshot({path:path.join(output,'17_拆分版本.png')});
  async function edge(version,id) {
    const query=new URLSearchParams({project_id:'yingmai',model_version_id:version,id});
    return api(`/api/v1/data/edge?${query}`);
  }
  const testedEdge=(await api(`/api/v1/data/edges?project_id=yingmai&model_version_id=${child.child_model_id}&kind=flow&limit=5`)).items
    .find(record=>record.status==='active');
  assert.ok(testedEdge);
  await draft(child.child_model_id);
  await queue('close_edge',[['连接 ID',testedEdge.id]]);
  await dialog.getByText('请确认连接状态变更已获批准。',{exact:true}).waitFor();
  assert.equal(await button('预览编辑').isDisabled(),true);
  await field('已核实并批准连接状态变更').check();
  await button('添加操作').click();
  const close=await submit(button('预览编辑'),'/preview');
  const closed=await commit(close);
  assert.equal((await edge(closed.child_model_id,testedEdge.id)).status,'closed');
  assert.equal((await edge(child.child_model_id,testedEdge.id)).status,'active');
  await draft(closed.child_model_id);
  await queue('restore_edge',[['连接 ID',testedEdge.id]]);
  await field('已核实并批准连接状态变更').check();
  await button('添加操作').click();
  const restore=await submit(button('预览编辑'),'/preview');
  const restored=await commit(restore);
  assert.equal((await edge(restored.child_model_id,testedEdge.id)).status,'active');
  assert.equal((await edge(closed.child_model_id,testedEdge.id)).status,'closed');
  report.checks.edge={id:testedEdge.id,approvalRequired:true,closed:closed.child_model_id,restored:restored.child_model_id};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await saveJSON(path.join(output,'browser-report.json'),report);
  await browser.close();
}
