import { setPngResolution, printSvg } from './v3-export.js';
import { schemeColor } from './v3-theme.js';
import {
  div,
  el,
  btn,
  row,
  field,
  select,
  stack,
  fmt,
  number,
  empty,
  exportCSV,
  saveFile,
  toast,
  color,
} from './ui-core.js';

const ns = 'http://www.w3.org/2000/svg';
let chartSerial = 0;
function svgEl(tag, attrs, value) {
  const node = document.createElementNS(ns, tag);
  for (const [key, val] of Object.entries(attrs || {})) node.setAttribute(key, val);
  if (value != null) node.textContent = value;
  return node;
}
function extent(values) {
  let min = Infinity,
    max = -Infinity;
  for (const value of values)
    if (value != null && Number.isFinite(value)) {
      min = Math.min(min, value);
      max = Math.max(max, value);
    }
  if (!Number.isFinite(min)) return null;
  if (max === min) {
    const d = Math.abs(max) * 0.03 || 1;
    return [min - d, max + d];
  }
  return [min, max];
}
function niceTicks(min, max, count = 5) {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [0, 1];
  if (min === max) {
    const d = Math.abs(min) * 0.05 || 1;
    min -= d;
    max += d;
  }
  const rough = (max - min) / Math.max(1, count - 1);
  const power = 10 ** Math.floor(Math.log10(rough || 1));
  const ratio = rough / power;
  const step = (ratio <= 1 ? 1 : ratio <= 2 ? 2 : ratio <= 2.5 ? 2.5 : ratio <= 5 ? 5 : 10) * power;
  return [Math.floor(min / step) * step, Math.ceil(max / step) * step];
}
const tick = (value) =>
  Math.abs(value) >= 1e5 || (value !== 0 && Math.abs(value) < 0.001)
    ? value.toExponential(1)
    : fmt(Number(value.toPrecision(3)), 4);
const brushPath = (points, close, bottom) => {
  if (!points.length) return '';
  const path = points.map((p, i) => `${i ? 'L' : 'M'}${p.x.toFixed(2)} ${p.y.toFixed(2)}`).join(' ');
  return close
    ? `${path} L${points.at(-1).x.toFixed(2)} ${bottom.toFixed(2)} L${points[0].x.toFixed(2)} ${bottom.toFixed(2)} Z`
    : path;
};

