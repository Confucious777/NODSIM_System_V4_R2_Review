import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import path from 'node:path';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { base, openBrowser } from './browser.mjs';

const output = process.argv[2] || 'evidence/v3-r1/engineering-edge-source';
await mkdir(output, { recursive:true });
const { browser } = await openBrowser();
const page = await browser.newPage({ viewport:{ width:1600, height:1000 }, acceptDownloads:true });
page.setDefaultTimeout(7500);
const report = { base, issues:[], checks:{} };
const results = page.locator('.v3-results');
const model = 'yingmai-s04-prior-4ca3eaa0f98c';
page.on('pageerror', error => report.issues.push(error.message));
const button = name => results.getByRole('button', { name, exact:true });
const sourceRequest = item => item.ok() && new URL(item.url()).searchParams.get('detail') === 'connection_source';
try {
  await page.goto(`${base}/?project_id=yingmai#v3/15`);
  const login = page.getByRole('button', { name:/登\s*录/ });
  if (await login.isVisible()) await login.click();
  for (const [scene, kind, tabName] of [['15','flow','路径证据'], ['16','exchange','接触证据']]) {
    await page.evaluate(id => { location.hash = `#v3/${id}`; }, scene);
    const object = page.getByLabel('井与计算对象', { exact:true });
    const edge = await object.locator(`option[value^="${kind}:"]`).first().getAttribute('value');
    await object.selectOption(edge);
    await results.getByRole('tab', { name:tabName, exact:true }).click();
    const open = button('查看工程源接触对');
    await open.waitFor();
    const [response] = await Promise.all([page.waitForResponse(sourceRequest), open.click()]);
    const initial = await response.json();
    assert.equal(initial.model_id, model);
    assert.equal(initial.edge_id, edge);
    assert.equal(initial.evidence_type, 'archived_patch_contacts');
    assert.equal(initial.coordinate_status, 'nominal_same_datum_unverified');
    assert.equal(initial.offset, 0);
    assert.ok(initial.items.length > 0);
    assert.ok(initial.source.sha256.length === 64 && initial.mapping_sha256.length === 64);
    const headers = results.getByRole('columnheader', { name:'源档案序号', exact:true });
    await headers.waitFor();
    assert.equal(await results.locator('tbody tr').count(), initial.items.length);
    await results.getByText('井震垂向基准待核实', { exact:true }).waitFor();
    await page.screenshot({path:path.join(output,`${scene}_engineering-contacts.png`)});
    if (initial.total > initial.limit) {
      const [next] = await Promise.all([page.waitForResponse(sourceRequest), button('下一页').click()]);
      const nextBody = await next.json();
      assert.equal(nextBody.offset, initial.limit);
      assert.ok(nextBody.items[0].source_index > initial.items.at(-1).source_index);
      await results.getByText(nextBody.items[0].source_index.toLocaleString('zh-CN'), { exact:true }).first().waitFor();
    }
    const [download] = await Promise.all([page.waitForEvent('download'), button('导出当前页接触证据').click()]);
    const filename = path.join(output, `${scene}_engineering-contacts.json`);
    await download.saveAs(filename);
    const exported = JSON.parse(await readFile(filename, 'utf8'));
    assert.equal(exported.edge_id, edge);
    assert.equal(exported.total, initial.total);
    assert.deepEqual(exported.source, initial.source);
    report.checks[kind] = { edge, total:initial.total, page:exported.offset, source:initial.source };
  }
  await page.evaluate(() => { location.hash = '#v3/12'; });
  await page.locator('#page-title').getByText('洞穴单元 C', { exact:true }).waitFor();
  const object = page.getByLabel('井与计算对象', { exact:true });
  const node = await object.locator('option[value]:not([value=""])').first().getAttribute('value');
  const [detail] = await Promise.all([
    page.waitForResponse(item => item.ok() && new URL(item.url()).searchParams.get('id') === node),
    object.selectOption(node),
  ]);
  const registered = (await detail.json()).object.source_ownership;
  assert.ok(registered.geometry_patches > 0);
  const [mappingFile] = await Promise.all([page.waitForEvent('download'),
    page.getByRole('link', { name:'下载节点源归属表', exact:true }).click()]);
  const mappingSHA = createHash('sha256').update(await readFile(await mappingFile.path())).digest('hex');
  assert.equal(mappingSHA, registered.mapping_sha256);
  report.checks.node = { id:node, patches:registered.geometry_patches, voxels:registered.source_voxels, mappingSHA };
  await page.screenshot({path:path.join(output,'12_engineering-node-source.png')});
  assert.deepEqual(report.issues, []);
  report.passed = true;
} finally {
  await writeFile(path.join(output, 'engineering-edge-source.json'), JSON.stringify(report, null, 2));
  await browser.close();
}
