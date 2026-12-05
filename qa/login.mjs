import assert from 'node:assert/strict';
import path from 'node:path';
import fs from 'node:fs/promises';
import { base, openBrowser } from './browser.mjs';

const { browser } = await openBrowser();
const out = process.env.NODSIM_LOGIN_SCREENSHOTS;
try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();
    await page.goto(`${base}/#model`);
    await page.waitForURL(/\/login\.html(?:\?|$)/, { timeout: 5000 });
    const username = page.getByLabel('用户名', { exact: true });
    await username.waitFor();
    assert.equal(await username.inputValue(), 'admin');
    const password = page.getByLabel('密码', { exact: true });
    await password.waitFor();
    assert.equal(await password.getAttribute('type'), 'password');
    assert.equal(await password.inputValue(), '');
    assert.equal(await password.getAttribute('required'), null);
    await username.fill('other');
    await page.getByRole('button', { name: /登\s*录/ }).click();
    await page.getByRole('alert').getByText('请输入用户名 admin').waitFor();
    await username.fill('admin');
    await page.locator('#login-error').getByText('请输入用户名 admin').waitFor({ state: 'hidden' });
    if (out) {
        await fs.mkdir(out, { recursive: true });
        await page.screenshot({path: path.join(out, '登录页.png')});
    }
    await password.press('Enter');
    await page.waitForURL(`${base}/#model`);
    await page.getByRole('heading', { name: '三维模型工作台', exact: true }).waitFor();
    await page.locator('canvas[data-role="webgl"]').waitFor();
    assert.equal(await page.locator('.sidebar').evaluate(el => getComputedStyle(el).backgroundColor), 'rgb(48, 65, 86)');
    assert.equal(await page.locator('.top').evaluate(el => getComputedStyle(el).backgroundColor), 'rgb(255, 255, 255)');
    assert.ok(await page.locator('.navitem[aria-current="page"]').evaluate(el => el.textContent.includes('三维模型工作台')));
    if (out) await page.screenshot({path: path.join(out, '经典风格工作台.png')});
    await page.reload();
    await page.getByRole('heading', { name: '三维模型工作台', exact: true }).waitFor();
    const second = await context.newPage();
    await second.goto(`${base}/#seismic`);
    await second.getByRole('heading', { name: '数据与地震属性', exact: true }).waitFor();
    await page.getByRole('button', { name: '退出登录', exact: true }).click();
    await page.waitForURL(`${base}/login.html`);
    await second.waitForURL(/\/login\.html(?:\?|$)/);
    await page.goto(`${base}/login.html?next=${encodeURIComponent('https://example.invalid/')}`);
    await page.getByLabel('用户名', {exact:true}).press('Enter');
    await page.waitForURL(`${base}/#overview`);
    console.log('Legacy login, validation, deep link, signed-in reload, cross-tab logout, theme and safe return passed.');
    await context.close();
} finally {
    await browser.close();
}
