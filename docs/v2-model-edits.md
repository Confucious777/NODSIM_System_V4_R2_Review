# V2 manual model edits

All paths below are under `/api/v1`. Use `?project_id=...` for a project other than `yingmai`. Native voxel coordinates are `[IL, XL, k]`. Node IDs are positive integers and edge IDs are strings. IDs refer to the current draft geometry when applying multiple operations in order.

## Integration contract

| Method and path | Request and response |
| --- | --- |
| `GET /models/{id}/edit-source` | Optional `namespace`. Returns `namespaces` (strings), `namespace`, `model_id`, `base_hash`, `head_model_id`, `head_hash`, `origin`, `shape`, `bounds`, `counts`, `classes`, `editable`, `blockers`, and parameter units. Default ROI for the baseline is `fault_track__baseline`. |
| `POST /models/{id}/edit-drafts` | Body `{"namespace":"fault_track__baseline","base_hash":"optional hash from edit-source","actor":"optional local operator label"}`. Returns `id`, `base_model_id`, `base_hash`, `namespace`, `status:"draft"`. |
| `GET /edit-drafts/{id}` | Returns the draft, its current `preview` (or null), and `child_model_id` after commit. |
| `POST /edit-drafts/{id}/preview` | Body `{"operations":[...]}`. Replaces the previous successful preview. Returns `expected_hash`, `base_hash`, `operations`, `events`, `mappings`, `before`, `after`, and `invalidation`. |
| `POST /edit-drafts/{id}/commit` | Body `{"expected_hash":"hash returned by preview"}`. Returns `status:"committed"`, `child_model_id`, and `model` (catalog record with a manifest). A changed source, newer head, replaced preview, or terminal draft gives `409`. |
| `POST /edit-drafts/{id}/cancel` | Empty body `{}`. Returns `status:"cancelled"`. |
| `GET /models/{id}/mappings` | Optional `namespace`, `parent_id`, `child_id`, `offset`, `limit`. Returns `model_id`, `parent_model_id`, paginated `items` of `{parent_id,child_id,voxels}`, `total`, and coordinate/source metadata. Includes identity mappings for unchanged owners. |
| `GET /models/{id}/edit-history` | Returns the selected version's ancestry in `items`. Entries include parent/child IDs, namespace, operator, timestamp, events, and invalidation. |

Each operation has `op`, `reason`, and `evidence` (nonempty text identifying the evidence). The following are the operation-specific keys.

| `op` | Keys |
| --- | --- |
| `merge` | `node_ids:[2,5]` for touching, same-class owners |
| `split` | `node_id:2`, and either `groups:[[[il,xl,k],...],...]` covering the exact owner once, or `axis:"k", index:190` to partition at `< index` and `>= index` |
| `set_node_status` | `node_id:2`, `status:"active"` or `"candidate"` |
| `add_edge_candidate` | `src` and `dst` for distinct owners, optional `kind:"flow"` or `"exchange"` matching the original classes. Requires shared native voxel faces. |
| `set_edge_status` | `edge_id:"flow:1"`, `status:"candidate"`, `"closed"`, or `"active"`. Closing or activating requires `approved:true`. |
| `close_edge`, `restore_edge` | `edge_id:"flow:1"`, `approved:true`. Restoration recovers the edge's status before closure. |
| `set_parameter` | `node_id` for `PV`, `edge_id` for `Tflow`, `Tex`, or `WI`, plus `parameter`, `value`, `unit`, `bounds:[min,max]`, and `source`. `edit-source` supplies units. `WI` requires an existing completion. |

On an edited model, browse `/data/scene?project_id=...&model_version_id={child_model_id}&model={namespace}&view=network|units|contacts`. The `model` key can be omitted for an edited version. Pass `node` to `units` and `edge` to `contacts`. Pass `format=ndg1` for the V1 binary scene. `/data/node`, `/data/nodes`, `/data/edge`, `/data/edges`, `/data/ownership`, `/data/voxel`, `/data/contact`, `/data/face`, and `/data/model` use the same version selector. Use `id` for object queries and `il`, `xl`, `k` for voxel queries. Viewer coordinates are `[XL,IL,k]`; each picked layer has the version ID as its namespace. Use `edit-source` to find the namespace and head for subsequent edits.

