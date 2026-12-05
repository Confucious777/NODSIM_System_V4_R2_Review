import assert from 'node:assert/strict';
import {base,openBrowser} from './browser.mjs';
const {browser}=await openBrowser();
const page=await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
try {
  await page.goto(`${base}/?project_id=yingmai#v3/09`);
  if(await page.getByRole('button',{name:/登\s*录/}).isVisible()) await page.getByRole('button',{name:/登\s*录/}).click();
  const canvas=page.locator('.v3-work-area canvas[data-role=webgl]');
  await canvas.waitFor();
  const rect=await canvas.boundingBox();
  await page.getByRole('button',{name:'框选',exact:true}).click();
  await page.mouse.move(rect.x+rect.width*.19,rect.y+rect.height*.20);
  await page.mouse.down();
  await page.mouse.move(rect.x+rect.width*.82,rect.y+rect.height*.78,{steps:10});
  await page.mouse.up();
  const status=page.locator('[data-role=roi-selection]');
  await status.getByText(/显示样点/).waitFor();
  const expected=await Promise.all(['IL 下界','IL 上界','XL 下界','XL 上界','k 下界','k 上界'].map(name=>page.getByLabel('研究区 '+name,{exact:true}).inputValue()));
  assert.ok(expected.every(s=>s!==''&&Number.isInteger(Number(s))));
  assert.ok([0,2,4].every(i=>+expected[i]<=+expected[i+1]));
  const screenshots=process.argv[2];
  if(screenshots) await page.screenshot({path:screenshots});
  await page.getByRole('button',{name:'登记研究区',exact:true}).click();
  const scope=page.getByRole('dialog',{name:'登记研究域'});
  assert.deepEqual(await Promise.all(['IL 下界','IL 上界','XL 下界','XL 上界','k 下界','k 上界'].map(name=>scope.getByLabel(name,{exact:true}).inputValue())),expected);
  console.log(JSON.stringify({passed:true,from:'真实地震切片框选',bounds:expected.map(Number)}));
} finally {await browser.close();}
