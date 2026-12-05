import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { PNG, delay, openBrowser, root, saveJSON, settle, sha } from './browser.mjs';
import { allowURL } from './measures.mjs';

// Run from the project root with: node qa/v2-ui.mjs
const evidence = path.join(root, 'evidence', 'v2-ui');
const tempRoot = await fs.realpath(os.tmpdir());
const workspacePrefix = 'nodsim-v2-ui-';
const scratch = await fs.mkdtemp(path.join(tempRoot, workspacePrefix));
const projectId = 'yingmai';
const viewport = { width: 1600, height: 1000 };
const report = { startedAt: new Date().toISOString(), viewport, checks: {}, screenshots: [], pageErrors: [] };
const python = path.join(root, 'runtime', 'python.exe');
const processServer = spawn(python, ['-B', '-m', 'server.app', '--port', '0', '--workspace', scratch], {
    cwd: root,
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
});
let serverFailure;
let control;
let origin;
let browser;
let passed = false;
const exited = new Promise((resolve) => {
    processServer.once('error', (error) => { serverFailure = error; resolve(); });
    processServer.once('close', resolve);
});
processServer.stdout.resume();
processServer.stderr.resume();

async function waitForServer() {
    const deadline = Date.now() + 20000;
    while (Date.now() < deadline) {
        if (serverFailure) throw serverFailure;
        if (processServer.exitCode !== null) throw new Error(`Local server exited with code ${processServer.exitCode}.`);
        try {
            control = JSON.parse(await fs.readFile(path.join(scratch, 'instance.json'), 'utf8'));
        } catch (error) {
            if (error.code !== 'ENOENT' && !(error instanceof SyntaxError)) throw error;
            await delay(80);
            continue;
        }
        assert.equal(control.pid, processServer.pid, 'Only the spawned test instance may be used.');
        assert.ok(Number.isInteger(control.port) && control.port > 0);
        origin = `http://127.0.0.1:${control.port}`;
        const response = await fetch(`${origin}/api/v1/health`, { signal: AbortSignal.timeout(2000) }).catch(() => null);
        if (response?.ok) return response.json();
        await delay(80);
    }
    throw new Error('The isolated local server did not become ready.');
}

async function stopServer() {
    try {
        if (origin && control?.pid === processServer.pid && processServer.exitCode === null) {
            const response = await fetch(`${origin}/api/v1/system/stop`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ key: control.key }),
                signal: AbortSignal.timeout(2500),
            });
            assert.ok(response.ok, 'The isolated server rejected shutdown.');
            await Promise.race([exited, delay(2500)]);
            if (processServer.exitCode === 0) return true;
        }
    } catch (error) {
        console.warn(error.message);
    }
    if (processServer.exitCode === null && processServer.signalCode === null && processServer.pid) processServer.kill();
    await exited;
    return false;
}

function button(host, name) {
    return host.getByRole('button', { name, exact: true });
}

async function json(response) {
    assert.ok(response.ok(), `${new URL(response.url()).pathname} returned ${response.status()}.`);
    return response.json();
}

async function capture(page, file, locator = null) {
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'));
    const box = locator && await locator.boundingBox();
    const expandedViewport = box && Math.ceil(box.height) + 230 > viewport.height;
    if (expandedViewport) await page.setViewportSize({ ...viewport, height: Math.ceil(box.height) + 230 });
    let bytes;
    try {
        await settle(page);
        bytes = await (locator || page).screenshot({ animations: 'disabled', timeout: 15000 });
    } finally {
        if (expandedViewport) await page.setViewportSize(viewport);
    }
    const { width, height } = PNG.sync.read(bytes);
    assert.ok(width > 300 && height > 180, `${file} has an unexpectedly small capture.`);
    await fs.writeFile(path.join(scratch, file), bytes);
    report.screenshots.push({ file, width, height, sha256: sha(bytes) });
}

