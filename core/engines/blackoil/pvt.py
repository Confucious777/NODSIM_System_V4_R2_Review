"""Black-oil PVT tables and a focused Eclipse/tNavigator PVT reader."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np


def _interp_extrapolated(x: float, xp: np.ndarray, fp: np.ndarray) -> float:
    """Linear interpolation with linear endpoint extrapolation."""
    xp = np.asarray(xp, dtype=float)
    fp = np.asarray(fp, dtype=float)
    if xp.size == 1:
        return float(fp[0])
    order = np.argsort(xp)
    xp = xp[order]
    fp = fp[order]
    if x < xp[0]:
        slope = (fp[1] - fp[0]) / max(xp[1] - xp[0], 1e-30)
        return float(fp[0] + slope * (x - xp[0]))
    if x > xp[-1]:
        slope = (fp[-1] - fp[-2]) / max(xp[-1] - xp[-2], 1e-30)
        return float(fp[-1] + slope * (x - xp[-1]))
    return float(np.interp(x, xp, fp))


def _interp_sorted(x: float, xp: np.ndarray, fp: np.ndarray) -> float:
    """Fast interpolation for arrays normalized to strictly increasing x."""
    if xp.size == 1:
        return float(fp[0])
    index = int(np.searchsorted(xp, x, side="right"))
    if index <= 0:
        left, right = 0, 1
    elif index >= xp.size:
        left, right = xp.size - 2, xp.size - 1
    else:
        left, right = index - 1, index
    weight = (x - xp[left]) / max(xp[right] - xp[left], 1e-30)
    return float(fp[left] + weight * (fp[right] - fp[left]))


def _interp_positive(x: float, xp: np.ndarray, fp: np.ndarray) -> float:
    """Linear interpolation with positive log-linear endpoint extrapolation."""
    xp = np.asarray(xp, dtype=float)
    fp = np.asarray(fp, dtype=float)
    if xp.size == 1:
        return float(max(fp[0], 1e-30))
    linear_value = _interp_sorted(x, xp, fp)
    if np.isfinite(linear_value) and linear_value > 1e-12:
        return linear_value
    if x < xp[0]:
        left, right = 0, 1
    else:
        left, right = xp.size - 2, xp.size - 1
    weight = (x - xp[left]) / max(xp[right] - xp[left], 1e-30)
    log_value = np.log(max(fp[left], 1e-30)) + weight * (
        np.log(max(fp[right], 1e-30))
        - np.log(max(fp[left], 1e-30))
    )
    return float(np.exp(np.clip(log_value, -60.0, 60.0)))


def _interp_positive_with_slope(
    x: float, xp: np.ndarray, fp: np.ndarray
) -> tuple[float, float]:
    """Return the positive table interpolation and its local x derivative."""

    xp = np.asarray(xp, dtype=float)
    fp = np.asarray(fp, dtype=float)
    if xp.size == 1:
        return float(max(fp[0], 1e-30)), 0.0
    index = int(np.searchsorted(xp, x, side="right"))
    if index <= 0:
        left, right = 0, 1
    elif index >= xp.size:
        left, right = xp.size - 2, xp.size - 1
    else:
        left, right = index - 1, index
    spacing = max(float(xp[right] - xp[left]), 1e-30)
    weight = (float(x) - float(xp[left])) / spacing
    slope = float(fp[right] - fp[left]) / spacing
    linear_value = float(fp[left] + weight * (fp[right] - fp[left]))
    if np.isfinite(linear_value) and linear_value > 1e-12:
        return linear_value, slope
    log_slope = (
        np.log(max(float(fp[right]), 1e-30))
        - np.log(max(float(fp[left]), 1e-30))
    ) / spacing
    log_value = np.log(max(float(fp[left]), 1e-30)) + weight * (
        np.log(max(float(fp[right]), 1e-30))
        - np.log(max(float(fp[left]), 1e-30))
    )
    clipped = float(np.clip(log_value, -60.0, 60.0))
    value = float(np.exp(clipped))
    derivative = 0.0 if clipped != float(log_value) else value * log_slope
    return value, derivative


def _positive_blend(left: float, right: float, weight: float) -> float:
    """Keep table interpolation linear and make only extrapolation positive."""
    linear_value = float(left + weight * (right - left))
    if np.isfinite(linear_value) and linear_value > 1e-12:
        return linear_value
    log_value = np.log(max(left, 1e-30)) + weight * (
        np.log(max(right, 1e-30)) - np.log(max(left, 1e-30))
    )
    return float(np.exp(np.clip(log_value, -60.0, 60.0)))


def _bracket(x: float, grid: np.ndarray) -> tuple[int, int, float]:
    if grid.size == 1:
        return 0, 0, 0.0
    index = int(np.searchsorted(grid, x, side="right"))
    if index <= 0:
        left, right = 0, 1
    elif index >= grid.size:
        left, right = grid.size - 2, grid.size - 1
    else:
        left, right = index - 1, index
    weight = (x - grid[left]) / max(grid[right] - grid[left], 1e-30)
    return left, right, float(weight)


@dataclass(frozen=True)
class WaterPVT:
    reference_pressure_mpa: float
    formation_volume_factor: float
    compressibility_per_mpa: float
    viscosity_cp: float
    viscosibility_per_mpa: float = 0.0

    def evaluate(self, pressure_mpa: float) -> tuple[float, float]:
        delta = float(pressure_mpa) - self.reference_pressure_mpa
        bw = self.formation_volume_factor * np.exp(-self.compressibility_per_mpa * delta)
        muw = self.viscosity_cp * np.exp(self.viscosibility_per_mpa * delta)
        return float(bw), float(muw)


@dataclass(frozen=True)
class OilBranch:
    rs: float
    pressure_mpa: np.ndarray
    formation_volume_factor: np.ndarray
    viscosity_cp: np.ndarray


class OilPVT:
    def __init__(self, branches: Iterable[OilBranch]):
        normalized = []
        for branch in branches:
            order = np.argsort(branch.pressure_mpa)
            normalized.append(OilBranch(
                branch.rs,
                np.asarray(branch.pressure_mpa, dtype=float)[order],
                np.asarray(branch.formation_volume_factor, dtype=float)[order],
                np.asarray(branch.viscosity_cp, dtype=float)[order],
            ))
        self.branches = sorted(normalized, key=lambda branch: branch.rs)
        if not self.branches:
            raise ValueError("PVTO requires at least one solution-GOR branch")
        self.rs_values = np.asarray([branch.rs for branch in self.branches], dtype=float)
        self.bubble_pressures = np.asarray([branch.pressure_mpa[0] for branch in self.branches], dtype=float)
        if np.any(np.diff(self.rs_values) <= 0.0):
            raise ValueError("PVTO solution-GOR branches must be strictly increasing")

    def rs_saturated(self, pressure_mpa: float) -> float:
        return max(0.0, _interp_extrapolated(pressure_mpa, self.bubble_pressures, self.rs_values))

    def evaluate(self, pressure_mpa: float, rs: float | None = None) -> tuple[float, float]:
        composition = self.rs_saturated(pressure_mpa) if rs is None else max(float(rs), 0.0)
        left, right, weight = _bracket(composition, self.rs_values)
        left_branch = self.branches[left]
        right_branch = self.branches[right]
        bo_left = _interp_positive(pressure_mpa, left_branch.pressure_mpa, left_branch.formation_volume_factor)
        mu_left = _interp_positive(pressure_mpa, left_branch.pressure_mpa, left_branch.viscosity_cp)
        if left == right:
            bo, mu = bo_left, mu_left
        else:
            bo_right = _interp_positive(pressure_mpa, right_branch.pressure_mpa, right_branch.formation_volume_factor)
            mu_right = _interp_positive(pressure_mpa, right_branch.pressure_mpa, right_branch.viscosity_cp)
            bo = _positive_blend(bo_left, bo_right, weight)
            mu = _positive_blend(mu_left, mu_right, weight)
        return max(bo, 1e-12), max(mu, 1e-12)

    def evaluate_with_rs_derivative(
        self, pressure_mpa: float, rs: float
    ) -> tuple[float, float]:
        """Return oil FVF and its exact local derivative on the PVTO table."""

        composition = max(float(rs), 0.0)
        left, right, weight = _bracket(composition, self.rs_values)
        left_branch = self.branches[left]
        bo_left = _interp_positive(
            pressure_mpa,
            left_branch.pressure_mpa,
            left_branch.formation_volume_factor,
        )
        if left == right:
            return max(bo_left, 1e-12), 0.0
        right_branch = self.branches[right]
        bo_right = _interp_positive(
            pressure_mpa,
            right_branch.pressure_mpa,
            right_branch.formation_volume_factor,
        )
        spacing = max(
            float(self.rs_values[right] - self.rs_values[left]), 1e-30
        )
        linear_value = float(bo_left + weight * (bo_right - bo_left))
        if np.isfinite(linear_value) and linear_value > 1e-12:
            return linear_value, float(bo_right - bo_left) / spacing
        log_slope = (
            np.log(max(bo_right, 1e-30))
            - np.log(max(bo_left, 1e-30))
        ) / spacing
        log_value = np.log(max(bo_left, 1e-30)) + weight * (
            np.log(max(bo_right, 1e-30))
            - np.log(max(bo_left, 1e-30))
        )
        clipped = float(np.clip(log_value, -60.0, 60.0))
        value = float(np.exp(clipped))
        derivative = 0.0 if clipped != float(log_value) else value * log_slope
        return max(value, 1e-12), derivative


@dataclass(frozen=True)
class GasBranch:
    pressure_mpa: float
    rv: np.ndarray
    formation_volume_factor: np.ndarray
    viscosity_cp: np.ndarray


class GasPVT:
    def __init__(self, branches: Iterable[GasBranch]):
        prepared = []
        for branch in branches:
            raw_rv = np.asarray(branch.rv, dtype=float)
            if raw_rv.size == 0:
                raise ValueError("PVTG pressure branch cannot be empty")
            saturated_rv = float(raw_rv[0])
            order = np.argsort(raw_rv)
            prepared.append((
                GasBranch(
                    branch.pressure_mpa,
                    raw_rv[order],
                    np.asarray(branch.formation_volume_factor, dtype=float)[order],
                    np.asarray(branch.viscosity_cp, dtype=float)[order],
                ),
                saturated_rv,
            ))
        prepared.sort(key=lambda item: item[0].pressure_mpa)
        self.branches = [item[0] for item in prepared]
        self._saturated_rv = np.asarray([item[1] for item in prepared], dtype=float)
        if not self.branches:
            raise ValueError("PVTG requires at least one pressure branch")
        self.pressures = np.asarray([branch.pressure_mpa for branch in self.branches], dtype=float)
        if np.any(np.diff(self.pressures) <= 0.0):
            raise ValueError("PVTG pressure branches must be strictly increasing")

    def rv_saturated(self, pressure_mpa: float) -> float:
        return max(0.0, _interp_extrapolated(pressure_mpa, self.pressures, self._saturated_rv))

    def evaluate(self, pressure_mpa: float, rv: float | None = None) -> tuple[float, float]:
        composition = self.rv_saturated(pressure_mpa) if rv is None else max(float(rv), 0.0)
        left, right, weight = _bracket(pressure_mpa, self.pressures)
        left_branch = self.branches[left]
        right_branch = self.branches[right]
        bg_left = _interp_positive(composition, left_branch.rv, left_branch.formation_volume_factor)
        mu_left = _interp_positive(composition, left_branch.rv, left_branch.viscosity_cp)
        if left == right:
            bg, mu = bg_left, mu_left
        else:
            bg_right = _interp_positive(composition, right_branch.rv, right_branch.formation_volume_factor)
            mu_right = _interp_positive(composition, right_branch.rv, right_branch.viscosity_cp)
            bg = _positive_blend(bg_left, bg_right, weight)
            mu = _positive_blend(mu_left, mu_right, weight)
        return max(bg, 1e-12), max(mu, 1e-12)

    def evaluate_with_rv_derivative(
        self, pressure_mpa: float, rv: float
    ) -> tuple[float, float]:
        """Return gas FVF and its exact local derivative on the PVTG table."""

        composition = max(float(rv), 0.0)
        left, right, weight = _bracket(pressure_mpa, self.pressures)
        left_branch = self.branches[left]
        bg_left, slope_left = _interp_positive_with_slope(
            composition,
            left_branch.rv,
            left_branch.formation_volume_factor,
        )
        if left == right:
            return max(bg_left, 1e-12), slope_left
        right_branch = self.branches[right]
        bg_right, slope_right = _interp_positive_with_slope(
            composition,
            right_branch.rv,
            right_branch.formation_volume_factor,
        )
        linear_value = float(bg_left + weight * (bg_right - bg_left))
        linear_slope = float(slope_left + weight * (slope_right - slope_left))
        if np.isfinite(linear_value) and linear_value > 1e-12:
            return linear_value, linear_slope
        log_value = np.log(max(bg_left, 1e-30)) + weight * (
            np.log(max(bg_right, 1e-30)) - np.log(max(bg_left, 1e-30))
        )
        clipped = float(np.clip(log_value, -60.0, 60.0))
        value = float(np.exp(clipped))
        if clipped != float(log_value):
            derivative = 0.0
        else:
            derivative = value * (
                (1.0 - weight) * slope_left / max(bg_left, 1e-30)
                + weight * slope_right / max(bg_right, 1e-30)
            )
        return max(value, 1e-12), float(derivative)


@dataclass(frozen=True)
class PVTProperties:
    bw: float
    bo: float
    bg: float
    muw: float
    muo: float
    mug: float
    rs_sat: float
    rv_sat: float
    rho_w: float
    rho_o: float
    rho_g: float

    @property
    def inverse_fvf(self) -> tuple[float, float, float]:
        return 1.0 / self.bw, 1.0 / self.bo, 1.0 / self.bg


@dataclass
class BlackOilPVT:
    water: WaterPVT
    oil: OilPVT
    gas: GasPVT
    rho_o_sc: float
    rho_w_sc: float
    rho_g_sc: float

    def evaluate(
        self,
        pressure_mpa: float,
        rs: float | None = None,
        rv: float | None = None,
        *,
        disgas: bool = True,
        vapoil: bool = False,
    ) -> PVTProperties:
        bw, muw = self.water.evaluate(pressure_mpa)
        rs_sat = self.oil.rs_saturated(pressure_mpa) if disgas else 0.0
        rv_sat = self.gas.rv_saturated(pressure_mpa) if vapoil else 0.0
        rs_value = rs_sat if rs is None else (max(rs, 0.0) if disgas else 0.0)
        rv_value = rv_sat if rv is None else (max(rv, 0.0) if vapoil else 0.0)
        bo, muo = self.oil.evaluate(pressure_mpa, rs_value)
        bg, mug = self.gas.evaluate(pressure_mpa, rv_value)
        bw_inv, bo_inv, bg_inv = 1.0 / bw, 1.0 / bo, 1.0 / bg
        return PVTProperties(
            bw=bw, bo=bo, bg=bg, muw=muw, muo=muo, mug=mug,
            rs_sat=rs_sat, rv_sat=rv_sat,
            rho_w=bw_inv * self.rho_w_sc,
            rho_o=bo_inv * (self.rho_o_sc + rs_value * self.rho_g_sc),
            rho_g=bg_inv * (self.rho_g_sc + rv_value * self.rho_o_sc),
        )

    def oil_fvf_with_rs_derivative(
        self, pressure_mpa: float, rs: float
    ) -> tuple[float, float]:
        return self.oil.evaluate_with_rs_derivative(pressure_mpa, rs)

    def gas_fvf_with_rv_derivative(
        self, pressure_mpa: float, rv: float
    ) -> tuple[float, float]:
        return self.gas.evaluate_with_rv_derivative(pressure_mpa, rv)


def _numeric_tokens(line: str) -> tuple[list[float], bool]:
    line = line.split("--", 1)[0].strip()
    if not line:
        return [], False
    terminated = "/" in line
    values = []
    for token in line.replace("/", " ").split():
        try:
            values.append(float(token))
        except ValueError:
            return [], terminated
    return values, terminated


def _keyword_index(lines: list[str], keyword: str) -> int:
    for index, line in enumerate(lines):
        if line.split("--", 1)[0].strip().upper() == keyword:
            return index
    raise ValueError(f"keyword {keyword} was not found")


def _parse_pvto(
    lines: list[str],
    pressure_factor: float,
    region_index: int = 0,
) -> OilPVT:
    branches: list[OilBranch] = []
    current_rs: float | None = None
    pressure: list[float] = []
    fvf: list[float] = []
    viscosity: list[float] = []
    active_region = 0
    for line in lines[_keyword_index(lines, "PVTO") + 1:]:
        values, terminated = _numeric_tokens(line)
        if not values:
            if line.split("--", 1)[0].strip() == "/":
                if active_region == region_index:
                    break
                active_region += 1
            continue
        if active_region != region_index:
            continue
        if current_rs is None:
            if len(values) != 4:
                raise ValueError(f"invalid first PVTO branch row: {line.strip()}")
            current_rs = values[0]
            p, b, mu = values[1:]
        else:
            if len(values) != 3:
                raise ValueError(f"invalid PVTO continuation row: {line.strip()}")
            p, b, mu = values
        pressure.append(p * pressure_factor)
        fvf.append(b)
        viscosity.append(mu)
        if terminated:
            branches.append(OilBranch(
                rs=float(current_rs),
                pressure_mpa=np.asarray(pressure),
                formation_volume_factor=np.asarray(fvf),
                viscosity_cp=np.asarray(viscosity),
            ))
            current_rs = None
            pressure, fvf, viscosity = [], [], []
    return OilPVT(branches)


def _parse_pvtg(
    lines: list[str],
    pressure_factor: float,
    region_index: int = 0,
) -> GasPVT:
    branches: list[GasBranch] = []
    current_pressure: float | None = None
    rv: list[float] = []
    fvf: list[float] = []
    viscosity: list[float] = []
    active_region = 0
    for line in lines[_keyword_index(lines, "PVTG") + 1:]:
        values, terminated = _numeric_tokens(line)
        if not values:
            if line.split("--", 1)[0].strip() == "/":
                if active_region == region_index:
                    break
                active_region += 1
            continue
        if active_region != region_index:
            continue
        if current_pressure is None:
            if len(values) != 4:
                raise ValueError(f"invalid first PVTG pressure row: {line.strip()}")
            current_pressure = values[0] * pressure_factor
            composition, b, mu = values[1:]
        else:
            if len(values) != 3:
                raise ValueError(f"invalid PVTG continuation row: {line.strip()}")
            composition, b, mu = values
        rv.append(composition)
        fvf.append(b)
        viscosity.append(mu)
        if terminated:
            branches.append(GasBranch(
                pressure_mpa=float(current_pressure),
                # PVTG defines the saturated Rv in the first row.  Keep deck
                # order here; the interpolation helper sorts a working copy.
                rv=np.asarray(rv),
                formation_volume_factor=np.asarray(fvf),
                viscosity_cp=np.asarray(viscosity),
            ))
            current_pressure = None
            rv, fvf, viscosity = [], [], []
    return GasPVT(branches)


def _first_record(
    lines: list[str], keyword: str, record_index: int = 0,
) -> list[float]:
    found = 0
    for line in lines[_keyword_index(lines, keyword) + 1:]:
        values, _ = _numeric_tokens(line)
        if values:
            if found == record_index:
                return values
            found += 1
    raise ValueError(
        f"keyword {keyword} has no numeric record {record_index + 1}"
    )


def read_eclipse_black_oil_pvt(
    path: Path,
    pressure_factor_to_mpa: float = 0.1,
    region_index: int = 0,
) -> BlackOilPVT:
    """Read one PVTO/PVTG/PVTW/DENSITY region from a metric include."""
    if region_index < 0:
        raise ValueError("PVT region index must be nonnegative")
    lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    pvtw = _first_record(lines, "PVTW", region_index)
    density = _first_record(lines, "DENSITY", region_index)
    if len(pvtw) < 4 or len(density) < 3:
        raise ValueError("PVTW requires four values and DENSITY requires three values")
    water = WaterPVT(
        reference_pressure_mpa=pvtw[0] * pressure_factor_to_mpa,
        formation_volume_factor=pvtw[1],
        compressibility_per_mpa=pvtw[2] / pressure_factor_to_mpa,
        viscosity_cp=pvtw[3],
        viscosibility_per_mpa=(pvtw[4] / pressure_factor_to_mpa if len(pvtw) > 4 else 0.0),
    )
    return BlackOilPVT(
        water=water,
        oil=_parse_pvto(lines, pressure_factor_to_mpa, region_index),
        gas=_parse_pvtg(lines, pressure_factor_to_mpa, region_index),
        rho_o_sc=density[0],
        rho_w_sc=density[1],
        rho_g_sc=density[2],
    )
