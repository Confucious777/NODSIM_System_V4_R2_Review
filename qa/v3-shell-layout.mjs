import assert from 'node:assert/strict';
import path from 'node:path';
import { mkdir, writeFile } from 'node:fs/promises';
import { base, openBrowser } from './browser.mjs';
import { scenes } from '../web/v3-catalog.js';
import { tokens } from '../web/v3-tokens.js';

const output = process.argv[2] || 'evidence/v3-r1/shell-layout';
await mkdir(output,{recursive:true});
const { browser } = await openBrowser();
const page = await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
const report = {base,viewport:[1600,1000],checks:[],issues:[]};
page.on('pageerror',error=>report.issues.push(error.message));
const target=(name,expected)=>assert.ok(Math.abs(name-expected)<=1.5,`Measured ${name}, expected ${expected}`);
const {ui,layout_px:layout}=tokens;
function rgb(color) {
  return `rgb(${[1,3,5].map(i=>parseInt(color.slice(i,i+2),16)).join(', ')})`;
}
try {
  await page.goto(`${base}/?project_id=yingmai#v3/01`);
  const login=page.getByRole('button',{name:/登\s*录/});
  if(await login.isVisible())await login.click();
  for(const scene of scenes) {
    await page.evaluate(id=>{location.hash=`#v3/${id}`;},scene.id);
    await page.waitForFunction(title=>document.querySelector('#page-title')?.textContent===title &&
      document.querySelector('#content .v3-frame .v3-work-area') && document.querySelector('#content').getAttribute('aria-busy')!=='true',scene.title);
    const dimensions=await page.evaluate(()=>{
      const e=selector=>document.querySelector(selector);
      const rect=selector=>e(selector).getBoundingClientRect();
      return {nav:rect('.sidebar').width, top:rect('.top').height, tabs:rect('.v3-scene-tabs').height,
        right:rect('.v3-inspector').width,dock:rect('.v3-results').height,footer:rect('#footer').height,
        navColor:getComputedStyle(e('.sidebar')).backgroundColor,
        areaColor:getComputedStyle(e('.v3-work-area')).backgroundColor,
        context:e('#context').querySelectorAll('select').length,
        mainLinks:[...e('.v3-nav-main').querySelectorAll('a')].map(link=>link.textContent.trim()),
        gap:parseFloat(getComputedStyle(e('.v3-layout')).gap),
        borderRadius:parseFloat(getComputedStyle(e('.v3-work-area')).borderRadius),
        inspectorOverflow:getComputedStyle(e('.v3-inspector-scroll')).overflowY,
        dominantRawBlocks:[...e('.v3-work-area').querySelectorAll('pre')].filter(pre=>pre.checkVisibility() &&
          pre.getBoundingClientRect().height>rect('.v3-work-area').height*.55).length,
        pageButtons:[...document.querySelectorAll('#headtools button')].map(button=>button.textContent.trim()),
        width:document.documentElement.scrollWidth};
    });
    target(dimensions.nav,layout.navigation); target(dimensions.top,layout.header); target(dimensions.tabs,layout.tabs);
    target(dimensions.right,layout.rightPanel); target(dimensions.dock,layout.bottomDefault); target(dimensions.footer,layout.status);
    assert.equal(dimensions.navColor,rgb(ui.nav));
    assert.equal(dimensions.areaColor,rgb(ui.panel));
    assert.equal(dimensions.context,3);
    assert.ok(['scroll','auto'].includes(dimensions.inspectorOverflow));
    assert.equal(dimensions.dominantRawBlocks,0,`${scene.id} has a dominant raw data block`);
    assert.deepEqual(dimensions.mainLinks,['项目概览','多源数据管理','地震约束建模','多尺度等效建模','油藏数值模拟','自动历史拟合','动态评价与优化']);
    target(dimensions.gap,layout.gap); target(dimensions.borderRadius,layout.panelRadius);
    assert.deepEqual(dimensions.pageButtons,['刷新']);
    assert.ok(dimensions.width<=1600);
    if(scene.id==='01') {
      await page.getByRole('button',{name:'新建项目',exact:true}).waitFor();
      await page.getByRole('button',{name:'导入项目 ZIP',exact:true}).click();
      const importer=page.getByRole('dialog',{name:'导入项目 ZIP',exact:true});
      await importer.waitFor();
      await importer.getByRole('button',{name:'取消',exact:true}).click();
    }
    report.checks.push({scene:scene.id,...dimensions});
  }
  await page.locator('.v3-results summary').click();
  const collapsed=await page.locator('.v3-results').boundingBox();
  target(collapsed.height,layout.bottomCollapsed);
  await page.locator('.v3-results summary').click();
  target((await page.locator('.v3-results').boundingBox()).height,layout.bottomDefault);
  report.collapseVerified=true;
  const adjust=page.getByRole('button',{name:'调整右侧面板宽度',exact:true});
  await adjust.press('ArrowLeft');
  const widened=(await page.locator('.v3-inspector').boundingBox()).width;
  assert.ok(widened>layout.rightPanel);
  await adjust.press('ArrowRight');
  target((await page.locator('.v3-inspector').boundingBox()).width,layout.rightPanel);
  const wave = await adjust.boundingBox();
  await page.mouse.move(wave.x+wave.width/2,wave.y+wave.height/2);
  await page.mouse.down();
  await page.mouse.move(wave.x-28,wave.y+wave.height/2,{steps:6});
  await page.mouse.up();
  const draggedWidth=(await page.locator('.v3-inspector').boundingBox()).width;
  assert.ok(draggedWidth > layout.rightPanel + 18);
  report.inspectorResize={widened,draggedWidth};

  const results=page.locator('.v3-results');
  const height=async ()=>(await results.boundingBox()).height;
  const handle=page.getByRole('button',{name:'调整结果面板高度',exact:true});
  await handle.press('ArrowUp',{timeout:3500});
  assert.ok(await height() > layout.bottomDefault);
  await handle.press('Home');
  target(await height(),layout.bottomDefault);
  const grip=await handle.boundingBox();
  await page.mouse.move(grip.x+grip.width/2,grip.y+grip.height/2);
  await page.mouse.down();
  await page.mouse.move(grip.x+grip.width/2,grip.y+grip.height/2-85,{steps:8});
  await page.mouse.up();
  const expanded=await height();
  assert.ok(expanded >= layout.bottomDefault + 60);
  await results.locator('summary').click();
  target(await height(),layout.bottomCollapsed);
  assert.equal(await handle.isVisible(),false);
  await results.locator('summary').click();
  target(await height(),expanded);
  await page.reload();
  await handle.waitFor();
  target(await height(),expanded);
  target((await page.locator('.v3-inspector').boundingBox()).width,draggedWidth);
  report.resultResize={expanded,persisted:true,viewports:[]};
  for(const [width,heightPx] of [[1366,768],[1600,1000],[1920,1080]]) {
    await page.setViewportSize({width,height:heightPx});
    const dimensions=await page.evaluate(()=>{
      const inside=selector=>document.querySelector(selector).getBoundingClientRect();
      return {width:document.documentElement.scrollWidth,results:inside('.v3-results').height,
        center:inside('.v3-work-area').height,main:inside('.v3-main').height};
    });
    assert.ok(dimensions.width<=width);
    assert.ok(dimensions.results<=dimensions.main/2+1);
    assert.ok(dimensions.center>=dimensions.main/2-layout.gap-1);
    await handle.press('ArrowDown');
    assert.ok(await height() < dimensions.results);
    await handle.press('ArrowUp');
    report.resultResize.viewports.push({width,height:heightPx,...dimensions});
    await page.screenshot({path:path.join(output,`${width}x${heightPx}-resized.png`)});
  }
  await handle.press('Home');
  target(await height(),layout.bottomDefault);
  assert.deepEqual(report.issues,[]);
  report.passed=true;
} finally {
  await writeFile(path.join(output,'shell-layout.json'),JSON.stringify(report,null,2));
  await browser.close();
}
