import assert from 'node:assert/strict';
import path from 'node:path';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {base,openBrowser} from './browser.mjs';

const output=process.argv[2]||'evidence/v3-r1/model-lineage';
await mkdir(output,{recursive:true});
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
const report={base,issues:[],checks:{}};
page.on('pageerror',error=>report.issues.push(error.message));
const scientific=JSON.parse(await readFile('evidence/v3-r1/simulation-plan/simulation-plan.json','utf8'));
const project='yingmai';
const model=scientific.checks.preflight.model_id;
const query=`project_id=${project}`;
const control=name=>page.getByLabel(name,{exact:true});
const button=(name,root=page)=>root.getByRole('button',{name,exact:true});
async function read(endpoint) {
  const response=await page.request.get(`${base}/api/v1${endpoint}`);
  assert.ok(response.ok(),await response.text());
  return response.json();
}
try {
  const health=await read('/health');
  assert.match(health.workspace,/[\\/]s03-regression-workspace$/);
  const references=await read(`/models/${model}/references?${query}&limit=100`);
  assert.equal(references.model_id,model);
  assert.ok(references.source_job);
  assert.ok(references.groups.jobs.items.some(item=>item.id===scientific.checks.task.id));
  assert.ok(references.groups.configurations.items.some(item=>item.id===scientific.checks.task.plan));
  assert.ok(references.groups.artifacts.total>0);
  const single=await read(`/models/${model}/references?${query}&limit=1&offset=1`);
  assert.equal(single.groups.artifacts.total,references.groups.artifacts.total);
  assert.notEqual(single.groups.artifacts.items[0].id,references.groups.artifacts.items[0].id);
  report.checks.linked={model,source:references.source_job.id,counts:Object.fromEntries(Object.entries(references.groups).map(([key,value])=>[key,value.total]))};

  await page.goto(`${base}/?project_id=${project}#v3/24`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  await control('当前模型版本').selectOption(model);
  await button('查看版本引用').click();
  const refs=page.getByRole('dialog',{name:'模型版本引用'});
  await refs.getByLabel('版本引用类型',{exact:true}).selectOption('configurations');
  await refs.getByText(scientific.checks.task.plan,{exact:true}).waitFor();
  await page.screenshot({path:path.join(output,'24_references.png')});
  await button('关闭',refs).click();

  await page.evaluate(()=>{location.hash='#v3/18';});
  await control('对照版本').selectOption(references.parent_model_id);
  await page.getByRole('tab',{name:'对比统计',exact:true}).click();
  const comparison=page.getByRole('tabpanel',{name:'对比统计'});
  await comparison.getByRole('columnheader',{name:'孔隙体积 (m³)',exact:true}).waitFor();
  for(const id of [model,references.parent_model_id]) {
    const geometry=await read(`/models/${id}/scientific?${query}`);
    const sum=Object.values(geometry.objects).filter(item=>Number.isSafeInteger(item.id)).reduce((total,item)=>total+item.pv,0);
    const row=comparison.getByRole('row').filter({hasText:id});
    const amount=Number((await row.getByRole('cell').last().textContent()).replaceAll(',',''));
    assert.ok(Math.abs(amount-sum)<=Math.max(0.001,Math.abs(sum)*5e-6));
  }
  await page.getByRole('tab',{name:'运行日志',exact:true}).click();
  const runLog=page.getByRole('tabpanel',{name:'运行日志'});
  const sourceTask=await read(`/jobs/${references.source_job.id}`);
  await runLog.getByText(sourceTask.request_hash,{exact:true}).waitFor();
  await runLog.getByText(sourceTask.request_hash,{exact:true}).scrollIntoViewIfNeeded();
  await page.screenshot({path:path.join(output,'18_comparison_log.png')});
  report.checks.comparison={model,baseline:references.parent_model_id,requestHash:sourceTask.request_hash};
  await page.evaluate(()=>{location.hash='#v3/24';});
  const editSource=await read(`/models/${project}-static/edit-source?${query}`);
  const head=editSource.head_model_id;
  const namespace=editSource.namespace;
  assert.notEqual(head,`${project}-static`);
  await control('当前模型版本').selectOption(head);
  await page.getByRole('tab',{name:'映射记录',exact:true}).click();
  await page.getByRole('columnheader',{name:'重叠体素',exact:true}).waitFor();
  const first=await read(`/models/${head}/mappings?${query}&namespace=${namespace}&limit=25`);
  assert.ok(first.total>25);
  const next=page.waitForResponse(item=>item.ok()&&item.url().includes('/mappings?')&&new URL(item.url()).searchParams.get('offset')==='25');
  await button('下一页映射').click();
  const second=await (await next).json();
  assert.equal(second.offset,25);
  assert.notDeepEqual(first.items[0],second.items[0]);
  await control('映射父节点').fill(String(first.items[0].parent_id));
  await button('检索映射').click();
  await page.getByText('父节点筛选已应用',{exact:true}).waitFor();
  await page.screenshot({path:path.join(output,'24_mapping_filter.png')});
  await button('打开编辑草稿').click();
  const draft=page.getByRole('dialog',{name:'模型手工编辑'});
  await button('创建编辑草稿',draft).waitFor();
  const created=page.waitForResponse(item=>item.request().method()==='POST'&&item.url().includes('/edit-drafts?'));
  await button('创建编辑草稿',draft).click();
  const response=await created;
  assert.ok(response.ok(),await response.text());
  const record=await response.json();
  assert.equal(record.base_model_id,head);
  await draft.getByText(record.id,{exact:true}).waitFor();
  await button('关闭',draft).click();
  await button('查看父版本').click();
  await page.waitForFunction(parent=>document.querySelector('[aria-label="当前模型版本"]')?.value===parent,first.parent_model_id);
  await button('打开编辑草稿').click();
  await draft.getByText('选择工作链最新版本',{exact:true}).waitFor();
  assert.equal(await button('创建编辑草稿',draft).isDisabled(),true);
  report.checks.mapping={head,parent:first.parent_model_id,total:first.total,draft:record.id,page:second.offset};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'model-lineage.json'),JSON.stringify(report,null,2));
  await browser.close();
}
