// WebGL 2 draw pass and depth-tested unsigned-integer ID pass share the same vertex shader.
import { AXES, blankBounds, centre, dot, hasBounds } from './viewer-geometry.js';
const VERTEX = `#version 300 es
precision highp float;
precision highp int;
layout(location=0) in vec3 aPosition;
layout(location=1) in vec3 aColor;
layout(location=2) in float aSelected;
layout(location=3) in vec3 aEnd;
layout(location=4) in vec3 aEndColor;
uniform vec3 uRight, uUp, uEye, uTarget, uLo, uHi;
uniform vec2 uViewport;
uniform float uSize, uWidth;
uniform int uArity;
uniform uint uFirst, uStride;
out vec3 vLocal, vColor;
flat out uint vToken;
flat out float vSelected;
vec3 projectLocal(vec3 p) {
  vec3 d = p-uTarget;
  return vec3(dot(d,uRight), dot(d,uUp), -dot(p,uEye));
}
void main() {
  vLocal=aPosition; vColor=aColor; vSelected=aSelected;
  vec3 clip=projectLocal(aPosition);
  uint index=uint(gl_VertexID/uArity);
  if (uArity==2) {
    // One screen-width quad per independent edge, including on lineWidth=1 devices.
    vec3 last=projectLocal(aEnd);
    vec2 d=(last.xy-clip.xy)*uViewport;
    float lengthPx=length(d);
    vec2 normal=lengthPx>0.0 ? vec2(-d.y,d.x)/lengthPx : vec2(0.,1.);
    if (gl_VertexID>=2) {clip=last; vLocal=aEnd; vColor=aEndColor;}
    float side=(gl_VertexID%2==0 ? -1.0 : 1.0);
    if (lengthPx<1.e-4) {
      // A vertical edge in plan view covers a cap. Resolve its nearest kept endpoint.
      vec3 delta=aEnd-aPosition;
      float first=0., lastT=1.;
      for(int axis=0;axis<3;axis++) {
        if(delta[axis]!=0.) {
          float lo=(uLo[axis]-aPosition[axis])/delta[axis];
          float hi=(uHi[axis]-aPosition[axis])/delta[axis];
          first=max(first,min(lo,hi)); lastT=min(lastT,max(lo,hi));
        }
      }
      float t=dot(delta,uEye)>0. ? lastT : first;
      vLocal=mix(aPosition,aEnd,clamp(t,0.,1.));vColor=mix(aColor,aEndColor,clamp(t,0.,1.));
      clip=projectLocal(vLocal);
      if(first>lastT) clip.z=2.;
      clip.xy+=vec2(gl_VertexID>=2 ? 1. : -1.,side)*uWidth/uViewport;
    } else clip.xy+=normal*side*uWidth/uViewport;
    index=uint(gl_InstanceID);
  }
  vToken=uFirst+index*uStride;
  gl_PointSize=uSize;
  gl_Position=vec4(clip,1.0);
}`;
const FRAG_HEAD = `#version 300 es
precision highp float;
precision highp int;
in vec3 vLocal, vColor;
flat in uint vToken;
flat in float vSelected;
uniform vec3 uLo,uHi;
uniform vec4 uPlane;
uniform int uArity;
void clipFragment() {
  if(any(lessThan(vLocal,uLo)) || any(greaterThan(vLocal,uHi)) || dot(vLocal,uPlane.xyz) > uPlane.w) discard;
  if(uArity==1 && dot(gl_PointCoord-.5,gl_PointCoord-.5)>.25) discard;
}`;
const COLOR = FRAG_HEAD + `
uniform float uOpacity;
uniform bool uShade;
out vec4 frag;
void main(){
  clipFragment();
  vec3 color=vColor;
  if(uShade) {
    vec3 n=cross(dFdx(vLocal),dFdy(vLocal));
    float light=abs(dot(n,vec3(.39,.46,.797)))/max(length(n),1e-20);
    color*=.81+.19*light;
  }
  if(vSelected>.5) color=vec3(.902,.294,.208);
  frag=vec4(color,uOpacity);
}`;
const PICK = FRAG_HEAD + `
layout(location=0) out highp uvec4 frag;
void main(){clipFragment(); frag=(uvec4(vToken)>>uvec4(0,8,16,24)) & uvec4(255);}`;
const CHUNK = 8192;
const ZERO_ID = new Uint32Array(4);
const ONE_DEPTH = new Float32Array([1]);

