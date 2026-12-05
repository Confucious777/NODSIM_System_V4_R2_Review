import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, writeFile } from 'node:fs/promises';
import { base, openBrowser } from './browser.mjs';
import { go } from './session.mjs';

const output = path.resolve(process.env.NODSIM_S02_EVIDENCE || 'evidence/s02/browser');
await mkdir(output,{recursive:true});
const { browser } = await openBrowser();
const context = await browser.newContext({viewport:{width:1600,height:1000}});
const page = await context.newPage();
const evidence = { base, jobs:{}, models:{}, checkpoints:[], errors:[] };
page.on('pageerror', e => evidence.errors.push(e.message));
const get = p => page.evaluate(async p => { const r=await fetch('/api/v1'+p); const value=await r.json(); if (!r.ok) throw Error(JSON.stringify(value)); return value; }, p);
const title = text => page.getByRole('heading',{name:text,exact:true});
const button = text => page.getByRole('button',{name:text,exact:true});
const model = () => page.getByLabel('当前模型版本',{exact:true});
const canvas = () => page.locator('#content canvas[data-role=webgl]').first();
const selected = async id => { await model().selectOption(id); await page.waitForFunction(()=>document.querySelector('#content')?.getAttribute('aria-busy')!=='true'); };
async function shot(name, locator) {
  if (locator) await locator.scrollIntoViewIfNeeded();
  await page.screenshot({path:path.join(output,name+'.png'),animations:'disabled'});
  evidence.checkpoints.push(name);
}
async function submit(clicked, label) {
  const response = page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname==='/api/v1/jobs');
  await clicked.click();
  const posted=await response;
  if (!posted.ok()) throw Error(await posted.text());
  const j=await posted.json();
  evidence.jobs[label]=j.id;
  console.log(label,j.id);
  let value;
  for(let tries=0; tries<180; tries++){
    value=await get(`/jobs/${j.id}`);
    if (!['queued','validating','running','cancel_requested'].includes(value.status)) break;
    await new Promise(resolve=>setTimeout(resolve,1000));
  }
  assert.equal(value.status,'succeeded',JSON.stringify(value));
  await button('刷新').click();
  await page.waitForFunction(()=>document.querySelector('#content')?.getAttribute('aria-busy')!=='true');
  return value;
}
async function models() { return (await get('/projects/yingmai/models')).items; }
try {
  const health=await (await context.request.get(`${base}/api/v1/health`)).json();
  assert.equal(health.integration_revision,'S02');
  await go(page,'jobs',true);
  await button('提交计算任务').click();
  const dialog=page.getByRole('dialog',{name:'提交计算任务'});
  await dialog.getByLabel('计算引擎',{exact:true}).selectOption('seismic_nodsim.builder48');
  const builder=await submit(dialog.getByRole('button',{name:'提交到后台',exact:true}),'builder');
  let versions=await models();
  const built=versions.find(m=>m.source_job_id===builder.id && m.scientific_type==='seismic_static');
  const forwardModel=versions.find(m=>m.parent_id===built.id && m.scientific_type==='seismic_forward');
  const prior=versions.find(m=>m.scientific_type==='seismic_prior');
  evidence.models={built:built.id,forward:forwardModel.id,prior:prior.id};
  assert.deepEqual(built.counts,{nodes:48,wells:16,completions:103,flow:30,exchange:14});
  await go(page,'model'); await selected(built.id); await canvas().waitFor();
  await shot('01-48node-network', title('Seismic-NODSIM 三维储渗网络'));
  const picker=page.getByLabel('科学对象编号',{exact:true});
  await picker.selectOption('0');
  await page.getByText('PV (m³)',{exact:true}).waitFor();
  await shot('02-node-pv', title('科学对象属性'));
  const link=await picker.locator('option').evaluateAll(opts=>opts.find(o=>o.value.startsWith('flow:')).value);
  await picker.selectOption(link); await page.getByText('Tflow',{exact:true}).waitFor();
  await shot('03-edge-tflow',title('科学对象属性'));
  await go(page,'simulation'); await selected(forwardModel.id);
  const simulation=await submit(button('提交 60 天黑油正演'),'forward');
  assert.equal(simulation.request.scientific_binding.source_job_id,builder.id);
  await go(page,'simulation'); await title('本轮黑油正演').waitFor();
  await shot('04-60day-blackoil',title('本轮黑油正演'));
  await button('查看本轮三相动态场').click(); await canvas().waitFor();
  await page.getByLabel('保存时刻',{exact:true}).selectOption({index:5});
  await page.getByLabel('动态对象',{exact:true}).selectOption('0');
  await shot('05-pressure',title('三相动态场'));
  for (const [k,name] of [['oil','oil'],['water','water'],['gas','gas']]) {
    await page.getByLabel('动态字段',{exact:true}).selectOption(k);
    await canvas().waitFor();
    await shot('06-saturation-'+name,title('三相动态场'));
  }
  await go(page,'history'); await selected(prior.id);
  const history=await submit(button('提交 96 天 ES-MDA'),'history');
  await go(page,'history'); await title('本轮拟合及留出成果').waitFor();
  await shot('07-history96',title('本轮拟合及留出成果'));
  versions=await models();
  const posterior=versions.find(m=>m.scientific_type==='seismic_posterior' && m.source_job_id===history.id);
  assert.equal(posterior.history_end,72);
  evidence.models.posterior=posterior.id;
  await button('选择本轮后验并打开正演').click();
  await title('已审核合成配置').waitFor();
  await shot('08-posterior-version',title('已审核合成配置'));
  const prediction=await submit(button('提交本轮后验独立正演'),'prediction');
  assert.equal(prediction.request.scientific_binding.source_job_id,history.id);
  assert.equal(prediction.model_id,posterior.id);
  await go(page,'simulation'); await title('本轮黑油正演').waitFor();
  await shot('09-posterior-replay',title('本轮黑油正演'));
  const downloaded=page.waitForEvent('download');
  await page.getByRole('link',{name:'baseline_forward.npz',exact:true}).click();
  const raw=await downloaded; await raw.saveAs(path.join(output,'posterior-export.npz'));
  await page.reload(); await title('本轮黑油正演').waitFor();
  assert.equal(await model().inputValue(),posterior.id);
  await selected('yingmai-static');
  for(const key of ['seismic','units','contacts','model']) { await go(page,key); await canvas().waitFor(); }
  await shot('10-v1-model-regression',title('三维 NODSIM 网络'));
  assert.deepEqual(evidence.errors,[]);
  evidence.passed=true;
} catch(error) {
  evidence.failure=String(error.stack || error);
  await page.screenshot({path:path.join(output,'failure.png')}).catch(()=>{});
  throw error;
} finally {
  await writeFile(path.join(output,'browser-run.json'),JSON.stringify(evidence,null,2));
  await browser.close();
}

