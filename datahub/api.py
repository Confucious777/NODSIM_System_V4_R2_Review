"""Server-independent dispatch for the fixed, read-only /data routes."""

from copy import deepcopy
from . import dynamic, graph, scenes, seismic, voxels
from .common import checked
from .store import current


def _model(db, q):
    return db.model(q.get("model", "full__block16"))


def _compare(db, q):
    model = _model(db, q)
    other = db.model(
        q.get("other", model["roi"] + ("__baseline" if model["block"] == 16 else "__block16"))
    )
    checked(model["bounds"] == other["bounds"], "Comparisons require the same ROI")
    return {
        "roi": model["roi"],
        "domain": "native_index",
        "kind": "geometric_block_comparison",
        "models": [deepcopy(model), deepcopy(other)],
        "measurement_tables": ["schur", "comparison", "errors"],
    }


ROUTES = {
    "/data/catalog": lambda db, q: db.catalog(),
    "/data/scene": scenes.scene,
    "/data/nodes": lambda db, q: graph.search(db, _model(db, q), q, "nodes"),
    "/data/edges": lambda db, q: graph.search(db, _model(db, q), q, "edges"),
    "/data/node": lambda db, q: graph.node(db, _model(db, q), q.get("id")),
    "/data/edge": lambda db, q: graph.edge(db, _model(db, q), q.get("id")),
    "/data/vtp": lambda db, q: db.export(_model(db, q)["source"], whole=True),
    "/data/slice": seismic.plane,
    "/data/volume-preview": seismic.preview_volume,
    "/data/attribute": lambda db, q: {
        **deepcopy(seismic.attribute(db, q)),
        "registration": deepcopy(db.meta["mapping"]),
        "metadata_source": "legacy/01_data_audit/grid_metadata.json",
    },
    "/data/histogram": seismic.histogram,
    "/data/point": seismic.point,
    "/data/model": lambda db, q: deepcopy(_model(db, q)),
    "/data/compare": _compare,
    "/data/ownership": lambda db, q: voxels.ownership(db, _model(db, q), q),
    "/data/voxel": lambda db, q: voxels.voxel(db, _model(db, q), q),
    "/data/face": lambda db, q: voxels.face_detail(db, _model(db, q), q),
    "/data/contact": lambda db, q: voxels.contact(db, _model(db, q), q),
    "/data/dynamic": dynamic.dynamic,
    "/data/series": lambda db, q: dynamic.read_table(db, q, True),
    "/data/measurements": lambda db, q: dynamic.read_table(db, q, False),
    "/data/sources": lambda db, q: db.sources(q),
    "/data/export": lambda db, q: db.export(q.get("id"), q.get("offset"), q.get("length")),
}


def dispatch(path, query):
    """Return JSON-ready data or (bytes, MIME). Unknown paths intentionally raise KeyError."""
    handler = ROUTES[path]
    checked(
        isinstance(query, dict)
        and all(isinstance(k, str) and isinstance(v, str) for k, v in query.items()),
        "Expected a flat dict of query strings",
    )
    return handler(current(), query)