async function read(page, endpoint) {
    return json(await page.request.get(`${origin}/api/v1${endpoint}`));
}

async function waitForWorkflow(page, workflowId, predicate) {
    const deadline = Date.now() + 30000;
    let run;
    while (Date.now() < deadline) {
        run = await read(page, `/workflows/${workflowId}?project_id=${projectId}`);
        if (predicate(run)) return run;
        await delay(150);
    }
    assert.fail(`${workflowId} remained ${run?.state} with stages ${run?.stages.map((stage) => stage.state).join(', ')}.`);
}

async function workflowForm(page, id) {
    await button(page, '提交工作流').click();
    const form = page.getByRole('dialog', { name: '提交工作流', exact: true });
    await form.getByLabel('工作流 ID', { exact: true }).fill(id);
    await form.getByLabel('工作流数据类型', { exact: true }).selectOption('real_index');
    return form;
}

async function selectAsset(form, stageId, assetLabel) {
    await form.locator(`#v2-workflow-assets-${stageId}`).getByRole('checkbox', {
        name: assetLabel,
        exact: true,
    }).check();
}

async function submitWorkflow(form) {
    await button(form, '运行工作流').click();
    await form.waitFor({ state: 'hidden' });
}

async function checkRoutes(page) {
    await page.goto(`${origin}/#overview`);
    await page.waitForURL(/\/login\.html(?:\?|$)/);
    await page.getByLabel('用户名', { exact: true }).press('Enter');
    await page.waitForURL(`${origin}/#overview`);
    const routes = await page.locator('#nav a.navitem').evaluateAll((anchors) => anchors.map((anchor) => anchor.hash));
    assert.deepEqual(routes, [
        '#overview', '#seismic', '#units', '#contacts', '#model',
        '#reduction', '#simulation', '#history', '#dynamic', '#jobs',
    ]);
    for (const route of routes) {
        await page.locator(`#nav a[href="${route}"]`).click();
        await page.waitForURL(`${origin}/${route}`);
        await page.waitForFunction(() => document.querySelectorAll('#v2-preparation').length === 1 &&
            !document.querySelector('#content[aria-busy="true"]'));
    }
    report.checks.routes = { login: 'passed', routes };
}

async function checkConfiguration(page) {
    // These are invented index control points, registered in the same data domain as the QC workflow.
    const fixture = {
        name: 'qa-registration-fixture.csv',
        role: 'registration',
        unit: 'm',
        data_kind: 'real_index',
        content: 'il,xl,x,y\n0,0,0,0\n1,0,10,0\n0,1,0,10\n',
    };
    const asset = await json(await page.request.post(`${origin}/api/v1/projects/${projectId}/assets`, { data: fixture }));
    assert.equal(asset.sha256, sha(Buffer.from(fixture.content)));
    const assetLabel = `${fixture.name} · ${fixture.role}`;
    await page.goto(`${origin}/#overview`);
    await page.reload();
    const preparation = page.locator('#v2-preparation');
    await preparation.locator(':scope > summary').click();
    await button(preparation, '新建 V2 配置').click();
    const dialog = page.getByRole('dialog', { name: '新建 V2 配置', exact: true });
    const name = '验收用 V2 配准配置';
    const parameters = { coordinate_domain: 'native_index', vertical_unit: 'sample' };
    await dialog.getByLabel('V2 配置名称', { exact: true }).fill(name);
    await dialog.getByLabel('V2 配置类型', { exact: true }).selectOption('registration');
    await dialog.getByLabel('V2 配置参数 JSON', { exact: true }).fill(JSON.stringify(parameters));
    await dialog.getByText('配置输入资产', { exact: true }).click();
    await dialog.getByRole('checkbox', { name: assetLabel, exact: true }).check();
    await button(dialog, '保存 V2 配置').click();
    await dialog.waitFor({ state: 'hidden' });
    await button(preparation, name).click();
    await preparation.getByRole('cell', { name: asset.sha256, exact: true }).waitFor();

    const configs = await read(page, `/projects/${projectId}/v2-configs`);
    const saved = configs.items.find((entry) => entry.name === name);
    assert.ok(saved && /^[0-9a-f]{64}$/.test(saved.config_hash));
    assert.equal(saved.kind, 'registration');
    assert.deepEqual(saved.parameters, parameters);
    assert.equal(saved.inputs.length, 1);
    const input = saved.inputs[0];
    assert.deepEqual({ asset_id: input.asset_id, role: input.role, sha256: input.sha256 }, {
        asset_id: asset.id, role: fixture.role, sha256: asset.sha256,
    });
    assert.equal(saved.gate.status, 'blocked');
    assert.ok(saved.gate.blockers.some((blocker) => blocker.code === 'ALGORITHM_PENDING'));
    await capture(page, '01-v2-configuration.png', preparation);
    report.checks.configuration = { id: saved.id, configSha256: saved.config_hash, fixtureSha256: asset.sha256, gate: saved.gate.status };
    await button(preparation, '计算工作流').click();
    await page.locator('#v2-workflows').waitFor();
    return assetLabel;
}

