import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, readFile,writeFile } from 'node:fs/promises';
import { execFile } from 'node:child_process';
import {promisify} from 'node:util';
import { base, openBrowser } from './browser.mjs';
import { go } from './session.mjs';

const v3 = process.env.NODSIM_S03_QA_V3 === '1';
const output = path.resolve(process.env.NODSIM_S03_QA_OUT || 'evidence/s03/browser');
await mkdir(output,{recursive:true});
const { browser } = await openBrowser();
const context = await browser.newContext({viewport:{width:1600,height:1000}});
const page = await context.newPage();
let result = {base,modelingUI:v3?'V3':'V2',jobs:{},models:{},screenshots:[],errors:[]};
page.on('pageerror', e => result.errors.push(e.message));
const get = p => page.evaluate(async p => {const r=await fetch('/api/v1'+p); const data=await r.json();if(!r.ok)throw Error(JSON.stringify(data));return data;},p);
const accessible = name => page.getByLabel(name,{exact:true});
const button = name => page.getByRole('button',{name,exact:true});
const heading = name => page.getByRole('heading',{name,exact:true});
const dialog = name => page.getByRole('dialog',{name,exact:true});
const route = (id,legacy) => v3 ? page.evaluate(id=>{location.hash=`#v3/${id}`;},id) : go(page,legacy);
async function snapshot(name, locator){
  if(locator) await locator.scrollIntoViewIfNeeded();
  await page.screenshot({path:path.join(output,name+'.png'),animations:'disabled'});
  result.screenshots.push(name);
}
async function selected(id){
  await accessible('当前模型版本').selectOption(id);
  await page.waitForFunction(()=>document.querySelector('#content')?.getAttribute('aria-busy')!=='true');
}
async function submit(clicked, label) {
  const response = page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname==='/api/v1/jobs');
  await clicked.click();
  const posted=await response;if(!posted.ok())throw Error(await posted.text());
  const job=await posted.json(); result.jobs[label]=job.id;console.log(label,job.id);
  if(v3)await page.waitForURL(/#v3\/44$/);
  let status;
  for(let tries=0; tries<180; tries++){
    status=await get(`/jobs/${job.id}`);
    if (!['queued','validating','running','cancel_requested'].includes(status.status)) break;
    await new Promise(resolve=>setTimeout(resolve,1000));
  }
  assert.equal(status.status,'succeeded',JSON.stringify(status));
  await button('刷新').click();
  await page.waitForFunction(()=>document.querySelector('#content')?.getAttribute('aria-busy')!=='true');
  return status;
}
async function version(job,type){
  const out=(await get('/projects/yingmai/models')).items.find(m=>m.source_job_id===job.id&&m.scientific_type===type);
  assert.ok(out);return out;
}
async function inputScenario(nextEnd, chosenWell){
  await button('载入标注的合成物性样例').click();
  const textBox=accessible('流体 PVT、相渗及初态');
  await page.waitForFunction(()=>document.querySelector('dialog textarea')?.value.includes('water_mu'));
  const physics=JSON.parse(await textBox.inputValue());
  physics.physics.water_mu=0.56;
  await textBox.fill(JSON.stringify(physics,null,2));
  await accessible('初始压力').fill('21');
  await accessible('初始含水饱和度').fill('0.29');
  await button('写入初态').click();
  await accessible('模拟结束日').fill(String(nextEnd));
  await accessible('制度井名').selectOption(chosenWell);
  await accessible('井控方式').selectOption('produce_bhp');
  await accessible('井控目标').fill('17');
  await button('写入井控事件').click();
}
try {
  const health=await (await context.request.get(`${base}/api/v1/health`)).json();assert.ok(['S03','S04-AB','S04-Final','V2.0-RC'].includes(health.integration_revision));
  if (v3) {
    await page.goto(`${base}/?project_id=yingmai#v3/10`);
    if (await page.getByRole('button',{name:/登\s*录/}).isVisible())
      await page.getByRole('button',{name:/登\s*录/}).click();
    await selected('yingmai-static');
  } else {
    await go(page,'units',true);
  }
  await button('设置建网参数').click();
  await accessible('建网候选策略').selectOption('remote');
  await accessible('井周距离').fill('455');
  await accessible('远区等效储集上限').fill('4');
  await snapshot('01-builder-configuration');
  const build=await submit(dialog('通用地震建网设置').getByRole('button',{name:'提交通用建网',exact:true}),'build');
  const built=await version(build,'s03_network');result.models.built=built.id;
  assert.notEqual(built.counts.nodes,48);
  if(v3) await page.evaluate(()=>{location.hash='#v3/17';});
  else await go(page,'model');
  await selected(built.id);
  await page.locator('#content canvas[data-role=webgl]').first().waitFor();
  await snapshot('02-custom-network',v3?page.locator('#page-title'):heading('Seismic-NODSIM 三维储渗网络'));
  const doc=await get(`/models/${built.id}/scientific?project_id=yingmai`);
  await accessible(v3?'井与计算对象':'科学对象编号').selectOption('0');
  await button('编辑网络物理参数').click();
  await accessible('新参数值').fill(String(doc.objects['0'].pv*1.10));
  await button('添加到修改表').click();
  await snapshot('03-parameter-edit');
  const edited=await submit(dialog('网络物理参数编辑').getByRole('button',{name:'保存参数子版本',exact:true}),'edit');
  const revised=await version(edited,'s03_edited');result.models.edited=revised.id;
  assert.equal(revised.parent_id,built.id);
  const chosen=doc.scene.layers.find(layer=>layer.name==='W · 井').ids[0];
  await route('29','simulation');await selected(revised.id);
  await button('配置通用黑油正演').click();
  await inputScenario(12,chosen);
  await snapshot('04-physics-initial',accessible('初始压力'));
  await snapshot('05-well-schedule',accessible('模拟结束日'));
  const forward=await submit(dialog('通用黑油正演配置').getByRole('button',{name:'提交通用正演',exact:true}),'forward');
  assert.equal(forward.request.config.parameters.initial.pressure,21);
  assert.equal(forward.request.config.schedule.end_day,12);
  await route('29','simulation');await heading('本轮黑油正演').waitFor();
  await accessible('井名').selectOption(chosen);
  await snapshot('06-forward-output',heading('逐井油水气地面相量'));
  const published=path.resolve(process.env.NODSIM_S03_QA_WORKSPACE || 'evidence/s03/browser-workspace','runs',forward.id,'published');
  const truth=path.join(output,'synthetic-truth.json');
  await promisify(execFile)(path.resolve('runtime/python.exe'),['-X','utf8','qa/s03-synthetic-truth.py',published,truth]);
  const known=JSON.parse(await readFile(truth,'utf8'));
  await route('32','history');await button('配置全历史 ES-MDA').click();
  await inputScenario(12,chosen);
  await accessible('参数分组').fill(JSON.stringify(known.groups,null,2));
  await accessible('独立历史观测').fill(JSON.stringify(known.observations,null,2));
  await snapshot('07-ensemble-configuration',accessible('集合成员'));
  const history=await submit(dialog('全历史 ES-MDA 配置').getByRole('button',{name:'提交全历史拟合',exact:true}),'history');
  const posterior=await version(history,'s03_posterior');result.models.posterior=posterior.id;
  assert.equal(posterior.history_end,12);
  if(v3) {
    await route('33','history');
    const plot=page.locator('.v3-fit-row .chartcard').first();
    await plot.waitFor();
    await snapshot('08-full-history-fit',plot);
    await route('34','history');
    await button('打开后验版本').click();
    await accessible('当前模型版本').selectOption(posterior.id);
    await route('29','simulation');
  } else {
    await go(page,'history');await heading('本轮全历史拟合成果').waitFor();
    await snapshot('08-full-history-fit',heading('产量拟合与累计'));
    await button('选择本轮后验并打开正演').click();
  }
  await button('配置未来注采预测').click();
  await accessible('模拟结束日').fill('18');
  await accessible('制度井名').selectOption(chosen);
  await accessible('井控方式').selectOption('produce_bhp');
  await accessible('井控目标').fill('16');
  await button('写入井控事件').click();
  await snapshot('09-future-controls');
  const future=await submit(dialog('未来注采预测配置').getByRole('button',{name:'提交连续未来预测',exact:true}),'future');
  assert.equal(future.request.scientific_binding.source_job_id,history.id);
  assert.ok(future.request.scientific_binding.roles.posterior_restart);
  assert.equal((await get(`/jobs/${future.id}/manifest`)).metrics.used_restart,true);
  await route('29','simulation');await heading('本轮黑油正演').waitFor();
  await snapshot('10-future-production',heading('逐井油水气地面相量'));
  if(v3) {
    await button('查看本轮三相动态场').click();
    await page.locator('.v3-work-area canvas[data-role=webgl]').first().waitFor();
    const field = page.waitForResponse(response=>{
      const url=new URL(response.url());
      return response.ok()&&url.pathname.endsWith(`/${future.id}/view`)&&url.searchParams.get('scientific')==='dynamic'
        &&url.searchParams.get('field')==='oil'&&url.searchParams.get('step')!=='0';
    });
    await accessible('计算时间步').evaluate(control=>{control.value=control.max;control.dispatchEvent(new Event('change',{bubbles:true}));});
    const fieldData=await (await field).json();
    assert.equal(fieldData.times[fieldData.step],18);
    await page.waitForFunction(()=>!!document.querySelector('.v3-work-area [data-day="18"]'));
    await accessible('动态储集单元').selectOption('0');
    await snapshot('11-future-saturation',page.locator('.v3-work-area canvas').first());
  } else {
    await button('查看本轮三相动态场').click();
    await accessible('动态字段').selectOption('oil');
    await page.waitForFunction(()=>document.querySelector('#content')?.getAttribute('aria-busy') !== 'true');
    const [fieldResponse] = await Promise.all([
      page.waitForResponse(response => {
        const url = new URL(response.url());
        return response.ok() && url.pathname.endsWith(`/${future.id}/view`) &&
          url.searchParams.get('scientific') === 'dynamic' && url.searchParams.get('field') === 'oil' &&
          url.searchParams.get('step') !== '0';
      }),
      accessible('保存时刻').selectOption({label:'18 d · 未来预测'}),
    ]);
    const fieldData = await fieldResponse.json();
    assert.equal(fieldData.times[fieldData.step], 18);
    await accessible('动态对象').selectOption('0');
    await page.getByText('"oil":',{exact:false}).first().waitFor();
    await page.locator('#content canvas[data-role=webgl]').first().waitFor();
    await snapshot('11-future-saturation',heading('三相动态场'));
  }
  const exportResult=page.waitForEvent('download');
  await route('29','simulation');
  await page.getByRole('link',{name:'baseline_forward.npz',exact:true}).click();
  await (await exportResult).saveAs(path.join(output,'future-browser-export.npz'));
  await page.reload();await heading('本轮黑油正演').waitFor();
  assert.equal(await accessible('当前模型版本').inputValue(),posterior.id);
  assert.deepEqual(result.errors,[]);
  result.passed=true;
} catch(error){
  result.failure=String(error.stack||error);
  await page.screenshot({path:path.join(output,'failure.png')}).catch(()=>{});
  throw error;
} finally {
  await writeFile(path.join(output,'browser-run.json'),JSON.stringify(result,null,2));
  await browser.close();
}

