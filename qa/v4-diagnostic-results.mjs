import assert from 'node:assert/strict';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { mkdir, readFile } from 'node:fs/promises';
import { api, base, openBrowser, PNG, saveJSON } from './browser.mjs';
import { byId } from '../web/v3-catalog.js';
import { readCSV } from '../web/ui-tabular.js';

const output = process.argv[2] || 'evidence/v4-r2/diagnostic-results';
await mkdir(output, { recursive: true });
const projectId = 'yingmai';
const modelId = 'yingmai-s04-prior-4ca3eaa0f98c';
const model = await api(`/api/v1/models/${modelId}/scientific?project_id=${projectId}`);
const fieldJobs = (await api(`/api/v1/jobs?project_id=${projectId}`)).items;
const source = fieldJobs.find(job => job.model_id === modelId && job.status === 'succeeded');
assert.ok(source);
const wells = model.scene.layers.find(layer => layer.name === 'W · 井').ids.slice(0, 4);
assert.equal(new Set(wells).size, 4);
const [a, b, c, d] = wells;
const identity = { contract_version:'1.0', project_id:projectId, model_id:modelId, source_job_id:source.id,
  day_range:[10, 20] };
const connectivity = { ...identity, job_id:'job-qa-r2-connectivity', capability_id:'interwell_connectivity',
  role:'connectivity_matrix', basis:'dynamic', metric:'QA pressure response', unit:'MPa',
  well_ids:[a,b], values:[[null,0.12], [0,null]] };
const allocation = { ...identity, job_id:'job-qa-r2-allocation', capability_id:'source_tracking',
  role:'allocation_edges', phase:'water', unit:'sm3', volume_reference:'surface', quantity:'interval_volume',
  injector_ids:[a,b], producer_ids:[c,d], edges:[{injector_id:a,producer_id:c,value:3},
    {injector_id:a,producer_id:d,value:1},{injector_id:b,producer_id:d,value:2}],
  balance:{relative_tolerance:1e-8, injectors:[{well_id:a,input:5,unassigned:1},{well_id:b,input:2,unassigned:0}]} };
const specimen = payload => {
  const bytes = JSON.stringify(payload);
  return { bytes, artifact:{ id:`artifact-${payload.job_id}`, project_id:projectId,
    model_id:modelId, job_id:payload.job_id, role:payload.role, path:`${payload.role}.json`,
    size_bytes:Buffer.byteLength(bytes), sha256:createHash('sha256').update(bytes).digest('hex') },
    job:{ id:payload.job_id, project_id:projectId, model_id:modelId, status:'succeeded' } };
};
let fixtures = [];
const { browser } = await openBrowser();
const page = await browser.newPage({ viewport:{width:1600,height:1000}, acceptDownloads:true });
page.setDefaultTimeout(7500);
const report = { base, verification:'Browser-scoped contract fixtures. Published field state is also checked with interceptors disabled.',
  testOnly:true, model:modelId, sourceJob:source.id, checks:{}, issues:[], writes:[] };
page.on('pageerror', error => report.issues.push(error.message));
page.on('request', request => {
  if (new URL(request.url()).pathname.startsWith('/api/v1/') && !['GET','HEAD'].includes(request.method()))
    report.writes.push(request.url());
});
const title = page.locator('#page-title');
const area = page.locator('.v3-work-area');
const result = area.locator('.v4-diagnostic-result');
const map = area.getByRole('region',{name:'当前模型几何',exact:true});
const open = async (id, reload=false) => {
  await page.evaluate(id=>{location.hash=`#v4/${id}`;},id);
  if (reload) await page.reload();
  await title.getByText(byId[id].title,{exact:true}).waitFor();
  await page.waitForFunction(()=>document.querySelector('#content .v3-frame') &&
    document.querySelector('#content').getAttribute('aria-busy')!=='true');
};
const resultState = expected => page.waitForFunction(state=>
  document.querySelector('.v3-work-area .v4-diagnostic-result')?.dataset.resultState===state, expected);
