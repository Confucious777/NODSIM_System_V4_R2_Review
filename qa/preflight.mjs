// This diagnostic runs without project data. It qualifies the capture setup only.
import path from 'node:path';
import fsp from 'node:fs/promises';
import { openBrowser, instrument, evidencePNG, memory, outRoot, saveJSON } from './browser.mjs';
const folder = path.join(outRoot, 'preflight');
await fsp.mkdir(folder, { recursive: true });
const { browser, cdp, env } = await openBrowser();
try {
    const { context, page, events } = await instrument(browser, [420, 260]);
    await page.goto('data:text/html,<canvas width="360" height="220"></canvas>');
    const info = await page.evaluate(() => {
        const c = document.querySelector('canvas'), gl = c.getContext('webgl2', { preserveDrawingBuffer: true });
        if (!gl)
            return { error: 'WebGL2 unavailable' };
        const shader = (type, source) => { const s = gl.createShader(type); gl.shaderSource(s, source); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS))
            throw Error(gl.getShaderInfoLog(s)); return s; };
        const p = gl.createProgram();
        gl.attachShader(p, shader(gl.VERTEX_SHADER, '#version 300 es\nvoid main(){vec2 pts[3]=vec2[](vec2(-.8,-.7),vec2(.8,-.7),vec2(0,.8));gl_Position=vec4(pts[gl_VertexID],0.,1.);}'));
        gl.attachShader(p, shader(gl.FRAGMENT_SHADER, '#version 300 es\nprecision mediump float;out vec4 col;void main(){col=vec4(.26,.65,.56,1.);}'));
        gl.linkProgram(p);
        gl.useProgram(p);
        gl.clearColor(1, 1, 1, 1);
        gl.clear(gl.COLOR_BUFFER_BIT);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        return window.__nodsimBrowserQA.canvas(c);
    });
    const picture = await evidencePNG(page.locator('canvas'), path.join(folder, 'calibration.png'));
    const passed = info.drawCalls === 1 && picture.shape.count > 1000;
    await saveJSON(path.join(folder, 'environment.json'), { purpose: 'Browser capture calibration only', passed, env, info, chromaticPixels: picture.shape.count, memory: await memory(cdp, true), events });
    console.log(passed ? 'Calibration passed' : 'Calibration failed', info.renderer, picture.shape.count);
    await context.close();
    if (!passed)
        process.exitCode = 1;
}
finally {
    await browser.close();
}
