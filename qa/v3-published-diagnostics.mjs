import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { api, base, openBrowser } from './browser.mjs';
import { readCSV } from '../web/ui-tabular.js';

const output = process.argv[2] || 'evidence/v3-r1/published-diagnostics';
await mkdir(output,{recursive:true});
const { browser } = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});
page.setDefaultTimeout(7500);
const report = {base, checks:{}, issues:[]};
page.on('pageerror',error=>report.issues.push(error.message));
try {
  await page.goto(`${base}/?project_id=yingmai#v4/37`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  for(const [scene,tab,column,key] of [
    ['37','通道列表','累计相流量绝对值 (sm³)','edge_throughput'],
    ['40','剩余油统计','油组分库存 (sm³)','rows']
  ]) {
    const result = page.waitForResponse(item=>item.ok() && new URL(item.url()).searchParams.get('scientific')===(scene==='37'?'engineering_history':'oil_inventory'));
    await page.evaluate(id=>{location.hash=`#v4/${id}`;},scene);
    const data=await (await result).json();
    const dock=page.locator('.v3-results');
    await page.locator('.v3-work-area canvas[data-role=webgl]').waitFor();
    await dock.getByRole('tab',{name:tab,exact:true}).click();
    await dock.getByRole('columnheader',{name:column,exact:true}).waitFor();
    const finalDay=data.final_day??data.day;
    assert.equal(finalDay,5645);
    assert.ok(data[key].length>0);
    assert.equal(await page.locator('.v3-actions button.primary').isDisabled(),true);
    await page.screenshot({path:path.join(output,`${scene}_published.png`)});
    if(scene==='37') await writeFile(path.join(output,`${key}.json`),JSON.stringify(data[key],null,2));
    report.checks[scene]={job:data.job_id,model:data.model_id,rows:data[key].length,finalDay};
    if(scene==='37') {
      const model=await api(`/api/v1/models/${data.model_id}/scientific?project_id=yingmai`);
      const legend=page.locator('.v3-work-area');
      const label=name=>page.getByLabel(name,{exact:true});
      await label('历史相态').selectOption('water');
      await label('通道连接类型').selectOption('exchange');
      await label('累计相流量下限').fill('0');
      await page.getByRole('button',{name:'应用通道筛选',exact:true}).click();
      await dock.getByRole('tab',{name:'通道列表',exact:true}).click();
      const expected=data.edge_throughput.map(record=>({id:`exchange:${record.a}:${record.b}`,record}))
        .filter(row=>model.objects[row.id]?.type==='exchange')
        .sort((a,b)=>b.record.exchange_total_abs_water_sm3-a.record.exchange_total_abs_water_sm3 || a.id.localeCompare(b.id));
      assert.ok(expected.length);
      await dock.getByRole('columnheader',{name:'传导系数 (m³/(d·MPa))',exact:true}).waitFor();
      assert.equal(await dock.locator('tbody tr').count(),expected.length);
      await dock.getByRole('button',{name:expected[0].id,exact:true}).click();
      const detail=page.locator('.v4-throughput-selection');
      await detail.getByText('介质交换系数 Tex (m³/(d·MPa))',{exact:true}).waitFor();
      assert.equal(await detail.getAttribute('data-selected-edge'),expected[0].id);
      assert.ok(await legend.getByText(/水相累计相流量绝对值/).count()>=1);
      const download=page.getByRole('button',{name:'导出通道统计 CSV',exact:true});
      const [saved]=await Promise.all([page.waitForEvent('download'),download.click()]);
      await saved.saveAs(path.join(output,'37_exchange_water.csv'));
      const csv=readCSV(await readFile(path.join(output,'37_exchange_water.csv'),'utf8'));
      assert.deepEqual(csv.rows.map(row=>row.edge_id),expected.map(row=>row.id));
      for(const [index,row] of csv.rows.entries()) {
        const {id,record}=expected[index];
        assert.equal(Number(row.throughput),record.exchange_total_abs_water_sm3);
        assert.equal(Number(row.conductance),model.objects[id].Tex);
        assert.deepEqual([row.connection_filter,row.minimum_throughput],['exchange','0']);
        assert.deepEqual([row.phase,row.unit,row.conductance_key,row.conductance_unit],['water','sm³','Tex','m³/(d·MPa)']);
        assert.deepEqual([row.job_id,row.model_id,row.network_sha256],[data.job_id,data.model_id,data.network_sha256]);
      }
      await page.screenshot({path:path.join(output,'37_exchange_water.png')});
      await label('累计相流量下限').fill(String(Number(csv.rows[0].throughput)+1));
      await page.getByRole('button',{name:'应用通道筛选',exact:true}).click();
      await dock.getByText('所选条件没有匹配的连接',{exact:true}).waitFor();
      assert.equal(await download.isDisabled(),true);
      report.checks[scene].filtered={phase:'water',kind:'exchange',rows:expected.length,staticParameter:'Tex',csvVerified:true,emptyVerified:true};
      await label('累计相流量下限').fill('0');
      await page.getByRole('button',{name:'应用通道筛选',exact:true}).click();
      await label('通道连接类型').selectOption('flow');
      const archived=await api(`/api/v1/models/${data.model_id}/paths?project_id=yingmai`);
      const edge=archived.paths.flatMap(path=>path.crossings).find(row=>row.edge_id?.startsWith('flow:')).edge_id;
      const pathIDs=archived.paths.filter(path=>path.crossings.some(row=>row.edge_id===edge)).map(path=>path.id);
      await dock.getByRole('tab',{name:'通道列表',exact:true}).click();
      await dock.getByRole('button',{name:edge,exact:true}).click();
      await detail.getByText('主流动传导系数 Tflow (m³/(d·MPa))',{exact:true}).waitFor();
      await detail.getByRole('button',{name:'查看关联的登记路径',exact:true}).click();
      await page.waitForURL(/#v4\/54$/);
      await page.locator('.v4-path-selection').getByText(edge,{exact:true}).waitFor();
      const received=await page.locator('.v4-path-selection').innerText();
      for(const pathID of pathIDs)assert.ok(received.includes(pathID));
      report.checks[scene].pathTrace={edge,paths:pathIDs};
    }
  }
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'published-diagnostics.json'),JSON.stringify(report,null,2));
  await browser.close();
}
