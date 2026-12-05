import assert from 'node:assert/strict';
import path from 'node:path';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {base,openBrowser} from './browser.mjs';

const output=process.argv[2]||'evidence/v3-r1/plan-properties';
await mkdir(output,{recursive:true});
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000}});
const fixture=JSON.parse(await readFile(process.env.NODSIM_QA_PLAN_REPORT ?? 'evidence/v3-r1/simulation-plan/simulation-plan.json','utf8'));
const report={base,issues:[],checks:{}};
page.on('pageerror',error=>report.issues.push(error.message));
const model=fixture.checks.preflight.model_id;
const plan=fixture.checks.task.plan;
async function read(endpoint,query={}) {
  const url=new URL(`/api/v1${endpoint}`,base);
  for(const [key,value] of Object.entries(query))url.searchParams.set(key,value);
  const result=await page.request.get(url.href);
  assert.ok(result.ok(),await result.text());
  return result.json();
}
try {
  const health=await read('/health');
  const expectedWorkspace = process.env.NODSIM_EXPECTED_QA_WORKSPACE;
  if (expectedWorkspace) assert.equal(path.resolve(health.workspace), path.resolve(expectedWorkspace));
  else assert.match(health.workspace,/[\\/]s03-regression-workspace$/);
  const query={project_id:'yingmai',model_id:model,plan_id:plan};
  const raw=await read('/s03/plan-properties',query);
  assert.equal(raw.plan_sha256,fixture.checks.task.planHash);
  assert.equal(raw.property_source,'synthetic');
  assert.ok(raw.relative_permeability.water.length>2);
  assert.ok(raw.oil.length>1);
  await page.goto(`${base}/?project_id=yingmai#v3/25`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  const field=name=>page.getByLabel(name,{exact:true});
  const button=name=>page.getByRole('button',{name,exact:true});
  const tab=name=>page.getByRole('tab',{name,exact:true});
  await field('当前模型版本').selectOption(model);
  await field('当前正演方案').selectOption(plan);
  await button('查看物性').click();
  await page.waitForURL(/#v3\/26$/);
  await field('方案物性分区').waitFor();
  assert.equal(await field('当前正演方案').inputValue(),plan);
  await page.locator('.v3-work-area .chartcard').nth(3).waitFor();
  await tab('单位校验').click();
  await page.getByText('初始压力范围 (MPa)',{exact:true}).waitFor();
  await page.screenshot({path:path.join(output,'26_properties.png')});
  if(raw.groups.length>1) {
    await field('方案物性分区').selectOption('1');
    const group=await read('/s03/plan-properties',{...query,group:1});
    assert.notEqual(group.groups[group.selected].medium,raw.groups[raw.selected].medium);
    await page.locator('.v3-inspector').getByText(group.groups[group.selected].medium,{exact:true}).waitFor();
  }
  await tab('配置记录').click();
  await page.getByText(raw.plan_sha256,{exact:true}).waitFor();
  report.checks.preview={plan,groups:raw.groups.length,oils:raw.oil.length,relative:raw.relative_permeability.source};
  const configs=await read('/projects/yingmai/configs');
  const parent=configs.items.find(item=>item.id===plan);
  const config=structuredClone(parent.parameters);
  const phaseTables={SWOF:[[0.1,0,1,0.12],[0.8,0.8,0,0]],SGOF:[[0,0,1,0],[0.8,0.8,0,0.1]]};
  config.synthetic_pvt=false;
  config.parameters.physics.pvt_tables={
    water:{reference_pressure_mpa:20,formation_volume_factor:1.02,compressibility_per_mpa:0.0004,viscosity_cp:0.53},
    densities:{rho_w_sc:1000,rho_o_sc:790,rho_g_sc:1.15},
    oil:[{rs:0.5,p_MPa:[10,20],B:[1.05,1.02],mu_cP:[1.55,1.58]}],
    gas:[{p_MPa:15,rv:[0.001,0],B:[0.1,0.099],mu_cP:[0.08,0.078]},
      {p_MPa:35,rv:[0.001,0],B:[0.05,0.049],mu_cP:[0.09,0.087]}],
  };
  config.parameters.physics.relperm_tables={test:phaseTables};
  config.parameters.physics.node_relperm_regions=Array(raw.groups.reduce((count,item)=>count+item.nodes,0)).fill('test');
  const stored=await page.request.post(`${base}/api/v1/projects/yingmai/configs`,{data:{
    name:'R1 物性分区校验算例',module:'v3-forward-plan',model_id:model,parent_id:plan,parameters:config,
  }});
  assert.ok(stored.ok(),await stored.text());
  const child=await stored.json();
  const authored=await read('/s03/plan-properties',{...query,plan_id:child.id});
  assert.equal(authored.property_source,'table');
  assert.equal(authored.relative_permeability.source,'table');
  assert.deepEqual(authored.relative_permeability.water,phaseTables.SWOF);
  assert.deepEqual(authored.relative_permeability.gas,phaseTables.SGOF);
  assert.deepEqual(authored.oil[0].volume,[1.05,1.02]);
  const current=await read('/s03/plan-properties',query);
  assert.equal(current.plan_sha256,raw.plan_sha256);
  await button('刷新').click();
  await field('当前正演方案').selectOption(child.id);
  await tab('单位校验').click();
  await page.getByText('超出表格范围',{exact:true}).waitFor();
  await page.locator('.v3-results-content').getByText('超出表格范围',{exact:true}).scrollIntoViewIfNeeded();
  await page.screenshot({path:path.join(output,'26_table_range.png')});
  report.checks.table={child:child.id,source:authored.property_source,oil:authored.oil[0],phaseTables,initialPressure:authored.initial_pressure_range};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'plan-properties.json'),JSON.stringify(report,null,2));
  await browser.close();
}
