import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { base, openBrowser } from './browser.mjs';
import { readCSV } from '../web/ui-tabular.js';

const output = process.argv[2] || 'evidence/v3-r1/ownership-mapping';
await mkdir(output,{recursive:true});
const { browser } = await openBrowser();
const page = await browser.newPage({ viewport:{width:1600,height:1000},acceptDownloads:true });
page.setDefaultTimeout(7500);
const report = {base, checks:{}, issues:[]};
page.on('pageerror',error=>report.issues.push(error.message));
const coarse = page.getByLabel('等效节点', {exact:true});
const result = page.locator('.v3-results-content');
async function verify(scope,node) {
  const response = page.waitForResponse(item=>item.ok() && new URL(item.url()).pathname==='/api/v1/data/ownership');
  await coarse.selectOption(node===undefined?{index:1}:String(node));
  const ownership = await (await response).json();
  assert.equal(ownership.model,`${scope}__block16`);
  assert.equal(ownership.overlap.model,`${scope}__baseline`);
  const owners = ownership.overlap.items;
  assert.equal(owners.reduce((total,row)=>total+row.voxels,0),ownership.total);
  await result.getByRole('columnheader',{name:'重叠体素',exact:true}).waitFor();
  const matches = await result.locator('tbody tr').evaluateAll(rows=>rows.map(row=>Array.from(row.cells,cell=>cell.textContent.trim())));
  assert.equal(matches.length,owners.length);
  assert.equal(matches.reduce((total,row)=>total+Number(row[1].replace(/,/g,'')),0),ownership.total);
  const displayed = await page.locator('.v3-scene-cell').first().getAttribute('data-selected-members');
  assert.ok(Number(displayed)>0);
  assert.ok(Number(displayed)<=owners.filter(row=>row.label!==0).length);
  const exportControl=page.getByRole('button',{name:'导出逐体素归属 CSV',exact:true});
  const [file]=await Promise.all([page.waitForEvent('download'),exportControl.click({timeout:5000})]);
  const exported=path.join(output,`${scope}_voxel_ownership.csv`);
  await file.saveAs(exported);
  const csv=readCSV(await readFile(exported,'utf8')).rows;
  assert.equal(csv.length,ownership.total);
  assert.ok(csv.every(row=>row.coordinate_domain==='native_index'&&row.coarse_model===ownership.model&&
    row.fine_model===ownership.overlap.model&&Number(row.coarse_label)===ownership.id));
  const byLabel=new Map();
  for(const row of csv)byLabel.set(row.fine_label,(byLabel.get(row.fine_label)??0)+1);
  assert.deepEqual([...byLabel].sort((a,b)=>Number(a[0])-Number(b[0])),owners.map(row=>[String(row.label),row.voxels]));
  await page.getByRole('tab',{name:'模型统计',exact:true}).click();
  await result.getByRole('columnheader',{name:'压缩率 (%)',exact:true}).waitFor();
  const counts=await result.locator('tbody tr').evaluateAll(rows=>rows.map(row=>Array.from(row.cells,cell=>cell.textContent.trim())));
  for(const [,fine,coarse,ratio] of counts) {
    const n=Number(fine.replaceAll(',','')), m=Number(coarse.replaceAll(',',''));
    if(n===0)assert.equal(ratio,'—');
    else assert.ok(Math.abs(Number(ratio)-(100*(n-m)/n))<0.0001);
  }
  await page.getByRole('tab',{name:'节点映射',exact:true}).click();
  await result.getByRole('columnheader',{name:'重叠体素',exact:true}).waitFor();
  return {coarse:ownership.model,fine:ownership.overlap.model,node:ownership.id,totalVoxels:ownership.total,
    owners,highlighted:Number(displayed),csvRows:csv.length,countsChecked:true};
}
try {
  await page.goto(`${base}/?project_id=yingmai#v4/21`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  await coarse.waitFor();
  const canvases = page.locator('.v3-scene-cell canvas[data-role=webgl]');
  await canvases.nth(1).waitFor();
  assert.equal(await canvases.count(),2);
  report.checks.central = await verify('central');
  await page.screenshot({path:path.join(output,'21_members.png')});
  await page.getByLabel('同一研究区',{exact:true}).selectOption('cave_peak');
  await coarse.waitFor();
  assert.equal(await coarse.inputValue(),'');
  report.checks.cave=await verify('cave_peak');
  await page.screenshot({path:path.join(output,'21_scope.png')});
  await page.getByLabel('同一研究区',{exact:true}).selectOption('fault_track');
  await coarse.waitFor();
  report.checks.fault_track=await verify('fault_track',1098);
  assert.ok(report.checks.fault_track.csvRows>2048);
  await page.screenshot({path:path.join(output,'21_fault_track.png')});
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'ownership-mapping.json'),JSON.stringify(report,null,2));
  await browser.close();
}
