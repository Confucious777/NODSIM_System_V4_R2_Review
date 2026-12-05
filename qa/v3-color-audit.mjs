import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { base, openBrowser } from './browser.mjs';
import { byId } from '../web/v3-catalog.js';
import { tokens } from '../web/v3-tokens.js';

const output = process.argv[2] || 'evidence/v3-r1/color-audit';
const design = process.argv[3] || 'F:/英买/NODSIM_UI_V3.0_R1_设计基线/NODSIM_UI_V3_1_NPG/docs/05_视觉设计令牌.json';
const qa=process.env.NODSIM_V4_COLOR_HISTORY_BASE ?? 'http://127.0.0.1:8864';
const fixture=JSON.parse(await readFile(process.env.NODSIM_QA_FIXTURE ?? 'evidence/v3-r1/s03-browser/browser-run.json','utf8'));
await mkdir(output,{recursive:true});
const { browser } = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
const report = {base,checks:{},issues:[]};
page.on('pageerror',error=>report.issues.push(error.message));
const approved=new Set([...tokens.categoricalSharedLineBar,tokens.history.observed]);
const charts=()=>page.locator('.v3-work-area .chartcard');
async function open(id) {
  await page.evaluate(id=>{location.hash=`#v3/${id}`;},id);
  await page.waitForFunction(title=>document.querySelector('#page-title')?.textContent===title &&
    document.querySelector('#content .v3-frame .v3-work-area') && document.querySelector('#content').getAttribute('aria-busy')!=='true',byId[id].title);
}
async function login() {
  const button=page.getByRole('button',{name:/登\s*录/});
  if(await button.isVisible())await button.click();
}
async function colors() {
  return charts().evaluateAll(cards=>cards.map(card=>({
    title:card.querySelector('h3')?.textContent,
    legend:[...card.querySelectorAll('.legend i')].map(mark=>mark.style.getPropertyValue('--series-color')),
    svg:[...card.querySelectorAll('svg [stroke], svg [fill]')].flatMap(element=>[element.getAttribute('stroke'),element.getAttribute('fill')])
  })));
}
async function audit(id,count) {
  await open(id);
  const entries=await colors();
  assert.ok(entries.length>=count);
  for(const entry of entries)for(const color of entry.legend) {
    assert.ok(approved.has(color),`${id}: ${entry.title}: ${color}`);
    assert.ok(entry.svg.includes(color),`${id}: legend differs from the plotted color`);
  }
  report.checks[id]=entries.map(({title,legend})=>({title,legend}));
  await page.screenshot({path:path.join(output,`${id}_palette.png`)});
  return entries;
}
try {
  const source=JSON.parse((await readFile(design,'utf8')).replace(/^\uFEFF/,''));
  assert.deepEqual(tokens,source);
  report.matchesDesignTokens=true;
  await page.goto(`${base}/?project_id=yingmai#v3/01`);
  await login();
  await audit('06',2);
  await audit('07',3);
  await audit('23',0);
  await audit('29',4);
  const planned=await audit('38',0);
  assert.equal(planned.length,0);
  assert.equal(await page.locator('.v3-work-area[data-v3-state="planned"]').count(),1);
  const initial=await audit('43',2);
  assert.deepEqual(initial[0].legend,tokens.categoricalSharedLineBar.slice(0,3));
  assert.deepEqual(initial[0].legend,initial[1].legend);
  async function filterB() {
    const B=page.getByLabel('对比方案 产液目标 100%',{exact:true});
    await B.waitFor();
    if(await B.isChecked())await B.uncheck();
    await page.waitForFunction(()=>document.querySelectorAll('.v3-work-area .chartcard .legend i').length===4);
    const [line,bars]=await colors();
    assert.deepEqual(line.legend,[tokens.categoricalSharedLineBar[0],tokens.categoricalSharedLineBar[2]]);
    assert.deepEqual(line.legend,bars.legend);
  }
  await filterB();
  await open('02');
  await page.locator('canvas[data-role=webgl]').waitFor();
  await open('43');await filterB();
  await page.reload();await filterB();
  report.reopenPreservesSchemeColors=true;
  await page.goto(`${qa}/?project_id=yingmai#v3/33`);
  await login();
  await page.getByLabel('当前模型版本',{exact:true}).selectOption(fixture.models.edited);
  const fits=await audit('33',1);
  assert.ok(fits[0].legend.includes(tokens.history.observed));
  assert.ok(fits[0].legend.includes(tokens.history.prior));
  assert.ok(fits[0].legend.includes(tokens.history.posterior));
  await audit('35',1);
  assert.deepEqual(await page.locator('.v3-work-area svg [data-role="confidence-interval"]').evaluateAll(elements=>
    Object.fromEntries(elements.map(element=>[element.getAttribute('data-band'),element.getAttribute('fill')]))),
    {prior:tokens.history.prior,posterior:tokens.history.posterior});
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'color-audit.json'),JSON.stringify(report,null,2));
  await browser.close();
}
