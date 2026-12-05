import assert from 'node:assert/strict';
import path from 'node:path';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {api,base,openBrowser} from './browser.mjs';
import {byId} from '../web/v3-catalog.js';

if(process.env.NODSIM_V4_WRITE_QA!=='1')throw Error('Use an isolated QA instance.');
const expected=process.env.NODSIM_EXPECTED_QA_WORKSPACE;
if(!expected)throw Error('The isolated QA workspace path is required.');
const health=await api('/api/v1/health');
assert.equal(path.resolve(health.workspace),path.resolve(expected));
const output=process.argv[2]||'evidence/v4-r2/parameter-version';
await mkdir(output,{recursive:true});
const fixture=JSON.parse(await readFile('evidence/v4-r2/s03-business/browser-run.json','utf8'));
const project='yingmai';
const readModel=id=>api(`/api/v1/models/${id}/scientific?project_id=${project}`);
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
page.setDefaultTimeout(7500);
const report={base,checks:{},issues:[]};
page.on('pageerror',error=>report.issues.push(error.message));
const label=name=>page.getByLabel(name,{exact:true});
const button=(name,root=page)=>root.getByRole('button',{name,exact:true});
const models=label('当前模型版本');
const done=()=>page.waitForFunction(()=>document.querySelector('#content')?.getAttribute('aria-busy')!=='true');
const png=name=>page.screenshot({path:path.join(output,`${name}.png`)});
const download=async name=>{
  const [file]=await Promise.all([page.waitForEvent('download'),button(name).click()]);
  return JSON.parse(await readFile(await file.path(),'utf8'));
};
const metrics=[
  {key:'pv',parameter:'PV',unit:'m³',test:record=>Number.isSafeInteger(record.id)},
  {key:'Tflow',parameter:'Tflow',unit:'m³/(d·MPa)',test:record=>record.type==='flow'},
  {key:'Tex',parameter:'Tex',unit:'m³/(d·MPa)',test:record=>record.type==='exchange'},
  {key:'WI',parameter:'WI',unit:'m³/(d·MPa)',test:record=>Number.isInteger(record.node)&&typeof record.well==='string'},
];

