import assert from 'node:assert/strict';
import path from 'node:path';
import {mkdir} from 'node:fs/promises';
import {base,openBrowser,saveJSON} from './browser.mjs';
import {byId} from '../web/v3-catalog.js';

const output=process.argv[2]??'evidence/v4-r2/path-representation';
await mkdir(output,{recursive:true});
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
const report={base,checks:{},issues:[],passed:false};
page.on('pageerror',error=>report.issues.push(error.message));
const pathResponse=()=>page.waitForResponse(item=>item.ok()&&new URL(item.url()).pathname.endsWith('/path-geometry'));
try {
  await page.goto(`${base}/?project_id=yingmai#v4/01`);
  const login=page.getByRole('button',{name:/^登\s*录$/});
  await login.or(page.locator('.v3-frame')).first().waitFor();
  if(await login.isVisible())await login.click();
  await page.locator('.v3-frame').waitFor();
  for(const [scene,representation] of [['49','both'],['50','projection'],['54','spatial']]) {
    const pending=pathResponse();
    await page.evaluate(id=>{location.hash=`#v4/${id}`;},scene);
    const response=await pending;
    await page.locator('#page-title').getByText(byId[scene].title,{exact:true}).waitFor();
    const url=new URL(response.url());
    const observed=await response.json();
    assert.equal(url.searchParams.get('representation')??'both',representation);
    const actualBytes=(await response.body()).length;
    url.searchParams.delete('representation');
    const reference=await page.request.get(url.href);
    assert.ok(reference.ok(),await reference.text());
    const complete=await reference.json();
    assert.equal(observed.voxel_count,complete.voxel_count);
    assert.deepEqual(observed.source,complete.source);
    assert.deepEqual(observed.network,complete.network);
    assert.equal(observed.background.voxel_count,complete.background.voxel_count);
    for(const [index,patch] of observed.patches.entries()) {
      const original=complete.patches[index];
      assert.equal(patch.patch,original.patch);
      assert.deepEqual(patch.points,representation==='projection'?[]:original.points);
      assert.deepEqual(patch.occupancy,representation==='spatial'?[]:original.occupancy);
    }
    assert.deepEqual(observed.background.points,representation==='projection'?[]:complete.background.points);
    assert.deepEqual(observed.background.patch_ids,representation==='projection'?[]:complete.background.patch_ids);
    assert.deepEqual(observed.background.occupancy,representation==='spatial'?[]:complete.background.occupancy);
    const fullBytes=(await reference.body()).length;
    if(representation==='both')assert.equal(actualBytes,fullBytes);
    else assert.ok(actualBytes<fullBytes,`${scene}: ${actualBytes} vs ${fullBytes}`);
    report.checks[scene]={representation,model:observed.model_id,voxels:observed.voxel_count,actualBytes,fullBytes};
  }
  const invalid=await page.request.get(`${base}/api/v1/models/${report.checks['54'].model}/path-geometry?project_id=yingmai&representation=invalid`);
  assert.equal(invalid.status(),422);
  report.invalidRepresentationRejected=true;
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await saveJSON(path.join(output,'browser-report.json'),report);
  await browser.close();
}
