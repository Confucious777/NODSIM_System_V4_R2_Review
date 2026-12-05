import { test } from 'node:test';
import assert from 'node:assert/strict';
import { allowURL, localBase, compareRasters, shapePixels, verdict } from './measures.mjs';
const base = 'http://127.0.0.1:8731';
test('compatible deployments use only loopback origins', () => {
    assert.equal(localBase(base + '/'), base);
    assert.equal(localBase('http://127.0.0.1:8740'), 'http://127.0.0.1:8740');
    assert.throws(() => localBase('https://outside.invalid'));
    assert.throws(() => localBase(base + '/other'));
});
test('project traffic stays at the exact local origin', () => {
    for (const url of [base + '/#model', 'blob:' + base + '/123', 'data:image/png;base64,aa', 'ws://127.0.0.1:8731/events'])
        assert.ok(allowURL(url, base), url);
    for (const url of ['https://foreign.invalid', 'http://127.0.0.1:1/', 'http://127.0.0.1.evil.invalid/', 'http://127.0.0.1:8731@other.invalid/', 'blob:https://foreign.invalid/a', 'file:///c:/'])
        assert.equal(allowURL(url, base), false, url);
});
function raster(point) {
    const width = 120, height = 100;
    const data = Buffer.alloc(width * height * 4, 255);
    if (point)
        for (let y = 24; y < 72; y++)
            for (let x = 20; x < 82; x++)
                data.set([213, 133, 81, 255], (y * width + x) * 4);
    return { width, height, data };
}
test('white canvas and unchanged images cannot prove geometry or an interaction', () => {
    assert.equal(shapePixels(raster(false)).count, 0);
    assert.equal(compareRasters(raster(true), raster(true)).changed, 0);
    assert.equal(compareRasters(raster(false), raster(true)).changed, 48 * 62);
    assert.throws(() => compareRasters(raster(true), { width: 5, height: 7, data: Buffer.alloc(140) }));
    assert.ok(shapePixels(raster(true)).occupiedCells > 3);
});
test('warnings do not silently erase failures or incomplete work', () => {
    assert.equal(verdict([{ status: 'PASS' }, { status: 'BLOCKED' }]), 'BLOCKED');
    assert.equal(verdict([{ status: 'BLOCKED' }, { status: 'FAIL' }]), 'FAIL');
    assert.equal(verdict([]), 'BLOCKED');
    assert.equal(verdict([{ status: 'PASS' }]), 'PASS');
});
