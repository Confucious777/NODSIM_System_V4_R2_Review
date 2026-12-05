# Core worker contract v1.0

The adapter release is `1.0.0`. Dispatch uses the exact `(operation, engine_id, engine_version)` tuple. Copy `version` from the capability record to `engine_version` in the formal request.

| Operation | Exact engine_id | data_kind | Built-in sample_id | Request fixture |
|---|---|---|---|---|
| `graph_inspect` | `yingmai.full_graph` | `real_index` | `full_block16` | `graph_inspect.json` |
| `build_network` | `yingmai.static24` | `real_index` | `roi24` | `static24.json` |
| `build_network` | `yingmai.static3d` | `real_index` | `aligned_rois` | `static3d.json` |
| `simulate` | `yingmai.roi_single_phase` | `real_index` | `roi_networks` | `roi_single_phase.json` |
| `reduce_network` | `yingmai.roi_schur` | `real_index` | `roi_networks` | `roi_schur.json` |
| `simulate` | `synthetic.threephase_wells` | `synthetic` | `well_schedule` | `well_controls.json` |
| `history_match` | `synthetic.esmda` | `synthetic` | `pressure_drop` | `esmda.json` |

## Worker invocation

Run in the system root with Python 3.11 and the dependencies in `core/requirements.txt`. The numeric kernels use Python assertions as part of their checks, so run with normal optimization settings. Each output directory belongs to a single invocation.

```powershell
python -m core.cli --version
python -m core.cli capabilities --json
python -m core.cli run --request core/tests/requests/static24.json --out core/tests/manual-static24
```

`capabilities --json` writes a JSON array containing data domains, input IDs and hashes, parameter schemas and defaults, outputs, progress semantics and gates. `run` accepts the formal handoff request schema. Each example in `core/tests/requests/` pins the inputs the server would send.

```json
{"schema_version":"1.0","job_id":"regression-24","project_id":"yingmai","model_version_id":"yingmai-static","engine_id":"yingmai.static24","engine_version":"1.0.0","operation":"build_network","data_kind":"real_index","inputs":[],"config":{}}
```

`inputs: []` selects the engine’s immutable built-in inputs. An explicit list must match every required role and digest. A server-owned asset ID can name the same bytes. Provenance records both IDs. Core verifies the actual files at execution. Server authorization binds `project_id` and `model_version_id` to the stored assets. Demo baselines use `<project_id>-static` and `<project_id>-synthetic`. `scenario_id` is an optional traceability ID. Pass the scenario’s scientific settings directly in `config`.

## Parameters and outputs

- **Full graph**. Verifies all VTP vertex IDs, cells, edge kinds, pairs and per-axis face counts against the NPZ. Recomputes components, degrees and isolated IDs. Cross-checks each edge's two-sided eight-attribute table and the voxel ownership of three block16 ROIs. Returns `topology_metrics.json` and `topology_membership.npz`.
- **Static 24×24**. Builds C/F/M_v classes, 1-based labels, nodes and shared-face edges from the supplied horizontal raw arrays. Returns CSV node/edge tables, NPY labels/classes, two-sided interface features and a summary. The sample covers IL 605–628 and XL 610–633 inclusive, k 204 on the seven reference cubes and k 208 on the fault cube. Fracture blocks use the reference fixture's local origin.
- **Static 3D**. `roi` selects `fault_track` (default), `central` or `cave_peak`. `block` selects 8 or 16 (default). `classification_mode` selects `fixed` (default) or `hysteresis`. `f_high` selects a published candidate threshold of 0.005, 0.01 (default) or 0.025. The builder operates on the materialized eight raw attributes. It preserves the global brick origin and derives objects, axis face counts, node attributes and two-sided interface samples. Registration metadata records the actual bounds, native coordinate origin, cube hashes and the fault offset. Each result includes `labels.npy`, `classes.npy`, `nodes.npz`, `edges.npz`, `interface_features.npz` and `static_summary.json`.
- **ROI single phase and Schur**. Both accept the same `roi` and `block`, `axis` in `IL`, `XL`, `k` (default `k`), `mode` in `steady`, `transient` (default `steady`) and positive `exchange_ratio` (default 0.1). Unit voxel storage, trial face weights, inlet/outlet heads of 1/0 and sealed sidewalls define the dimensionless diagnostic. `roi_state.npz` contains `node_pressure_star[time,node]`, `edge_flux_star[time,edge]`, `times`, `node_id`, `edge_endpoints`, `n_flow` and the per-kind edge IDs. Signed flux is positive from the smaller endpoint to the larger one. `roi_geometry.npz` carries the matching ROI and partition namespace. The reference/Schur comparison includes measured solve times, active/internal/interface counts, voxel-pressure and outlet-flux differences. Relative outlet error is null near zero reference flux.
- **Synthetic three-phase wells**. The four-node fixture runs the original common-datum, gravity-off, one-way completion model. `dt_days` defaults to 0.2. The supplied 1.3-day schedule covers requested rate, BHP limits, shut-in and gas injection. An optional `events` array supplies a different complete synthetic schedule on the same I/P completions. Days must start at zero and increase. Each event supplies its active wells with `well`, `control`, `target` and an optional rate-control `bhp_limit`. The parameter schema lists the original control modes. Surface rates use positive well-direction magnitudes. The CSV records applied BHP, oil/water/gas rates, completions, actual substeps and component balance. A shut-in BHP stays empty.
- **Synthetic ES-MDA**. `seed`, `ensemble_size` and `iterations` default to 815, 24 and 4. Each member forecast runs the fully implicit black-oil model. Three synthetic pressure-drop observations enter the updates. Two later observations evaluate holdout RMSE. The CSV, parameter ensemble and update JSON preserve the prior and posterior calculations. The reference predictions evaluate the model at the mean log conductance multiplier.