async function checkBlockedWorkflow(page, assetLabel) {
    const id = 'qa-v2-workflow-gate';
    const form = await workflowForm(page, id);
    await selectAsset(form, 'inspect_data-1', assetLabel);
    await form.getByLabel('工作流阶段类型', { exact: true }).selectOption('build_network');
    await button(form, '添加阶段').click();
    await form.getByRole('checkbox', { name: '依赖 inspect_data-1', exact: true }).check();
    await form.getByLabel('引用 inspect_data-1 输出', { exact: true }).selectOption('qc_report');
    await submitWorkflow(form);

    const run = await waitForWorkflow(page, id, (record) => record.state === 'blocked');
    const [qc, science] = run.stages;
    assert.equal(qc.state, 'succeeded');
    assert.equal(qc.outputs.length, 1);
    assert.equal(science.state, 'blocked');
    assert.deepEqual(science.depends_on, [qc.stage_id]);
    assert.equal(science.error.code, 'ENGINE_RESERVED');
    assert.equal(science.outputs.length, 0);
    const root = page.locator('#v2-workflows');
    const blockedStage = root.getByRole('row').filter({
        has: page.getByRole('cell', { name: science.stage_id, exact: true }),
    });
    await blockedStage.getByRole('cell', { name: '已阻塞', exact: true }).waitFor();
    const blockerSummary = root.getByText(`阶段记录 · ${science.stage_id}`, { exact: true });
    await blockerSummary.click();
    await root.getByText(/该科学阶段的 V2 引擎适配已延期/).first().waitFor();
    await blockerSummary.locator('xpath=..').getByText('阶段输入、输出与尝试', { exact: true }).click();
    assert.equal(await button(root, '重试工作流').isEnabled(), false);
    await capture(page, '02-workflow-blocked.png', root);
    await blockerSummary.click();

    const output = qc.outputs[0];
    assert.equal(output.role, 'qc_report');
    await button(root, '查看成果 qc_report').click();
    await root.getByText('已核验成果内容', { exact: true }).waitFor();
    const [download] = await Promise.all([
        page.waitForEvent('download'),
        root.getByRole('link', { name: '下载成果 qc_report', exact: true }).click(),
    ]);
    const bytes = await fs.readFile(await download.path());
    assert.equal(sha(bytes), output.sha256);
    await root.getByText('工作流事件', { exact: true }).click();
    await root.getByText('workflow_created', { exact: true }).waitFor();
    await capture(page, '03-workflow-qc-ready.png', root);
    report.checks.workflowGate = {
        id, state: run.state, qcState: qc.state, blockedStage: science.stage_id,
        errorCode: science.error.code, artifactRole: output.role, downloadSha256: output.sha256,
    };
}

