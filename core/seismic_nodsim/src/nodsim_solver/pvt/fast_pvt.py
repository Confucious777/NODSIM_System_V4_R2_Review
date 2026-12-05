"""Compiled batch interpolation kernels for black-oil PVT tables."""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import sys

import numpy as np

_VENDOR = Path(__file__).resolve().parents[1] / ".vendor"
if _VENDOR.exists() and str(_VENDOR) not in sys.path:
    sys.path.insert(0, str(_VENDOR))

try:
    from numba import njit
except ImportError:  # pragma: no cover - exercised on minimal deployments.
    def njit(*args, **kwargs):
        if args and callable(args[0]):
            return args[0]

        def decorate(function):
            return function

        return decorate

from .pvt import BlackOilPVT


@dataclass(frozen=True)
class BatchPVTProperties:
    bw: np.ndarray
    bo: np.ndarray
    bg: np.ndarray
    muw: np.ndarray
    muo: np.ndarray
    mug: np.ndarray
    rs_sat: np.ndarray
    rv_sat: np.ndarray
    rho_w: np.ndarray
    rho_o: np.ndarray
    rho_g: np.ndarray

    @property
    def inverse_fvf(self) -> np.ndarray:
        return np.column_stack(
            [1.0 / self.bw, 1.0 / self.bo, 1.0 / self.bg]
        )


@dataclass(frozen=True)
class BatchBlackOilFlash:
    pressure_mpa: np.ndarray
    sw: np.ndarray
    so: np.ndarray
    sg: np.ndarray
    rs: np.ndarray
    rv: np.ndarray
    pvt: BatchPVTProperties
    phase_code: np.ndarray


