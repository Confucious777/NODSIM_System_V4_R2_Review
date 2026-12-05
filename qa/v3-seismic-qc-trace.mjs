import assert from 'node:assert/strict';
import path from 'node:path';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {base,openBrowser} from './browser.mjs';

const output=process.argv[2]||'evidence/v3-r1/seismic-qc-trace';
await mkdir(output,{recursive:true});
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
page.setDefaultTimeout(7500);
const report={base,issues:[],checks:{}};
page.on('pageerror',error=>report.issues.push(error.message));
const button=(name,root=page)=>root.getByRole('button',{name,exact:true});
const dock=page.locator('.v3-results');
async function read(endpoint,...params) {
  const url=new URL(`/api/v1/data/${endpoint}`,base);
  for(const [key,value] of params)url.searchParams.set(key,value);
  url.searchParams.set('project_id','yingmai');
  const response=await page.request.get(url.href);
  assert.ok(response.ok(),await response.text());
  return response.json();
}
async function download(action) {
  const [file]=await Promise.all([page.waitForEvent('download'),action.click()]);
  return JSON.parse(await readFile(await file.path(),'utf8'));
}
try {
  const header=await read('attribute',['attr','M']);
  await page.goto(`${base}/?project_id=yingmai#v3/08`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  await page.getByLabel('质控属性',{exact:true}).selectOption('M');
  await button('执行检查').click();
  await page.getByText('原生样点复核完成',{exact:true}).waitFor();
  const qc=await download(button('导出质控记录'));
  assert.equal(qc.verification.length,2);
  const minimum=qc.verification.find(item=>item.kind==='min');
  assert.equal(minimum.point.value,header.metadata.stats.min);
  assert.equal(minimum.point.qc,'suspect_negative');
  assert.equal(minimum.point.native_sha256,header.metadata.file_sha256);
  await dock.getByRole('tab',{name:'异常样本',exact:true}).click();
  await dock.getByText('原始样值',{exact:true}).waitFor();
  await page.screenshot({path:path.join(output,'08_native_verification.png')});
  await button('在三向剖面定位',dock).click();
  await page.waitForURL(/#v3\/04$/);
  const attribute=await page.getByLabel('属性体',{exact:true}).inputValue();
  assert.equal(attribute,'M');
  const point=minimum.indices;
  await dock.getByText('原始样值',{exact:true}).waitFor();
  const slices=page.locator('.v3-slice-grid canvas');
  assert.equal(await slices.count(),3);
  const axes={IL:point[0],XL:point[1],k:point[2]};
  const intersection=await slices.evaluateAll(nodes=>nodes.map(node=>JSON.parse(node.dataset.focus)));
  assert.equal(intersection.length,3);
  for(const item of intersection) {
    assert.equal(item.row,axes[item.rowAxis]);
    assert.equal(item.col,axes[item.colAxis]);
    assert.equal(item.value,minimum.point.value);
  }
  const state=await download(button('保存剖面视图'));
  assert.equal(state.attr,'M');
  assert.deepEqual(state.point,point);
  assert.equal(state.sample.value,minimum.point.value);
  await page.screenshot({path:path.join(output,'04_linked_extremum.png')});
  const fresh=await read('point',['attr','M'],['il',point[0]],['xl',point[1]],['k',point[2]],['source','segy']);
  assert.equal(fresh.value,minimum.point.value);
  await page.getByLabel('Inline',{exact:true}).fill(String(point[0]+1));
  await button('定位剖面').click();
  await page.getByText(`Inline ${point[0]+1}`,{exact:true}).waitFor();
  const file=page.getByLabel('载入剖面视图',{exact:true});
  await file.setInputFiles({name:'slice-view.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(state))});
  await page.getByText(`Inline ${point[0]}`,{exact:true}).waitFor();
  const restored=await slices.evaluateAll(nodes=>nodes.map(node=>JSON.parse(node.dataset.focus)));
  assert.deepEqual(restored,intersection);
  await file.setInputFiles({name:'invalid-slice.json',mimeType:'application/json',
    buffer:Buffer.from(JSON.stringify({...state,point:[point[0],point[1],-1]}))});
  await page.getByText('剖面索引超出属性范围。',{exact:true}).waitFor();
  assert.deepEqual(await slices.evaluateAll(nodes=>nodes.map(node=>JSON.parse(node.dataset.focus))),intersection);
  report.checks={sample:minimum.point,intersection,state,retained:fresh.value,restored:true,outOfRangeRejected:true};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'seismic-qc-trace.json'),JSON.stringify(report,null,2));
  await browser.close();
}
