"""Normalize Yingmai deck properties with provenance, without claiming field calibration."""

from collections import defaultdict
from pathlib import Path
import math
import re
import struct

import numpy as np

NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][+-]?\d+)?\Z")


def blocks(path, requested):
    groups = defaultdict(list)
    keyword = None
    table = 0
    for line_no, raw in enumerate(Path(path).read_text(encoding="utf-8-sig", errors="replace").splitlines(), 1):
        line = raw.split("--", 1)[0].strip()
        if not line:
            continue
        if re.fullmatch(r"[A-Z][A-Z_0-9]+", line):
            keyword = line if line in requested else None
            table = 0
            continue
        if not keyword:
            continue
        values = line.replace("/", "").split()
        if not values:
            table += int("/" in line)
            continue
        if not all(NUMBER.fullmatch(token) for token in values):
            raise ValueError(f"Unsupported data at {Path(path).name}:{line_no}")
        entry = [float(v.replace("D", "E").replace("d", "e")) for v in values]
        if not all(math.isfinite(v) for v in entry):
            raise ValueError(f"Non-finite data at {Path(path).name}:{line_no}")
        groups[keyword].append((table + 1, line_no, entry))
        table += int("/" in line)
    return groups


def normalized_deck(include):
    include = Path(include)
    names = {"PVT": ("PVDO", "PVDG", "PVTW", "DENSITY"), "RP": ("SWOF", "SGOF"),
             "PROPS": ("ROCK", "STCOND"), "SOLUTION": ("EQUIL", "RSVD")}
    data = {}
    for suffix, keywords in names.items():
        path = include / f"2-8_{suffix}.inc"
        parsed = blocks(path, keywords)
        for keyword in keywords:
            if not parsed.get(keyword):
                raise ValueError(f"Missing {keyword} in {path.name}")
            data[keyword] = (path.name, parsed[keyword])
    pvt, relperm, equilibrium = [], [], []
    for kind in ("PVDO", "PVDG"):
        path, rows = data[kind]
        previous = -1
        for table, line, (pressure, B, mu) in rows:
            if pressure <= previous or min(B, mu) <= 0:
                raise ValueError(f"Invalid {kind} pressure order or property")
            previous = pressure
            pvt.append(dict(keyword=kind, source=path, line=line, pressure_bar=pressure,
                            pressure_MPa=pressure/10, formation_volume_factor=B, viscosity_cP=mu))
    rows_by_table = defaultdict(list)
    for kind in ("SWOF", "SGOF"):
        path, rows = data[kind]
        for table, line, (sat, kr_displacer, kr_oil, pc) in rows:
            record = dict(keyword=kind, table=table, line=line, source=path, saturation=sat,
                          kr_displacing=kr_displacer, kr_oil=kr_oil, pc_bar=pc, pc_MPa=pc/10)
            rows_by_table[(kind, table)].append(record)
            relperm.append(record)
    qc = []
    for (kind, table), rows in rows_by_table.items():
        axis = np.array([r["saturation"] for r in rows])
        kr = np.array([[r["kr_displacing"], r["kr_oil"]] for r in rows])
        qc.append(dict(keyword=kind, table=table, n=len(rows), saturation_min=float(axis.min()),
                       saturation_max=float(axis.max()), axis_increasing=bool((np.diff(axis)>0).all()),
                       kr_in_unit_range=bool(((kr>=0)&(kr<=1)).all()),
                       pc_max_MPa=max(r['pc_MPa'] for r in rows), medium_assignment="unknown"))
    path, rows = data["EQUIL"]
    for region, line, v in rows:
        equilibrium.append(dict(region=region, source=path, line=line, datum_depth_deck_m=v[0], datum_pressure_bar=v[1],
                                datum_pressure_MPa=v[1]/10, fwl_deck_m=v[2], pcow_MPa=v[3]/10,
                                goc_deck_m=v[4], pcgo_MPa=v[5]/10, network_zone="unassigned"))
    w = data["PVTW"][1][0][2]
    density = data["DENSITY"][1][0][2]
    rock = data["ROCK"][1][0][2]
    conditions = data["STCOND"][1][0][2]
    physical = {"source_class": "engineering_deck_input", "solver_input_ready": False,
                "water": dict(reference_pressure_MPa=w[0]/10, B=w[1], compressibility_per_MPa=w[2]*10, viscosity_cP=w[3]),
                "surface_density_kg_m3": dict(zip(("oil", "water", "gas"), density)),
                "rock": dict(reference_pressure_MPa=rock[0]/10, compressibility_per_MPa=rock[1]*10),
                "surface_conditions_deck": {"temperature_degC": conditions[0], "pressure_bar": conditions[1]},
                "rsvd_deck": [v for _, _, v in data["RSVD"][1]],
                "pvdo_pvdg_mapping": "pressure-only dead-fluid engineering tables",
                "relperm_ingestion": "SWOF and SGOF preserved, region assignment and table-law or approved Corey calibration pending",
                "initial_state": {"pressure_MPa": None, "sw": None, "so": None, "sg": None,
                                  "component_inventory": None, "stock_tank_ooip": None}}
    return pvt, relperm, qc, equilibrium, physical


