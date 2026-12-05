import assert from 'node:assert/strict';
import path from 'node:path';
import {mkdir, writeFile} from 'node:fs/promises';
import {base, openBrowser} from './browser.mjs';
import {byId} from '../web/v3-catalog.js';

const output = process.argv[2] || 'evidence/v3-r1/result-tabs';
await mkdir(output, {recursive:true});
const {browser} = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
const report = {base, checks:[], issues:[]};
page.on('pageerror', error => report.issues.push(error.message));
const dock = page.locator('.v3-results');
async function open(id) {
  await page.evaluate(id=>{location.hash=`#v3/${id}`;},id);
  await page.waitForFunction(title=>document.querySelector('#page-title')?.textContent===title &&
    document.querySelector('#content .v3-frame') && document.querySelector('#content').getAttribute('aria-busy')!=='true',byId[id].title);
}
async function check(id, label, expected) {
  await open(id);
  await dock.getByRole('tab',{name:label,exact:true}).click();
  const content = dock.locator('.v3-results-content');
  await content.getByText(expected).first().waitFor();
  report.checks.push({id,label,matched:String(expected)});
  await page.screenshot({path:path.join(output,`${id}_${byId[id].results.indexOf(label)+1}.png`)});
}
try {
  await page.goto(`${base}/?project_id=yingmai#v3/05`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  await check('05','完井记录',/^completion_id$/);
  await check('05','配准检查',/^vertical_status$/);
  await check('06','单位检查',/^黏度$/);
  await check('07','缺失记录',/^原始字段$/);
  await check('12','体积统计',/^登记 PV \(m³\)$/);
  await check('15','连接列表',/^Tflow$/);
  await check('16','交换边列表',/^Tex$/);
  await check('21','模型统计',/^注册模型$/);
  await check('23','误差统计',/^相对误差 \(%\)$/);
  await check('25','版本记录',/^配置摘要$/);
  await check('27','饱和度检查',/^闭合差$/);
  await check('30','生产曲线',/逐井相量/);
  await check('30','守恒检查',/^组分相对误差$/);
  await check('47','数据来源',/^属性剖面$/);
  await check('36','井对响应',/待接入|未发布/);
  await open('05');
  const stale = url=>url.pathname.endsWith('/field-files/completion_trace');
  await page.route(stale, route=>route.fulfill({status:409,contentType:'application/json',body:JSON.stringify({error:'FIELD_REVIEW',message:'资料摘要校验失败'})}),{times:1});
  await dock.getByRole('tab',{name:'完井记录',exact:true}).click();
  await dock.getByText('完井记录登记版本待核验',{exact:true}).waitFor();
  await page.screenshot({path:path.join(output,'05_conflict.png')});
  await dock.getByRole('button',{name:'重试读取',exact:true}).click();
  await dock.getByText('completion_id',{exact:true}).waitFor();
  report.checks.push({id:'05',label:'完井记录冲突与重试',injectedStatus:409,reloadedOriginal:true});
  const completion=dock.getByRole('tab',{name:'完井记录',exact:true});
  await completion.press('ArrowRight');
  await dock.getByRole('tabpanel',{name:'配准检查'}).getByText('vertical_status',{exact:true}).waitFor();
  assert.equal(await dock.getByRole('tab',{name:'配准检查',exact:true}).evaluate(node=>node===document.activeElement),true);
  report.checks.push({id:'05',label:'键盘切换与焦点归属'});
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'result-tabs.json'), JSON.stringify(report,null,2));
  await browser.close();
}