A minimal alternative synthetic control configuration is shown below. The pinned case supplies its completions and run interval.

```json
{"events":[{"day":0,"wells":[{"well":"I","control":"inject_water_rate","target":1.0},{"well":"P","control":"produce_bhp","target":19.85}]}]}
```

All index models use IL/XL/native k. Node IDs are local to the model, ROI and partition. ID zero in a label field means unassigned. Packed edge arrays list flow rows first, then exchange rows. Edge indices start at one within each kind. For two-sided attributes, `raw_sum / valid_count` gives the mean on each side. Zero valid count gives a null mean. `valid_count / sum(faces)` gives coverage. `PV`, `T`, `Tex`, `WI`, measured wells and independent matrix support stay null on these index-only jobs.

## Results and gates

Use a new or empty caller-controlled staging directory. The CLI writes fixed relative artifact names, validates the handoff result schema and publishes `result_manifest.json` last. Downloadable artifacts carry byte counts, SHA-256, data kind, units and coordinate domain. `provenance.json` records actual assets, sample, resolved parameters, model context, request digest, source inventory digest and environment. Metrics include measured elapsed time and process peak memory when the OS exposes it. The CLI checks the requested memory budget at admission and before publishing. The supervising process handles cancellation and in-flight resource enforcement. Native math libraries run with one thread.

Stdout is UTF-8 JSON Lines. Phase events use `progress: null` between observed milestones. Completed ES-MDA updates carry the actual member and update counts. The process returns 0 for success, 3 for blocked operations, 1 for a numerical or integrity failure and 2 for invalid input or unusable staging. A schema-valid request with an engine/domain/parameter failure produces a formal terminal manifest in valid staging. An invalid outer envelope produces a diagnostic event. Only `succeeded` results qualify for publication.

The executable field gate rejects field simulation and field history requests, including a request that supplies a gate ID. The capability records list the independent data required for calibrated PV/T/Tex/WI, wells/completions, effective matrix support, physical fast reduction, dynamic connectivity/allocation and optimization. Unknown operations, engine versions, file-path parameters and mismatched input digests receive a rejection. `blocked_field.json` exercises this boundary.

## Implementation audit and reproduction

| Source inspected | Use in this release |
|---|---|
| Formal graph verifier and V1.3 lightweight archive | VTP/NPZ/ROI integrity checks, independently recomputed topology and node membership |
| Handoff `fixture_baseline.py` and `yingmai_roi24_raw.npz` | Exact 2D numerical routine, compared to every supplied node/edge field and every label |
| V1.2 `static_network.py`, `run_network.py`, audited eight-cube cache | Production classifier, stable connected components, global brick partition, raw node statistics and face extraction on three named windows |
| 2026-12-02 `contact_model.py`, `benchmark_flow.py`, `subgrid_flow.py`, `model.py` | Two-sided face accumulation, fine-grid reference, sparse Schur elimination and conservative signed-flux recovery |
| Incremental `well_schedule.py`, V1.2 `physics_solver.py` and `run_solver_validation.py` | Original synthetic physics configuration, event stepping, nonlinear well controls and pressure-drop assimilation design |
| V1.6 `09_src/core/vendor` | Actual black-oil solver, PVT, relperm and ES-MDA update kernels. The V1.6 `ensemble16.py` experiment uses a different parameter vector and forecast design. This adapter uses the formal handoff's pressure-drop fixture. |
| V1.3 field gate, incremental selected configuration and V1.6 handoff data-gap register | Confirmed missing independent CRS/time-depth, wells/completions, matrix mask, physics, initial state and field controls/observations |

`core/engines/SOURCES.json` records the upstream paths, SHA-256 and packaging changes. The worker reads two verified archives in place and the small 2D raw fixture. Three aligned windows from the audited full-volume cache fit in the 8.24 MB `core_resources/aligned_rois.npz`. The system therefore has no runtime import or data dependency on a sibling engine or the separately built datahub datasets. The materialization command only needs the original cache when reproducing this resource.

```powershell
python -m core.prepare_resources --cache 'F:/英买/地震属性快速缓存'
python -B -m unittest discover -s core/tests -v
python -B -m core.tests.smoke --out core/tests/replayed-smoke
```

`core/tests/replayed-final/smoke_summary.json` records the final replay. `core/tests/evidence/smoke_summary.json` preserves the first execution. Each report identifies every executed request, exit code, result-manifest digest, schema validation and artifact verification. Its sibling job folders contain the actual computed arrays and reports. The regression suite also checks both block sizes on all three static windows, the published high-threshold/hysteresis candidates, archived transient states and signed fluxes, original well-control rows, configurable well events, ES-MDA results, input corruption, budget rejection and cleanup after a mid-computation failure. `core/tests/evidence/file_inventory.json` lists the delivered files and their digests.