async function checkCancellation(page, assetLabel) {
    const id = 'qa-v2-workflow-retry';
    const form = await workflowForm(page, id);
    // A queue of real QC stages leaves an observable cancellation window with the standard scheduler.
    const stageCount = 16;
    for (let index = 1; index <= stageCount; index++) {
        if (index > 1) await button(form, '添加阶段').click();
        await selectAsset(form, `inspect_data-${index}`, assetLabel);
    }
    await submitWorkflow(form);
    const workflow = page.locator('#v2-workflows');
    await button(workflow, '取消工作流').click();
    const cancelled = await waitForWorkflow(page, id, (record) => record.state === 'cancelled');
    const cancelledStages = cancelled.stages.filter((stage) => stage.state === 'cancelled');
    assert.ok(cancelledStages.length > 0);
    await button(workflow, '重试工作流').click();
    const retried = await waitForWorkflow(page, id, (record) => record.state === 'succeeded');
    for (const stage of cancelledStages) {
        const returned = retried.stages.find((record) => record.stage_id === stage.stage_id);
        assert.deepEqual(returned.attempts.map((attempt) => attempt.state), ['cancelled', 'succeeded']);
        assert.equal(returned.attempts[1].parent_job_id, stage.job_id);
    }
    for (const stage of retried.stages) assert.equal(stage.outputs[0].role, 'qc_report');
    report.checks.workflowRetry = { id, stageCount, cancelledStages: cancelledStages.length, states: [cancelled.state, retried.state] };
}

async function checkModelEdit(page) {
    await page.locator('#nav a[href="#model"]').click();
    const model = page.getByLabel('当前模型版本', { exact: true });
    const baseId = await model.inputValue();
    const editSource = await read(page, `/models/${baseId}/edit-source?project_id=${projectId}`);
    assert.equal(editSource.editable, true);
    await page.locator('#v2-edit-model').click();
    const editor = page.getByRole('dialog', { name: '模型手工编辑', exact: true });
    await button(editor, '创建编辑草稿').click();
    const nodeId = 1;
    await editor.getByLabel('节点 ID', { exact: true }).fill(String(nodeId));
    await editor.getByLabel('编辑原因', { exact: true }).fill('浏览器验收，登记候选节点');
    await editor.getByLabel('编辑证据', { exact: true }).fill('验收仅使用已登记 ROI 节点 1');
    await button(editor, '添加操作').click();
    const [previewResponse] = await Promise.all([
        page.waitForResponse((response) => response.request().method() === 'POST' &&
            /\/edit-drafts\/[^/]+\/preview$/.test(new URL(response.url()).pathname)),
        button(editor, '预览编辑').click(),
    ]);
    const preview = await json(previewResponse);
    assert.equal(preview.base_hash, editSource.base_hash);
    assert.match(preview.expected_hash, /^[0-9a-f]{64}$/);
    assert.equal(preview.events.length, 1);
    assert.equal(preview.operations[0].status, 'candidate');
    const previewView = editor.locator('#v2-edit-preview');
    await previewView.getByRole('heading', { name: '编辑预览', exact: true }).waitFor();
    await previewView.getByText('原值、新值与证据', { exact: true }).click();
    const eventCode = previewView.locator('pre').filter({ hasText: '"set_node_status"' });
    await eventCode.evaluate((code) => {
        const lines = code.textContent.split('\n');
        const previewAfter = lines.findIndex((line) => line.includes('"after":'));
        if (previewAfter < 0) return;
        const lineHeight = parseFloat(getComputedStyle(code).lineHeight) || 16;
        code.scrollTop = Math.max(0, (previewAfter - 1) * lineHeight);
    });
    await capture(page, '04-manual-edit-preview.png', previewView);

    const [commitResponse] = await Promise.all([
        page.waitForResponse((response) => response.request().method() === 'POST' &&
            /\/edit-drafts\/[^/]+\/commit$/.test(new URL(response.url()).pathname)),
        button(editor, '提交模型版本').click(),
    ]);
    assert.equal(commitResponse.request().postDataJSON().expected_hash, preview.expected_hash);
    const committed = await json(commitResponse);
    const childId = committed.child_model_id;
    assert.equal(committed.status, 'committed');
    assert.equal(committed.model.parent_id, baseId);
    assert.equal(committed.model.edit_namespace, editSource.namespace);

    const [sceneResponse] = await Promise.all([
        page.waitForResponse((response) => {
            const url = new URL(response.url());
            return url.pathname === '/api/v1/data/scene' && url.searchParams.get('model_version_id') === childId;
        }),
        button(editor, '选择新版本').click(),
    ]);
    assert.ok(sceneResponse.ok());
    await editor.waitFor({ state: 'hidden' });
    assert.equal(await model.inputValue(), childId);
    const node = await read(page, `/data/node?project_id=${projectId}&model_version_id=${childId}&id=${nodeId}`);
    assert.equal(node.model, childId);
    assert.equal(node.status, 'candidate');
    const mappings = await read(page, `/models/${childId}/mappings?project_id=${projectId}&limit=1`);
    assert.equal(mappings.parent_model_id, baseId);
    assert.ok(mappings.total > 0);
    await page.locator('canvas[data-role="webgl"]').waitFor();
    await page.locator('.viewer-meta').getByText(childId, { exact: true }).waitFor();
    await page.getByLabel('对象 ID', { exact: true }).fill(String(nodeId));
    await button(page, '筛选').click();
    await page.getByText('编辑状态', { exact: true }).waitFor();
    await page.locator('#workspace').evaluate((area) => area.scrollTo(0, 0));
    await capture(page, '05-committed-3d-child.png');
    report.checks.modelEdit = {
        baseId, childId, namespace: editSource.namespace, nodeId, nodeStatus: node.status,
        previewHash: preview.expected_hash, mappings: mappings.total, webgl: true,
    };
}

