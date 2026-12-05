"""Read versioned Seismic-NODSIM outputs using the published scientific axes."""

import csv
from itertools import groupby

import numpy as np

from core.io import read_json, sha256
from . import scientific_models
from .result_view import shape_points, typed_csv
from .scientific_arrays import (
    FIELDS, PHASES, SATURATION_TOLERANCE, display_field, displayed_flux,
    inventory_fields, playback_arrays, real_array, require, time_axis,
)
from .store import Fault

COLORS = {"flow": "#C18B5B", "exchange": "#5C9BB8", "completion": "#8260A3", "track": "#3C5488"}


def network_scene(net, namespace, *, values=None, scale=None, field=None, tracks=None):
    details, layers = {}, []
    coords = {node["id"]: node["xyz"] for node in net["nodes"]}
    for role in sorted({node["role"] for node in net["nodes"]}):
        ids = [node["id"] for node in net["nodes"] if node["role"] == role]
        layers.append(shape_points(np.asarray([coords[i] for i in ids]), role, np.asarray(ids), namespace,
                                   np.asarray([values[i] for i in ids], dtype=float) if values is not None else None, scale))
    for node in net["nodes"]:
        details[str(node["id"])] = node if values is None else {**node, field: values[node["id"]]}
    def line_layer(name, records):
        if records:
            layers.append({"name": name, "kind": name, "namespace": namespace, "primitive": "lines",
                           "ids": [r[0] for r in records], "xyz": [v for _, pair in records for point in pair for v in point],
                           "color": COLORS[name]})
    for kind, key in (("flow", "Tflow"), ("exchange", "Tex")):
        records = []
        for edge in net["links"]:
            if edge[key] <= 0:
                continue
            identifier = f'{kind}:{edge["a"]}:{edge["b"]}'
            details[identifier] = {"type": kind, "link_key": f'{edge["a"]}:{edge["b"]}', **edge}
            records.append((identifier, (coords[edge["a"]], coords[edge["b"]])))
        line_layer(kind, records)
    well_points, well_ids, connections = [], [], []
    for completion in net["completions"]:
        identifier = completion["id"]
        connections.append((identifier, (completion["xyz_in"], completion["xyz_out"])))
        details[identifier] = completion
        well = completion["well"]
        if well not in well_ids:
            well_ids.append(well)
            well_points.append(completion["xyz_in"])
            details[well] = {"well": well, "marker": "首个登记完井点", "xyz": completion["xyz_in"]}
    line_layer("completion", connections)
    if well_ids:
        layers.append(shape_points(np.asarray(well_points), "W · 井", np.asarray(well_ids), namespace))
    if tracks:
        tracks_in_domain = []
        for well, rows in groupby(sorted(tracks, key=lambda a: (a["well"], float(a["md_deck"]))), key=lambda a: a["well"]):
            if well not in well_ids:
                continue
            # The frozen trajectory is displayed over the reservoir depth range; its full range remains downloadable.
            top = min(v[2] for v in coords.values()) - 250
            bottom = max(v[2] for v in coords.values()) + 250
            points = [[float(r[f"{k}_deck"]) for k in "xyz"] for r in rows]
            for i, (a, b) in enumerate(zip(points, points[1:])):
                if min(a[2], b[2]) > bottom or max(a[2], b[2]) < top:
                    continue
                identifier = f"轨迹:{well}:{i}"
                tracks_in_domain.append((identifier, (a, b)))
                details[identifier] = {"well": well, "start": a, "end": b, "coordinate_status": net["coordinate_status"]}
        line_layer("track", tracks_in_domain)
    return {"domain": "nominal_m", "zMode": "native-k", "axes": ["X (m)", "Y (m)", "Z (m)"],
            "counts": scientific_models.network_counts(net), "layers": layers, "source": namespace,
            "model": namespace, "view": field or "seismic_network"}, details


