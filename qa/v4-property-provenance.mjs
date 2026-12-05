import assert from 'node:assert/strict';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { api, base, openBrowser, saveJSON } from './browser.mjs';
import { readCSV } from '../web/ui-tabular.js';

const output = process.argv[2] || 'evidence/v4-r2/property-provenance';
await mkdir(output, {recursive:true});
const model = 'yingmai-s04-prior-4ca3eaa0f98c';
const route = `/api/v1/models/${model}`;
const report = {base, model, passed:false, sources:{}, checks:[], issues:[]};
const { browser } = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
page.on('pageerror',error=>report.issues.push(error.message));
await page.addInitScript(()=>{
  // Read exhaustive CSV exports at the download link to avoid browser throttling
  // repeated saves. Representative CSV and SVG files use the browser download.
  document.addEventListener('click',event=>{
    const link=event.target.closest?.('a[download]');
    if(!window.capturePropertyCSV||!link?.download.endsWith('.csv'))return;
    event.preventDefault();
    window.propertyCSV=fetch(link.href).then(response=>response.text());
  },true);
});
const label = name=>page.getByLabel(name,{exact:true});
const options = {
  pvt: {axis:'pressure_MPa', sourceAxis:'pressure_bar', fields:[['formation_volume_factor','体积系数'],['viscosity_cP','黏度']]},
  relperm: {axis:'saturation', fields:[['kr_displacing','驱替相相对渗透率'],['kr_oil','油相相对渗透率'],['pc_MPa','毛管压力']]},
};
const area = page.locator('.v3-work-area');
async function ready() {
  await page.waitForFunction(()=>document.querySelector('#content .v3-frame') &&
    document.querySelector('#content').getAttribute('aria-busy')!=='true');
}
async function select(name, value) {
  await label(name).selectOption(value);
  await ready();
  assert.equal(await label(name).inputValue(),value);
}
async function figureExport(card, name, actualDownload) {
  const button=card.getByRole('button',{name,exact:true});
  await page.evaluate(capture=>{
    window.capturePropertyCSV=capture;
    window.propertyCSV=null;
  },!actualDownload&&name==='CSV');
  if(!actualDownload&&name==='CSV') {
    await button.click({timeout:5000});
    const csv=await page.evaluate(()=>window.propertyCSV);
    assert.equal(typeof csv,'string','Expected the export button to generate a CSV download');
    return csv;
  }
  const [file]=await Promise.all([
    page.waitForEvent('download',{timeout:10000}),button.click({timeout:5000})
  ]);
  assert.ok(file.suggestedFilename().endsWith(`.${name.toLowerCase()}`));
  return readFile(await file.path(),'utf8');
}
async function verify(role, source, keyword, region, inspect) {
  const format=options[role];
  const rows=source.rows.filter(row=>row.keyword===keyword&&(region==null||row.table===region));
  assert.ok(rows.length);
  for(const [key,title] of format.fields) {
    const heading=page.getByRole('heading',{name:`${keyword} · ${title}`,exact:true});
    const card=area.locator('.chartcard').filter({has:heading});
    await card.waitFor();
    const actualDownload=key===format.fields[0][0]&&['06_PVDO','26_SGOF_24'].includes(inspect);
    const text=await figureExport(card,'CSV',actualDownload);
    const csv=readCSV(text);
    assert.deepEqual(csv.columns,[format.axis,key]);
    assert.deepEqual(csv.rows,rows.map(row=>({[format.axis]:row[format.axis],[key]:row[key]})));
  }
  if(inspect) {
    const first=area.locator('.chartcard').first();
    const svg=await figureExport(first,'SVG',true);
    const meta=await page.evaluate(text=>JSON.parse(new DOMParser().parseFromString(text,'image/svg+xml')
      .querySelector('metadata').textContent),svg);
    assert.equal(meta.source.模型,model);
    assert.equal(meta.source.文件,source.binding.relative_path);
    assert.equal(meta.source['SHA-256'],source.binding.sha256);
    assert.equal(meta.source.关键字,keyword);
    if(region!=null)assert.equal(meta.source.分表,region);
    await writeFile(path.join(output,`${inspect}.svg`),svg);
  }
  report.checks.push({scene:new URL(page.url()).hash,role,keyword,region,rows:rows.length,curves:format.fields.length});
}

try {
  const response=await api(`${route}/scientific?project_id=yingmai`);
  const source={};
  for(const role of Object.keys(options)) {
    const binding=response.model.artifact_bindings[role];
    const result=await fetch(`${base}${route}/field-files/${role}?project_id=yingmai`);
    assert.ok(result.ok);
    const raw=Buffer.from(await result.arrayBuffer());
    assert.equal(raw.length,binding.size_bytes);
    assert.equal(createHash('sha256').update(raw).digest('hex'),binding.sha256);
    source[role]={binding,rows:readCSV(raw.toString('utf8')).rows};
    const rows=source[role].rows;
    for(const row of rows) {
      const [bar,mpa]=role==='pvt'?['pressure_bar','pressure_MPa']:['pc_bar','pc_MPa'];
      assert.ok(Math.abs(Number(row[bar])*.1-Number(row[mpa]))<1e-10);
    }
    report.sources[role]={file:binding.relative_path,sha256:binding.sha256,records:rows.length};
  }
  await page.goto(`${base}/?project_id=yingmai#v4/06`);
  const login=page.getByRole('button',{name:/^登\s*录$/});
  await login.or(label('物性表类型')).first().waitFor();
  if(await login.isVisible())await login.click();
  await label('物性表类型').waitFor();
  assert.equal(await label('当前模型版本').inputValue(),model);
  for(const role of Object.keys(options)) {
    await select('物性表类型',role);
    const values=source[role];
    const keywords=[...new Set(values.rows.map(row=>row.keyword))];
    for(const keyword of keywords) {
      await select('物性关键字',keyword);
      if(role==='pvt')await verify(role,values,keyword,null,`06_${keyword}`);
      else {
        const regions=[...new Set(values.rows.filter(row=>row.keyword===keyword).map(row=>row.table))];
        for(const table of regions) {
          await select('相渗分区',table);
          await verify(role,values,keyword,table,table===regions.at(-1)?`06_${keyword}_${table}`:null);
        }
      }
    }
  }
  await page.evaluate(()=>{location.hash='#v4/26';});
  await page.locator('#page-title').getByText('流体与岩石物性',{exact:true}).waitFor();
  await ready();
  await select('物性表类型','relperm');
  await select('物性关键字','SGOF');
  await select('相渗分区','24');
  await verify('relperm',source.relperm,'SGOF','24','26_SGOF_24');
  await page.screenshot({path:path.join(output,'26_登记相渗原值.png')});
  assert.equal(report.checks.filter(row=>row.scene==='#v4/06').reduce((n,row)=>n+row.rows,0),725);
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await saveJSON(path.join(output,'property-provenance-browser.json'),report);
  await browser.close();
}
