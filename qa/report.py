"""Summarize one completed, two-viewport browser run. Run from any directory."""
import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit
from PIL import Image, ImageDraw, ImageFont

QA = Path(__file__).resolve().parent
EVIDENCE = QA.parent / 'evidence' / 'browser'
SIZES = ('1920x1080', '1366x768')


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as src:
        for chunk in iter(lambda: src.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def text(path, lines):
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def evidence_rows(run, size):
    here = run / size
    checks = {row['id']: row for row in load(here / 'checks.json')}
    return here, checks, load(here / 'pages.json'), load(here / 'events.json')


def ms(value):
    return '—' if value is None else f'{value:,.1f}'


def mib(value):
    return '—' if value is None else f'{value / (1024 ** 2):,.1f}'


def gallery(run, size, pages):
    width, height, margin, label = 420, 237, 12, 27
    sheet = Image.new('RGB', (2 * width + 3 * margin, 5 * (height + label + margin) + margin), '#f1f5f8')
    draw = ImageDraw.Draw(sheet)
    font_path = Path('C:/Windows/Fonts/segoeui.ttf')
    font = ImageFont.truetype(str(font_path), 16) if font_path.exists() else ImageFont.load_default()
    for i, page in enumerate(pages):
        x = margin + (i % 2) * (width + margin)
        y = margin + (i // 2) * (height + label + margin)
        with Image.open(run / size / page['screen']) as im:
            assert list(im.size) == [page['width'], page['height']]
            im.thumbnail((width, height), Image.Resampling.LANCZOS)
            sheet.paste(im.convert('RGB'), (x, y + label))
        draw.text((x, y), f"{i + 1:02d}   {page['key']}   {size}", font=font, fill='#23445d')
    sheet.save(run / f'gallery-{size}.jpg', quality=89, subsampling=0)


def inventory(root, destination, files):
    targets = sorted((p for p in files if p.is_file() and p != destination), key=lambda p:p.as_posix())
    with destination.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream, delimiter='\t', lineterminator='\n')
        writer.writerow(['path', 'bytes', 'sha256'])
        for file in targets:
            writer.writerow([file.relative_to(root).as_posix(), file.stat().st_size, digest(file)])
    return len(targets)


def render(run):
    report = load(run / 'summary.json')
    launch = load(run / 'launch.json')
    groups = {size:evidence_rows(run, size) for size in SIZES}
    if any(len(g[2]) != 10 for g in groups.values()):
        raise ValueError('Select a complete two-viewport run with ten captures in each viewport.')
    counts = Counter(c['status'] for _, cs, _, _ in groups.values() for c in cs.values())
    env = report['env']
    lines = ['# NODSIM browser verification', '',
             f"**{report['status']}** · {sum(counts.values())} checks · " + ' · '.join(f'{v} {k}' for k,v in counts.items()), '',
             f"The browser connected to `{launch['base']}`. UTC run window {report['utc']} to {report['finishedUtc']}.", '',
             f"Chrome {env['browser']} used {env['os']} and {env['cpu']} with {env['logicalProcessors']} logical processors. Automation used Playwright {env['automationVersion']} and Node {env['node']}.", '',
             '[All files with SHA-256](FILES.tsv) · [Test matrix](checks.tsv) · [Capture manifest](launch.json) · [Summary JSON](summary.json)', '',
             '## Load, render and interaction measurements', '',
             'Navigation time starts immediately before the menu click. The first route uses a fresh browser context. First draw measures the first observed nonempty batch submitted to the default WebGL framebuffer. Ready time includes the workspace data and two browser animation frames. The screenshot and OS memory scan occur afterward.', '',
             '| Viewport | First overview draw (ms) | Overview ready (ms) | Full-model page first draw (ms) | Model ready (ms) | Drag draws / frames | Drawn frames/s | Median / p95 interval (ms) |',
             '|---|---:|---:|---:|---:|---:|---:|---:|']
    measurement_notes=[]
    memory_lines=[]
    screen_table = ['| Page | 1920 × 1080 | 1366 × 768 |','|---|---|---|']
    matrix = [['viewport','check','handoff_ids','status','elapsed_ms','error']]
    all_issues=[]
    for size, (here, checks, pages, events) in groups.items():
        gallery(run,size,pages)
        per_page={p['key']:p['timing'] for p in pages}
        large=checks.get('model-drag-zoom',{}).get('detail',{}) or {}
        drag=large.get('sample',{})
        ov, model = per_page['overview'], per_page['model']
        lines.append(f"| {size} | {ms(ov['firstDrawFromRouteMs'])} | {ms(ov['readyFromRouteMs'])} | {ms(model['firstDrawFromRouteMs'])} | {ms(model['readyFromRouteMs'])} | {drag.get('defaultBufferDrawCalls','—')} / {drag.get('framesWithDraw','—')} | {ms(drag.get('fpsOverInputWindow'))} | {ms(drag.get('medianIntervalMs'))} / {ms(drag.get('p95IntervalMs'))} |")
        mem=load(here/'model-memory.json')
        gpu=next((x for x in mem['processes'] if x['type']=='GPU'),{})
        counters=mem.get('gpuAdapterCounters')
        values={k:sum(int(r[k]) for r in counters) if counters else None for k in ('DedicatedUsage','SharedUsage')}
        memory_lines.append(f"| {size} | {gpu.get('pid','—')} | {mib(gpu.get('workingSetBytes'))} | {mib(gpu.get('privateBytes'))} | {mib(values['DedicatedUsage'])} | {mib(values['SharedUsage'])} |")
        l=checks.get('model-layer-visibility',{}).get('detail',{}) or {}
        selection=(checks.get('model-pick-source',{}).get('detail',{}) or {}).get('hit',{})
        observation=next((c['observation'] for c in load(here/'05-model.json')['canvases'] if c['observation'] and 'webgl' in c['observation']['glType']),{})
        before = f"{l['beforePixels']:,}" if 'beforePixels' in l else '—'
        measurement_notes.append(f"- At {size}, showing all five model layers produced {before} colored interior pixels and hiding them left {l.get('hiddenPixels','—')}. The pointer selected {selection.get('type','—')} `{selection.get('id','—')}` in `{selection.get('model','—')}`. The rendered canvas reported `{observation.get('renderer','—')}`.")
        for c in checks.values():
            matrix.append([size,c['id'],','.join(c['acceptance']),c['status'],c['elapsedMs'],c.get('error','')])
            if c['status']!='PASS' and c['id']!='browser-diagnostics':all_issues.append(f"- {size} `{c['id']}` {c['status']}. {c.get('error','')[:230]}")
    lines += ['', 'The drag used 38 pointer moves with a 12 ms requested pause between moves. The measured interval counts browser animation frames that actually contained a scene draw. Browser scheduling, driver calls and input dispatch contribute to this result.', '',*measurement_notes,'',
              '### Model-page memory sample', '',
              '| Viewport | GPU process PID | Working set (MiB) | Private bytes (MiB) | Dedicated GPU (MiB) | Shared GPU (MiB) |','|---|---:|---:|---:|---:|---:|',*memory_lines,'',
              'Working set and private bytes come from Windows process counters for the PID identified through Chromium. Dedicated and shared allocations come from Windows GPU per-process counters. Each value is one sample taken on the model page. A dash means the counter was unavailable.', '',
              '## Downloads and jobs','']
    job_checks=groups['1920x1080'][1]
    for engine in ('yingmai.full_graph','yingmai.static24'):
        c=job_checks.get('job-'+engine,{}); detail=c.get('detail') or {};view=detail.get('resultView',{})
        if 'id' in detail:
            lines.append(f"- `{engine}` job `{detail['id']}` finished `{detail['status']}`. The result popup used {view.get('transport','unknown')} and exposed {view.get('registeredDownloads','—')} registered downloads. The original task emitted {detail['events']} events. [Opened result](1920x1080/{engine}-opened-result.png)")
    cancel=job_checks.get('job-cancel-retry',{}).get('detail') or {}
    if cancel:lines.append(f"- Cancellation left {cancel['publishedAfterCancel']} published artifacts for `{cancel['cancelled']}`. Its independent retry `{cancel['retry']}` finished `{cancel['retryStatus']}`.")
    vtp=job_checks.get('model-complete-vtp',{}).get('detail') or {}
    if vtp:lines.append(f"- The full VTP download contained {vtp['points']:,} points and {vtp['lines']:,} lines in {vtp['size']:,} bytes. SHA-256 `{vtp['sha256']}`. The model page submitted 3,600 points and 2,400 lines at its default 6,000-primitive display budget.")
    lines+=['','## Browser events','']
    for size,(here,checks,pages,events) in groups.items():
        kinds=Counter(e['kind'] for e in events)
        failed=Counter((e.get('status'),urlsplit(e['url']).path) for e in events if e['kind']=='http-error')
        aborted=sum(e.get('error')=='net::ERR_ABORTED' for e in events)
        lines.append(f"- {size} recorded {kinds['console-warning']} console warnings, {kinds['console-error']} console errors, {kinds['page-exception']} uncaught page exceptions, {sum(failed.values())} HTTP errors and {kinds['network-exception']} request exceptions ({aborted} browser cancellations). [Event details]({size}/events.json) · [Request timings]({size}/requests.json)")
        for (status,url),num in failed.items():all_issues.append(f'- {size} received HTTP {status} on `{url}` {num} times.')
    if (run/'release-console.log').exists():
        console=(run/'release-console.log').read_text(encoding='utf-8-sig',errors='replace')
        disconnects=console.count('ConnectionAbortedError: [WinError 10053]')
        if disconnects:
            lines+=['',f'The local HTTP server logged {disconnects} Windows connection abort while reading the next request line during the navigation exercise. [Release console](release-console.log)']
        else:
            lines+=['','[Release console](release-console.log)']
    if report.get('assetChangesDuringRun')==[]:
        lines+=['','All deployed static asset digests matched at the start and end of the run. [Closing asset check](launch-end.json)']
    if all_issues:lines+=['','### Open findings','',*all_issues]
    lines+=['','## Ten live page captures','', '[1920 × 1080 contact sheet](gallery-1920x1080.jpg) · [1366 × 768 contact sheet](gallery-1366x768.jpg)','']
    for i,p in enumerate(groups[SIZES[0]][2]):
        screen_table.append(f"| {i+1:02d} {p['key']} | [PNG]({SIZES[0]}/{p['screen']}) | [PNG]({SIZES[1]}/{p['screen']}) |")
    lines += screen_table+['','The raw page JSON captures the selected menu, DOM dimensions, controls, source warnings, canvas bounds, actual WebGL calls and first paint timings. The action JSON records the original object IDs, source checks, pixel differences and download digests.', '',
                            '## Coverage boundary','', 'The browser exercised the ten released pages, real-index and synthetic views, two published-job workflows and cancellation/retry. Worker crash recovery, clean-install server restart, failed-job handling, full numerical engine validation and scientific calibration have separate acceptance evidence. [QA coverage](../../../qa/README.md)']
    text(run/'REPORT.md',lines)
    with (run/'checks.tsv').open('w',encoding='utf-8-sig',newline='') as f:csv.writer(f,delimiter='\t',lineterminator='\n').writerows(matrix)
    inventory(run,run/'FILES.tsv',run.rglob('*'))
    rel=run.name
    text(EVIDENCE/'README.md',['# NODSIM browser evidence','',f"**{report['status']}** on `{launch['base']}` with {len(matrix)-1} reported checks across two viewport sizes. UTC {report['utc']}.",'',
         f'[Verification report]({rel}/REPORT.md) · [Per-check results]({rel}/checks.tsv) · [Full file list with digests]({rel}/FILES.tsv)', '',
         f'[1920 × 1080 gallery]({rel}/gallery-1920x1080.jpg) · [1366 × 768 gallery]({rel}/gallery-1366x768.jpg)', '',
         '[Integration findings](parent-handoff.md) · [Run instructions](../../qa/README.md) · [Inventory of all runs and QA files](inventory.tsv)'])
    inventory(QA.parent,EVIDENCE/'inventory.tsv',list(QA.rglob('*'))+list(EVIDENCE.rglob('*')))
    print(run/'REPORT.md')


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run',help='Name of one timestamped directory under evidence/browser')
    arg=parser.parse_args().run
    if Path(arg).name!=arg or arg.startswith('.'):
        parser.error('Expected a timestamp directory name')
    render(EVIDENCE/arg)
