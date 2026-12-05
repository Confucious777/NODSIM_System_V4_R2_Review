import assert from 'node:assert/strict';
import path from 'node:path';
import {mkdir, writeFile} from 'node:fs/promises';
import {base, openBrowser} from './browser.mjs';
import {routes} from './contract.mjs';
import {go} from './session.mjs';

const [model, job, directory] = process.argv.slice(2);
assert.ok(model && job && directory, 'Required: model-id job-id evidence-directory');
const out = path.resolve(directory);
await mkdir(out, {recursive:true});
const {browser} = await openBrowser();
const context = await browser.newContext({viewport:{width:1600,height:1000}});
const page = await context.newPage();
const errors = [];
page.on('pageerror', e => errors.push(e.message));
const read = async url => {
  const response = await context.request.get(`${base}/api/v1${url}`);
  assert.ok(response.ok(), await response.text());
  return response.json();
};
const recorded = [];
try {
  const saved = await read(`/jobs/${job}`);
  assert.equal(saved.model_id, model);
  assert.equal(saved.status, 'succeeded');
  await go(page,'overview',true);
  await page.getByLabel('当前模型版本',{exact:true}).selectOption(model);
  for (const [route, title] of routes) {
    await go(page,route);
    await page.getByRole('heading',{name:title,exact:true}).first().waitFor();
    if (route === 'simulation') await page.getByRole('heading',{name:'本轮黑油正演',exact:true}).waitFor();
    if (route === 'dynamic') await page.locator('#content canvas[data-role="webgl"]').first().waitFor();
    const file = `${String(recorded.length+1).padStart(2,'0')}-${route}.png`;
    await page.screenshot({path:path.join(out,file),animations:'disabled'});
    recorded.push({route,title,file});
  }
  const view = await read(`/jobs/${job}/view?project_id=yingmai&scientific=forward`);
  assert.equal(view.metrics.final_day, 5645);
  assert.equal(view.rows.at(-1).day, 5645);
  assert.ok(view.schedule.preview);
  await go(page,'simulation');
  await page.getByRole('button',{name:'查看本轮三相动态场',exact:true}).click();
  await page.getByLabel('保存时刻',{exact:true}).selectOption(String(view.rows.length-1));
  const dynamic = await read(`/jobs/${job}/view?project_id=yingmai&scientific=dynamic&field=pressure&step=${view.rows.length-1}`);
  assert.equal(dynamic.times[dynamic.step],5645);
  assert.ok(Object.keys(dynamic.objects).length>48);
  await page.screenshot({path:path.join(out,'11-cutoff-pressure.png'),animations:'disabled'});
  assert.deepEqual(errors,[]);
  await writeFile(path.join(out,'summary.json'),JSON.stringify({model,job,pages:recorded,errors,metrics:view.metrics},null,2));
  console.log(`Verified ${recorded.length} workspaces and the complete field-engineering run.`);
} finally { await context.close(); await browser.close(); }