def model_view(store, model_id, query):
    model = store.obj(model_id, "models", query.get("project_id", "yingmai"))
    net = scientific_models.load_model(store, model)
    if query.get("detail") == "completion_source":
        from .completion_trace import completion_trace

        return completion_trace(store, model, net, query.get("id"))
    if query.get("detail") == "connection_source":
        from .connection_trace import connection_trace

        return connection_trace(store, model, net, query)
    tracks = None
    if "well_trajectory" in model.get("artifact_bindings", {}):
        path = scientific_models.artifact_path(store, model, "well_trajectory")
        with path.open(encoding="utf-8-sig", newline="") as stream:
            tracks = list(csv.DictReader(stream))
        if tracks and "md" in tracks[0] and "md_deck" not in tracks[0]:
            tracks = [{"well": row["well"], **{f"{name}_deck": row[name] for name in ("md","x","y","z")}}
                      for row in tracks]
    scene, objects = network_scene(net, model_id, tracks=tracks)
    if "id" in query:
        key = query["id"]
        if key not in objects:
            raise Fault(404, "SCIENTIFIC_OBJECT", "科学对象编号不存在")
        obj = objects[key]
        if isinstance(obj.get("id"), int) and "source_mapping" in model.get("artifact_bindings", {}):
            mapping_path = scientific_models.artifact_path(store, model, "source_mapping")
            with np.load(mapping_path, allow_pickle=False) as mapping:
                owned = np.flatnonzero(mapping["owner"] == obj["id"])
                voxel_key = "source_voxels" if "source_voxels" in mapping else "voxels"
                patch_key = "geometry_patch" if "geometry_patch" in mapping else "patch"
                obj = {**obj, "source_ownership": {"geometry_patches": len(owned),
                    "source_voxels": int(mapping[voxel_key][owned].sum()),
                    "examples": mapping[patch_key][owned[:24]].tolist(),
                    "mapping_sha256": model["artifact_bindings"]["source_mapping"]["sha256"]}}
        if isinstance(obj.get("id"), int) and "tn_node_initial" in model.get("artifact_bindings", {}):
            path = scientific_models.artifact_path(store, model, "tn_node_initial")
            projection = next(row for row in typed_csv(path) if row["node_id"] == obj["id"])
            obj = {**obj, "tn_initial_projection": projection}
        return {"model_id": model_id, "object": obj, "coordinate_domain": "nominal_m"}
    return {"model": model, "scene": scene, "objects": objects}


def finite(value):
    return float(value) if np.isfinite(value) else None


def oil_inventory_view(job, files, axes, arrays, query):
    if job['engine_id'] not in {
        'seismic_nodsim.tn_forward', 'seismic_nodsim.s03_forward', 'seismic_nodsim.s03_future',
        'seismic_nodsim.blackoil60', 'seismic_nodsim.posterior96',
    } or job['status'] != 'succeeded':
        raise Fault(409, 'SCIENTIFIC_VIEW', '请选择已发布的黑油正演或预测任务')
    days, pore_volume, stock, saturation, ranges = inventory_fields(arrays, axes)
    try:
        step = int(query.get('step', len(days) - 1))
        if not 0 <= step < len(days):
            raise ValueError()
    except (ValueError, TypeError) as error:
        raise Fault(422, 'SCIENTIFIC_STEP', '时间步越界') from error
    network = read_json(files['solver_network'])
    nodes = network['nodes']
    if [node['id'] for node in nodes] != axes['node_ids']:
        raise Fault(409, 'SCIENTIFIC_VIEW', '库存与计算数组轴不一致')
    amounts = stock[step]
    rows = [{'id': node['id'], 'medium': node['medium'], 'pv_m3': finite(volume),
             'oil_component_sm3': finite(amount), 'oil_saturation': finite(fraction)}
            for node, volume, amount, fraction in zip(nodes, pore_volume[step], amounts, saturation[step])]
    scene, _ = network_scene(network, job['model_id'])
    scene['source'] = job['id']
    return {'job_id': job['id'], 'model_id': job['model_id'], 'data_kind': job['request'].get('data_kind'),
            'step': step, 'day': float(days[step]), 'times': days.tolist(), 'rows': rows, 'scene': scene,
            'total_oil_component_sm3': finite(amounts.sum()), 'ranges': ranges, 'array_source': files['solver_arrays'].name,
            'network_sha256': axes['network_sha256'], 'volume_reference': 'surface'}