function program(gl, fragment) {
    const shaders = [];
    const p = gl.createProgram();
    try {
        for (const [type, src] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, fragment]]) {
            const s = gl.createShader(type);
            shaders.push(s);
            gl.shaderSource(s, src);
            gl.compileShader(s);
            if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
                throw Error(gl.getShaderInfoLog(s));
            }
            gl.attachShader(p, s);
        }
        gl.linkProgram(p);
        if (!gl.getProgramParameter(p, gl.LINK_STATUS)) {
            throw Error(gl.getProgramInfoLog(p));
        }
        const uniforms = {};
        for (const name of ['Right', 'Up', 'Eye', 'Target', 'Viewport', 'Size', 'Width', 'Arity', 'First', 'Stride', 'Lo', 'Hi', 'Plane', 'Opacity', 'Shade']) {
            uniforms[name] = gl.getUniformLocation(p, 'u' + name);
        }
        return { p, ...uniforms };
    }
    catch (e) {
        gl.deleteProgram(p);
        throw e;
    }
    finally {
        shaders.forEach(s => gl.deleteShader(s));
    }
}

function rgb(hex) {
    const h = hex.length === 4 ? [...hex.slice(1)].map(c => c + c).join('') : hex.slice(1);
    return [0, 2, 4].map(i => parseInt(h.slice(i, i + 2), 16) / 255);
}

function upload(gl, data) {
    const b = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, b);
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    return b;
}

function attribute(gl, location, size, type, normalized, step, offset, divisor) {
    gl.enableVertexAttribArray(location);
    gl.vertexAttribPointer(location, size, type, normalized, step, offset);
    if (divisor) {
        gl.vertexAttribDivisor(location, divisor);
    }
}

function removeChunk(gl, c) {
    gl.deleteVertexArray(c.vao);
    gl.deleteBuffer(c.position);
    gl.deleteBuffer(c.color);
    gl.deleteBuffer(c.marks);
}

function buildChunk(gl, layer, origin, stride, start, count) {
    const arity = layer.arity, size = count * arity * 3, pos = new Float32Array(size);
    const color = layer.colors ? new Uint8Array(size) : null, bounds = blankBounds();
    for (let i = 0; i < count; i++) {
        const src = (start + i * stride) * arity * 3;
        for (let j = 0; j < arity * 3; j++) {
            const axis = j % 3, dest = i * arity * 3 + j, value = layer.xyz[src + j];
            pos[dest] = value - origin[axis];
            if (value < bounds[axis]) {
                bounds[axis] = value;
            }
            if (value > bounds[axis + 3]) {
                bounds[axis + 3] = value;
            }
            if (color) {
                color[dest] = Math.round(255 * layer.colors[src + j]);
            }
        }
    }
    const vao = gl.createVertexArray();
    gl.bindVertexArray(vao);
    const position = upload(gl, pos), line = arity === 2;
    attribute(gl, 0, 3, gl.FLOAT, false, line ? 24 : 0, 0, line ? 1 : 0);
    if (line) {
        attribute(gl, 3, 3, gl.FLOAT, false, 24, 12, 1);
    }
    let colorBuffer = null;
    if (color) {
        colorBuffer = upload(gl, color);
        attribute(gl, 1, 3, gl.UNSIGNED_BYTE, true, line ? 6 : 0, 0, line ? 1 : 0);
        if (line) {
            attribute(gl, 4, 3, gl.UNSIGNED_BYTE, true, 6, 3, 1);
        }
    }
    gl.bindVertexArray(null);
    return { vao, position, color: colorBuffer, marks: null, start, count, bounds };
}

function updateMarks(gl, chunk, layer, stride, ids) {
    gl.bindVertexArray(chunk.vao);
    if (!ids?.size) {
        gl.disableVertexAttribArray(2);
        gl.deleteBuffer(chunk.marks);
        chunk.marks = null;
        return;
    }
    const repeats = layer.arity === 2 ? 1 : layer.arity;
    const marks = new Uint8Array(chunk.count * repeats);
    let any = false;
    for (let i = 0; i < chunk.count; i++) {
        if (ids.has(layer.ids[chunk.start + i * stride])) {
            marks.fill(1, i * repeats, (i + 1) * repeats);
            any = true;
        }
    }
    if (!any) {
        gl.disableVertexAttribArray(2);
        gl.deleteBuffer(chunk.marks);
        chunk.marks = null;
        return;
    }
    if (!chunk.marks) {
        chunk.marks = gl.createBuffer();
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, chunk.marks);
    gl.bufferData(gl.ARRAY_BUFFER, marks, gl.DYNAMIC_DRAW);
    attribute(gl, 2, 1, gl.UNSIGNED_BYTE, false, 0, 0, layer.arity === 2 ? 1 : 0);
}