const selected = async (expected) => {
  await page.waitForFunction(wells => {
    const region = document.querySelector('.v3-work-area [aria-label="当前模型几何"]');
    return region?.dataset.selectedWells === JSON.stringify(wells) && Number(region.dataset.highlightedWells) === wells.length;
  }, expected);
};
async function download(label) {
  const button=page.getByRole('button',{name:label,exact:true});
  const [file]=await Promise.all([page.waitForEvent('download'),button.click({timeout:5000})]);
  return readFile(await file.path());
}
async function svgMetadata(svg) {
  return page.evaluate(text=>JSON.parse(new DOMParser().parseFromString(text,'image/svg+xml')
    .querySelector('metadata').textContent),svg.toString('utf8'));
}
const disabled = id => page.locator('.v3-actions').getByRole('button',{name:byId[id].action,exact:true}).isDisabled();
try {
  await page.goto(`${base}/?project_id=${projectId}#v4/36`);
  const login = page.getByRole('button',{name:/登\s*录/});
  if (await login.isVisible()) await login.click();
  await page.getByLabel('当前模型版本',{exact:true}).selectOption(modelId);
  for (const id of ['36','38']) {
    await open(id);
    await resultState('planned');
    await map.locator('canvas[data-role=webgl]').waitFor();
    assert.equal(await area.locator('.v4-diagnostic-result .v4-sankey, .v4-diagnostic-result table').count(),0);
    assert.equal(await disabled(id),true);
  }
  report.checks.currentField = { scenes:['36','38'], phase:'planned', readOnly:true };

  await page.route(url=>url.pathname===`/api/v1/projects/${projectId}/results`,async route=>{
    const response=await route.fetch();
    const original=await response.json();
    await route.fulfill({response,json:{...original,items:[...fixtures.map(item=>item.artifact),...original.items]}});
  });
  await page.route(url=>url.pathname==='/api/v1/jobs' && url.searchParams.get('project_id')===projectId,async route=>{
    const response=await route.fetch();
    const original=await response.json();
    await route.fulfill({response,json:{...original,items:[...fixtures.map(item=>item.job),...original.items]}});
  });
  await page.route(/\/api\/v1\/artifacts\/artifact-job-qa-r2-[^/]+\/download/,async route=>{
    const url=new URL(route.request().url());
    assert.equal(url.searchParams.get('project_id'),projectId);
    assert.equal(url.searchParams.get('preview'),'1');
    const reference=fixtures.find(item=>url.pathname.includes(item.artifact.id));
    assert.ok(reference);
    await route.fulfill({contentType:'application/json',body:reference.bytes});
  });

  fixtures=[specimen(connectivity),specimen(allocation)];
  await open('36',true);
  await resultState('published');
  await result.locator('[data-from][data-to]').filter({hasText:'0.12'}).getByRole('button').click();
  await selected([a,b]);
  assert.equal(await result.locator('[data-from][data-to]').filter({hasText:/^0$/}).count(),1);
  assert.equal(await result.locator('[data-missing="true"]').count(),2);
  await map.getByRole('button',{name:'图层 / 剖切',exact:true}).click();
  await map.getByLabel('查找图层',{exact:true}).selectOption('W · 井');
  await map.getByLabel('原始 ID',{exact:true}).fill(b);
  await map.getByRole('button',{name:'查找 ID',exact:true}).click();
  await selected([b]);
  const dock=page.locator('.v3-results');
  const dockMatrix=dock.getByRole('table',{name:'井间连通原值矩阵',exact:true});
  const tab=name=>dock.getByRole('tab',{name,exact:true});
  await tab('井对响应').click();
  await tab('连通矩阵').click();
  await dockMatrix.waitFor();
  async function activePairs(matrix) {
    return matrix.locator('[data-from][data-to][data-active="true"]').evaluateAll(cells=>
      cells.map(cell=>[cell.dataset.from,cell.dataset.to]));
  }
  assert.deepEqual(await activePairs(dockMatrix),await activePairs(result),'Reopened result matrix must show the picked well');
  await dockMatrix.locator('[data-from][data-to]').filter({hasText:/^0$/}).getByRole('button').press('Enter');
  await selected([b,a]);
  assert.deepEqual(await activePairs(result),[[b,a]]);
  assert.deepEqual(await activePairs(dockMatrix),[[b,a]]);
  const button=page.getByRole('button',{name:'导出登记结果 JSON',exact:true});
  const [file]=await Promise.all([page.waitForEvent('download'),button.click()]);
  assert.deepEqual(JSON.parse(await readFile(await file.path(),'utf8')),connectivity);
  const matrixCSV=readCSV((await download('导出诊断原值 CSV')).toString('utf8')).rows;
  assert.deepEqual(matrixCSV.map(row=>[row.from_well,row.to_well,row.value]),
    [[a,a,null],[a,b,'0.12'],[b,a,'0'],[b,b,null]]);
  assert.ok(matrixCSV.every(row=>row.model_id===modelId&&row.source_job_id===source.id&&
    row.artifact_sha256===fixtures[0].artifact.sha256&&row.unit==='MPa'));
  const matrixSVG=await download('导出诊断 SVG');
  const matrixMeta=await svgMetadata(matrixSVG);
  assert.deepEqual(matrixMeta.selected_wells,[b,a]);
  assert.equal(matrixMeta.artifact_sha256,fixtures[0].artifact.sha256);
  assert.ok(matrixSVG.includes(Buffer.from('data-value="0.12"')));
  assert.ok(matrixSVG.includes(Buffer.from('data-missing="true"')));
  const shownColor=await result.locator('[data-from][data-to]').filter({hasText:'0.12'}).getByRole('button')
    .evaluate(button=>getComputedStyle(button).backgroundColor);
  const figureColor=await page.evaluate(text=>new DOMParser().parseFromString(text,'image/svg+xml')
    .querySelector('rect[data-value="0.12"]').getAttribute('fill'),matrixSVG.toString('utf8'));
  assert.equal(shownColor.replaceAll(' ',''),figureColor);
  report.checks.connectivity={preservedZero:true, missingCells:2, bidirectional:true, dockSelectionSynchronized:true,
    originalExport:true,csvAndSVGVerified:true};

  await open('38');
  await resultState('published');
  const bands=result.locator('path[data-producer-id]');
  assert.equal(await bands.count(),3);
  const widths=await bands.evaluateAll(paths=>paths.map(p=>[p.dataset.value,Number(p.getAttribute('stroke-width'))]));
  const unitWidth=widths.find(([value])=>value==='1')[1];
  for (const [value,width] of widths) assert.ok(Math.abs(width-Number(value)*unitWidth)<1e-6);
  await bands.first().press('Enter');
  await selected([a,c]);
  await page.locator('.v3-results').getByRole('tab',{name:'守恒检查',exact:true}).click();
  await page.locator('.v3-results').getByRole('columnheader',{name:'已分配 (sm3)',exact:true}).waitFor();
  await page.locator('.v3-results').getByRole('tab',{name:'分配系数',exact:true}).click();
  await page.locator('.v3-results').getByRole('columnheader',{name:'占归属输入比例',exact:true}).waitFor();
  assert.equal(await page.locator('.v3-results tbody tr').first().locator('td').last().textContent(),'0.6');
  const edgesCSV=readCSV((await download('导出诊断原值 CSV')).toString('utf8')).rows;
  assert.deepEqual(edgesCSV.map(row=>[row.injector_id,row.producer_id,Number(row.value)]),
    allocation.edges.map(edge=>[edge.injector_id,edge.producer_id,edge.value]));
  assert.ok(edgesCSV.every(row=>row.quantity==='interval_volume'&&row.volume_reference==='surface'&&row.phase==='water'));
  const balanceCSV=readCSV((await download('导出守恒 CSV')).toString('utf8')).rows;
  assert.deepEqual(balanceCSV.map(row=>[row.well_id,row.input,row.assigned,row.unassigned,row.residual]),
    [[a,'5','4','1','0'],[b,'2','2','0','0']]);
  const png=await download('导出诊断 300 DPI PNG');
  assert.equal(png.subarray(1,4).toString(),'PNG');
  const density=png.indexOf('pHYs')+4;
  assert.equal(png.readUInt32BE(density),11811);
  assert.equal(png.readUInt32BE(density+4),11811);
  const raster=PNG.sync.read(png);
  assert.ok(raster.width>=2000 && raster.width<=4096 && raster.height>=1000);
  let coloredPixels=0;
  for(let offset=0;offset<raster.data.length;offset+=4) {
    const r=raster.data[offset], g=raster.data[offset+1], b=raster.data[offset+2];
    if(raster.data[offset+3]===255 && Math.max(r,g,b)-Math.min(r,g,b)>32)coloredPixels++;
  }
  assert.ok(coloredPixels>10000,'Exported Sankey PNG must contain the flow bands');
  const [preview]=await Promise.all([page.waitForEvent('popup'),
    page.getByRole('button',{name:'打印诊断图／另存 PDF',exact:true}).click({timeout:5000})]);
  await preview.getByRole('button',{name:'打印／另存为 PDF',exact:true}).waitFor();
  const allocationMeta=JSON.parse(await preview.locator('svg metadata').textContent());
  assert.equal(allocationMeta.artifact_sha256,fixtures[1].artifact.sha256);
  assert.equal(allocationMeta.phase,'water');
  assert.deepEqual(allocationMeta.day_range,[10,20]);
  assert.deepEqual(allocationMeta.selected_wells,[a,c]);
  const figurePDF=await preview.pdf({printBackground:true});
  assert.equal(figurePDF.subarray(0,5).toString(),'%PDF-');
  await preview.close();
  report.checks.allocation={bands:widths, highlighted:[a,c], balanceTable:true, allocationFractionVerified:true,
    edgeAndBalanceCSVVerified:true,pngDPI:300,pngSize:[raster.width,raster.height],coloredPixels,vectorPDFVerified:true};

  const rejected = [];
  for (const [id,label,fixture] of [
    ['36','wrong_project',{...connectivity,project_id:'qa-mismatched'}],
    ['36','wrong_source',{...connectivity,source_job_id:'missing-source'}],
    ['36','matrix_shape',{...connectivity,values:[[null],[0,null]]}],
    ['36','unknown_well',{...connectivity,well_ids:[a,'missing-well']}],
    ['38','illegal_phase',{...allocation,phase:'steam'}],
    ['38','non_conservative',{...allocation,balance:{...allocation.balance,injectors:[{well_id:a,input:4,unassigned:1},{well_id:b,input:2,unassigned:0}]}}],
  ]) {
    fixtures=[specimen(fixture)];
    await open(id,true);
    await resultState('rejected');
    await map.locator('canvas[data-role=webgl]').waitFor();
    assert.equal(await result.locator('.v4-sankey, table').count(),0);
    rejected.push(label);
  }
  report.checks.rejected = rejected;
  assert.deepEqual(report.issues,[]);
  assert.deepEqual(report.writes,[]);
  report.passed = true;
} catch (error) {
  report.failure = error.stack || error.message;
  throw error;
} finally {
  await saveJSON(path.join(output,'diagnostic-results.json'),report);
  await browser.close();
}
