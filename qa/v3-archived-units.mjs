import assert from 'node:assert/strict';
import path from 'node:path';
import {mkdir,writeFile} from 'node:fs/promises';
import {api,base,openBrowser} from './browser.mjs';

const output=process.argv[2]||'evidence/v3-r1/archived-units';
await mkdir(output,{recursive:true});
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
const report={base,issues:[],checks:{}};
page.on('pageerror',error=>report.issues.push(error.message));
const dock=page.locator('.v3-results');
const inspector=page.locator('.v3-inspector');
try {
  await page.goto(`${base}/?project_id=yingmai#v4/12`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  for(const [id,kind,tab] of [['12','C','提取证据'],['13','F','路径证据'],['14','M_v','归属检查']]) {
    await page.evaluate(id=>{location.hash=`#v4/${id}`;},id);
    await page.getByRole('button',{name:'查看解释体素',exact:true}).click();
    const object=page.getByLabel('归档对象编号',{exact:true});
    await object.waitFor();
    await page.locator('.v3-work-area canvas[data-role=webgl]').waitFor();
    const archive=await object.inputValue();
    const owner=page.waitForResponse(item=>item.ok()&&new URL(item.url()).pathname==='/api/v1/data/voxel');
    await dock.getByRole('tab',{name:tab,exact:true}).click();
    await dock.getByRole('button',{name:'查看归属体素',exact:true}).first().click();
    const voxel=await (await owner).json();
    assert.equal(String(voxel.owner),archive);
    assert.equal(voxel.kind,kind);
    await inspector.getByText('原生所有者',{exact:true}).waitFor();
    assert.ok((await inspector.innerText()).includes(voxel.source));
    await page.screenshot({path:path.join(output,`${id}_ownership.png`)});
    report.checks[id]={kind,model:voxel.model,node:voxel.owner,index:[voxel.il,voxel.xl,voxel.k],source:voxel.source};
  }
  const kind=page.getByLabel('归档单元类型',{exact:true});
  await kind.waitFor();
  assert.equal(await kind.inputValue(),'M_v');
  const {model,node}=report.checks['14'];
  const baseline=model.replace(/__block16$/,'__baseline');
  const original=await api(`/api/v1/data/ownership?project_id=yingmai&model=${model}&id=${node}&limit=1&other=${baseline}`);
  assert.equal(original.overlap.items.reduce((total,row)=>total+row.voxels,0),original.total);
  const rows=dock.getByRole('table',{name:'同域归属映射',exact:true});
  await rows.waitFor();
  const displayed=await rows.locator('tbody tr').evaluateAll(elements=>elements.map(element=>
    [...element.cells].map(cell=>cell.textContent.trim().replaceAll(',',''))));
  assert.deepEqual(displayed,original.overlap.items.map(({label,voxels})=>[label===0?'未归属':String(label),String(voxels)]));
  const resize=page.getByRole('button',{name:'调整结果面板高度',exact:true});
  for(let i=0;i<7;i++)await resize.press('ArrowUp');
  await rows.scrollIntoViewIfNeeded();
  await page.screenshot({path:path.join(output,'14_source_map.png')});
  await dock.getByRole('tab',{name:'PV 统计',exact:true}).click();
  await dock.getByText('物理孔隙体积未登记',{exact:true}).waitFor();
  await kind.selectOption('M_matrix');
  await page.getByText('当前研究区未登记基质单元',{exact:true}).waitFor();
  assert.equal(await page.locator('.v3-work-area canvas[data-role=webgl]').count(),0);
  await page.screenshot({path:path.join(output,'14_matrix_state.png')});
  await kind.selectOption('M_v');
  await page.locator('.v3-work-area canvas[data-role=webgl]').waitFor();
  assert.equal(await page.getByLabel('归档对象编号',{exact:true}).inputValue(),String(node));
  report.checks['14']={...report.checks['14'],nativeOwnership:original.total,mappedTo:baseline,
    mapping:original.overlap.items,physicalStatus:'index_only',matrixKind:'unregistered',restored:true};
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'archived-units.json'),JSON.stringify(report,null,2));
  await browser.close();
}