function outside(bounds, clip) {
    return AXES.some((a, i) => (clip[a][0] !== null && bounds[i + 3] < clip[a][0]) ||
        (clip[a][1] !== null && bounds[i] > clip[a][1]));
}

export class GpuRenderer {
    constructor(gl) {
        this.gl = gl;
        this.cache = new Map();
        this.cages = new Map();
        this.target = null;
        this.color = program(gl, COLOR);
        try {
            this.pick = program(gl, PICK);
        }
        catch (e) {
            gl.deleteProgram(this.color.p);
            throw e;
        }
        this.maxSize = Math.min(gl.getParameter(gl.MAX_TEXTURE_SIZE), gl.getParameter(gl.MAX_RENDERBUFFER_SIZE), ...gl.getParameter(gl.MAX_VIEWPORT_DIMS));
        this.maxPointSize = gl.getParameter(gl.ALIASED_POINT_SIZE_RANGE)[1];
        gl.disable(gl.CULL_FACE);
        gl.disable(gl.DITHER);
        gl.enable(gl.DEPTH_TEST);
        gl.depthFunc(gl.LEQUAL);
    }

    recolor(view, previous, next) {
        const cache = this.cache.get(view);
        if (!cache) return;
        const gl = this.gl;
        const transferred = new Map();
        for (const [index, layer] of previous.layers.entries()) {
            const batch = cache.get(layer);
            if (!batch) continue;
            const updated = next.layers[index];
            batch.rgb = rgb(updated.color);
            if (updated.colors && updated.colors !== layer.colors) {
                const components = updated.arity * 3;
                for (const chunk of batch.chunks) {
                    const colors = new Uint8Array(chunk.count * components);
                    for (let i = 0; i < chunk.count; i++) {
                        const source = (chunk.start + i * batch.stride) * components;
                        for (let j = 0; j < components; j++) {
                            colors[i * components + j] = Math.round(255 * updated.colors[source + j]);
                        }
                    }
                    gl.bindBuffer(gl.ARRAY_BUFFER, chunk.color);
                    gl.bufferSubData(gl.ARRAY_BUFFER, 0, colors);
                }
            }
            transferred.set(updated, batch);
        }
        gl.bindBuffer(gl.ARRAY_BUFFER, null);
        this.cache.set(view, transferred);
    }

    forget(view) {
        const cache = this.cache.get(view);
        if (cache) {
            for (const batch of cache.values()) {
                batch.chunks.forEach(c => removeChunk(this.gl, c));
            }
        }
        this.cache.delete(view);
        const cage = this.cages.get(view);
        if (cage) {
            removeChunk(this.gl, cage);
        }
        this.cages.delete(view);
    }

    disposeTarget() {
        const { gl, target: t } = this;
        if (t) {
            gl.deleteFramebuffer(t.fbo);
            gl.deleteTexture(t.tex);
            gl.deleteRenderbuffer(t.depth);
            this.target = null;
        }
    }

    dispose() {
        for (const view of ['primary', 'compare']) {
            this.forget(view);
        }
        this.disposeTarget();
        this.gl.deleteProgram(this.color.p);
        this.gl.deleteProgram(this.pick.p);
    }

