import assert from 'node:assert/strict';
import path from 'node:path';
import fs from 'node:fs/promises';
import { base, openBrowser } from './browser.mjs';
import { go } from './session.mjs';

const output = process.env.NODSIM_ALIGNMENT_SCREENSHOTS;
const routes = ['units', 'seismic', 'contacts', 'model', 'dynamic'];
const supportingRows = {
    overview: ['最近任务'],
    reduction: ['求解核验'],
    simulation: ['产量对比', '井控事件与守恒'],
    history: ['评价记录'],
    jobs: ['运行日志', '任务成果与清单'],
};
async function verifyAlignedRows(page, route) {
    const rows = page.locator('#content .aligned-layout');
    await rows.first().waitFor({ timeout: 5000 });
    for (const row of await rows.all()) {
        const heights = await row.evaluate(element => [...element.children].filter(child => child.offsetHeight).map(child => child.getBoundingClientRect().height));
        assert.ok(Math.max(...heights) - Math.min(...heights) < 1, `${route} has unequal panels: ${heights}`);
    }
    for (const title of supportingRows[route]) {
        const heading = page.getByRole('heading', { name: title, exact: true });
        const [titleTop, alignedBottom] = await Promise.all([
            heading.evaluate(element => element.getBoundingClientRect().top),
            rows.first().evaluate(element => element.getBoundingClientRect().bottom),
        ]);
        assert.ok(titleTop >= alignedBottom, `${route} placed ${title} inside the first row`);
    }
    const width = await page.locator('#workspace').evaluate(element => [element.scrollWidth, element.clientWidth]);
    assert.equal(...width, `${route} workspace overflowed horizontally`);
}
const { browser } = await openBrowser();
try {
    for (const [width, height] of [[1366, 768], [1920, 1080]]) {
        const page = await browser.newPage({ viewport: { width, height } });
        for (const [index, route] of routes.entries()) {
            await go(page, route, index === 0);
            const toolbar = page.locator('.workbench');
            await toolbar.waitFor({ timeout: 5000 });
            await toolbar.locator('canvas[data-role="webgl"]').waitFor();
            const geometry = await toolbar.evaluate((root) => {
                const rect = (element) => element.getBoundingClientRect().toJSON();
                const work = root.ownerDocument.getElementById('workspace');
                return {
                    main: rect(root),
                    columns: [...root.children].map(rect),
                    support: rect(root.nextElementSibling),
                    canvas: rect(root.querySelector('canvas[data-role="webgl"]')),
                    scrollWidth: work.scrollWidth,
                    clientWidth: work.clientWidth,
                };
            });
            const { columns, main, support, canvas } = geometry;
            assert.equal(columns.length, 3);
            for (const column of columns) {
                assert.ok(Math.abs(column.top - main.top) < 1, `${route} heading misaligned`);
                assert.ok(Math.abs(column.bottom - main.bottom) < 1, `${route} bottom misaligned`);
            }
            assert.ok(support.top >= main.bottom && Math.abs(support.width - main.width) < 1);
            assert.ok(canvas.height >= 240 && canvas.width > 330);
            assert.equal(geometry.scrollWidth, geometry.clientWidth);
            if (output && route === 'units') {
                await fs.mkdir(output, { recursive: true });
                await page.screenshot({path: path.join(output, `基本单元提取-${width}.png`)});
                const evidence = page.getByRole('heading', { name: '同址证据链', exact: true });
                await evidence.evaluate(el => el.scrollIntoView({ block: 'center', behavior: 'instant' }));
                await page.waitForFunction(() => document.getElementById('workspace').scrollTop > 0);
                await page.screenshot({path: path.join(output, `同址证据-${width}.png`)});
            }
            console.log(`${width} ${route} — matched columns, full-width support, visible canvas`);
        }
        for (const route of Object.keys(supportingRows)) {
            await go(page, route);
            await verifyAlignedRows(page, route);
            if (output && (route === 'history' || route === 'jobs')) {
                await page.screenshot({path: path.join(output, `${route === 'history' ? '历史拟合' : '计算任务'}-${width}.png`)});
            }
            console.log(`${width} ${route} — matched panel heights, independent support rows`);
        }
        await page.close();
    }
} finally {
    await browser.close();
}
