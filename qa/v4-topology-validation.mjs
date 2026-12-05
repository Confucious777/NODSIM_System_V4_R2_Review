import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, readFile } from 'node:fs/promises';
import { api, base, openBrowser, saveJSON } from './browser.mjs';

const output = process.argv[2] || 'evidence/v4-r2/topology-validation';
await mkdir(output, {recursive:true});
const model = 'yingmai-s04-prior-4ca3eaa0f98c';
const modelPath = `/api/v1/models/${model}/scientific`;
const registered = await api(`${modelPath}?project_id=yingmai`);
const original = registered.objects;
const check = {base, model, passed:false, issues:[]};
const { browser } = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
page.on('pageerror',error=>check.issues.push(error.message));
const button = name => page.getByRole('button',{name,exact:true});
const control = name => page.getByLabel(name,{exact:true});
const selector = address => address.pathname===modelPath && !address.searchParams.has('id');
async function open() {
  await page.goto(`${base}/?project_id=yingmai#v4/19`);
  const login=page.getByRole('button',{name:/^登\s*录$/});
  await login.or(button('导出检查')).first().waitFor();
  if(await login.isVisible())await login.click();
  await button('导出检查').waitFor();
  await page.locator('.v3-work-area canvas[data-role=webgl]').waitFor();
}
async function auditExport() {
  const [file]=await Promise.all([page.waitForEvent('download'),button('导出检查').click()]);
  return JSON.parse(await readFile(await file.path(),'utf8'));
}
try {
  await open();
  const sourceLayer=registered.scene.layers.find(layer=>layer.name==='F');
  const sourceId=String(sourceLayer.ids[0]);
  const originalOwner=(await api(`${modelPath}?project_id=yingmai&id=${sourceId}`)).object.source_ownership;
  assert.ok(originalOwner.geometry_patches>0);
  await button('图层 / 剖切').click();
  await control('查找图层').selectOption(sourceLayer.name);
  await control('原始 ID').fill(sourceId);
  await button('查找 ID').click();
  const provenance=page.locator('.v3-check-location').getByRole('region',{name:'源归属记录',exact:true});
  await provenance.getByText('源归属摘要',{exact:true}).waitFor();
  await provenance.getByText(originalOwner.mapping_sha256,{exact:true}).waitFor();
  check.real={id:sourceId,sourcePatches:originalOwner.geometry_patches,sourceVoxels:originalOwner.source_voxels,
    mappingSha256:originalOwner.mapping_sha256};
  await page.screenshot({path:path.join(output,'19_原生归属.png')});

  const fixture = structuredClone(registered);
  const nodes=Object.entries(fixture.objects).filter(([,record])=>Number.isSafeInteger(record.id));
  const edges=Object.entries(fixture.objects).filter(([,record])=>['flow','exchange'].includes(record.type));
  const [edgeKey, edge]=edges.find(([key,record])=>record.type==='flow'&&record.a!==record.b);
  const separate=nodes.find(([,value])=>![edge.a,edge.b].includes(value.id));
  const [selfKey,selfNode]=separate;
  const [missingPV,badPV,brokenParts,invalidParts]=nodes.filter(([key])=>![selfKey,String(edge.a),String(edge.b)].includes(key)).slice(0,4);
  const completion=Object.entries(fixture.objects).find(([,record])=>Number.isFinite(record.WI));
  for(const [key,record] of edges) {
    if([record.a,record.b].includes(selfNode.id))delete fixture.objects[key];
  }
  fixture.objects['test-self-loop']={a:selfNode.id,b:selfNode.id,type:'flow'};
  fixture.objects['test-duplicate']={...edge,a:edge.b,b:edge.a};
  fixture.objects['test-dangling']={a:edge.a,b:-1000,type:'flow'};
  fixture.objects[missingPV[0]].pv=null;
  fixture.objects[badPV[0]].pv=-5;
  fixture.objects[brokenParts[0]].pv_by_medium={fixture:1e10};
  fixture.objects[invalidParts[0]].pv_by_medium={fixture:-1};
  fixture.objects[completion[0]].node=-1000;
  for(const layer of fixture.scene.layers) {
    if(!['flow','exchange'].includes(layer.name))continue;
    const sample=layer.ids.flatMap((id,index)=>Object.hasOwn(fixture.objects,id)?[index]:[]);
    layer.ids=sample.map(index=>layer.ids[index]);
    layer.xyz=sample.flatMap(index=>layer.xyz.slice(index*6,index*6+6));
  }
  let controlledReads=0;
  const request = route=>{controlledReads++;return route.fulfill({status:200,json:fixture});};
  await page.route(selector,request);
  try {
    await Promise.all([
      page.waitForResponse(item=>item.ok()&&selector(new URL(item.url()))),
      button('运行检查').click(),
    ]);
    await button('定位 自环连接').waitFor();
    assert.ok(controlledReads>0);
    const report=await auditExport();
    assert.equal(report.model,model);
    const issues=report.checks;
    assert.ok(issues['孤立节点'].includes(selfKey),JSON.stringify({controlledReads,selfKey,isolated:issues['孤立节点'],loops:issues['自环连接']}));
    assert.deepEqual(issues['自环连接'],['test-self-loop']);
    assert.ok(issues['悬空连接'].includes('test-dangling'));
    assert.ok(issues['重复连接'].includes('test-duplicate'));
    assert.ok(issues['PV 未登记'].includes(missingPV[0]));
    assert.ok(issues['PV 无效'].includes(badPV[0]));
    assert.ok(issues['PV 分项不一致'].includes(brokenParts[0]));
    assert.ok(issues['PV 分项无效'].includes(invalidParts[0]));
    assert.ok(issues['完井宿主待核对'].includes(completion[0]));
    await button('定位 悬空连接').click();
    const glMark=await page.locator('.v3-scene-cell').first().getAttribute('data-selected-members');
    assert.ok(Number(glMark)>0);
    await page.locator('.v3-check-location').getByText('test-dangling',{exact:false}).waitFor();
    check.controlled={malformedCases:9, coverage:Object.fromEntries(Object.entries(issues).map(([name,ids])=>[name,ids.length])),
      markedAnchors:Number(glMark), baseFlow:edgeKey};
    await page.screenshot({path:path.join(output,'19_受控错误定位.png')});
  } finally {await page.unroute(selector,request);}
  assert.deepEqual(check.issues,[]);
  check.passed=true;
} finally {
  await saveJSON(path.join(output,'topology-validation.json'),check);
  await browser.close();
}