    pickTarget(w, h) {
        const gl = this.gl;
        if (this.target?.w === w && this.target.h === h) {
            gl.bindFramebuffer(gl.FRAMEBUFFER, this.target.fbo);
            return;
        }
        this.disposeTarget();
        const t = { w, h, fbo: gl.createFramebuffer(), depth: gl.createRenderbuffer(), tex: gl.createTexture() };
        this.target = t;
        gl.bindFramebuffer(gl.FRAMEBUFFER, t.fbo);
        gl.bindTexture(gl.TEXTURE_2D, t.tex);
        gl.texStorage2D(gl.TEXTURE_2D, 1, gl.RGBA8UI, w, h);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
        gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t.tex, 0);
        gl.bindRenderbuffer(gl.RENDERBUFFER, t.depth);
        gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT24, w, h);
        gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, t.depth);
        if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) {
            this.disposeTarget();
            gl.bindFramebuffer(gl.FRAMEBUFFER, null);
            throw Error('无法分配 GPU 拾取缓冲');
        }
    }

    batch(view, scene, layer, stride, selected) {
        let cache = this.cache.get(view);
        if (!cache) {
            cache = new Map();
            this.cache.set(view, cache);
        }
        let b = cache.get(layer);
        if (!b || b.stride !== stride) {
            if (b) {
                b.chunks.forEach(c => removeChunk(this.gl, c));
            }
            b = { chunks: [], stride, selected: null, rgb: rgb(layer.color) };
            cache.set(layer, b);
            const count = Math.ceil(layer.count / stride);
            for (let i = 0; i < count; i += CHUNK) {
                b.chunks.push(buildChunk(this.gl, layer, scene.origin, stride, i * stride, Math.min(CHUNK, count - i)));
            }
        }
        if (b.selected !== selected) {
            b.chunks.forEach(c => updateMarks(this.gl, c, layer, stride, selected));
            b.selected = selected;
            this.gl.bindVertexArray(null);
        }
        return b;
    }

    drawCage(view, scene, ratio) {
        if (!hasBounds(scene.bounds)) {
            return;
        }
        const gl = this.gl, p = this.color;
        let cage = this.cages.get(view);
        if (!cage) {
            const corners = Array.from({ length: 8 }, (_, mask) => [0, 1, 2].map(j => scene.bounds[j + ((mask >> j) & 1) * 3]));
            const xyz = [];
            for (let mask = 0; mask < 8; mask++) {
                for (let j = 0; j < 3; j++) {
                    if (!(mask & (1 << j)) && scene.bounds[j] !== scene.bounds[j + 3]) {
                        xyz.push(...corners[mask], ...corners[mask | (1 << j)]);
                    }
                }
            }
            if (!xyz.length) {
                return;
            }
            cage = buildChunk(gl, { arity: 2, xyz }, scene.origin, 1, 0, xyz.length / 6);
            this.cages.set(view, cage);
        }
        // Reference lines are behind every data batch and do not participate in ID/depth picking.
        gl.depthMask(false);
        gl.uniform1i(p.Arity, 2);
        gl.uniform1f(p.Width, .8 * ratio);
        gl.uniform1i(p.Shade, 0);
        gl.uniform1f(p.Opacity, 1);
        gl.uniform3f(p.Lo, -3e38, -3e38, -3e38);
        gl.uniform3f(p.Hi, 3e38, 3e38, 3e38);
        gl.vertexAttrib3f(1, .85, .89, .92);
        gl.vertexAttrib3f(4, .85, .89, .92);
        gl.vertexAttrib1f(2, 0);
        gl.bindVertexArray(cage.vao);
        gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, cage.count);
        gl.bindVertexArray(null);
        gl.depthMask(true);
    }
    // rect and region are in drawing-buffer pixels, measured from the top left.
    draw(viewData, clip, ratio, { pick = false, region = viewData.frame.rect, white = false, axes = false, background, plane = null } = {}) {
        const { gl } = this, { view, frame, filters, marks } = viewData, { scene, rect } = frame, p = pick ? this.pick : this.color;
        const height = gl.drawingBufferHeight;
        if (pick) {
            this.pickTarget(gl.drawingBufferWidth, height);
        }
        else {
            gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        }
        gl.viewport(rect.x, height - rect.y - rect.h, rect.w, rect.h);
        gl.enable(gl.SCISSOR_TEST);
        gl.scissor(region.x, height - region.y - region.h, region.w, region.h);
        gl.depthMask(true);
        gl.disable(gl.BLEND);
        if (pick) {
            gl.clearBufferuiv(gl.COLOR, 0, ZERO_ID);
            gl.clearBufferfv(gl.DEPTH, 0, ONE_DEPTH);
        }
        else {
            if (white) {
                gl.clearColor(1, 1, 1, 1);
            }
            else {
                gl.clearColor(...(background ?? [.9686, .9804, .9882]), 1);
            }
            gl.clearDepth(1);
            gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
        }
        gl.useProgram(p.p);
        gl.uniform2f(p.Viewport, rect.w, rect.h);
        gl.uniform3fv(p.Right, frame.right.map(v => v / frame.halfW));
        gl.uniform3fv(p.Up, frame.up.map(v => v / frame.halfH));
        gl.uniform3fv(p.Eye, frame.eye.map(v => v / (scene.radius * 1.01 || 1)));
        gl.uniform3fv(p.Target, frame.camera.target.map((v, j) => v - scene.origin[j]));
        if (axes && !pick) {
            this.drawCage(view, scene, ratio);
        }
        gl.uniform3fv(p.Lo, AXES.map((a, j) => clip[a][0] === null ? -3e38 : clip[a][0] - scene.origin[j]));
        gl.uniform3fv(p.Hi, AXES.map((a, j) => clip[a][1] === null ? 3e38 : clip[a][1] - scene.origin[j]));
        gl.uniform4fv(p.Plane, plane ? [...plane.normal,dot(plane.normal,plane.point.map((v,j)=>v-scene.origin[j]))] : [0,0,0,3e38]);
        const layers = scene.layers.filter(l => filters[l.name].visible && filters[l.name].opacity > 0 && l.count && !outside(l.bounds, clip));
        // Opaque depth first. Transparent batches are back-to-front, with stable topology tie breaks.
        const depth = l => dot(centre(l.bounds).map((v, j) => v - scene.origin[j]), frame.eye);
        layers.sort((a, b) => {
            if (!pick) {
                const ta = filters[a.name].opacity < 1, tb = filters[b.name].opacity < 1;
                if (ta !== tb) {
                    return Number(ta) - Number(tb);
                }
                if (ta && tb) {
                    const diff = depth(a) - depth(b);
                    if (diff) {
                        return diff;
                    }
                }
            }
            return b.arity - a.arity;
        });
        const submitted = { points: 0, lines: 0, triangles: 0 };
        for (const layer of layers) {
            const f = filters[layer.name], batch = this.batch(view, scene, layer, f.stride, marks.get(layer.name) ?? null);
            if (!pick) {
                if (f.opacity < 1) {
                    gl.enable(gl.BLEND);
                    gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
                    gl.depthMask(false);
                }
                else {
                    gl.disable(gl.BLEND);
                    gl.depthMask(true);
                }
                gl.uniform1f(p.Opacity, f.opacity);
                gl.uniform1i(p.Shade, layer.arity === 3 && !layer.colors ? 1 : 0);
            }
            gl.uniform1i(p.Arity, layer.arity);
            gl.uniform1ui(p.Stride, f.stride);
            gl.uniform1f(p.Width, 1.75 * ratio);
            gl.uniform1f(p.Size, Math.min(this.maxPointSize, layer.pointSize * ratio));
            gl.vertexAttrib3fv(1, batch.rgb);
            gl.vertexAttrib3fv(4, batch.rgb);
            gl.vertexAttrib1f(2, 0);
            for (const c of batch.chunks) {
                if (outside(c.bounds, clip)) {
                    continue;
                }
                gl.bindVertexArray(c.vao);
                gl.uniform1ui(p.First, layer.base + c.start);
                if (layer.arity === 2) {
                    gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, c.count);
                }
                else {
                    gl.drawArrays(layer.arity === 1 ? gl.POINTS : gl.TRIANGLES, 0, c.count * layer.arity);
                }
                submitted[layer.primitive] += c.count;
            }
        }
        gl.bindVertexArray(null);
        gl.depthMask(true);
        gl.disable(gl.BLEND);
        gl.disable(gl.SCISSOR_TEST);
        return submitted;
    }
    // Return one actual covered pixel per token, or only the closest covered sample for a click.
    read(viewData, clip, ratio, region, click = null, plane = null) {
        const gl = this.gl, found = new Map();
        let best = null, bestDist = Infinity;
        this.draw(viewData, clip, ratio, { pick: true, region, plane });
        try {
            const rows = Math.min(96, region.h), bytes = new Uint8Array(region.w * rows * 4);
            for (let offset = 0; offset < region.h; offset += rows) {
                const n = Math.min(rows, region.h - offset), bottom = gl.drawingBufferHeight - region.y - offset - n;
                gl.readPixels(region.x, bottom, region.w, n, gl.RGBA_INTEGER, gl.UNSIGNED_BYTE, bytes);
                for (let row = 0; row < n; row++) {
                    for (let col = 0; col < region.w; col++) {
                        const i = 4 * (row * region.w + col), token = bytes[i] + 256 * bytes[i + 1] + 65536 * bytes[i + 2] + 16777216 * bytes[i + 3];
                        if (!token || (!click && found.has(token))) {
                            continue;
                        }
                        const x = region.x + col + .5, y = region.y + offset + n - row - .5;
                        if (click) {
                            const dist = (x - click[0]) ** 2 + (y - click[1]) ** 2;
                            if (dist < bestDist) {
                                bestDist = dist;
                                best = [token, x, y];
                            }
                        }
                        else {
                            found.set(token, [token, x, y]);
                        }
                    }
                }
            }
            return click ? (best ? [best] : []) : found.values();
        }
        finally {
            gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        }
    }
}
