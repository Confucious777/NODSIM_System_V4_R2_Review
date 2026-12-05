import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { base, openBrowser } from './browser.mjs';

const output = process.argv[2] || 'evidence/v3-r1/planned-contracts';
await mkdir(output,{recursive:true});
const { browser } = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
page.setDefaultTimeout(7500);
const report = {base, checks:[], writes:[], issues:[]};
page.on('pageerror',error=>report.issues.push(error.message));
page.on('request',req=>{
  const url = new URL(req.url());
  if(url.pathname.startsWith('/api/v1/')&&!['GET','HEAD'].includes(req.method()))report.writes.push(url.pathname);
});
try {
  await page.goto(`${base}/?project_id=yingmai#v3/36`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  for(const id of ['12','13','14','20','36','37','38','39','40','41']) {
    await page.evaluate(id=>{location.hash=`#v3/${id}`;},id);
    const toolbar=page.locator('.v3-actions');
    const button=toolbar.getByRole('button',{name:'下载接口约定',exact:true});
    await button.waitFor();
    assert.equal(await toolbar.locator('button.primary').isDisabled(),true);
    const [download]=await Promise.all([page.waitForEvent('download'),button.click()]);
    const docFile=path.join(output,`${id}_contract.json`);
    await download.saveAs(docFile);
    const doc=JSON.parse(await readFile(docFile,'utf8'));
    assert.equal(doc.scene,id);
    assert.equal(doc.status,'planned');
    assert.equal(doc.requestSchema.properties.capability_id.const,doc.id);
    assert.ok(doc.requestSchema.required.includes('parameters'));
    assert.ok(doc.requestSchema.properties.parameters.required.length>0);
    assert.ok(doc.resultSchema.properties.artifacts.minItems>0);
    assert.ok(doc.resultSchema.properties.artifacts.items.required.includes('sha256'));
    assert.ok(doc.resultSchema.properties.artifacts.items.required.includes('source_job_id'));
    let payloadRole;
    if (id==='36'||id==='38') {
      const schema=doc.artifactPayloadSchema;
      payloadRole=id==='36'?'connectivity_matrix':'allocation_edges';
      assert.equal(schema.properties.role.const,payloadRole);
      assert.equal(schema.properties.capability_id.const,doc.id);
      assert.ok(schema.required.includes('source_job_id')&&schema.required.includes('unit'));
      assert.ok(schema.required.includes(id==='36'?'values':'balance'));
    }
    report.checks.push({scene:id,id:doc.id,status:doc.status,payloadRole});
  }
  await page.screenshot({path:path.join(output,'41_planned.png')});
  assert.deepEqual(report.writes,[]);
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'planned-contracts.json'),JSON.stringify(report,null,2));
  await browser.close();
}