Instantiate `ModelEdits(store)` in the application, call `dispatch(method, path, q, b)` before legacy routing, and call `scene_dispatch(path, q)` for GET `/data/*` requests before datahub fallback. Both return `None` for routes they do not handle. `scene_dispatch` returns V1 JSON-ready objects. The app handles `format=ndg1` via `server.wire.encode_scene` as with V1. `openapi(add)` registers the edit routes. `Fault` uses the existing HTTP error envelope.

## Source and version behavior

- The `yingmai-static` project model and seeded copies expose three read-verified ROI sources (`central`, `fault_track`, `cave_peak`) in the `baseline` and `block16` partitions. The API verifies cached label and class SHA-256 digests, the node population and class lookup, and actual shared-face counts against the imported edge table. A partition namespace determines the meaning of its IDs. The child keeps that namespace and records its original datahub generation.
- Merge requires same-class owners connected through native voxel faces. Split accepts an explicit partition or an integer cut. Both retain the original mask of owned cells and the original class per cell. Unassigned voxels keep label `0`. The mapping retains assigned voxel counts by parent and child. Active and candidate voxels are included in the coverage totals.
- Repartitioning gives the new owners fresh IDs. Existing neighboring interfaces whose owner IDs change are remapped as candidates. If any contributing edge was closed, the remapped edge remains closed and restores to candidate for review. Changed edge parameters require a fresh source. Direct edges between new owners from the same split require a user to register and explicitly activate a candidate. Candidate edges use current shared native faces and follow the V1 flow/exchange class rules. Closing an edge preserves its geometry and evidence. A candidate node suppresses its incident edges in the active graph without changing their recorded status.
- Each preview hash binds a specific draft, revision, accepted operations, effects and base. Commit reruns the operations and requires the namespace head to match the draft's model and base hash. Transactions advancing different ROI or partition namespaces have independent heads. Older versions can be selected for inspection. Subsequent edits start from the namespace head. The audit actor is a supplied local label, with `local-operator` as the default.
- Annotations store a positive value, positive ordered bounds, the declared unit and a source reference. `PV` uses `m3` of pore volume. `Tflow`, `Tex` and `WI` use the intrinsic `m3` coefficient convention described in the V2 handoff. The API reports manual entries as `manual_unverified` and leaves calibrated fields null. Repartitioning an owner with a recorded PV entry requires a sourced per-cell allocation. All available ROIs lack registered completions, so `WI` yields `EDIT_COMPLETION`.
- Child graph and geometry queries use the immutable owner snapshot. Closed edges remain queryable. The network depicts the graph and the units and contacts views use native voxel surfaces and exact shared faces. Node and face attributes use the pinned original ROI data where available. Prior dynamic and derived views return `409 EDIT_RESULT_INVALIDATED` for an edited version. Job views, result manifests and artifact requests also reject an old result when the request binds it to a child with `model_version_id`. Existing V1 solver adapters require their registered model binding, and the edited child stays `index_only`.

## Project ZIP integration

Call `ModelEdits(store).export_members(project_id)`. It returns `{member_path: bytes}` for committed edits in that project. Write each pair using `ZipFile.writestr`. The four members under `model-edits/{child_model_id}/` are `manifest.json`, `audit.json`, `mappings.json`, and `snapshot.npz`. The snapshot has a little-endian `int32` owner grid in `[IL, XL, k]` order and UTF-8 graph records as a byte array. The manifest contains the file digest, the mapping and audit digests, and the original source references. Model edit registry metadata is stored in `v2_edit_drafts`, `v2_edit_versions`, and `v2_edit_heads`. Snapshot files are content-addressed under the workspace's `model-edits/snapshots/` directory. ZIP import/replay of these extensions requires its own transfer adapter.

## Blocked capabilities

Full-region editing and edits of unbound model records return an edit-source blocker. Missing inputs include checked per-cell PV allocation for affected owners, original well/completion geometry and a verified solver binding for edited versions. Geometry edits preserve the registered classification and use shared faces within the supplied ROI. Physical-ready certification, field simulation, automated edge discovery and physical reduction require separate adapters and evidence.