/** Each row is a source record. A missing value breaks its own series. */
export function chart(
  title,
  rows,
  series,
  {
    x = 'x',
    xLabel = '',
    yLabel = '',
    bars = false,
    bands = [],
    category = false,
    shade,
    shadeLabel = '留出期',
    selectX,
    onPick,
    small = false,
    logY = false,
    unit = '',
    note = '',
    source = null,
    xRange,
    yRange,
    fromZero = false,
    preciseYTicks = false,
  } = {}
) {
  const width = small ? 430 : 720,
    height = small ? 250 : 306,
    left = preciseYTicks ? 104 : (small ? 50 : 58),
    right = 18,
    top = 28,
    bottom = 38,
    w = width - left - right,
    h = height - top - bottom;
  const records = rows
    .map((r, i) => ({ r, i, x: category ? i : number(r[x]) }))
    .filter((p) => p.x != null);
  const values = records.flatMap(({r}) => [...series.map(s=>number(r[s.key])),
    ...bands.flatMap(band=>[number(r[band.lower]),number(r[band.upper])])]);
  if (!records.length || !values.some((v) => v != null))
    return stack(el('h3', {}, title), empty('没有可绘制的数值', '请检查筛选范围和源字段。', 'chart'));
  const asScale = (v) => (logY ? Math.log10(1 + Math.max(0, v)) : v);
  const xValues = records.map((p) => p.x);
  const rawX = category ? [0, records.length - 1] : xRange || extent(xValues);
  if (category) {
    rawX[0] = -0.5;
    rawX[1] = records.length - 0.5;
  }
  const rawY = extent(
    (bars || values.some((v) => v != null && v < 0) ? [0, ...values] : values)
      .filter((v) => v != null)
      .map(asScale)
  );
  const yAxis = niceTicks(rawY[0], rawY[1], 5);
  const pad = (rawY[1] - rawY[0]) * 0.07;
  const fixedY = Array.isArray(yRange) && yRange.length === 2 && yRange.every(Number.isFinite) && yRange[0] < yRange[1];
  const yMin = fixedY ? asScale(yRange[0]) : (fromZero || bars) && rawY[0] >= 0 ? 0 : logY ? Math.max(0, rawY[0]) : Math.min(yAxis[0], rawY[0] - pad * 0.25);
  const yMax = fixedY ? asScale(yRange[1]) : Math.max(yAxis[1], rawY[1] + pad * 0.25);
  const usable = series.filter((s) => records.some((p) => number(p.r[s.key]) != null));
  const serial = ++chartSerial;
  const clipID = `nodsim-chart-clip-${serial}`;
  const areaID = `nodsim-chart-area-${serial}`;
  let zoom = 1,
    center = 0.5,
    active = null;
  let linkedDay = null, linkedCursor;
  const palette = [color.ink, color.F, color.C, color.M_v, '#8B72A9', '#9A8D72'];
  const themed = document.body.classList.contains('nodsim-v3');
  const figure = {family:'Arial',fontSize:null,lineWidth:null,legend:true};
  const plotted = usable.map((s, i) => ({
    ...s,
    color: themed ? s.v3Color ?? schemeColor(s.seriesId ?? s.key) : s.color || palette[i % palette.length],
    dash: s.dash ?? (themed && !bars ? ({ B:'7 4', C:'2 4' })[s.seriesId] : undefined),
  }));

  const hidden = new Set();
  const labeledSeries = plotted.filter(s => s.label && s.legend !== false);
  const tipSeries = plotted.filter(s => s.label && s.tooltip !== false);

  function domain() {
    if (category || zoom <= 1.0001) return [rawX[0], rawX[1]];
    const size = (rawX[1] - rawX[0]) / zoom;
    const centre = rawX[0] + (rawX[1] - rawX[0]) * center;
    return [Math.max(rawX[0], centre - size / 2), Math.min(rawX[1], centre + size / 2)];
  }
  const svg = svgEl('svg', {
    xmlns: ns,
    viewBox: `0 0 ${width} ${height}`,
    role: 'img',
    'aria-label': `${title}${yLabel ? '，纵轴 ' + yLabel : ''}`,
    tabindex: 0,
  });
  const tip = div('chart-tip charttip');
  tip.hidden = true;
  const chartbox = div('chartbox', svg, tip);
  const zoomIn = btn('＋', () => changeZoom(1.35), { kind: 'mini', title: '放大横轴' });
  const zoomOut = btn('－', () => changeZoom(1 / 1.35), { kind: 'mini', title: '缩小横轴' });
  const zoomReset = btn('⟲', () => resetZoom(), { kind: 'mini', title: '显示全部横轴' });
  const zoomBar = div('chart-zoom', zoomIn, zoomOut, zoomReset);
  if (category) zoomBar.hidden = true;
  chartbox.append(zoomBar);

  let overlay;
  const pointNodes = [];
  function changeZoom(factor) {
    if (category) return;
    zoom = Math.max(1, Math.min(14, zoom * factor));
    if (zoom <= 1.001) center = 0.5;
    drawChart();
  }
  function resetZoom() {
    zoom = 1;
    center = 0.5;
    drawChart();
  }
  function scaleY(v) {
    const scaled = asScale(v);
    return top + h - ((scaled - yMin) / (yMax - yMin || 1)) * h;
  }
  function showTip(index, event) {
    if (index == null || !records[index]) {
      hideTip();
      return;
    }
    active = index;
    const p = records[index],
      [xr0, xr1] = domain(),
      px = left + ((p.x - xr0) / (xr1 - xr0 || 1)) * w;
    if (px < left - 0.5 || px > left + w + 0.5) {
      hideTip();
      return;
    }
    if (overlay) {
      overlay.setAttribute('visibility', 'visible');
      const guide = overlay.querySelector('[data-role=guide]');
      guide?.setAttribute('x1', px);
      guide?.setAttribute('x2', px);
      for (const dot of pointNodes) {
        const value = number(p.r[dot.key]),
          dotNode = dot.node;
        if (value == null || px < left || px > left + w) dotNode.setAttribute('visibility', 'hidden');
        else {
          dotNode.setAttribute('cx', px);
          dotNode.setAttribute('cy', scaleY(value));
          dotNode.setAttribute('visibility', 'visible');
        }
      }
    }
    tip.replaceChildren(
      div('chart-tip-x', `${xLabel || x} · ${fmt(p.r[x])}`),
      ...tipSeries.map((s) =>
        div('chart-tip-row', el('i', { style: `background:${s.color}` }), s.label, el('span', {}, fmt(p.r[s.key])))
      )
    );
    tip.hidden = false;
    const box = chartbox.getBoundingClientRect();
    const localX = box.width * (px / width);
    const localY = event ? event.clientY - box.top : 28;
    const maxLeft = Math.max(4, box.width - tip.offsetWidth - 8);
    const xPos = event ? event.clientX - box.left : localX;
    tip.style.left = `${Math.max(4, Math.min(maxLeft, xPos + (xPos > box.width * 0.68 ? -tip.offsetWidth - 9 : 9)))}px`;
    tip.style.top = `${Math.max(5, Math.min(box.height - tip.offsetHeight - 5, localY - 12))}px`;
  }
  function hideTip() {
    active = null;
    tip.hidden = true;
    overlay?.setAttribute('visibility', 'hidden');
  }
  function locate(event) {
    if (!records.length) return;
    const matrix = svg.getScreenCTM();
    if (!matrix) return;
    const pointerX = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse()).x;
    const [xr0, xr1] = domain();
    let best = -1,
      distance = Infinity;
    records.forEach((p, i) => {
      const px = left + ((p.x - xr0) / (xr1 - xr0 || 1)) * w;
      const d = Math.abs(px - pointerX);
      if (px >= left - 2 && px <= left + w + 2 && d < distance) {
        best = i;
        distance = d;
      }
    });
    if (best >= 0) {
      showTip(best, event);
      return;
    }
    hideTip();
  }
  function drawChart() {
    svg.replaceChildren();
    const [xr0, xr1] = domain();
    const px = (v) => left + ((v - xr0) / (xr1 - xr0 || 1)) * w;
    if(themed)svg.style.fontFamily=`${figure.family}, Microsoft YaHei, sans-serif`;
    const add = (tag, attrs, value) => {
      const style = tag==='text'&&figure.fontSize ? {...attrs,'font-size':figure.fontSize} : attrs;
      const node = svgEl(tag, style, value);
      svg.append(node);
      return node;
    };
    add('title', {}, title);
    add('desc', {}, `${records.length} 条源记录；点击或方向键可核对原始数值。`);
    const defs = add('defs');
    const clip = svgEl('clipPath', { id: clipID });
    clip.append(svgEl('rect', { x: left, y: top - 2, width: w, height: h + 4 }));
    defs.append(clip);
    const gradient = svgEl('linearGradient', { id: areaID, x1: '0', y1: '0', x2: '0', y2: '1' });
    gradient.append(
      svgEl('stop', {
        offset: '0%',
        'stop-color': plotted[0]?.color || color.blue,
        'stop-opacity': '.18',
      }),
      svgEl('stop', {
        offset: '100%',
        'stop-color': plotted[0]?.color || color.blue,
        'stop-opacity': '.015',
      })
    );
    defs.append(gradient);
    add('rect', { x: 0, y: 0, width, height, fill: '#fff' });
    add('rect', { x: left, y: top, width: w, height: h, fill: '#fbfdff' });
    if (number(shade) != null && shade >= xr0 && shade <= xr1) {
      const xx = px(Math.max(shade, xr0));
      add('rect', {
        x: xx,
        y: top,
        width: Math.max(0, left + w - xx),
        height: h,
        fill: '#e8f2f8',
        opacity: '.72',
      });
      add('line', {
        x1: xx,
        y1: top,
        x2: xx,
        y2: top + h,
        stroke: '#78a3bc',
        'stroke-width': 1,
        'stroke-dasharray': '4 4',
      });
      if (xx < left + w - 44)
        add('text', { x: xx + 5, y: top + 13, fill: '#587d93', 'font-size': small ? 8.5 : 9 }, shadeLabel);
    }
    const yTickValues=Array.from({length:5},(_,i)=>{
      const value=yMin+(yMax-yMin)*i/4;
      return logY ? 10**value-1 : value;
    });
    let yTickLabels=yTickValues.map(tick);
    if(preciseYTicks) {
      for(let digits=4;digits<=16&&new Set(yTickLabels).size<yTickValues.length;digits++) {
        yTickLabels=yTickValues.map(value=>String(Number(value.toPrecision(digits))));
      }
    }
    for (let i = 0; i < yTickValues.length; i++) {
      const yy = top + h - (i/4)*h;
      add('line', {
        x1: left,
        y1: yy,
        x2: left + w,
        y2: yy,
        stroke: i === 0 ? '#ccdae5' : '#e4edf3',
        'stroke-width': i === 0 ? 1 : 0.8,
        'stroke-dasharray': i === 0 ? 'none' : '3 4',
      });
      add(
        'text',
        {
          x: left - 8,
          y: yy + 3.5,
          'text-anchor': 'end',
          fill: '#7b8f9f',
          'font-size': small ? 8.5 : 9.5,
          'font-family': 'Microsoft YaHei,Segoe UI,sans-serif',
          'data-axis-tick': 'y',
        },
        yTickLabels[i]
      );
    }
    if (category) {
      const stride = Math.max(1, Math.ceil(records.length / (small ? 4 : 8)));
      records.forEach((p, i) => {
        if (i % stride === 0)
          add(
            'text',
            {
              x: px(p.x),
              y: top + h + 18,
              'text-anchor': 'middle',
              fill: '#718697',
              'font-size': small ? 8.5 : 9.5,
              'data-axis-tick': 'x',
            },
            typeof p.r[x] === 'number' ? tick(p.r[x]) : String(p.r[x] ?? '')
          );
      });
    } else {
      for (let i = 0; i <= 4; i++) {
        const value = xr0 + ((xr1 - xr0) * i) / 4;
        add(
          'text',
          {
            x: px(value),
            y: top + h + 18,
            'text-anchor': i === 0 ? 'start' : i === 4 ? 'end' : 'middle',
            fill: '#718697',
            'font-size': small ? 8.5 : 9.5,
          },
          tick(value)
        );
      }
    }
    if (yLabel)
      add(
        'text',
        {
          x: 10,
          y: 17,
          fill: '#587186',
          'font-size': small ? 8.5 : 9.5,
          'font-weight': '600',
          'letter-spacing': '.02em',
        },
        yLabel
      );
    if (xLabel)
      add(
        'text',
        {
          x: width - 18,
          y: height - 4,
          fill: '#8194a3',
          'font-size': small ? 8.5 : 9,
          'text-anchor': 'end',
        },
        xLabel
      );
    const clipped = svgEl('g', { 'clip-path': `url(#${clipID})` });
    svg.append(clipped);
    const visible = records.filter((p) => p.x >= xr0 && p.x <= xr1);
    if (bars) {
      const band = w / Math.max(1, records.length);
      const barWidth = Math.max(0.7, Math.min(small ? 18 : 27, (band * 0.72) / plotted.length));
      plotted.forEach((s, j) => {
        if (hidden.has(s.key)) return;
        for (const p of visible) {
          const v = number(p.r[s.key]);
          if (v == null) continue;
          const base = scaleY(0),
            yy = scaleY(v),
            xPos = px(p.x) - band * 0.36 + j * (barWidth + 1.2);
          clipped.append(
            svgEl('rect', {
              x: xPos,
              y: Math.min(base, yy),
              width: barWidth,
              height: Math.max(1, Math.abs(base - yy)),
              rx: Math.min(2, barWidth / 2),
              fill: s.color,
              opacity: themed ? 1 : '.88',
            })
          );
        }
      });
    } else {
      for(const band of bands) {
        if(hidden.has(band.seriesKey))continue;
        let upper=[], lower=[];
        const drawBand=()=>{
          if(upper.length>1) {
            const boundary=[...upper,...lower.slice().reverse()];
            clipped.append(svgEl('path',{d:brushPath(boundary,false)+' Z',fill:band.color,
              'fill-opacity':band.opacity??.16,'data-role':'confidence-interval','data-band':band.id}));
          }
          upper=[];
          lower=[];
        };
        for(const p of visible) {
          const lo=number(p.r[band.lower]), hi=number(p.r[band.upper]);
          if(lo==null||hi==null||lo>hi){drawBand();continue;}
          const position=px(p.x);
          upper.push({x:position,y:scaleY(hi)});
          lower.push({x:position,y:scaleY(lo)});
        }
        drawBand();
      }
      plotted.forEach((s) => {
        if (hidden.has(s.key)) return;
        let path = '',
          connected = false;
        const points = [];
        for (const p of visible) {
          const v = number(p.r[s.key]);
          if (v == null) {
            connected = false;
            continue;
          }
          const xx = px(p.x),
            yy = scaleY(v);
          path += `${connected ? ' L' : ' M'}${xx.toFixed(2)} ${yy.toFixed(2)}`;
          points.push({ x: xx, y: yy });
          connected = true;
        }
        if (plotted.length === 1 && points.length > 1 && s.area !== false)
          clipped.append(svgEl('path', { d: brushPath(points, true, top + h), fill: `url(#${areaID})` }));
        if (path && !s.pointsOnly)
          clipped.append(
            svgEl('path', {
              d: path,
              fill: 'none',
              stroke: s.color,
              'stroke-width': figure.lineWidth ?? s.width ?? (s.dash ? 1.8 : 2.2),
              'stroke-dasharray': typeof s.dash === 'string' ? s.dash : s.dash ? '5 4' : 'none',
              'stroke-linejoin': 'round',
              'stroke-linecap': 'round',
              opacity: s.opacity ?? (s.muted ? '.75' : '1'),
            })
          );
        for (const point of points)
          if (s.pointsOnly || s.dots || (s.markers !== false && visible.length <= 22))
            clipped.append(
              svgEl('circle', {
                cx: point.x,
                cy: point.y,
                r: s.pointsOnly ? 2.3 : s.dots ? 2.8 : 1.8,
                fill: s.pointsOnly ? s.color : '#fff',
                stroke: s.color,
                'stroke-width': 1.4,
              })
            );
      });
    }
    add('line', {
      x1: left,
      y1: top + h,
      x2: left + w,
      y2: top + h,
      stroke: '#c5d6e2',
      'stroke-width': 1,
    });
    overlay = svgEl('g', { visibility: 'hidden' });
    overlay.append(
      svgEl('line', {
        'data-role': 'guide',
        x1: 0,
        x2: 0,
        y1: top,
        y2: top + h,
        stroke: '#5b8298',
        'stroke-width': 1,
        'stroke-dasharray': '3 3',
        opacity: '.7',
      })
    );
    pointNodes.length = 0;
    for (const s of tipSeries) {
      const dot = svgEl('circle', {
        r: 4,
        fill: '#fff',
        stroke: s.color,
        'stroke-width': 2,
        visibility: 'hidden',
      });
      overlay.append(dot);
      pointNodes.push({ key: s.key, node: dot });
    }
    svg.append(overlay);
    linkedCursor=add('line',{'data-role':'linked-cursor',visibility:'hidden',
      y1:top,y2:top+h,stroke:'#326FA7','stroke-width':1,'stroke-dasharray':'4 3'});
    drawLinkedCursor();
    zoomIn.disabled = zoom >= 13.9;
    zoomOut.disabled = zoom <= 1.001;
    zoomReset.disabled = zoom <= 1.001;
    if (active != null && !visible.some((p) => p === records[active])) hideTip();
  }

  function drawLinkedCursor() {
    if(!linkedCursor)return;
    const [min,max]=domain();
    const visible=Number.isFinite(linkedDay)&&linkedDay>=min&&linkedDay<=max;
    linkedCursor.setAttribute('visibility',visible?'visible':'hidden');
    if(!visible)return;
    const x=left+(linkedDay-min)/(max-min||1)*w;
    linkedCursor.setAttribute('x1',x);
    linkedCursor.setAttribute('x2',x);
    linkedCursor.setAttribute('data-day',linkedDay);
  }
  svg.addEventListener('pointermove', (event) => locate(event));
  svg.addEventListener('pointerleave', hideTip);
  svg.addEventListener('click', (event) => {
    locate(event);
    if (active != null) onPick?.(records[active].r);
  });
  svg.addEventListener(
    'wheel',
    (event) => {
      if (category || !event.ctrlKey || event.deltaY === 0) return;
      event.preventDefault();
      changeZoom(event.deltaY < 0 ? 1.2 : 1 / 1.2);
    },
    { passive: false }
  );
  svg.addEventListener('keydown', (event) => {
    if (!['ArrowLeft', 'ArrowRight', 'Enter', 'Home'].includes(event.key)) return;
    event.preventDefault();
    const [xr0, xr1] = domain();
    const visible = records.filter((p) => p.x >= xr0 && p.x <= xr1);
    if (!visible.length) return;
    if (event.key === 'Home') {
      resetZoom();
      hideTip();
      return;
    }
    const current =
      active == null ? visible.findIndex((p) => p.r[x] === selectX) : visible.indexOf(records[active]);
    const next =
      event.key === 'ArrowLeft'
        ? Math.max(0, (current < 0 ? visible.length : current) - 1)
        : event.key === 'ArrowRight'
          ? Math.min(visible.length - 1, current + 1)
          : Math.max(0, current);
    const global = records.indexOf(visible[next]);
    const rect = chartbox.getBoundingClientRect();
    const pointer = left + ((visible[next].x - xr0) / (xr1 - xr0 || 1)) * w;
    showTip(global, {
      clientX: rect.left + (pointer / width) * rect.width,
      clientY: rect.top + rect.height * 0.34,
    });
    if (event.key === 'Enter') onPick?.(records[global].r);
  });
  const chosen = records.findIndex((p) => p.r[x] === selectX);
  drawChart();
  if (chosen >= 0) {
    const p = records[chosen],
      [xr0, xr1] = domain();
    if (p.x >= xr0 && p.x <= xr1) active = chosen;
  }

  const exportedTitle = title;
  function buildExportSVG() {
    const legend = [];
    let x = 16, row = 0;
    const shown=figure.legend?labeledSeries.filter(item=>!hidden.has(item.key)):[];
    for (const series of shown) {
      const markerWidth = 28 + String(series.label).length * 9;
      if (x + markerWidth > width - 10 && x > 16) { x = 16; row++; }
      legend.push({ series, x, row });
      x += markerWidth;
    }
    const origin = source && typeof source==='object' ? source : source ? {source} : null;
    const sourceText = origin ? Object.entries(origin).filter(([,value])=>value!=null&&value!=='')
      .map(([key,value])=>`${key} ${value}`).join(' · ') : note;
    const chunkLength = Math.floor((width - 32) / 9);
    const sourceLines=[];
    const chars=Array.from(sourceText||'');
    for(let i=0;i<chars.length;i+=chunkLength)sourceLines.push(chars.slice(i,i+chunkLength).join(''));
    const outHeight = height + 50 + (legend.length?16*(row+1):0) + sourceLines.length*14,
      out = svgEl('svg', {
        xmlns: ns,
        viewBox: `0 0 ${width} ${outHeight}`,
        width,
        height: outHeight,
        style: `background:white;font:12px ${figure.family},Microsoft YaHei,sans-serif`,
      });
    out.append(
      svgEl('rect', { width, height: outHeight, fill: 'white' }),
      svgEl(
        'text',
        { x: 16, y: 21, fill: '#20394e', 'font-size': 14, 'font-weight': '600' },
        exportedTitle
      ),
      svgEl(
        'text',
        {
          x: width - 18,
          y: 21,
          fill: '#7890a1',
          'font-size': 9,
          'text-anchor': 'end',
        },
        `NODSIM · ${fmt(records.length)} source records`
      )
    );
    const plot = svg.cloneNode(true);
    plot.removeAttribute('tabindex');
    plot.setAttribute('x', 0);
    plot.setAttribute('y', 24);
    plot.setAttribute('width', width);
    plot.setAttribute('height', height);
    plot.querySelector('[data-role=guide]')?.parentElement?.setAttribute('visibility', 'hidden');
    out.append(plot);
    if(legend.length) {
      const group=svgEl('g',{'data-role':'export-legend'});
      for (const {series, x, row} of legend) {
        const y = height + 41 + row * 16;
        const marker = series.pointsOnly ? svgEl('circle', {cx: x + 5, cy: y, r: 2.4, fill: series.color}) :
          svgEl('line', {x1:x, x2:x+13, y1:y, y2:y, stroke:series.color, 'stroke-width':figure.lineWidth??1.8,
            'stroke-dasharray': typeof series.dash === 'string' ? series.dash : series.dash ? '5 4' : 'none'});
        group.append(marker,svgEl('text',{x:x+17,y:y+3,fill:'#526b7d','font-size':figure.fontSize??10},series.label));
      }
      out.append(group);
    }
    if(sourceLines.length) {
      const group=svgEl('g',{'data-role':'export-provenance'});
      sourceLines.forEach((value,i)=>group.append(svgEl('text',{x:16,y:outHeight-7-(sourceLines.length-1-i)*14,
        fill:'#526b7d','font-size':9},value)));
      out.append(group);
    }
    out.append(svgEl('metadata',{},JSON.stringify({title,xUnit:xLabel,yUnit:yLabel,source:origin,style:figure,
      series:plotted.filter(item=>!hidden.has(item.key)).map(({key,label,color,dash})=>({key,label,color,dash}))})));
    return { out, width, outHeight };
  }
  function exportSVG() {
    const { out } = buildExportSVG();
    saveFile(exportedTitle + '.svg', new XMLSerializer().serializeToString(out), 'image/svg+xml');
  }
  async function exportPNG(dpi) {
    try {
      const { out, width: exportWidth, outHeight } = buildExportSVG();
      const source = new Blob([new XMLSerializer().serializeToString(out)], {
        type: 'image/svg+xml',
      });
      const url = URL.createObjectURL(source);
      const image = new Image();
      await new Promise((resolve, reject) => {
        image.onload = resolve;
        image.onerror = reject;
        image.src = url;
      });
      const canvas = document.createElement('canvas');
      const scale = dpi ? dpi / 96 : 2;
      canvas.width = Math.round(exportWidth * scale);
      canvas.height = Math.round(outHeight * scale);
      const context = canvas.getContext('2d');
      context.fillStyle = '#fff';
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(image, 0, 0, canvas.width, canvas.height);
      URL.revokeObjectURL(url);
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
      if (blob) saveFile(exportedTitle + (dpi ? `-${dpi}dpi` : '') + '.png', dpi ? await setPngResolution(blob,dpi) : blob);
    } catch(error) {
      if(themed) toast('PNG 导出失败 · ' + error.message,true);
      else exportSVG();
    }
  }
  function fullscreen() {
    if (!document.fullscreenElement) card.requestFullscreen?.().catch(() => {});
    else document.exitFullscreen?.().catch(() => {});
  }
  const styles=div('v3-figure-style');
  styles.hidden=true;
  function numberStyle(label,value,min,max,step,onChange) {
    const input=el('input',{type:'number',value,min,max,step,'aria-label':label});
    input.onchange=()=>{
      if(!input.reportValidity()||input.value==='')return;
      onChange(Number(input.value));
      drawChart();
    };
    return field(label,input);
  }
  const showLegend=el('input',{type:'checkbox',checked:true,'aria-label':'显示图例'});
  showLegend.onchange=()=>{figure.legend=showLegend.checked;footer.querySelector('.legend').hidden=!figure.legend;};
  styles.append(row(field('字体',select(['Arial','Segoe UI','Microsoft YaHei'],figure.family,value=>{figure.family=value;drawChart();},'字体')),
    numberStyle('字号',10,8,16,.5,value=>{figure.fontSize=value;}),
    numberStyle('线宽',2.2,.8,4,.1,value=>{figure.lineWidth=value;}),field('显示图例',showLegend)));
  const styleButton=btn('图件样式',()=>{styles.hidden=!styles.hidden;styleButton.setAttribute('aria-expanded',String(!styles.hidden));},{kind:'mini'});
  styleButton.setAttribute('aria-expanded','false');
  const actions = row(
    btn('全屏', fullscreen, { kind: 'mini', title: '全屏查看图表' }),
    themed ? styleButton : null,
    btn('PNG', () => exportPNG(themed ? 300 : undefined), { kind: 'mini', title: themed ? '导出 300 dpi PNG' : '导出高清 PNG' }),
    themed ? btn('600 dpi',() => exportPNG(600),{kind:'mini',title:'导出 600 dpi PNG'}) : null,
    themed ? btn('PDF',() => {
      try { printSvg(buildExportSVG().out,exportedTitle); }
      catch(error) {toast(error.message,true);}
    },{kind:'mini',title:'打开矢量打印视图'}) : null,
    btn('SVG', exportSVG, { kind: 'mini', title: '导出矢量图' }),
    btn(
      'CSV',
      () => {
        const hcols = [x, ...series.map((s) => s.key)];
        exportCSV(
          exportedTitle,
          hcols,
          rows.map((r) => hcols.map((k) => r[k]))
        );
      },
      { kind: 'mini', title: '导出当前数据原值' }
    )
  );
  actions.className = 'chart-tools';
  const header = div('charthead', el('h3', {}, title), actions);
  const summary = div(
    'chart-meta',
    el('span', {}, `${fmt(records.length)} 条记录`),
    el('i'),
    el('span', {}, `${plotted.length} 个序列`),
    yLabel ? el('i') : null,
    yLabel ? el('span', {}, yLabel) : null,
    note ? el('i') : null,
    note ? el('span', {}, note) : null
  );
  const footer = div(
    'chart-footer',
    div(
      'legend',
      labeledSeries.map((s) => {
        const swatch=el('i', { class: s.pointsOnly ? 'series-point' : s.dash ? 'series-dash' : 'series-line', style: `--series-color:${s.color}` });
        if(!themed) return el('span',{},swatch,s.label);
        const toggle=el('button',{type:'button',class:'v3-series-toggle','aria-pressed':'true',title:'显示或隐藏序列'},swatch,s.label);
        toggle.onclick=()=>{
          if(hidden.delete(s.key)) toggle.setAttribute('aria-pressed','true');
          else {hidden.add(s.key);toggle.setAttribute('aria-pressed','false');}
          drawChart();
        };
        return toggle;
      })
    ),
    el('span', { class: 'chart-hint' }, '悬停查询 · 点击锁定 · Ctrl+滚轮缩放')
  );
  const card = div('chartcard fullscreen-chart', header, themed?styles:null, summary, chartbox, footer);
  card._chart = { reset: resetZoom, cursorAt(day) {linkedDay=day;drawLinkedCursor();} };
  return card;
}

