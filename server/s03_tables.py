"""Normalize explicitly selected engineering tables against a project network."""

import csv
import io
from pathlib import Path
from tempfile import TemporaryDirectory

from .scientific_models import load_model
from .store import Fault, digest


def content(store, project, reference):
    if not isinstance(reference, dict) or set(reference) not in ({"text"}, {"asset_id"}):
        raise ValueError("请提供上传 CSV 或当前工程的资料编号")
    if "asset_id" in reference:
        asset = store.obj(reference["asset_id"], "assets", project)
        path = store.asset_path(asset)
        if asset.get("format") != "csv" or asset.get("status") != "validated" or digest(path) != asset["sha256"]:
            raise ValueError("工程资料未校验或摘要不匹配")
        value = path.read_text(encoding="utf-8-sig")
    else:
        value = reference["text"]
    if not isinstance(value, str) or not value.strip() or len(value.encode("utf8")) > 4 * 1024**2:
        raise ValueError("CSV 需为 UTF-8，且不超过 4 MiB")
    return value.lstrip("\ufeff")


def table_rows(value):
    reader = csv.DictReader(io.StringIO(value, newline=""))
    headers = reader.fieldnames or []
    if not headers or len(headers) != len(set(headers)) or any(not h for h in headers):
        raise ValueError("CSV 表头须完整且唯一")
    data = list(reader)
    if not data or any(None in row or None in row.values() for row in data):
        raise ValueError("CSV 缺少数据行或列数不一致")
    return data


def preview(store, body):
    from nodsim_integration.tables import day, make_schedule, observations, physics_tables

    project = body.get("project_id", "yingmai")
    model = store.obj(body.get("model_id"), "models", project)
    network = load_model(store, model)
    kind = body.get("kind")
    try:
        if kind == "physics":
            with TemporaryDirectory(prefix="nodsim-physics-") as temporary:
                sources = {}
                for name, reference in body["tables"].items():
                    if name not in {"pvt", "relperm", "initial"}:
                        raise ValueError("此物性表类型尚无转换接口")
                    value = content(store, project, reference)
                    table_rows(value)
                    path = Path(temporary) / (name + ".csv")
                    path.write_text(value, encoding="utf8")
                    sources[name] = path
                result = physics_tables(body["base"], sources, network)
            return {"data": result}
        records = table_rows(content(store, project, body["table"]))
        origin = body["origin"]
        if kind == "schedule":
            result = make_schedule(records, network, origin, body["end_date"])
            if model.get("scientific_type") == "s03_posterior" and body.get("future") is True:
                cutoff = model["history_end"]
                if any(day(row["date"], origin) < cutoff for row in records):
                    raise ValueError("预测 CSV 的事件必须位于历史截止日及之后")
                result["events"] = [event for event in result["events"] if event["day"] >= cutoff]
                if not result["events"] or result["events"][0]["day"] != cutoff:
                    raise ValueError("预测 CSV 首个事件须等于历史截止日")
            result["provenance"] = {"origin_date": origin, "end_date": body["end_date"], "format": "control_csv"}
        elif kind in {"production", "pressure"}:
            result = observations(records, kind, network, origin)
        else:
            raise ValueError("未知工程表类型")
        return {"data": result}
    except (ValueError, KeyError, TypeError, csv.Error) as error:
        raise Fault(422, "S03_TABLE", str(error)) from error