try {
  const before=await readModel(fixture.models.edited);
  const posterior=await readModel(fixture.models.posterior);
  await page.goto(`${base}/?project_id=${project}#v4/34`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  await models.selectOption(before.model.id);
  await label('拟合任务').selectOption(fixture.jobs.history);
  const selector=label('比较参数');
  const matches=label('对应对象');
  const verify=[];
  for(const metric of metrics) {
    await selector.selectOption(metric.key);
    await done();
    const candidates=Object.entries(before.objects).filter(([,obj])=>metric.test(obj)&&Number.isFinite(obj[metric.key]));
    const after=Object.entries(posterior.objects).filter(([,obj])=>metric.test(obj)&&Number.isFinite(obj[metric.key]));
    const values=[...candidates,...after].map(([,obj])=>obj[metric.key]);
    const [target,datum]=candidates[0];
    await matches.selectOption(target);
    const summary=await download('导出参数对比');
    assert.equal(summary.parameter,metric.key);
    assert.equal(summary.unit,metric.unit);
    await page.getByRole('tabpanel',{name:'参数变化'}).getByRole('columnheader',{name:`先验 (${metric.unit})`,exact:true}).waitFor();
    assert.equal(summary.coordinates_agree,true);
    assert.ok(summary.shared_bounds.every(Number.isFinite));
    assert.deepEqual(summary.versions.map(row=>row.id),[before.model.id,posterior.model.id]);
    assert.deepEqual(summary.range,[Math.min(...values),Math.max(...values)]);
    assert.deepEqual(summary.paired.map(obj=>obj.id),candidates.map(([id])=>id));
    assert.equal(summary.paired.find(obj=>obj.id===target).before,datum[metric.key]);
    assert.equal(summary.paired.find(obj=>obj.id===target).after,posterior.objects[target][metric.key]);
    assert.deepEqual(summary.unmatched,{before:[],after:[]});
    assert.deepEqual(await page.locator('.v3-scene-cell').evaluateAll(nodes=>nodes.map(el=>el.dataset.selectedMembers)),['1','1']);
    verify.push({key:metric.key,count:summary.paired.length,target,unit:metric.unit,range:summary.range});
    if(metric.key==='Tflow')await png('34_主流动传导系数先验后验');
    if(metric.key==='WI')await png('34_完井井指数先验后验');
  }
  const results=page.locator('.v3-results');
  await results.getByRole('tab',{name:'反演日志',exact:true}).click();
  await results.getByText('参数组对数倍率分位数（无量纲）',{exact:true}).waitFor();
  const cameras=await download('保存视角');
  assert.deepEqual(cameras.viewers[0].camera,cameras.viewers[1].camera);
  report.checks.comparison={fields:verify,sameCamera:true};
  const postPath=url=>url.pathname.endsWith(`/models/${posterior.model.id}/scientific`)&&!url.searchParams.has('id');
  const foreignScope=structuredClone(posterior);
  foreignScope.model.scope_id='other-scope';
  await page.route(postPath,route=>route.fulfill({status:200,json:foreignScope}));
  await selector.selectOption('pv');
  const sync=label('比较视图联动');
  await done();
  assert.equal(await sync.inputValue(),'off');
  assert.equal(await sync.isDisabled(),true);
  const separate=await download('导出参数对比');
  assert.equal(separate.coordinates_agree,false);
  assert.equal(separate.shared_bounds,null);
  assert.equal(separate.paired.length,0);
  assert.equal(separate.unmatched.before.length,52);
  assert.ok(separate.unmatched.before.every(row=>row.value>0));
  await page.unroute(postPath);
  await page.route(postPath,route=>route.fulfill({status:200,json:before}));
  await selector.selectOption('Tex');
  await page.getByText('科学网络返回的项目或模型版本与请求不一致。',{exact:true}).waitFor();
  assert.equal(await page.locator('.v3-scene-cell').count(),0);
  await page.unroute(postPath);
  report.checks.incompatible={foreignScopePaired:separate.paired.length,unpaired:separate.unmatched.before.length,
    syncDisabled:true,wrongVersionRejected:true};

  await page.evaluate(()=>{location.hash='#v4/22';});
  await page.locator('#page-title').getByText(byId['22'].title,{exact:true}).waitFor();
  await label('物理参数').waitFor();
  await button('编辑网络物理参数').click();
  const edit=page.getByRole('dialog',{name:'网络物理参数编辑'});
  const object=edit.getByLabel('参数对象',{exact:true});
  const number=edit.getByLabel('新参数值',{exact:true});
  const revised=[];
  for(const metric of metrics) {
    const [key,record]=Object.entries(before.objects).find(([,obj])=>metric.test(obj)&&Number.isFinite(obj[metric.key]));
    const id=record.type?`${record.a}:${record.b}`:record.id;
    await object.selectOption({label:`${metric.parameter} · ${id}`});
    if(metric.key==='WI') {
      await number.fill('0');
      await button('添加到修改表',edit).click();
      await page.getByText('WI 必须大于零。',{exact:true}).waitFor();
    }
    const replacement=record[metric.key]*1.01;
    await number.fill(String(replacement));
    await button('添加到修改表',edit).click();
    revised.push({key,id,parameter:metric.parameter,metric:metric.key,value:replacement,source:record[metric.key],unit:metric.unit});
  }
  await button('撤销',edit).click();
  await button('重做',edit).click();
  await png('22_四类参数登记前');
  const posted=page.waitForResponse(item=>item.request().method()==='POST'&&new URL(item.url()).pathname==='/api/v1/jobs');
  await button('保存参数子版本',edit).click();
  const response=await posted;
  assert.ok(response.ok(),await response.text());
  const task=await response.json();
  assert.equal(task.model_id,before.model.id);
  assert.deepEqual(task.request.config.edits,revised.map(({parameter,id,value})=>({parameter,id,value})));
  let settled;
  for(let i=0;i<60;i++) {
    settled=await api(`/api/v1/jobs/${task.id}`);
    if(settled.status==='succeeded')break;
    if(!['queued','validating','running'].includes(settled.status))throw Error(JSON.stringify(settled.error));
    await new Promise(resolve=>setTimeout(resolve,300));
  }
  assert.equal(settled.status,'succeeded');
  const versions=(await api('/api/v1/projects/yingmai/models')).items;
  const child=versions.find(item=>item.source_job_id===task.id&&item.parent_id===before.model.id);
  assert.ok(child);
  const original=await readModel(before.model.id);
  const saved=await readModel(child.id);
  assert.deepEqual(original.objects,before.objects);
  for(const record of revised)assert.equal(saved.objects[record.key][record.metric],record.value);
  await page.goto(`${base}/?project_id=${project}#v4/22`);
  await page.reload();
  await models.selectOption(child.id);
  await done();
  for(const record of revised) {
    await label('物理参数').selectOption(record.metric);
    await done();
    await label('参数对象').selectOption(record.key);
    assert.equal(Number(await page.locator('.v3-parameter-value').getAttribute('data-value')),record.value);
    const evidence=await download('导出参数表');
    assert.equal(evidence.model,child.id);
    assert.equal(evidence.unit,record.unit);
    assert.deepEqual(evidence.records.find(([key])=>key===record.key),[record.key,record.value]);
  }
  await png('22_重开子版本井指数');
  report.checks.persisted={task:task.id,parent:before.model.id,child:child.id,fields:revised};

  const peer=await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
  peer.setDefaultTimeout(7500);
  peer.on('pageerror',error=>report.issues.push(error.message));
  const baseNode=Object.values(before.objects).find(row=>row.role==='F'&&Number.isFinite(row.pv));
  assert.ok(baseNode);
  const prepareChild=async(instance,factor)=>{
    await instance.goto(`${base}/?project_id=${project}#v4/22`);
    const login=instance.getByRole('button',{name:/^登\s*录$/});
    const modelPicker=instance.getByLabel('当前模型版本',{exact:true});
    await login.or(modelPicker).first().waitFor();
    if(await login.isVisible())await login.click();
    await modelPicker.selectOption(before.model.id);
    await instance.getByRole('button',{name:'编辑网络物理参数',exact:true}).click();
    const dialog=instance.getByRole('dialog',{name:'网络物理参数编辑',exact:true});
    await dialog.getByLabel('参数对象',{exact:true}).selectOption({label:`PV · ${baseNode.id}`});
    const value=baseNode.pv*factor;
    await dialog.getByLabel('新参数值',{exact:true}).fill(String(value));
    await dialog.getByRole('button',{name:'添加到修改表',exact:true}).click();
    const undo=dialog.getByRole('button',{name:'撤销',exact:true});
    const redo=dialog.getByRole('button',{name:'重做',exact:true});
    await undo.click();
    assert.equal(Number(await dialog.getByLabel('新参数值',{exact:true}).inputValue()),baseNode.pv);
    assert.ok(await undo.isDisabled());
    await redo.click();
    assert.equal(Number(await dialog.getByLabel('新参数值',{exact:true}).inputValue()),value);
    assert.ok(await redo.isDisabled());
    return {instance,dialog,value};
  };
  const drafts=await Promise.all([prepareChild(page,1.127),prepareChild(peer,1.193)]);
  const upload=drafts.map(({instance})=>instance.waitForResponse(item=>item.request().method()==='POST'&&new URL(item.url()).pathname==='/api/v1/jobs'));
  await Promise.all(drafts.map(({dialog})=>dialog.getByRole('button',{name:'保存参数子版本',exact:true}).click()));
  const twoTasks=await Promise.all(upload.map(async pending=>{
    const response=await pending;
    assert.ok(response.ok());
    return response.json();
  }));
  assert.notEqual(twoTasks[0].id,twoTasks[1].id);
  assert.notEqual(twoTasks[0].request_hash,twoTasks[1].request_hash);
  const both=[];
  for(const [index,item] of twoTasks.entries()) {
    const {instance,value}=drafts[index];
    assert.equal(item.model_id,before.model.id);
    assert.deepEqual(item.request.config.edits,[{parameter:'PV',id:baseNode.id,value}]);
    await instance.waitForURL(/#v[34]\/44$/);
    const published=instance.getByRole('button',{name:'查看生成模型',exact:true});
    await published.waitFor({timeout:30000});
    const publishedRecord=(await api('/api/v1/projects/yingmai/models')).items.find(model=>model.source_job_id===item.id);
    assert.ok(publishedRecord&&publishedRecord.parent_id===before.model.id);
    const versions=await readModel(publishedRecord.id);
    assert.equal(versions.objects[baseNode.id].pv,value);
    await published.click();
    await instance.waitForURL(/#v4\/24$/);
    assert.equal(await instance.getByLabel('当前模型版本',{exact:true}).inputValue(),publishedRecord.id);
    await instance.getByRole('button',{name:'查看来源任务',exact:true}).click();
    await instance.waitForURL(/#v4\/44$/);
    await instance.getByRole('button',{name:'查看生成模型',exact:true}).waitFor();
    await instance.locator('.v3-work-area').getByText(item.request_hash,{exact:true}).waitFor();
    both.push({task:item.id,child:publishedRecord.id,parent:before.model.id,value,requestHash:item.request_hash,openedRoundTrip:true});
  }
  assert.notEqual(both[0].child,both[1].child);
  assert.deepEqual((await readModel(before.model.id)).objects,before.objects);
  report.checks.concurrentSiblings={node:baseNode.id,basePV:baseNode.pv,children:both};
  await page.screenshot({path:path.join(output,'44_编辑任务与生成版本.png')});
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'parameter-version-report.json'),JSON.stringify(report,null,2));
  await browser.close();
}
