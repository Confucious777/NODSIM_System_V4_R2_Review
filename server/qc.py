"""Engineering table schemas. All quantities are stored in the unit declared by the importer."""

import csv
import io
import math
from collections import defaultdict

# Column order is conventional; headers are matched by name. Required units are explicit.
SCHEMAS = {
    "trajectory": ("well md x y z", ["m", "ft"]),
    "completion": ("well top bottom", ["m", "ft"]),
    "production": ("well time oil water gas", ["m3/d", "m³/d"]),
    "injection": ("well time rate", ["m3/d", "m³/d"]),
    "pvt": ("pressure bo mu", ["MPa,1,mPa.s", "bar,1,cP"]),
    "relperm": ("sw krw kro", ["1", "fraction"]),
    "schedule": ("well time control target", ["m3/d", "MPa"]),
    "observation": ("well time value", ["MPa", "bar", "m3/d"]),
    "registration": ("il xl x y", ["m", "ft"]),
    "initial_state": ("node_id pressure sw sg", ["MPa,1,1"]),
}
ALIASES = {
    "井名": "well",
    "井号": "well",
    "测深": "md",
    "时间": "time",
    "压力": "pressure",
    "相对渗透率": "relperm",
    "井轨迹": "trajectory",
    "完井": "completion",
    "生产": "production",
    "注入": "injection",
}


def validate_csv(role, unit, content):
    role = ALIASES.get(role, role)
    if role not in SCHEMAS:
        raise ValueError("未知资料角色，可用 " + ", ".join(SCHEMAS))
    fields, units = SCHEMAS[role]
    if unit not in units:
        raise ValueError("单位应为 " + " / ".join(units))
    required = fields.split()
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
    actual = [
        ALIASES.get(c.strip().lower(), c.strip().lower())
        for c in reader.fieldnames or []
    ]
    if len(set(actual)) != len(actual) or set(required) - set(actual):
        raise ValueError("表头必须包含 " + ",".join(required))
    reader.fieldnames = actual
    count = 0
    missing = defaultdict(int)
    last = {}
    dynamic_times = set()
    for i, row in enumerate(reader, 2):
        if i > 100002:
            raise ValueError("单次导入最多十万行")
        if None in row or any(v is None for v in row.values()):
            raise ValueError(f"第 {i} 行字段数不符")
        vals = {}
        for k in required:
            raw = row[k].strip()
            if k in ("well", "control", "time"):
                if not raw:
                    raise ValueError(f"第 {i} 行缺少 {k}")
                continue
            if not raw and role in ("production", "observation", "injection"):
                missing[k] += 1
                continue
            try:
                v = float(raw)
            except ValueError:
                raise ValueError(f"第 {i} 行 {k} 应为数值") from None
            if not math.isfinite(v):
                raise ValueError(f"第 {i} 行 {k} 必须是有限数")
            if k in ("sw", "sg", "krw", "kro") and not 0 <= v <= 1:
                raise ValueError(f"第 {i} 行 {k} 超出 [0,1]")
            if k in ("bo", "mu") and v <= 0:
                raise ValueError(f"第 {i} 行 {k} 应大于零")
            if k == "node_id" and (not v.is_integer() or v < 0):
                raise ValueError(f"第 {i} 行单元 ID 无效")
            vals[k] = v
        if role in ('production', 'injection'):
            key = row['well'].strip(), row['time'].strip()
            if key in dynamic_times:
                raise ValueError(f'第 {i} 行重复登记同一井和时间：{key[0]} / {key[1]}')
            dynamic_times.add(key)
        if role == "completion" and vals["bottom"] < vals["top"]:
            raise ValueError(f"第 {i} 行完井底界小于顶界")
        if role == "initial_state" and vals["sw"] + vals["sg"] > 1 + 1e-10:
            raise ValueError(f"第 {i} 行饱和度闭合失败")
        if role == "trajectory":
            well = row["well"]
            md = vals["md"]
            if well in last and md <= last[well]:
                raise ValueError(f"第 {i} 行同井 MD 应递增")
            last[well] = md
        count += 1
    if not count:
        raise ValueError("表格只有表头，请提供至少一条记录")
    return {
        "status": "validated",
        "rows": count,
        "columns": actual,
        "unit": unit,
        "missing": dict(missing),
        "role": role,
        "physical_review": "待工程复核",
    }