try {
    const health = await waitForServer();
    assert.equal(health.version, '2.0.0');
    report.server = { origin, version: health.version, isolatedWorkspace: true };
    const opened = await openBrowser();
    browser = opened.browser;
    report.browser = browser.version();
    const context = await browser.newContext({ viewport, acceptDownloads: true, serviceWorkers: 'block' });
    await context.route('**/*', (route) => allowURL(route.request().url(), origin) ? route.continue() : route.abort());
    const page = await context.newPage();
    page.setDefaultTimeout(18000);
    page.on('pageerror', (error) => report.pageErrors.push(error.message));
    await checkRoutes(page);
    const assetLabel = await checkConfiguration(page);
    await checkBlockedWorkflow(page, assetLabel);
    await checkCancellation(page, assetLabel);
    await checkModelEdit(page);
    assert.deepEqual(report.pageErrors, []);
    assert.equal(report.screenshots.length, 5);
    await context.close();
    passed = true;
} finally {
    if (browser) await browser.close();
    report.serverStopped = await stopServer();
    report.finishedAt = new Date().toISOString();
    const resolved = await fs.realpath(scratch);
    assert.equal(path.dirname(resolved), tempRoot);
    assert.ok(path.basename(resolved).startsWith(workspacePrefix));
    try {
        if (passed) {
            assert.equal(report.serverStopped, true, 'The isolated server must exit normally.');
            await fs.mkdir(evidence, { recursive: true });
            for (const { file } of report.screenshots) await fs.copyFile(path.join(scratch, file), path.join(evidence, file));
            report.status = 'passed';
            await saveJSON(path.join(evidence, 'run.json'), report);
        }
    } finally {
        await fs.rm(resolved, { recursive: true, force: true, maxRetries: 3 });
    }
}
console.log(JSON.stringify(report, null, 2));
