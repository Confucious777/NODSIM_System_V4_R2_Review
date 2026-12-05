# NODSIM project ZIP import

`server.transfer.import_project(app, payload: bytes)` accepts a snapshot written by `Application.export`. It returns a project dictionary with the new `id` at the top level, in the same shape as `Store.project`. The caller supplies `app.s` and `app.worker`. Each call creates an independent project, including when a user imports the same archive twice or imports back into its original workspace. The HTTP caller can pass the raw body of `POST /api/v1/projects/import` with content type `application/zip`.

## What the copy preserves

| Export contents | Behavior in the new project |
| --- | --- |
| Project and registry | Preserves the name, description, active or archived status, timestamps, all six object collections, configuration values and version ancestry. The importer allocates fresh IDs and resolves typed references inside the snapshot, including nested asset lists, saved result selections, retry parents and job-produced model versions. |
| Uploaded engineering tables | Restores the exact original bytes, including BOM and line endings, into `blobs/<new-project>/<verified-sha256>`. The importer checks size and digest, runs the store's CSV validation again and compares the complete QC record. Equal bytes can share a blob within the new project. |
| Installed Yingmai baseline | Matches each handoff asset against the immutable local baseline by SHA-256, verifies the local file size and digest, and obtains its path from the installed record. The required scope, static model and synthetic model must also match. Each new copy gets the baseline IDs its adapters expect. |
| Terminal jobs | Preserves status, timestamps, attempts, context, configuration and available UTF-8 logs. The new requests carry the destination IDs and a fresh canonical request hash. Importing schedules zero jobs. |
| Published results | Verifies the request, installed input pins, manifest, registry descriptors and SHA-256 and length of every artifact. Restores every registered output of each supported engine. The download returns byte-identical data, including the original provenance receipt. The manifest contains the new job and model IDs. |
| Field gate | Checks every model's exported gate against the local gate rules. Field readiness stays false and each blocker survives the transfer. Synthetic readiness follows the validated model stage. |

**Download-only results.** In an imported project's result list, `download_only` is `true`, `source_role` is the original scientific role, and `role` is `download.<source_role>`. Use `source_role` for a display label and `download_url` for the file. The result manifest retains its original scientific roles. The distinct local roles keep result viewers and series selectors from opening uploaded CSVs or numerical arrays. A second export and import preserves this behavior and the original digests.

The provenance artifact keeps the original run IDs and request hash because those values describe the calculation that produced its immutable bytes. The destination request and manifest refer to the new catalog rows. Each imported successful job ID binds its new project to the verified provenance digest so that another transfer can check both records. ZIP contents carry no publisher signature. Hashes establish byte integrity and consistency with the installed baseline.

## Accepted archive and limits

The six required root files are `project.json`, `registry.json`, `jobs.json`, `artifacts.json`, `gate.json` and the generated `report.md`. The importer checks the report's project name and counts. Conditional members follow the exporter layout below.

```text
assets/<source-asset-id>.csv
runs/<source-job-id>/request.json
runs/<source-job-id>/worker.log
runs/<source-job-id>/published/result_manifest.json
runs/<source-job-id>/published/<registered-engine-output>
```

A successful job requires its matching request, manifest and complete set of output files. A cancelled job that never started may have no run directory. Each file must have exactly one registry or structural use. The importer constructs destination paths from local filenames, verified digests and generated IDs. A supplied asset `source_ref` is discarded.

| Limit | Maximum per import |
| --- | ---: |
| ZIP payload | 64 MiB |
| Expanded data | 128 MiB total, 32 MiB per file |
| Archive members | 2,048 regular files |
| Member path | 200 ASCII characters, 4 components, 96 characters per component |
| Catalog records | 8,192 including the project |
| Parsed JSON | 4 MiB per document, 48 nesting levels, 120,000 values |
| Engineering CSV | 4 MiB, 256 columns, plus the store's role-specific row and unit checks |
| Worker log and generated report | 4 MiB per log, 32 KiB for the report |

The reader accepts single-disk ZIP32 with stored or deflated members. It checks central and local headers, actual deflate boundaries and CRC. It rejects duplicate or case-colliding names, traversal, special files, links, extra members, unsupported ZIP features and unrecognized outputs. JSON metadata must be UTF-8 with unique keys and finite numbers. Uploaded result arrays and nested archives remain opaque download bytes.

`Fault.status` is 413 for byte, member or record budgets and 422 for malformed or unsupported snapshots. Active jobs, live process records, missing parents, unsupported reference types, contradictory gate claims and unknown engine or input contracts reject the entire import. The v1 exporter omits the SQLite event table and selects up to 500 job rows. Missing referenced jobs fail validation. An imported job receives one local import event. The exporter regenerates the human-readable report on each export.

## Publication and verification

Validation and file staging take place in a private directory on the destination workspace filesystem. One SQLite write transaction inserts the project, registry, jobs, artifacts and import events. All file directories move into fresh, checked destinations before commit. Readers can first discover the project at commit. A validation, file move or commit failure rolls back the catalog and removes directories created by that attempt. A process killed before commit can leave unreachable directories on disk. They have no catalog entries and restoring the same archive allocates new IDs.

Run the transfer tests from the system directory. They use independent temporary stores and an actual export of a completed `yingmai.static24` job.

```powershell
python -B -m unittest discover -s tests -p test_transfer.py -v
```