def job_view(app, job, files, query):
    if "solver_axes" not in files:
        raise Fault(409, "SCIENTIFIC_VIEW", "此任务没有已登记的 S02 数组轴")
    view = query.get("scientific")
    axes = read_json(files["solver_axes"])
    if sha256(files["solver_network"]) != axes["network_sha256"]:
        raise Fault(409, "SCIENTIFIC_VIEW", "计算网络与数组轴的摘要不一致")
    status = read_json(files["solver_status"])
    cutoff = None
    if job["engine_id"] == "seismic_nodsim.s03_future":
        parent = app.s.obj(job["model_id"], "models", job["project_id"])
        cutoff = parent.get("history_end")
    if view == "history_health":
        from .history_review import ensemble_health

        if "history_audit" not in files:
            raise Fault(409, "SCIENTIFIC_VIEW", "此任务没有已发布的拟合集合审计")
        return ensemble_health(job, read_json(files["history_audit"]))
    if view == "history_iterations":
        from .history_plot import history_iteration_payload

        if not {"history_ensembles", "history_audit"}.issubset(files):
            raise Fault(409, "SCIENTIFIC_VIEW", "此任务没有已发布的逐轮集合响应")
        well = query.get("well")
        if well not in axes["well_names"]:
            raise Fault(422, "SCIENTIFIC_WELL", "该井不在任务数组轴")
        tokens = query.get("rows", "").split(",")
        if len(tokens) not in (1, 2) or any(len(token) > 10 or not token.isascii() or not token.isdecimal() for token in tokens):
            raise Fault(422, "SCIENTIFIC_OBSERVATION", "请按原始编号选择一条观测或一对同窗油水观测")
        identity = [int(token) for token in tokens]
        source = next(record for record in app.worker.artifacts(jid=job["id"]) if record["role"] == "history_ensembles")
        array_path = files["history_ensembles"]
        if not array_path.is_file() or sha256(array_path) != source["sha256"]:
            raise Fault(409, "SCIENTIFIC_VIEW", "逐轮集合文件与登记摘要不一致")
        training = [r for r in read_json(files["history_audit"])["observations"] if r["status"] == "used"]
        try:
            with np.load(array_path, allow_pickle=False) as history:
                result = history_iteration_payload(training, history["history_response"], well, identity)
        except (ValueError, KeyError) as exc:
            raise Fault(409, "SCIENTIFIC_VIEW", str(exc)) from exc
        return {"job_id": job["id"], "model_id": job["model_id"], "array_source": files["history_ensembles"].name,
                "array_sha256": source["sha256"], **result}
    if view == "history_members":
        if not {"history_ensembles", "history_audit", "forecast_responses"}.issubset(files):
            raise Fault(409, "SCIENTIFIC_VIEW", "此任务没有已发布的 ES-MDA 集合响应")
        from .history_plot import history_plot_payload

        well = query.get("well")
        if well not in axes["well_names"]:
            raise Fault(422, "SCIENTIFIC_WELL", "该井不在任务数组轴")
        training = [r for r in read_json(files["history_audit"])["observations"] if r["status"] == "used"]
        with np.load(files["history_ensembles"], allow_pickle=False) as history:
            rounds = history["history_response"]
        forecast = None
        if "forecast_ensemble_responses" in files:
            with np.load(files["forecast_ensemble_responses"], allow_pickle=False) as responses:
                forecast = responses["posterior"]
        try:
            rows = typed_csv(files["forecast_responses"], text_fields=("location",))
            result = history_plot_payload(rows, training, rounds, forecast, well)
        except ValueError as exc:
            raise Fault(409, "SCIENTIFIC_VIEW", str(exc)) from exc
        return {"job_id": job["id"], **result}
    if view == "history":
        if "forecast_responses" not in files:
            raise Fault(409, "SCIENTIFIC_VIEW", "该任务没有历史拟合与留出成果")
        with np.load(files["history_ensembles"], allow_pickle=False) as ensemble:
            bands = {key: np.percentile(ensemble[key], [5, 50, 95], axis=0).tolist() for key in ("prior", "posterior")}
        return {"job_id": job["id"], "model_id": job["model_id"], "summary": read_json(files["forecast_summary"]),
                "audit": read_json(files["history_audit"])["iterations"], "axes": axes,
                "groups": read_json(files["active_groups"]), "bands": bands,
                "sensitivity": read_json(files["sensitivity_screen"])["groups"],
                "observations": typed_csv(files["observations_audit"]),
                "errors": typed_csv(files["per_well_error"]), "rows": typed_csv(files["forecast_responses"])}
    source = files["solver_arrays"]
    archive = playback_arrays(source) if view == "dynamic" else np.load(source, allow_pickle=False)
    with archive as arrays:
        if view == "oil_inventory":
            return oil_inventory_view(job, files, axes, arrays, query)
        if view == "initial_inventory":
            days = time_axis(arrays)
            ids = axes.get('node_ids')
            require(isinstance(ids, list) and ids and all(type(node) is int for node in ids)
                    and len(ids) == len(set(ids)), '初始存量节点编号无效')
            require(axes.get('components') == PHASES, '初始存量组分轴不一致')
            shape = (len(days), len(ids))
            pore_volume = real_array(arrays, 'pv', shape)[0].astype(float)
            concentration = real_array(arrays, 'component_concentration', (*shape, len(PHASES)))[0].astype(float)
            volumes = pore_volume[:, None] * concentration
            require(np.isfinite(volumes).all() and (pore_volume >= 0).all() and (concentration >= 0).all(),
                    '初始存量的孔隙体积或组分浓度无效')
            result = {
                'job_id': job['id'], 'model_id': job['model_id'], 'step': 0, 'day': float(days[0]),
                'rows': [{'id': node, **dict(zip(PHASES, values.tolist()))} for node, values in zip(ids, volumes)],
                'total_sm3': dict(zip(PHASES, volumes.sum(axis=0).tolist())), 'array_source': files['solver_arrays'].name,
                'volume_reference': 'surface', 'unit': 'sm³', 'network_sha256': axes['network_sha256'],
            }
            if query.get('include_state') == '1':
                require(axes.get('phases') == PHASES, '初始饱和度相态轴不一致')
                pressure = real_array(arrays, 'pressure', shape)[0]
                saturation = real_array(arrays, 'saturation', (*shape, len(PHASES)))[0]
                present = saturation[np.isfinite(saturation)]
                tolerance = SATURATION_TOLERANCE
                sums = np.nansum(saturation, axis=1)
                complete = np.isfinite(saturation).all(axis=1)
                require((pressure[np.isfinite(pressure)] > 0).all(), '初始压力须为正值')
                require(((present >= -tolerance) & (present <= 1+tolerance)).all()
                        and (sums <= 1+tolerance).all() and (np.abs(sums[complete]-1) <= tolerance).all(),
                        '初始三相饱和度无效或不闭合')
                result['state_rows'] = [dict(id=node, pressure_MPa=finite(p), pv_m3=float(pv),
                                             sw=finite(row[0]), so=finite(row[1]), sg=finite(row[2]))
                                        for node,p,pv,row in zip(ids,pressure,pore_volume,saturation)]
            return result
        if view == "engineering_history":
            if job["engine_id"] != "seismic_nodsim.tn_forward" or status.get("status") != "success":
                raise Fault(409, "SCIENTIFIC_VIEW", "当前任务没有已发布的工程历史统计")
            from .research_history import history_statistics

            network = read_json(files["solver_network"])
            if [node["id"] for node in network["nodes"]] != axes["node_ids"] or not np.array_equal(
                arrays["edge_index"], axes["edge_endpoints"]
            ):
                raise Fault(409, "SCIENTIFIC_VIEW", "工程历史统计与计算数组轴不一致")
            data = history_statistics(network, arrays)
            if data["final_day"] != status["metrics"]["final_day"]:
                raise Fault(409, "SCIENTIFIC_VIEW", "工程历史截止时间与发布记录不一致")
            return {
                "job_id": job["id"], "model_id": job["model_id"], "engine_id": job["engine_id"],
                "scope": "published_engineering_history", "volume_reference": "surface", "unit": "sm³",
                "array_source": files["solver_arrays"].name, "network_sha256": axes["network_sha256"], **data,
            }
        if view == "node_series":
            node_id = query.get("node")
            node_keys = list(map(str, axes["node_ids"]))
            if node_id not in node_keys:
                raise Fault(422, "SCIENTIFIC_NODE", "该储集单元不在任务数组轴")
            column = node_keys.index(node_id)
            field = query.get("field", "pressure")
            if field not in FIELDS:
                raise Fault(422, "SCIENTIFIC_FIELD", "未知动态字段")
            days, data, unit, _ = display_field(arrays, axes, field)
            values = data[:, column]
            indices = np.linspace(0, len(days)-1, min(360, len(days)), dtype=int)
            return {"job_id": job["id"], "model_id": job["model_id"], "node_id": node_id,
                    "field": field, "unit": unit, "network_sha256": axes["network_sha256"],
                    "step_count": len(days), "rows": [
                        {"step": int(i), "day": float(days[i]), "value": finite(values[i])} for i in indices
                    ]}
        if view == "forward":
            well = query.get("well", axes["well_names"][0])
            if well not in axes["well_names"]:
                raise Fault(422, "SCIENTIFIC_WELL", "该井不在任务数组轴")
            index = axes["well_names"].index(well)
            perfs = [i for i, w in enumerate(axes["completion_wells"]) if w == well]
            phase = arrays["completion_phase_rate"][:, perfs, :].sum(axis=1)
            dt = arrays["dt"][:, None]
            produced = np.cumsum(np.maximum(-phase, 0) * dt, axis=0)
            injected = np.cumsum(np.maximum(phase, 0) * dt, axis=0)
            times, modes = arrays["day"], arrays["well_mode"][:, index]
            bottom = arrays["well_bhp"][:, index]
            rows = [{"day": float(t), "bhp": finite(bottom[i]), "mode": str(modes[i]),
                     **{p: finite(phase[i, j]) for j, p in enumerate(PHASES)},
                     **{p + "_produced": float(produced[i, j]) for j, p in enumerate(PHASES)},
                     **{p + "_injected": float(injected[i, j]) for j, p in enumerate(PHASES)}} for i, t in enumerate(times)]
            step_arrays = [arrays[k][-128:] for k in ("day", "dt", "iterations", "local_residual", "saturation_closure", "relative_balance")]
            steps = [{"day": float(day), "dt": float(delta), "iterations": int(iterations),
                      "residual": float(residual), "closure": float(closure), "relative_balance": balance.tolist()}
                     for day, delta, iterations, residual, closure, balance in zip(*step_arrays)]
            schedule = read_json(files["schedule_input"])
            if len(schedule["events"]) > 128:
                schedule = {**schedule, "event_count": len(schedule["events"]), "preview": True,
                            "events": schedule["events"][:24] + schedule["events"][-24:]}
            attempts = status["attempts"]
            return {"job_id": job["id"], "model_id": job["model_id"], "engine_id": job["engine_id"], "axes": axes,
                    "well": well, "rows": rows, "steps": steps, "step_count": len(times),
                    "attempts": attempts[-128:], "attempt_count": len(attempts),
                    "metrics": status["metrics"], "history_end": cutoff, "schedule": schedule}
        if view != "dynamic":
            raise Fault(422, "SCIENTIFIC_VIEW", "未知成果视图")
        field = query.get("field", "pressure")
        if field not in FIELDS:
            raise Fault(422, "SCIENTIFIC_FIELD", "未知动态字段")
        days, array, unit, scale = display_field(arrays, axes, field)
        try:
            index = int(query.get("step", "0"))
            if not 0 <= index < len(days):
                raise ValueError()
        except (ValueError, TypeError) as error:
            raise Fault(422, "SCIENTIFIC_STEP", "时间步越界") from error
        net = read_json(files["solver_network"])
        flux = displayed_flux(arrays, axes, net, len(days), index)
        values = [finite(value) for value in array[index]]
        missing = values.count(None)
        scene, objects = network_scene(net, job["model_id"], values=values, scale=scale, field=field)
        scene["legend"] = {"label": field, "unit": unit, "min": scale[0], "max": scale[1],
                           "stops": ["#283E65", "#497BA5", "#4EADA7", "#BED6A0", "#EBCB75"]}
        scene['legend']['missing_count'] = missing
        edge_rate = flux['edge_phase_rate']
        exchanges = flux['exchange_phase_rate']
        completion_rate = flux['completion_phase_rate']
        well_bhp = flux['well_bhp']
        well_rate = flux['well_rate']
        for i, (a, b) in enumerate(axes["edge_endpoints"]):
            exchange = exchanges[i]
            for kind, values in (("exchange", exchange), ("flow", edge_rate[i] - exchange)):
                identifier = f"{kind}:{a}:{b}"
                if identifier in objects:
                    objects[identifier]["phase_rate_sm3_d"] = dict(zip(PHASES, map(finite, values)))
        for i, identifier in enumerate(axes["completion_ids"]):
            objects[identifier]["phase_rate_sm3_d"] = dict(zip(PHASES, map(finite, completion_rate[i])))
        for i, well in enumerate(axes["well_names"]):
            if well in objects:
                objects[well]["bhp_mpa"] = finite(well_bhp[i])
                objects[well]["component_rate_sm3_d"] = dict(zip(PHASES, map(finite, well_rate[i])))
        return {"job_id": job["id"], "model_id": job["model_id"], "scene": scene, "objects": objects,
                "times": days.tolist(), "step": index, "unit": unit, "range": scale, "field": field,
                "missing_count": missing,
                "network_sha256": axes["network_sha256"], "history_end": cutoff}