def _pack_rows(rows: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    lengths = np.asarray([len(row) for row in rows], dtype=np.int64)
    width = int(np.max(lengths))
    packed = np.zeros((len(rows), width), dtype=np.float64)
    for index, row in enumerate(rows):
        packed[index, : lengths[index]] = np.asarray(row, dtype=float)
    return packed, lengths


@njit(cache=True)
def _bracket_scalar(x: float, grid: np.ndarray) -> tuple[int, int, float]:
    count = grid.size
    if count == 1:
        return 0, 0, 0.0
    index = int(np.searchsorted(grid, x, side="right"))
    if index <= 0:
        left, right = 0, 1
    elif index >= count:
        left, right = count - 2, count - 1
    else:
        left, right = index - 1, index
    denominator = max(grid[right] - grid[left], 1e-30)
    return left, right, (x - grid[left]) / denominator


@njit(cache=True)
def _interp_row(
    x: float,
    grid: np.ndarray,
    values: np.ndarray,
    count: int,
) -> float:
    if count == 1:
        return values[0]
    index = int(np.searchsorted(grid[:count], x, side="right"))
    if index <= 0:
        left, right = 0, 1
    elif index >= count:
        left, right = count - 2, count - 1
    else:
        left, right = index - 1, index
    denominator = max(grid[right] - grid[left], 1e-30)
    weight = (x - grid[left]) / denominator
    return values[left] + weight * (values[right] - values[left])


@njit(cache=True)
def _interp_vector(
    x: float,
    grid: np.ndarray,
    values: np.ndarray,
) -> float:
    return _interp_row(x, grid, values, grid.size)


@njit(cache=True)
def _interp_positive_row(
    x: float,
    grid: np.ndarray,
    values: np.ndarray,
    count: int,
) -> float:
    linear_value = _interp_row(x, grid, values, count)
    if np.isfinite(linear_value) and linear_value > 1e-12:
        return linear_value
    if count == 1:
        return max(values[0], 1e-30)
    if x < grid[0]:
        left, right = 0, 1
    else:
        left, right = count - 2, count - 1
    weight = (x - grid[left]) / max(
        grid[right] - grid[left],
        1e-30,
    )
    log_value = np.log(max(values[left], 1e-30)) + weight * (
        np.log(max(values[right], 1e-30))
        - np.log(max(values[left], 1e-30))
    )
    return np.exp(min(max(log_value, -60.0), 60.0))


@njit(cache=True)
def _positive_blend_scalar(
    left: float,
    right: float,
    weight: float,
) -> float:
    linear_value = left + weight * (right - left)
    if np.isfinite(linear_value) and linear_value > 1e-12:
        return linear_value
    log_value = np.log(max(left, 1e-30)) + weight * (
        np.log(max(right, 1e-30)) - np.log(max(left, 1e-30))
    )
    return np.exp(min(max(log_value, -60.0), 60.0))


@njit(cache=True)
def _evaluate_one_kernel(
    p: float,
    rs_input: float,
    rv_input: float,
    disgas: bool,
    vapoil: bool,
    rs_multiplier: float,
    gas_fvf_multiplier: float,
    gas_viscosity_multiplier: float,
    water_reference_pressure: float,
    water_fvf: float,
    water_compressibility: float,
    water_viscosity: float,
    water_viscosibility: float,
    oil_rs: np.ndarray,
    oil_bubble_pressure: np.ndarray,
    oil_pressure: np.ndarray,
    oil_bo: np.ndarray,
    oil_muo: np.ndarray,
    oil_lengths: np.ndarray,
    gas_pressure: np.ndarray,
    gas_saturated_rv: np.ndarray,
    gas_rv: np.ndarray,
    gas_bg: np.ndarray,
    gas_mug: np.ndarray,
    gas_lengths: np.ndarray,
    rho_o_sc: float,
    rho_w_sc: float,
    rho_g_sc: float,
):
    delta = p - water_reference_pressure
    bw = water_fvf * np.exp(-water_compressibility * delta)
    muw = water_viscosity * np.exp(water_viscosibility * delta)
    base_rs_sat = (
        max(0.0, _interp_vector(p, oil_bubble_pressure, oil_rs))
        if disgas
        else 0.0
    )
    rs_sat = base_rs_sat * rs_multiplier
    rv_sat = (
        max(0.0, _interp_vector(p, gas_pressure, gas_saturated_rv))
        if vapoil
        else 0.0
    )
    rs = rs_sat if np.isnan(rs_input) else max(rs_input, 0.0)
    rv = rv_sat if np.isnan(rv_input) else max(rv_input, 0.0)
    if not disgas:
        rs = 0.0
    if not vapoil:
        rv = 0.0

    base_rs = rs / max(rs_multiplier, 1e-30)
    oil_left, oil_right, oil_weight = _bracket_scalar(base_rs, oil_rs)
    bo_left = _interp_positive_row(
        p,
        oil_pressure[oil_left],
        oil_bo[oil_left],
        int(oil_lengths[oil_left]),
    )
    muo_left = _interp_positive_row(
        p,
        oil_pressure[oil_left],
        oil_muo[oil_left],
        int(oil_lengths[oil_left]),
    )
    if oil_left == oil_right:
        bo = bo_left
        muo = muo_left
    else:
        bo_right = _interp_positive_row(
            p,
            oil_pressure[oil_right],
            oil_bo[oil_right],
            int(oil_lengths[oil_right]),
        )
        muo_right = _interp_positive_row(
            p,
            oil_pressure[oil_right],
            oil_muo[oil_right],
            int(oil_lengths[oil_right]),
        )
        bo = _positive_blend_scalar(bo_left, bo_right, oil_weight)
        muo = _positive_blend_scalar(muo_left, muo_right, oil_weight)

    gas_left, gas_right, gas_weight = _bracket_scalar(p, gas_pressure)
    bg_left = _interp_positive_row(
        rv,
        gas_rv[gas_left],
        gas_bg[gas_left],
        int(gas_lengths[gas_left]),
    )
    mug_left = _interp_positive_row(
        rv,
        gas_rv[gas_left],
        gas_mug[gas_left],
        int(gas_lengths[gas_left]),
    )
    if gas_left == gas_right:
        bg = bg_left
        mug = mug_left
    else:
        bg_right = _interp_positive_row(
            rv,
            gas_rv[gas_right],
            gas_bg[gas_right],
            int(gas_lengths[gas_right]),
        )
        mug_right = _interp_positive_row(
            rv,
            gas_rv[gas_right],
            gas_mug[gas_right],
            int(gas_lengths[gas_right]),
        )
        bg = _positive_blend_scalar(bg_left, bg_right, gas_weight)
        mug = _positive_blend_scalar(mug_left, mug_right, gas_weight)
    bw = max(bw, 1e-12)
    bo = max(bo, 1e-12)
    bg = max(bg * gas_fvf_multiplier, 1e-12)
    muw = max(muw, 1e-12)
    muo = max(muo, 1e-12)
    mug = max(mug * gas_viscosity_multiplier, 1e-12)
    rho_w = rho_w_sc / bw
    rho_o = (rho_o_sc + rs * rho_g_sc) / bo
    rho_g = (rho_g_sc + rv * rho_o_sc) / bg
    return (
        bw,
        bo,
        bg,
        muw,
        muo,
        mug,
        rs_sat,
        rv_sat,
        rho_w,
        rho_o,
        rho_g,
    )


@njit(cache=True)
def _flash_one_kernel(
    p: float,
    aw: float,
    ao: float,
    ag: float,
    disgas: bool,
    vapoil: bool,
    pvt_args,
):
    aw = max(aw, 0.0)
    ao = max(ao, 0.0)
    ag = max(ag, 0.0)
    saturated = _evaluate_one_kernel(
        p,
        np.nan,
        np.nan,
        disgas,
        vapoil,
        *pvt_args,
    )
    bw, bo, bg = saturated[0], saturated[1], saturated[2]
    rs_sat, rv_sat = saturated[6], saturated[7]
    sw = aw * bw
    tolerance = 1e-10
    if ao <= tolerance and ag <= tolerance:
        return sw, 0.0, 0.0, 0.0, 0.0, saturated
    if ao > tolerance and (
        (disgas and ag / ao <= rs_sat + tolerance)
        or ((not disgas) and ag <= tolerance)
    ):
        rs = min(max(ag / ao, 0.0), rs_sat) if disgas else 0.0
        props = _evaluate_one_kernel(
            p,
            rs,
            0.0,
            disgas,
            vapoil,
            *pvt_args,
        )
        return sw, ao * props[1], 0.0, rs, 0.0, props
    if ao <= tolerance and ag > tolerance:
        props = _evaluate_one_kernel(
            p,
            0.0,
            0.0,
            disgas,
            vapoil,
            *pvt_args,
        )
        return sw, 0.0, ag * props[2], 0.0, 0.0, props

    denominator = max(1.0 - rs_sat * rv_sat, 1e-12)
    so = bo * (ao - rv_sat * ag) / denominator
    sg = bg * (ag - rs_sat * ao) / denominator
    if so < -tolerance and vapoil and ag > tolerance:
        rv = min(max(ao / ag, 0.0), rv_sat)
        props = _evaluate_one_kernel(
            p,
            0.0,
            rv,
            disgas,
            True,
            *pvt_args,
        )
        return sw, 0.0, ag * props[2], 0.0, rv, props
    if sg < -tolerance:
        rs = min(max(ag / max(ao, tolerance), 0.0), rs_sat)
        props = _evaluate_one_kernel(
            p,
            rs,
            0.0,
            disgas,
            vapoil,
            *pvt_args,
        )
        return sw, ao * props[1], 0.0, rs, 0.0, props
    return sw, max(so, 0.0), max(sg, 0.0), rs_sat, rv_sat, saturated


@njit(cache=True)
def _closure_errors_kernel(pressure, components, disgas, vapoil, args, normalize):
    errors = np.empty(len(components), dtype=np.float64)
    for index in range(len(components)):
        aw, ao, ag = components[index]
        if normalize:
            aw, ao, ag = max(aw, 1e-18), max(ao, 1e-18), max(ag, 1e-18)
        sw, so, sg, _, _, _ = _flash_one_kernel(
            pressure[index], aw, ao, ag, disgas, vapoil, args)
        closure = sw + so + sg
        if normalize:
            # Same initial radial scaling and up to three corrections as FT.
            for iteration in range(4):
                if not np.isfinite(closure) or closure <= 1e-20:
                    break
                aw, ao, ag = aw / closure, ao / closure, ag / closure
                sw, so, sg, _, _, _ = _flash_one_kernel(
                    pressure[index], aw, ao, ag, disgas, vapoil, args)
                closure = sw + so + sg
                if abs(closure - 1.0) <= 1e-8:
                    break
        errors[index] = abs(closure - 1.0) if np.isfinite(closure) else np.inf
    return errors


@njit(cache=True)
def _storage_gauge_transport_one_kernel(
    p: float,
    components: np.ndarray,
    total_rate: float,
    disgas: bool,
    vapoil: bool,
    pvt_args,
    relperm_args,
    phase_multipliers,
):
    """Evaluate a conserved radial state with one black-oil flash."""

    sw, so, sg, rs, rv, props = _flash_one_kernel(
        p,
        components[0],
        components[1],
        components[2],
        disgas,
        vapoil,
        pvt_args,
    )
    closure = sw + so + sg
    if not math.isfinite(closure) or closure <= 1e-30:
        return np.zeros(3), np.zeros(3), np.zeros(3), False
    normalized = components / closure
    saturations = np.asarray([sw / closure, so / closure, sg / closure])
    (
        swc,
        sorw,
        sorg,
        sgc,
        krw_end,
        krg_end,
        krow_end,
        krog_end,
        nw,
        ng,
        now,
        nog,
        gas_linear_fraction,
        hyperbolic_oil_product,
    ) = relperm_args
    sw_star = min(
        max(
            (saturations[0] - swc)
            / max(1.0 - swc - sorw - sgc, 1e-30),
            0.0,
        ),
        1.0,
    )
    sg_star = min(
        max(
            (saturations[2] - sgc)
            / max(1.0 - swc - sorg - sgc, 1e-30),
            0.0,
        ),
        1.0,
    )
    krw = krw_end * sw_star ** nw
    krg = krg_end * (
        gas_linear_fraction * sg_star
        + (1.0 - gas_linear_fraction) * sg_star ** ng
    )
    krow = krow_end * (1.0 - sw_star) ** now
    krog = krog_end * (1.0 - sg_star) ** nog
    if hyperbolic_oil_product:
        mobile_oil = min(max(1.0 - sw_star - sg_star, 0.0), 1.0)
        kro = (
            math.sqrt(krow_end * krog_end)
            * mobile_oil
            * (1.0 - sw_star) ** max(now - 1.0, 0.0)
            * (1.0 - sg_star) ** max(nog - 1.0, 0.0)
        )
    else:
        krocw = max(krow_end, 1e-14)
        kro = krocw * (
            (krow / krocw + krw) * (krog / krocw + krg)
            - krw
            - krg
        )
    kro = min(max(kro, 0.0), max(krow_end, krog_end))
    mobility_w = phase_multipliers[0] * krw / props[3]
    mobility_o = phase_multipliers[1] * kro / props[4]
    mobility_g = phase_multipliers[2] * krg / props[5]
    mobility_total = mobility_w + mobility_o + mobility_g
    if mobility_total <= 1e-20:
        return normalized, saturations, np.zeros(3), False
    qw = total_rate * mobility_w / mobility_total
    qo = total_rate * mobility_o / mobility_total
    qg = total_rate * mobility_g / mobility_total
    flux = np.empty(3, dtype=np.float64)
    flux[0] = qw / props[0]
    flux[1] = qo / props[1] + rv * qg / props[2]
    flux[2] = qg / props[2] + rs * qo / props[1]
    return normalized, saturations, flux, True


@njit(cache=True)
def _component_flux_one_kernel(
    p: float,
    components: np.ndarray,
    total_rate: float,
    disgas: bool,
    vapoil: bool,
    pvt_args,
    relperm_args,
    phase_multipliers,
):
    sw, so, sg, rs, rv, props = _flash_one_kernel(
        p,
        components[0],
        components[1],
        components[2],
        disgas,
        vapoil,
        pvt_args,
    )
    (
        swc,
        sorw,
        sorg,
        sgc,
        krw_end,
        krg_end,
        krow_end,
        krog_end,
        nw,
        ng,
        now,
        nog,
        gas_linear_fraction,
        hyperbolic_oil_product,
    ) = relperm_args
    sw_star = min(
        max(
            (sw - swc) / max(1.0 - swc - sorw - sgc, 1e-30),
            0.0,
        ),
        1.0,
    )
    sg_star = min(
        max(
            (sg - sgc) / max(1.0 - swc - sorg - sgc, 1e-30),
            0.0,
        ),
        1.0,
    )
    krw = krw_end * sw_star ** nw
    krg = krg_end * (
        gas_linear_fraction * sg_star
        + (1.0 - gas_linear_fraction) * sg_star ** ng
    )
    krow = krow_end * (1.0 - sw_star) ** now
    krog = krog_end * (1.0 - sg_star) ** nog
    if hyperbolic_oil_product:
        mobile_oil = min(max(1.0 - sw_star - sg_star, 0.0), 1.0)
        kro = (
            math.sqrt(krow_end * krog_end)
            * mobile_oil
            * (1.0 - sw_star) ** max(now - 1.0, 0.0)
            * (1.0 - sg_star) ** max(nog - 1.0, 0.0)
        )
    else:
        krocw = max(krow_end, 1e-14)
        kro = krocw * (
            (krow / krocw + krw) * (krog / krocw + krg)
            - krw
            - krg
        )
    kro = min(max(kro, 0.0), max(krow_end, krog_end))
    mobility_w = phase_multipliers[0] * krw / props[3]
    mobility_o = phase_multipliers[1] * kro / props[4]
    mobility_g = phase_multipliers[2] * krg / props[5]
    mobility_total = mobility_w + mobility_o + mobility_g
    if mobility_total <= 1e-20:
        return np.zeros(3), abs(sw + so + sg - 1.0), False
    qw = total_rate * mobility_w / mobility_total
    qo = total_rate * mobility_o / mobility_total
    qg = total_rate * mobility_g / mobility_total
    flux = np.empty(3, dtype=np.float64)
    flux[0] = qw / props[0]
    flux[1] = qo / props[1] + rv * qg / props[2]
    flux[2] = qg / props[2] + rs * qo / props[1]
    return flux, abs(sw + so + sg - 1.0), True


@njit(cache=True)
def _saturated_coordinate_flux_jacobian_kernel(
    p: float,
    coordinates: np.ndarray,
    disgas: bool,
    vapoil: bool,
    pvt_args,
    relperm_args,
    phase_multipliers: np.ndarray,
):
    """Closed-state and flux Jacobians on a smooth saturated three-phase branch."""

    props = _evaluate_one_kernel(
        p, np.nan, np.nan, disgas, vapoil, *pvt_args
    )
    bw, bo, bg = props[0], props[1], props[2]
    muw, muo, mug = props[3], props[4], props[5]
    rs = props[6] if disgas else 0.0
    rv = props[7] if vapoil else 0.0
    denominator = max(1.0 - rs * rv, 1e-12)

    maximum = max(coordinates[0], 0.0, coordinates[1])
    raw = np.empty(3, dtype=np.float64)
    raw[0] = math.exp(coordinates[0] - maximum)
    raw[1] = math.exp(-maximum)
    raw[2] = math.exp(coordinates[1] - maximum)
    raw /= np.sum(raw)
    raw_jacobian = np.empty((3, 2), dtype=np.float64)
    raw_jacobian[0, 0] = raw[0] * (1.0 - raw[0])
    raw_jacobian[0, 1] = -raw[0] * raw[2]
    raw_jacobian[1, 0] = -raw[1] * raw[0]
    raw_jacobian[1, 1] = -raw[1] * raw[2]
    raw_jacobian[2, 0] = -raw[2] * raw[0]
    raw_jacobian[2, 1] = raw[2] * (1.0 - raw[2])

    closure_gradient = np.empty(3, dtype=np.float64)
    closure_gradient[0] = bw
    closure_gradient[1] = (bo - bg * rs) / denominator
    closure_gradient[2] = (bg - bo * rv) / denominator
    closure = float(np.dot(closure_gradient, raw))
    state = raw / closure
    closure_jacobian = closure_gradient @ raw_jacobian
    state_jacobian = (
        raw_jacobian * closure
        - raw.reshape((3, 1)) * closure_jacobian.reshape((1, 2))
    ) / (closure * closure)

    aw, ao, ag = state[0], state[1], state[2]
    if ao <= 1e-10 or (
        disgas and ag / max(ao, 1e-30) <= rs + 1e-10
    ):
        return False, state, state_jacobian, np.zeros(3), np.zeros((3, 2))
    sw = aw * bw
    sg = bg * (ag - rs * ao) / denominator
    so = bo * (ao - rv * ag) / denominator
    if min(sw, so, sg) <= 1e-12:
        return False, state, state_jacobian, np.zeros(3), np.zeros((3, 2))

    (
        swc, sorw, sorg, sgc, krw_end, krg_end, krow_end, krog_end,
        nw, ng, now, nog, gas_linear_fraction, hyperbolic_oil_product,
    ) = relperm_args
    sw_width = 1.0 - swc - sorw - sgc
    sg_width = 1.0 - swc - sorg - sgc
    sw_star = (sw - swc) / sw_width
    sg_star = (sg - sgc) / sg_width
    margin = 2e-7
    if not (
        margin < sw_star < 1.0 - margin
        and margin < sg_star < 1.0 - margin
    ):
        return False, state, state_jacobian, np.zeros(3), np.zeros((3, 2))
    if hyperbolic_oil_product and not (
        margin < 1.0 - sw_star - sg_star < 1.0 - margin
    ):
        return False, state, state_jacobian, np.zeros(3), np.zeros((3, 2))

    dsw_star = 1.0 / sw_width
    dsg_star = 1.0 / sg_width
    krw = krw_end * sw_star ** nw
    dkrw = krw_end * nw * sw_star ** (nw - 1.0) * dsw_star
    krg = krg_end * (
        gas_linear_fraction * sg_star
        + (1.0 - gas_linear_fraction) * sg_star ** ng
    )
    dkrg = krg_end * (
        gas_linear_fraction
        + (1.0 - gas_linear_fraction) * ng * sg_star ** (ng - 1.0)
    ) * dsg_star
    krow = krow_end * (1.0 - sw_star) ** now
    krog = krog_end * (1.0 - sg_star) ** nog
    dkrow = -krow_end * now * (1.0 - sw_star) ** (now - 1.0) * dsw_star
    dkrog = -krog_end * nog * (1.0 - sg_star) ** (nog - 1.0) * dsg_star

    if hyperbolic_oil_product:
        exponent_w = max(now - 1.0, 0.0)
        exponent_g = max(nog - 1.0, 0.0)
        mobile_oil = 1.0 - sw_star - sg_star
        water_factor = (1.0 - sw_star) ** exponent_w
        gas_factor = (1.0 - sg_star) ** exponent_g
        endpoint = math.sqrt(krow_end * krog_end)
        kro = endpoint * mobile_oil * water_factor * gas_factor
        water_derivative = (
            -exponent_w * (1.0 - sw_star) ** (exponent_w - 1.0)
            if exponent_w > 0.0 else 0.0
        )
        gas_derivative = (
            -exponent_g * (1.0 - sg_star) ** (exponent_g - 1.0)
            if exponent_g > 0.0 else 0.0
        )
        dkro_sw = endpoint * gas_factor * (
            -water_factor + mobile_oil * water_derivative
        ) * dsw_star
        dkro_sg = endpoint * water_factor * (
            -gas_factor + mobile_oil * gas_derivative
        ) * dsg_star
    else:
        krocw = max(krow_end, 1e-14)
        water_term = krow / krocw + krw
        gas_term = krog / krocw + krg
        kro = krocw * (water_term * gas_term - krw - krg)
        dkro_sw = krocw * (
            (dkrow / krocw + dkrw) * gas_term - dkrw
        )
        dkro_sg = krocw * (
            water_term * (dkrog / krocw + dkrg) - dkrg
        )
    kro_limit = max(krow_end, krog_end)
    if not 0.0 < kro < kro_limit:
        return False, state, state_jacobian, np.zeros(3), np.zeros((3, 2))

    saturation_component_jacobian = np.empty((2, 3), dtype=np.float64)
    saturation_component_jacobian[0, 0] = bw
    saturation_component_jacobian[0, 1] = 0.0
    saturation_component_jacobian[0, 2] = 0.0
    saturation_component_jacobian[1, 0] = 0.0
    saturation_component_jacobian[1, 1] = -rs * bg / denominator
    saturation_component_jacobian[1, 2] = bg / denominator
    saturation_jacobian = saturation_component_jacobian @ state_jacobian

    relperm = np.asarray([krw, kro, krg])
    relperm_jacobian = np.zeros((3, 2), dtype=np.float64)
    relperm_jacobian[0, 0] = dkrw
    relperm_jacobian[1, 0] = dkro_sw
    relperm_jacobian[1, 1] = dkro_sg
    relperm_jacobian[2, 1] = dkrg
    viscosity = np.asarray([muw, muo, mug])
    mobility = phase_multipliers * relperm / viscosity
    mobility_jacobian = (
        phase_multipliers.reshape((3, 1)) * relperm_jacobian
        / viscosity.reshape((3, 1))
    )
    mobility_total = float(np.sum(mobility))
    if mobility_total <= 1e-20:
        return False, state, state_jacobian, np.zeros(3), np.zeros((3, 2))
    total_jacobian = np.sum(mobility_jacobian, axis=0)
    phase_fraction = mobility / mobility_total
    phase_fraction_jacobian = (
        mobility_jacobian * mobility_total
        - mobility.reshape((3, 1)) * total_jacobian.reshape((1, 2))
    ) / (mobility_total * mobility_total)

    component_phase_map = np.zeros((3, 3), dtype=np.float64)
    component_phase_map[0, 0] = 1.0 / bw
    component_phase_map[1, 1] = 1.0 / bo
    component_phase_map[1, 2] = rv / bg
    component_phase_map[2, 1] = rs / bo
    component_phase_map[2, 2] = 1.0 / bg
    flux = component_phase_map @ phase_fraction
    flux_jacobian = (
        component_phase_map @ phase_fraction_jacobian @ saturation_jacobian
    )
    return True, state, state_jacobian, flux, flux_jacobian


@njit(cache=True)
def _evaluate_batch_kernel(
    pressure: np.ndarray,
    rs_input: np.ndarray,
    rv_input: np.ndarray,
    disgas: bool,
    vapoil: bool,
    water_reference_pressure: float,
    water_fvf: float,
    water_compressibility: float,
    water_viscosity: float,
    water_viscosibility: float,
    oil_rs: np.ndarray,
    oil_bubble_pressure: np.ndarray,
    oil_pressure: np.ndarray,
    oil_bo: np.ndarray,
    oil_muo: np.ndarray,
    oil_lengths: np.ndarray,
    gas_pressure: np.ndarray,
    gas_saturated_rv: np.ndarray,
    gas_rv: np.ndarray,
    gas_bg: np.ndarray,
    gas_mug: np.ndarray,
    gas_lengths: np.ndarray,
    rho_o_sc: float,
    rho_w_sc: float,
    rho_g_sc: float,
):
    count = pressure.size
    bw = np.empty(count, dtype=np.float64)
    bo = np.empty(count, dtype=np.float64)
    bg = np.empty(count, dtype=np.float64)
    muw = np.empty(count, dtype=np.float64)
    muo = np.empty(count, dtype=np.float64)
    mug = np.empty(count, dtype=np.float64)
    rs_sat = np.empty(count, dtype=np.float64)
    rv_sat = np.empty(count, dtype=np.float64)
    rho_w = np.empty(count, dtype=np.float64)
    rho_o = np.empty(count, dtype=np.float64)
    rho_g = np.empty(count, dtype=np.float64)

    for index in range(count):
        p = pressure[index]
        delta = p - water_reference_pressure
        local_bw = water_fvf * np.exp(-water_compressibility * delta)
        local_muw = water_viscosity * np.exp(water_viscosibility * delta)
        saturated_rs = (
            max(
                0.0,
                _interp_vector(p, oil_bubble_pressure, oil_rs),
            )
            if disgas
            else 0.0
        )
        saturated_rv = (
            max(
                0.0,
                _interp_vector(p, gas_pressure, gas_saturated_rv),
            )
            if vapoil
            else 0.0
        )
        local_rs = (
            saturated_rs
            if np.isnan(rs_input[index])
            else max(rs_input[index], 0.0)
        )
        local_rv = (
            saturated_rv
            if np.isnan(rv_input[index])
            else max(rv_input[index], 0.0)
        )
        if not disgas:
            local_rs = 0.0
        if not vapoil:
            local_rv = 0.0

        oil_left, oil_right, oil_weight = _bracket_scalar(
            local_rs,
            oil_rs,
        )
        bo_left = _interp_positive_row(
            p,
            oil_pressure[oil_left],
            oil_bo[oil_left],
            int(oil_lengths[oil_left]),
        )
        muo_left = _interp_positive_row(
            p,
            oil_pressure[oil_left],
            oil_muo[oil_left],
            int(oil_lengths[oil_left]),
        )
        if oil_left == oil_right:
            local_bo = bo_left
            local_muo = muo_left
        else:
            bo_right = _interp_positive_row(
                p,
                oil_pressure[oil_right],
                oil_bo[oil_right],
                int(oil_lengths[oil_right]),
            )
            muo_right = _interp_positive_row(
                p,
                oil_pressure[oil_right],
                oil_muo[oil_right],
                int(oil_lengths[oil_right]),
            )
            local_bo = _positive_blend_scalar(
                bo_left, bo_right, oil_weight
            )
            local_muo = _positive_blend_scalar(
                muo_left, muo_right, oil_weight
            )

        gas_left, gas_right, gas_weight = _bracket_scalar(
            p,
            gas_pressure,
        )
        bg_left = _interp_positive_row(
            local_rv,
            gas_rv[gas_left],
            gas_bg[gas_left],
            int(gas_lengths[gas_left]),
        )
        mug_left = _interp_positive_row(
            local_rv,
            gas_rv[gas_left],
            gas_mug[gas_left],
            int(gas_lengths[gas_left]),
        )
        if gas_left == gas_right:
            local_bg = bg_left
            local_mug = mug_left
        else:
            bg_right = _interp_positive_row(
                local_rv,
                gas_rv[gas_right],
                gas_bg[gas_right],
                int(gas_lengths[gas_right]),
            )
            mug_right = _interp_positive_row(
                local_rv,
                gas_rv[gas_right],
                gas_mug[gas_right],
                int(gas_lengths[gas_right]),
            )
            local_bg = _positive_blend_scalar(
                bg_left, bg_right, gas_weight
            )
            local_mug = _positive_blend_scalar(
                mug_left, mug_right, gas_weight
            )

        local_bw = max(local_bw, 1e-12)
        local_bo = max(local_bo, 1e-12)
        local_bg = max(local_bg, 1e-12)
        local_muw = max(local_muw, 1e-12)
        local_muo = max(local_muo, 1e-12)
        local_mug = max(local_mug, 1e-12)
        bw[index] = local_bw
        bo[index] = local_bo
        bg[index] = local_bg
        muw[index] = local_muw
        muo[index] = local_muo
        mug[index] = local_mug
        rs_sat[index] = saturated_rs
        rv_sat[index] = saturated_rv
        rho_w[index] = rho_w_sc / local_bw
        rho_o[index] = (
            rho_o_sc + local_rs * rho_g_sc
        ) / local_bo
        rho_g[index] = (
            rho_g_sc + local_rv * rho_o_sc
        ) / local_bg
    return (
        bw,
        bo,
        bg,
        muw,
        muo,
        mug,
        rs_sat,
        rv_sat,
        rho_w,
        rho_o,
        rho_g,
    )


class CompiledBlackOilPVT:
    """Contiguous, JIT-ready representation of one black-oil PVT region."""

    def __init__(self, source: BlackOilPVT):
        self.wrapper = source
        self.source = getattr(source, "base", source)
        self.rs_multiplier = float(
            getattr(source, "rs_multiplier", 1.0)
        )
        self.gas_fvf_multiplier = float(
            getattr(source, "gas_fvf_multiplier", 1.0)
        )
        self.gas_viscosity_multiplier = float(
            getattr(source, "gas_viscosity_multiplier", 1.0)
        )
        oil = self.source.oil
        gas = self.source.gas
        self.oil_rs = np.ascontiguousarray(oil.rs_values, dtype=float)
        self.oil_bubble_pressure = np.ascontiguousarray(
            oil.bubble_pressures,
            dtype=float,
        )
        self.oil_pressure, self.oil_lengths = _pack_rows(
            [branch.pressure_mpa for branch in oil.branches]
        )
        self.oil_bo, _ = _pack_rows(
            [branch.formation_volume_factor for branch in oil.branches]
        )
        self.oil_muo, _ = _pack_rows(
            [branch.viscosity_cp for branch in oil.branches]
        )
        self.gas_pressure = np.ascontiguousarray(
            gas.pressures,
            dtype=float,
        )
        self.gas_saturated_rv = np.ascontiguousarray(
            gas._saturated_rv,
            dtype=float,
        )
        self.gas_rv, self.gas_lengths = _pack_rows(
            [branch.rv for branch in gas.branches]
        )
        self.gas_bg, _ = _pack_rows(
            [branch.formation_volume_factor for branch in gas.branches]
        )
        self.gas_mug, _ = _pack_rows(
            [branch.viscosity_cp for branch in gas.branches]
        )
        water = self.source.water
        self.scalar_kernel_args = (
            self.rs_multiplier,
            self.gas_fvf_multiplier,
            self.gas_viscosity_multiplier,
            float(water.reference_pressure_mpa),
            float(water.formation_volume_factor),
            float(water.compressibility_per_mpa),
            float(water.viscosity_cp),
            float(water.viscosibility_per_mpa),
            self.oil_rs,
            self.oil_bubble_pressure,
            self.oil_pressure,
            self.oil_bo,
            self.oil_muo,
            self.oil_lengths,
            self.gas_pressure,
            self.gas_saturated_rv,
            self.gas_rv,
            self.gas_bg,
            self.gas_mug,
            self.gas_lengths,
            float(self.source.rho_o_sc),
            float(self.source.rho_w_sc),
            float(self.source.rho_g_sc),
        )

    def evaluate(
        self,
        pressure_mpa,
        rs=None,
        rv=None,
        *,
        disgas: bool = True,
        vapoil: bool = False,
    ) -> BatchPVTProperties:
        pressure = np.ascontiguousarray(
            np.atleast_1d(np.asarray(pressure_mpa, dtype=float)),
        )
        physical_rs = np.full(pressure.shape, np.nan, dtype=float)
        rs_values = np.full(pressure.shape, np.nan, dtype=float)
        rv_values = np.full(pressure.shape, np.nan, dtype=float)
        if rs is not None:
            physical_rs[:] = np.broadcast_to(
                np.asarray(rs, dtype=float),
                pressure.shape,
            )
            rs_values[:] = physical_rs / self.rs_multiplier
        if rv is not None:
            rv_values[:] = np.broadcast_to(
                np.asarray(rv, dtype=float),
                pressure.shape,
            )
        water = self.source.water
        values = _evaluate_batch_kernel(
            pressure,
            np.ascontiguousarray(rs_values),
            np.ascontiguousarray(rv_values),
            bool(disgas),
            bool(vapoil),
            float(water.reference_pressure_mpa),
            float(water.formation_volume_factor),
            float(water.compressibility_per_mpa),
            float(water.viscosity_cp),
            float(water.viscosibility_per_mpa),
            self.oil_rs,
            self.oil_bubble_pressure,
            self.oil_pressure,
            self.oil_bo,
            self.oil_muo,
            self.oil_lengths,
            self.gas_pressure,
            self.gas_saturated_rv,
            self.gas_rv,
            self.gas_bg,
            self.gas_mug,
            self.gas_lengths,
            float(self.source.rho_o_sc),
            float(self.source.rho_w_sc),
            float(self.source.rho_g_sc),
        )
        (
            bw,
            bo,
            bg,
            muw,
            muo,
            mug,
            rs_sat,
            rv_sat,
            rho_w,
            _,
            _,
        ) = values
        physical_rs_sat = rs_sat * self.rs_multiplier
        physical_rs_value = np.where(
            np.isnan(physical_rs),
            physical_rs_sat,
            np.maximum(physical_rs, 0.0),
        )
        physical_rv_value = np.where(
            np.isnan(rv_values),
            rv_sat,
            np.maximum(rv_values, 0.0),
        )
        bg = bg * self.gas_fvf_multiplier
        mug = mug * self.gas_viscosity_multiplier
        rho_o = (
            self.source.rho_o_sc
            + physical_rs_value * self.source.rho_g_sc
        ) / bo
        rho_g = (
            self.source.rho_g_sc
            + physical_rv_value * self.source.rho_o_sc
        ) / bg
        return BatchPVTProperties(
            bw=bw,
            bo=bo,
            bg=bg,
            muw=muw,
            muo=muo,
            mug=mug,
            rs_sat=physical_rs_sat,
            rv_sat=rv_sat,
            rho_w=rho_w,
            rho_o=rho_o,
            rho_g=rho_g,
        )

    def warm_up(self) -> None:
        self.evaluate(
            np.asarray([10.0, 20.0]),
            disgas=True,
            vapoil=True,
        )
        _flash_one_kernel(
            20.0,
            0.2,
            0.5,
            50.0,
            True,
            True,
            self.scalar_kernel_args,
        )

    def saturation_closure_errors(self, pressure_mpa, components_per_pv, *,
            disgas: bool, vapoil: bool, normalize: bool = False):
        """Batch the scalar diagnostic kernel without changing stored states."""
        components = np.ascontiguousarray(components_per_pv, dtype=float)
        if components.ndim != 2 or components.shape[1] != 3:
            raise ValueError('closure diagnostic components must have shape (count, 3)')
        pressure = np.ascontiguousarray(np.broadcast_to(
            np.asarray(pressure_mpa, dtype=float), (len(components),)))
        return _closure_errors_kernel(pressure, components, bool(disgas),
            bool(vapoil), self.scalar_kernel_args, bool(normalize))

    def flash_scalar(
        self,
        pressure_mpa: float,
        components_per_pv,
        *,
        disgas: bool,
        vapoil: bool,
    ):
        components = np.asarray(components_per_pv, dtype=float)
        return _flash_one_kernel(
            float(pressure_mpa),
            float(components[0]),
            float(components[1]),
            float(components[2]),
            bool(disgas),
            bool(vapoil),
            self.scalar_kernel_args,
        )

    def component_flux_scalar(
        self,
        pressure_mpa: float,
        components_per_pv,
        total_rate_m3d: float,
        relperm,
        *,
        disgas: bool,
        vapoil: bool,
        phase_multipliers=None,
    ) -> tuple[np.ndarray, float, bool]:
        relperm_args = (
            float(relperm.swc),
            float(relperm.sorw),
            float(relperm.sorg),
            float(relperm.sgc),
            float(relperm.krw_end),
            float(relperm.krg_end),
            float(relperm.krow_end),
            float(relperm.krog_end),
            float(relperm.nw),
            float(relperm.ng),
            float(relperm.now),
            float(relperm.nog),
            float(getattr(relperm, "gas_linear_fraction", 0.0)),
            bool(getattr(relperm, "hyperbolic_oil_product", False)),
        )
        multipliers = (
            np.ones(3, dtype=float)
            if phase_multipliers is None
            else np.ascontiguousarray(
                np.asarray(phase_multipliers, dtype=float)
            )
        )
        return _component_flux_one_kernel(
            float(pressure_mpa),
            np.ascontiguousarray(
                np.asarray(components_per_pv, dtype=float)
            ),
            float(total_rate_m3d),
            bool(disgas),
            bool(vapoil),
            self.scalar_kernel_args,
            relperm_args,
            multipliers,
        )

    def storage_gauge_transport_scalar(
        self,
        pressure_mpa: float,
        components_per_pv,
        total_rate_m3d: float,
        relperm,
        *,
        disgas: bool,
        vapoil: bool,
        phase_multipliers=None,
    ):
        """Return normalized state, saturations, and flux in one flash."""

        relperm_args = (
            float(relperm.swc),
            float(relperm.sorw),
            float(relperm.sorg),
            float(relperm.sgc),
            float(relperm.krw_end),
            float(relperm.krg_end),
            float(relperm.krow_end),
            float(relperm.krog_end),
            float(relperm.nw),
            float(relperm.ng),
            float(relperm.now),
            float(relperm.nog),
            float(getattr(relperm, "gas_linear_fraction", 0.0)),
            bool(getattr(relperm, "hyperbolic_oil_product", False)),
        )
        multipliers = (
            np.ones(3, dtype=float)
            if phase_multipliers is None
            else np.ascontiguousarray(
                np.asarray(phase_multipliers, dtype=float)
            )
        )
        return _storage_gauge_transport_one_kernel(
            float(pressure_mpa),
            np.ascontiguousarray(
                np.asarray(components_per_pv, dtype=float)
            ),
            float(total_rate_m3d),
            bool(disgas),
            bool(vapoil),
            self.scalar_kernel_args,
            relperm_args,
            multipliers,
        )

    def saturated_coordinate_flux_jacobian_scalar(
        self,
        pressure_mpa: float,
        coordinates,
        relperm,
        *,
        disgas: bool,
        vapoil: bool,
        phase_multipliers=None,
    ):
        relperm_args = (
            float(relperm.swc), float(relperm.sorw), float(relperm.sorg),
            float(relperm.sgc), float(relperm.krw_end), float(relperm.krg_end),
            float(relperm.krow_end), float(relperm.krog_end), float(relperm.nw),
            float(relperm.ng), float(relperm.now), float(relperm.nog),
            float(getattr(relperm, "gas_linear_fraction", 0.0)),
            bool(getattr(relperm, "hyperbolic_oil_product", False)),
        )
        multipliers = (
            np.ones(3, dtype=float)
            if phase_multipliers is None
            else np.ascontiguousarray(np.asarray(phase_multipliers, dtype=float))
        )
        return _saturated_coordinate_flux_jacobian_kernel(
            float(pressure_mpa),
            np.ascontiguousarray(np.asarray(coordinates, dtype=float)),
            bool(disgas), bool(vapoil), self.scalar_kernel_args,
            relperm_args, multipliers,
        )

    def flash_components(
        self,
        pressure_mpa,
        components_per_pv,
        *,
        disgas: bool = True,
        vapoil: bool = False,
    ) -> BatchBlackOilFlash:
        pressure = np.ascontiguousarray(
            np.atleast_1d(np.asarray(pressure_mpa, dtype=float)),
        )
        components = np.maximum(
            np.asarray(components_per_pv, dtype=float),
            0.0,
        )
        if components.shape != (pressure.size, 3):
            raise ValueError(
                "batch flash components must have shape (count, 3)"
            )
        aw, ao, ag = components.T
        saturated = self.evaluate(
            pressure,
            disgas=disgas,
            vapoil=vapoil,
        )
        tolerance = 1e-10
        water_only = (ao <= tolerance) & (ag <= tolerance)
        oil_only = (ao > tolerance) & (
            (
                bool(disgas)
                & (
                    np.divide(
                        ag,
                        ao,
                        out=np.zeros_like(ag),
                        where=ao > tolerance,
                    )
                    <= saturated.rs_sat + tolerance
                )
            )
            | ((not disgas) & (ag <= tolerance))
        )
        gas_only = (ao <= tolerance) & (ag > tolerance)
        unresolved = ~(water_only | oil_only | gas_only)
        denominator = np.maximum(
            1.0 - saturated.rs_sat * saturated.rv_sat,
            1e-12,
        )
        saturated_so = (
            saturated.bo
            * (ao - saturated.rv_sat * ag)
            / denominator
        )
        saturated_sg = (
            saturated.bg
            * (ag - saturated.rs_sat * ao)
            / denominator
        )
        undersaturated_gas = (
            unresolved
            & (saturated_so < -tolerance)
            & bool(vapoil)
            & (ag > tolerance)
        )
        undersaturated_oil = unresolved & (
            saturated_sg < -tolerance
        )
        saturated_two_phase = unresolved & ~(
            undersaturated_gas | undersaturated_oil
        )

        rs = saturated.rs_sat.copy()
        rv = saturated.rv_sat.copy()
        rs[water_only | gas_only | undersaturated_gas] = 0.0
        rv[water_only | oil_only | gas_only | undersaturated_oil] = 0.0
        oil_state = oil_only | undersaturated_oil
        rs[oil_state] = np.minimum(
            np.divide(
                ag[oil_state],
                np.maximum(ao[oil_state], tolerance),
            ),
            saturated.rs_sat[oil_state],
        )
        rv[undersaturated_gas] = np.minimum(
            np.divide(
                ao[undersaturated_gas],
                np.maximum(ag[undersaturated_gas], tolerance),
            ),
            saturated.rv_sat[undersaturated_gas],
        )
        properties = self.evaluate(
            pressure,
            rs=rs,
            rv=rv,
            disgas=disgas,
            vapoil=vapoil,
        )
        sw = aw * properties.bw
        so = np.zeros_like(sw)
        sg = np.zeros_like(sw)
        so[oil_state] = ao[oil_state] * properties.bo[oil_state]
        gas_state = gas_only | undersaturated_gas
        sg[gas_state] = ag[gas_state] * properties.bg[gas_state]
        so[saturated_two_phase] = np.maximum(
            saturated_so[saturated_two_phase],
            0.0,
        )
        sg[saturated_two_phase] = np.maximum(
            saturated_sg[saturated_two_phase],
            0.0,
        )
        phase_code = np.full(pressure.size, 4, dtype=np.int8)
        phase_code[water_only] = 0
        phase_code[oil_state] = 1
        phase_code[gas_only] = 2
        phase_code[undersaturated_gas] = 3
        return BatchBlackOilFlash(
            pressure_mpa=pressure,
            sw=sw,
            so=so,
            sg=sg,
            rs=rs,
            rv=rv,
            pvt=properties,
            phase_code=phase_code,
        )