def pressure_only_pvt_candidate(rows, engineering):
    """Use the deck's PVDO/PVDG as constant-composition branches for table evaluation."""
    oil = [r for r in rows if r["keyword"] == "PVDO"]
    gas = [r for r in rows if r["keyword"] == "PVDG"]
    water, densities = (engineering[key] for key in ("water", "surface_density_kg_m3"))
    return {"disgas": False, "vapoil": False, "pvt_tables": {
        "oil": [{"rs": 0.0, "p_MPa": [r["pressure_MPa"] for r in oil],
                 "B": [r["formation_volume_factor"] for r in oil], "mu_cP": [r["viscosity_cP"] for r in oil]}],
        "gas": [{"p_MPa": r["pressure_MPa"], "rv": [0.0], "B": [r["formation_volume_factor"]],
                 "mu_cP": [r["viscosity_cP"]]} for r in gas],
        "water": {"reference_pressure_mpa": water["reference_pressure_MPa"],
                  "formation_volume_factor": water["B"], "compressibility_per_mpa": water["compressibility_per_MPa"],
                  "viscosity_cp": water["viscosity_cP"]},
        "densities": {"rho_o_sc": densities["oil"], "rho_w_sc": densities["water"], "rho_g_sc": densities["gas"]}}}


def segy_headers(path, traces, samples):
    records = []
    with Path(path).open("rb") as stream:
        header = stream.read(3600)
        sample_interval, samples_in_header, encoding = (struct.unpack_from(">H", header, i)[0] for i in (3216,3220,3224))
        measurement_system = struct.unpack_from(">h", header, 3254)[0]
        if samples_in_header != samples or encoding != 1:
            raise ValueError(f"Unexpected binary header for {path.name}")
        for index in (0, traces//2, traces-1):
            stream.seek(3600 + index*(240+4*samples))
            trace = stream.read(240)
            scalar = struct.unpack_from(">h",trace,70)[0]
            factor = 1/abs(scalar) if scalar < 0 else (scalar or 1)
            x, y, il, xl = struct.unpack_from(">iiii", trace, 180)
            records.append(dict(file=path.name, trace_index=index, binary_interval_raw=sample_interval,
                binary_measurement_system=measurement_system, xy_scalar=scalar, xy_units_code=struct.unpack_from(">h",trace,88)[0],
                delay_raw=struct.unpack_from(">h",trace,108)[0], trace_interval_raw=struct.unpack_from(">H",trace,116)[0],
                inline=il,crossline=xl,cdp_x_scaled=x*factor,cdp_y_scaled=y*factor,physical_domain="unconfirmed"))
    return records


def readiness(evidence, operation):
    requirements = ["geometry_identity", "crs_and_vertical_datum", "completion_registration", "network_physics",
                    "pvt_relperm_and_initial_state", "controls_and_boundaries"]
    if operation == "history_match":
        requirements.append("independent_observations")
    accepted = {"verified", "approved_engineering_prior"}
    blockers = []
    for key in requirements:
        item = evidence.get(key, {})
        allowed = accepted if key == "network_physics" else {"verified"}
        if item.get("status") not in allowed or not item.get("source"):
            blockers.append({"code": key,"reason": item.get("reason", "缺少可核验资料及来源"),
                             "status": item.get("status", "missing")})
    return {"ready": not blockers, "blockers": blockers}
