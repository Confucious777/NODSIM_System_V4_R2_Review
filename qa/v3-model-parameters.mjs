import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { base, openBrowser } from './browser.mjs';
import { readCSV } from '../web/ui-tabular.js';

const output = process.argv[2] || 'evidence/v3-r1/model-parameters';
await mkdir(output,{recursive:true});
const { browser } = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
page.setDefaultTimeout(7500);
const report = {base, checks:{}, issues:[]};
page.on('pageerror',error=>report.issues.push(error.message));
const label=name=>page.getByLabel(name,{exact:true});
const dock=page.locator('.v3-results');
async function read(endpoint) {
  const response=await page.request.get(`${base}/api/v1${endpoint}`);
  assert.ok(response.ok(),await response.text());
  return response.json();
}
try {
  await page.goto(`${base}/?project_id=yingmai#v3/22`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  const models=label('当前模型版本');
  await page.waitForFunction(()=>!!document.querySelector('[aria-label="当前模型版本"]')?.value);
  const model=await models.inputValue();
  const network=await read(`/models/${model}/scientific?project_id=yingmai`);
  await label('物理参数').selectOption('Tflow');
  const chosen=label('参数对象');
  await chosen.selectOption({index:1});
  const id=await chosen.inputValue();
  const readout=page.locator('.v3-parameter-value');
  assert.equal(Number(await readout.getAttribute('data-value')),network.objects[id].Tflow);
  assert.equal(await page.locator('.v3-scene-cell').first().getAttribute('data-selected-members'),'1');
  await dock.getByRole('tab',{name:'参数表',exact:true}).click();
  await dock.getByRole('columnheader',{name:'主流动传导系数 Tflow',exact:true}).waitFor();
  await page.screenshot({path:path.join(output,'22_flow.png')});
  await label('物理参数').selectOption('pv');
  await label('参数对象类型').selectOption('C');
  const known=Object.values(network.objects).filter(value=>value.role==='C'&&Number.isFinite(value.pv));
  await page.waitForFunction(count=>document.querySelector('[aria-label="参数对象"]')?.options.length===count,known.length+1);
  report.checks.parameter={flowId:id,value:network.objects[id].Tflow,cavityPVs:known.length};

  await page.evaluate(()=>{location.hash='#v4/27';});
  await page.locator('.v3-work-area canvas[data-role=webgl]').waitFor();
  const pending=page.waitForResponse(item=>item.ok()&&new URL(item.url()).searchParams.get('scientific')==='initial_inventory');
  await dock.getByRole('tab',{name:'存量检查',exact:true}).click();
  const data=await (await pending).json();
  assert.equal(data.model_id,model);
  assert.equal(data.rows.length,Object.values(network.objects).filter(record=>typeof record.id==='number').length);
  assert.ok(data.total_sm3.oil>0);
  await dock.getByRole('columnheader',{name:'油组分 (sm³)',exact:true}).waitFor();
  const [file]=await Promise.all([page.waitForEvent('download'),dock.getByRole('button',{name:'导出初始存量',exact:true}).click()]);
  const target=path.join(output,'27_inventory.json');
  await file.saveAs(target);
  const saved=JSON.parse(await readFile(target,'utf8'));
  assert.deepEqual(saved.total_sm3,data.total_sm3);
  assert.deepEqual(saved.rows,data.rows);
  report.checks.inventory={job:data.job_id,rows:data.rows.length,total:data.total_sm3};
  await page.screenshot({path:path.join(output,'27_inventory.png')});
  await dock.getByRole('tab',{name:'初始状态表',exact:true}).click();
  await dock.getByRole('columnheader',{name:'初始孔隙体积 (m³)',exact:true}).waitFor();
  const [csvFile]=await Promise.all([page.waitForEvent('download'),dock.getByRole('button',{name:'导出起算态 CSV',exact:true}).click()]);
  const initialFile=path.join(output,'27_initial_state.csv');
  await csvFile.saveAs(initialFile);
  const rows=readCSV(await readFile(initialFile,'utf8')).rows;
  assert.equal(rows.length,data.rows.length);
  const fieldOutputs=await Promise.all(['pressure','water','oil','gas'].map(field=>
    read(`/jobs/${data.job_id}/view?project_id=yingmai&scientific=dynamic&field=${field}&step=0`)));
  const keys=['pressure_MPa','sw','so','sg'];
  for(const [index,row] of rows.entries()) {
    assert.deepEqual([row.job_id,row.model_id,row.network_sha256],[data.job_id,model,data.network_sha256]);
    assert.equal(Number(row.node_id),data.rows[index].id);
    assert.equal(Number(row.day),data.day);
    for(const [fieldIndex,key] of ['pressure','water','oil','gas'].entries()) {
      assert.equal(Number(row[keys[fieldIndex]]),fieldOutputs[fieldIndex].objects[row.node_id][key]);
    }
    assert.ok(Number(row.pv_m3)>0);
  }
  await page.screenshot({path:path.join(output,'27_initial_state.png')});
  const wrongInitialization=url=>url.searchParams.get('scientific')==='initial_inventory'&&url.searchParams.get('include_state')==='1';
  await page.route(wrongInitialization,async request=>{
    const response=await request.fetch();
    const changed=await response.json();
    changed.network_sha256='0'.repeat(64);
    await request.fulfill({response,json:changed});
  });
  await dock.getByRole('tab',{name:'存量检查',exact:true}).click();
  await dock.getByRole('tab',{name:'初始状态表',exact:true}).click();
  await dock.getByText('初始状态或存量与选定任务的模型和数组轴不一致。',{exact:true}).waitFor();
  assert.equal(await dock.getByRole('button',{name:'导出起算态 CSV',exact:true}).count(),0);
  await page.unroute(wrongInitialization);
  report.checks.state={job:data.job_id,model,rows:rows.length,step:0,boundToPublishedArrays:true,mismatchedNetworkRejected:true};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'model-parameters.json'),JSON.stringify(report,null,2));
  await browser.close();
}