const ramp = [
  [40, 62, 101],
  [73, 123, 165],
  [78, 173, 167],
  [189, 214, 160],
  [235, 203, 117],
];
function rgb(v, min, max) {
  if (v == null) return [168, 181, 191];
  const t = Math.max(0, Math.min(1, (v - min) / (max - min || 1))) * 4;
  const i = Math.min(3, Math.floor(t));
  return ramp[i].map((c, k) => Math.round(c + (ramp[i + 1][k] - c) * (t - i)));
}
/** Raster pixels and axes both refer to the received numeric sample, never to an image archive. */
export function sliceFigure(slice, label, lo, hi, onPick, {paths=[],focus=null}={}) {
  const { rows, cols, values } = slice;
  if (!values?.length || !rows?.length || !cols?.length) return empty('缺少切片', label);
  const canvas = el('canvas', {
    width: cols.length,
    height: rows.length,
    tabindex: 0,
    'aria-label': label + '，方向键定位，回车查询',
  });
  const ctx = canvas.getContext('2d');
  const image = ctx.createImageData(cols.length, rows.length);
  let r = 0,
    c = 0,
    selected = false;
  const readout = el('span', { class: 'slice-sample' }, '在切片上取样以核对原值');
  const zeroRgb = slice.zero_color?.match(/[0-9a-f]{2}/gi)?.map(channel => parseInt(channel, 16));
  for (let i = 0; i < rows.length; i++)
    for (let j = 0; j < cols.length; j++) {
      const v = number(values[i]?.[j]);
      const shown = slice.suspect_rule === 'raw < 0' && v < 0 ? null : v;
      image.data.set([...(zeroRgb && v===0 ? zeroRgb : rgb(shown, lo, hi)), 255], 4 * (i * cols.length + j));
    }
  function pixel(axis,value) {
    if(!Number.isFinite(value)||value<axis[0]||value>axis.at(-1))return null;
    if(value===axis.at(-1))return axis.length-.5;
    let left=0,right=axis.length-1;
    while(right-left>1) {
      const middle=Math.floor((left+right)/2);
      if(axis[middle]<=value)left=middle;else right=middle;
    }
    return left+.5+(value-axis[left])/(axis[right]-axis[left]);
  }
  if(paths.length)canvas.dataset.overlayPaths=String(paths.length);
  if(focus) {
    const rowIndex=rows.indexOf(focus.row);
    const colIndex=cols.indexOf(focus.col);
    if(rowIndex!==-1&&colIndex!==-1) {
      r=rowIndex;
      c=colIndex;
      selected=true;
      canvas.dataset.focus=JSON.stringify({row:rows[r],col:cols[c],rowAxis:slice.row_axis,colAxis:slice.col_axis,value:values[r][c]});
      readout.textContent=labelFor(r,c);
      readout.classList.add('active');
    }
  }
  function draw(hover = null) {
    ctx.putImageData(image, 0, 0);
    for(const track of paths) {
      ctx.beginPath();
      ctx.lineWidth=1.6;
      ctx.strokeStyle=track.color;
      let previous=false;
      for(const [row,col] of track.points) {
        const x=pixel(cols,col), y=pixel(rows,row);
        if(x==null||y==null){previous=false;continue;}
        if(previous)ctx.lineTo(x,y);else ctx.moveTo(x,y);
        previous=true;
      }
      ctx.stroke();
    }
    if (selected) {
      ctx.fillStyle = '#fff9';
      ctx.fillRect(0, r, cols.length, 1);
      ctx.fillRect(c, 0, 1, rows.length);
      ctx.fillStyle = '#fff';
      ctx.strokeStyle = '#173d57';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.arc(c, r, 3.4, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }
    if (hover) {
      ctx.fillStyle = '#ffffffa3';
      ctx.fillRect(hover.c, 0, 1, rows.length);
      ctx.fillRect(0, hover.r, cols.length, 1);
    }
  }
  draw();
  function labelFor(row, col) {
    return `${fmt(cols[col])} / ${fmt(rows[row])} · ${fmt(values[row]?.[col])}`;
  }
  function selectPoint(point) {
    selected = true;
    r = point.r;
    c = point.c;
    readout.textContent = labelFor(r, c);
    readout.classList.add('active');
    draw();
    onPick(rows[r], cols[c], values[r][c]);
  }
  canvas.onpointermove = (e) => {
    const box = canvas.getBoundingClientRect();
    const hc = Math.min(
        cols.length - 1,
        Math.max(0, Math.floor(((e.clientX - box.left) / box.width) * cols.length))
      ),
      hr = Math.min(
        rows.length - 1,
        Math.max(0, Math.floor(((e.clientY - box.top) / box.height) * rows.length))
      );
    draw({ r: hr, c: hc });
    readout.textContent = labelFor(hr, hc);
    readout.classList.remove('active');
  };
  canvas.onpointerleave = () => {
    draw();
    if (selected) {
      readout.textContent = labelFor(r, c);
      readout.classList.add('active');
    } else readout.textContent = '在切片上取样以核对原值';
  };
  canvas.onclick = (e) => {
    const box = canvas.getBoundingClientRect();
    selectPoint({
      c: Math.min(
        cols.length - 1,
        Math.max(0, Math.floor(((e.clientX - box.left) / box.width) * cols.length))
      ),
      r: Math.min(
        rows.length - 1,
        Math.max(0, Math.floor(((e.clientY - box.top) / box.height) * rows.length))
      ),
    });
  };
  canvas.onkeydown = (e) => {
    const d = {
      ArrowLeft: [0, -1],
      ArrowRight: [0, 1],
      ArrowUp: [-1, 0],
      ArrowDown: [1, 0],
      Enter: [0, 0],
    }[e.key];
    if (d) {
      e.preventDefault();
      selectPoint({
        r: Math.max(0, Math.min(rows.length - 1, r + d[0])),
        c: Math.max(0, Math.min(cols.length - 1, c + d[1])),
      });
    }
  };
  return el(
    'figure',
    { class: 'slice' },
    el('figcaption', {}, el('span', {}, label), el('small', {}, `${rows.length} × ${cols.length}`)),
    el('div', { class: 'slice-stage' }, canvas),
    el(
      'div',
      { class: 'slice-scale' },
      el('span', {}, fmt(lo)),
      el('i'),
      el('span', {}, fmt(hi))
    ),
    readout
  );
}