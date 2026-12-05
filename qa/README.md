# NODSIM browser QA

This suite drives installed Chrome or Edge against the deployed NODSIM loopback service. It captures all ten hash routes at 1920 × 1080 and 1366 × 768 with device pixel ratio 1. Each viewport receives its own empty browser context. `web/ui-contract.md` supplies the route names. The acceptance IDs refer to `handoff/03_验收/系统验收清单.csv`.

## Run on Windows

The host needs Node.js, local `playwright-core` and `pngjs` packages, and an installed Chrome or Edge. The verified host used Node 24, Playwright Core 1.62.1 and PNGJS 7.0.0. The suite can discover a local Codex dependency bundle. `NODSIM_QA_NODE_MODULES` can point at an already installed `node_modules` directory. `NODSIM_QA_BROWSER` can specify an installed Chromium executable. Python with Pillow builds the two galleries and the indexed report.

```powershell
Set-Location -LiteralPath 'F:/英买/NODSIM_System_V1.0'
node --test qa/measures.test.mjs
python -X utf8 -u scripts/browser_release_check.py -- --jobs
python qa/report.py <timestamp-directory-printed-by-run>
```

The release entry point starts an HTTP server from the current source, supplies its assigned loopback port to the harness and cleans the temporary project after the browser exits. To use the persistent integration deployment, set `$env:NODSIM_QA_BASE` to `http://127.0.0.1:8731`, run `node qa/launch.mjs`, then `node qa/run.mjs --jobs`. `NODSIM_QA_BASE` accepts a numeric IPv4 loopback HTTP origin and defaults to `http://127.0.0.1:8740` for the separate installation. The launch probe reads the deployed assets and follows their same-origin dependencies. `node qa/preflight.mjs` measures the local browser capture path using a calibration triangle. Its output lives in `evidence/browser/preflight`.

The regular run drives navigation, science queries and exports. `--jobs` also submits the full-graph and 24² engines under the built-in `yingmai` project through the browser form. It submits a further graph task for cancellation and creates a retry from that task's own job ID. These operations create persistent, identifiable records in the application. The suite runs the job sequence once at the large viewport. Each browser context accepts same-origin requests. Chromium uses a fresh temporary profile, a loopback-only proxy bypass and a blocked external resolver. The evidence stays on disk in the project.

| Option | Work performed |
|---|---|
| `--layout-only` | Both ten-page screenshot sets, canvas evidence, memory samples and diagnostics |
| `--interactions-only` | Camera, layers, filters, native and published source queries, export, phase/field controls and navigation |
| `--jobs --jobs-only --large-only` | UI job submission, navigation/reload, reference validation, log/manifest/file downloads, result popups, cancel and retry |
| `--small-only` or `--large-only` | Select one viewport |
| `--wait` | Retry the deployed module graph for about 200 seconds before a blocked launch |

Every run prints its timestamped evidence directory. Exit 0 means the selected checks passed. Exit 1 means a check failed. Exit 2 means the required service, modules or capability were unavailable. Separate timestamped runs preserve integration findings and later retests.

## Acceptance coverage

| Handoff IDs | Browser evidence |
|---|---|
| S01, S24–S26 | Service identity and hashed modules, direct hash routes, ten active menus and real viewport PNGs. The shell checks dimensions and horizontal document overflow. |
| S03, S27 | All eight attributes. Three JSON-exported native sections per attribute, native array row/column lookup from a 2D click, histogram request, source digest and matching sample value. |
| S05–S08, S28, S30 | Successful draws on each expected WebGL surface, interior scene pixels, oblique/top/drag/wheel changes, independent layers, actual point/edge IDs checked against source records, category filters, XL clip persisted in exported JSON and a full VTP download with the reference point and line counts. |
| S07, S19 | Local C/F/M_v voxel ownership and original attributes, all four evidence tabs, missing field-well data state. The paged ownership check compares the total with the source node count, checks distinct coordinates across the first two pages and checks the first and last coordinate on each page through the voxel endpoint. Source namespace changes clear the selected record. |
| S08, S28 | Both edge namespaces, endpoint IDs, eight source/destination attributes, directional face totals and visible independent A/B/shared-face layers. |
| S11, S29 | Matched ROI metadata and independent pixel changes on both sides of the fine/coarse comparison after changing the shared camera. |
| S14, S17, S18, S21, S27, S29 | Field gate with missing physical values, original synthetic well CSV, history holdout rows and chart tooltip, dynamic time-step and selected-node pressure checked against the source time series. |
| S02, S12 | Namespace change, selection invalidation, back/forward navigation and disposal of the jobs polling interval after leaving its page. Browser reload during real task execution is included in the job suite. |
| S09, S10, S12, S13 | Both registered jobs return actual 202 responses. Compare full-graph topology to the handoff and 24² C/F/M and edge counts to the reference fixture. Download ordered logs, verify artifact size/SHA-256 and manifest metrics, open the specific result popup, pick a published 24² object, cancel only a newly created job and check its independent retry. |

This matrix records browser evidence for the listed criteria. Deployment/restore, scientific engine regression and failure injection have their own acceptance runs. The application marks field physics, physical fast reduction and field optimization according to the handoff. The browser checks the available data controls and gate presentation.

## Evidence files

| File | Purpose |
|---|---|
| `launch.mjs`, `contract.mjs`, `run.mjs` | Module readiness, route/acceptance contract and suite entry point |
| `browser.mjs`, `session.mjs` | Browser and process setup, loopback request controls, page snapshots, network/console diagnostics and downloads |
| `webgl-observer.js`, `measures.mjs`, `measures.test.mjs`, `preflight.mjs` | Observe actual application draws, compare screenshot pixels, validate safety/measurement helpers and qualify the host capture setup |
| `interactions.mjs`, `pages.mjs`, `jobs.mjs` | Real input and source assertions for model controls, science pages and task/result lifecycle |
| `report.py` | Galleries, Markdown report, check matrix and full content-digest inventories |

`evidence/browser/README.md` opens the selected complete run. `inventory.tsv` lists the QA sources and all retained runs. A complete run also contains `summary.json`, its own `FILES.tsv`, `checks.tsv` and two viewport directories. Each viewport contains canonical full-page PNGs, DOM/control snapshots, `checks.json`, `events.json`, `requests.json`, `pages.json`, a Windows GPU process sample and the downloaded outputs. Canvas-only screenshots hide the sibling orientation HUD while retaining the composited scene. Full viewport shots use the application as presented.

The renderer observer attaches to contexts acquired by the application, counts default-framebuffer submissions and excludes ID-buffer draws. Timings use the browser's monotonic clock and the automation host's monotonic clock. The sustained drag reports frames containing actual draws, median/p95 frame intervals and its measured input interval. Browser cancellations retain their URL, originating stage and error code. Memory reporting identifies the GPU process by Chromium PID and reports OS working set/private bytes alongside available per-PID GPU dedicated/shared allocation counters.
