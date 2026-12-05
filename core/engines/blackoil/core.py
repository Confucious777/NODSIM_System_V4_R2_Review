"""Conservative generalized black-oil network with dissolved gas and volatile oil."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

import numpy as np
from scipy.optimize import least_squares
from scipy.sparse import lil_matrix

from .pvt import BlackOilPVT, PVTProperties
from .relperm import RegionalThreePhaseRelPerm, ThreePhaseRelPerm


WATER = 0
OIL = 1
GAS = 2
COMPONENT_NAMES = ("water", "oil", "gas")
GRAVITY_MPA_PER_KGM3_M = 9.80665e-6


@dataclass(frozen=True)
class BlackOilOptions:
    disgas: bool = True
    vapoil: bool = False
    gravity: bool = True
    n2tracer: bool = False
    reference_pressure_mpa: float = 24.14
    rock_compressibility_per_mpa: float = 0.0
    pressure_min_mpa: float = 0.1
    pressure_max_mpa: float = 100.0
    nonlinear_tolerance: float = 1e-8
    max_nfev: int = 300


@dataclass(frozen=True)
class BlackOilNode:
    name: str
    depth_m: float = 0.0
    pore_volume_m3: float | None = None

    def __post_init__(self) -> None:
        if self.pore_volume_m3 is not None and (
            self.pore_volume_m3 <= 0.0 or not np.isfinite(self.pore_volume_m3)
        ):
            raise ValueError("explicit node pore volume must be finite and positive")


@dataclass(frozen=True)
class BlackOilConnection:
    i: int
    j: int
    name: str
    conductance: float
    pore_volume_m3: float
    n2_dispersive_conductance: float = 0.0
    phase_conductance_multipliers: tuple[float, float, float] = (1.0, 1.0, 1.0)
    transport_pore_volume_multiplier: float = 1.0
    transport_cell_pv_fractions: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        if self.i == self.j:
            raise ValueError("a black-oil connection must join two different nodes")
        if self.conductance < 0.0 or not np.isfinite(self.conductance):
            raise ValueError("connection conductance must be finite and nonnegative")
        if self.pore_volume_m3 <= 0.0 or not np.isfinite(self.pore_volume_m3):
            raise ValueError("connection pore volume must be finite and positive")
        if self.n2_dispersive_conductance < 0.0:
            raise ValueError("N2 dispersive conductance cannot be negative")
        if (
            self.transport_pore_volume_multiplier <= 0.0
            or self.transport_pore_volume_multiplier >= 2.0
            or not np.isfinite(self.transport_pore_volume_multiplier)
        ):
            raise ValueError(
                "transport pore-volume multiplier must be finite and lie in (0, 2)"
            )
        fractions = np.asarray(self.transport_cell_pv_fractions, dtype=float)
        if fractions.ndim != 1 or (fractions.size and (
            np.any(~np.isfinite(fractions)) or np.any(fractions <= 0.0)
            or not np.isclose(fractions.sum(), 1.0, atol=1e-12, rtol=0.0)
        )):
            raise ValueError("transport cell PV fractions must be positive and sum to one")
        multipliers = np.asarray(self.phase_conductance_multipliers, dtype=float)
        if multipliers.shape != (3,) or np.any(~np.isfinite(multipliers)) or np.any(multipliers < 0.0):
            raise ValueError("phase conductance multipliers must contain three finite nonnegative values")


@dataclass
class BlackOilState:
    pressure_mpa: np.ndarray
    components_per_pv: np.ndarray
    n2_inventory_sc_m3: np.ndarray | None = None

    def copy(self) -> "BlackOilState":
        return BlackOilState(
            self.pressure_mpa.copy(),
            self.components_per_pv.copy(),
            None if self.n2_inventory_sc_m3 is None else self.n2_inventory_sc_m3.copy(),
        )


@dataclass(frozen=True)
class NodeFlash:
    pressure_mpa: float
    sw: float
    so: float
    sg: float
    rs: float
    rv: float
    pvt: PVTProperties
    phase_state: str

    @property
    def saturations(self) -> np.ndarray:
        return np.asarray([self.sw, self.so, self.sg], dtype=float)


def flash_blackoil_components(
    pressure_mpa: float,
    components_per_pv: np.ndarray,
    pvt: BlackOilPVT,
    options: BlackOilOptions,
) -> NodeFlash:
    """Flash surface-component contents into a local black-oil phase state."""

    aw, ao, ag = np.maximum(np.asarray(components_per_pv, dtype=float), 0.0)
    saturated = pvt.evaluate(
        pressure_mpa,
        disgas=options.disgas,
        vapoil=options.vapoil,
    )
    sw = aw * saturated.bw
    rs_sat = saturated.rs_sat if options.disgas else 0.0
    rv_sat = saturated.rv_sat if options.vapoil else 0.0
    tolerance = 1e-10

    if ao <= tolerance and ag <= tolerance:
        return NodeFlash(
            pressure_mpa, sw, 0.0, 0.0, 0.0, 0.0, saturated, "water-only"
        )

    can_be_oil_only = ao > tolerance and (
        (options.disgas and ag / ao <= rs_sat + tolerance)
        or (not options.disgas and ag <= tolerance)
    )
    if can_be_oil_only:
        rs = min(max(ag / ao, 0.0), rs_sat) if options.disgas else 0.0
        props = pvt.evaluate(
            pressure_mpa,
            rs=rs,
            rv=0.0,
            disgas=options.disgas,
            vapoil=options.vapoil,
        )
        return NodeFlash(
            pressure_mpa,
            sw,
            ao * props.bo,
            0.0,
            rs,
            0.0,
            props,
            "undersaturated-oil",
        )

    if ao <= tolerance and ag > tolerance:
        props = pvt.evaluate(
            pressure_mpa,
            rs=0.0,
            rv=0.0,
            disgas=options.disgas,
            vapoil=options.vapoil,
        )
        return NodeFlash(
            pressure_mpa,
            sw,
            0.0,
            ag * props.bg,
            0.0,
            0.0,
            props,
            "gas-only",
        )

    props = saturated
    b_o = 1.0 / props.bo
    b_g = 1.0 / props.bg
    denominator = max(1.0 - rs_sat * rv_sat, 1e-12)
    so = (ao - rv_sat * ag) / (b_o * denominator)
    sg = (ag - rs_sat * ao) / (b_g * denominator)

    if so < -tolerance and options.vapoil and ag > tolerance:
        rv = min(max(ao / ag, 0.0), rv_sat)
        props = pvt.evaluate(
            pressure_mpa,
            rs=0.0,
            rv=rv,
            disgas=options.disgas,
            vapoil=True,
        )
        return NodeFlash(
            pressure_mpa,
            sw,
            0.0,
            ag * props.bg,
            0.0,
            rv,
            props,
            "undersaturated-gas",
        )
    if sg < -tolerance:
        rs = min(max(ag / max(ao, tolerance), 0.0), rs_sat)
        props = pvt.evaluate(
            pressure_mpa,
            rs=rs,
            rv=0.0,
            disgas=options.disgas,
            vapoil=options.vapoil,
        )
        return NodeFlash(
            pressure_mpa,
            sw,
            ao * props.bo,
            0.0,
            rs,
            0.0,
            props,
            "undersaturated-oil",
        )

    return NodeFlash(
        pressure_mpa,
        sw,
        max(so, 0.0),
        max(sg, 0.0),
        rs_sat,
        rv_sat,
        props,
        "saturated-oil-gas",
    )


def blackoil_volume_closure_gradient(
    pressure_mpa: float,
    components_per_pv: np.ndarray,
    pvt: BlackOilPVT,
    options: BlackOilOptions,
) -> tuple[float, np.ndarray, str]:
    """Return phase-volume closure and its local component gradient.

    The generalized black-oil flash is piecewise homogeneous in surface
    component amounts.  Inside one phase/PVT interpolation branch this gives
    an analytic volume gradient; callers should use a one-sided fallback when
    a state sits on a phase-switch tolerance.
    """

    components = np.maximum(
        np.asarray(components_per_pv, dtype=float), 0.0
    )
    aw, ao, ag = components
    flash = flash_blackoil_components(
        pressure_mpa, components, pvt, options
    )
    closure = float(flash.sw + flash.so + flash.sg)
    gradient = np.zeros(3, dtype=float)
    gradient[WATER] = flash.pvt.bw

    if flash.phase_state == "water-only":
        return closure, gradient, flash.phase_state
    if flash.phase_state == "gas-only":
        gradient[GAS] = flash.pvt.bg
        return closure, gradient, flash.phase_state
    if flash.phase_state == "undersaturated-oil":
        rs = ag / max(ao, 1e-30) if options.disgas else 0.0
        bo, dbo_drs = pvt.oil_fvf_with_rs_derivative(
            pressure_mpa, rs
        )
        gradient[OIL] = bo - dbo_drs * rs
        gradient[GAS] = dbo_drs if options.disgas else 0.0
        return closure, gradient, flash.phase_state
    if flash.phase_state == "undersaturated-gas":
        rv = ao / max(ag, 1e-30) if options.vapoil else 0.0
        bg, dbg_drv = pvt.gas_fvf_with_rv_derivative(
            pressure_mpa, rv
        )
        gradient[OIL] = dbg_drv if options.vapoil else 0.0
        gradient[GAS] = bg - dbg_drv * rv
        return closure, gradient, flash.phase_state

    rs_sat = flash.pvt.rs_sat if options.disgas else 0.0
    rv_sat = flash.pvt.rv_sat if options.vapoil else 0.0
    denominator = max(1.0 - rs_sat * rv_sat, 1e-12)
    gradient[OIL] = (
        flash.pvt.bo - flash.pvt.bg * rs_sat
    ) / denominator
    gradient[GAS] = (
        flash.pvt.bg - flash.pvt.bo * rv_sat
    ) / denominator
    return closure, gradient, flash.phase_state


def blackoil_components_from_saturations(
    pressure_mpa: float,
    sw: float,
    sg: float,
    pvt: BlackOilPVT,
    options: BlackOilOptions,
    *,
    rs: float | None = None,
    rv: float | None = None,
) -> np.ndarray:
    """Convert a valid local phase state to conserved surface components."""

    sw_value = float(sw)
    sg_value = float(sg)
    so_value = 1.0 - sw_value - sg_value
    if min(sw_value, sg_value, so_value) < -1e-12:
        raise ValueError("phase saturations must be nonnegative and sum to one")
    saturated = pvt.evaluate(
        pressure_mpa,
        disgas=options.disgas,
        vapoil=options.vapoil,
    )
    rs_value = 0.0 if not options.disgas else (
        saturated.rs_sat
        if sg_value > 1e-12
        else saturated.rs_sat if rs is None else float(rs)
    )
    rv_value = 0.0 if not options.vapoil else (
        saturated.rv_sat
        if sg_value > 1e-12 and so_value > 1e-12
        else 0.0 if rv is None else float(rv)
    )
    props = pvt.evaluate(
        pressure_mpa,
        rs=rs_value,
        rv=rv_value,
        disgas=options.disgas,
        vapoil=options.vapoil,
    )
    b_w, b_o, b_g = props.inverse_fvf
    return np.asarray(
        [
            b_w * sw_value,
            b_o * so_value + rv_value * b_g * sg_value,
            b_g * sg_value + rs_value * b_o * so_value,
        ],
        dtype=float,
    )


@dataclass
class StepDiagnostics:
    converged: bool
    nonlinear_evaluations: int
    nonlinear_cost: float
    max_normalized_residual: float
    component_balance_relative_error: dict[str, float]
    component_inventory_change_sc_m3: dict[str, float]
    component_source_sc_m3: dict[str, float]
    phase_state_counts: dict[str, int]
    n2_balance_relative_error: float | None = None
    surface_component_source_rates_m3d: np.ndarray | None = None
    producer_phase_rates_reservoir_m3d: np.ndarray | None = None
    producer_component_rates_surface_m3d: np.ndarray | None = None
    producer_bhp_mpa: np.ndarray | None = None
    injector_bhp_mpa: np.ndarray | None = None


@dataclass
class FluxResult:
    phase_reservoir_rates_m3d: np.ndarray
    component_surface_fluxes_m3d: np.ndarray
    phase_upstream_nodes: np.ndarray


@dataclass
class RateControlResult:
    """State-dependent sources and predicted rates for total-liquid controls."""

    component_source_surface_m3d: np.ndarray
    producer_phase_rates_reservoir_m3d: np.ndarray
    producer_component_rates_surface_m3d: np.ndarray
    producer_bhp_mpa: np.ndarray | None = None
    injector_bhp_mpa: np.ndarray | None = None


class GeneralizedBlackOilNetwork:
    """Fully implicit W/O/G surface-component network.

    The nonlinear unknowns at every node are ``p, A_W, A_O, A_G``.  Local
    black-oil flash converts component contents into phase saturations and
    automatically switches between undersaturated oil and free-gas states.
    """

    def __init__(
        self,
        nodes: Iterable[BlackOilNode],
        connections: Iterable[BlackOilConnection],
        pvt: BlackOilPVT,
        relperm: ThreePhaseRelPerm | RegionalThreePhaseRelPerm | None = None,
        options: BlackOilOptions | None = None,
        phase_mobility_multipliers: np.ndarray | None = None,
    ) -> None:
        self.nodes = list(nodes)
        self.connections = list(connections)
        self.pvt = pvt
        self.relperm = relperm or ThreePhaseRelPerm()
        self.options = options or BlackOilOptions()
        self.transport_mode = "lumped"
        self.node_count = len(self.nodes)
        if self.node_count == 0:
            raise ValueError("black-oil network requires at least one node")
        self.phase_mobility_multipliers = self._validate_phase_mobility_multipliers(
            phase_mobility_multipliers
        )
        self._validate_connections()
        self.node_pv0_m3 = self._node_pore_volume_from_connections()
        self.state: BlackOilState | None = None
        self.history: list[dict] = []

    def _validate_phase_mobility_multipliers(self, values: np.ndarray | None) -> np.ndarray:
        if values is None:
            return np.ones((self.node_count, 3), dtype=float)
        multiplier = np.asarray(values, dtype=float)
        if multiplier.shape != (self.node_count, 3):
            raise ValueError("phase mobility multipliers must have shape (node_count, 3)")
        if np.any(~np.isfinite(multiplier)) or np.any(multiplier <= 0.0):
            raise ValueError("phase mobility multipliers must be finite and positive")
        return multiplier.copy()

    def _validate_connections(self) -> None:
        names = set()
        for connection in self.connections:
            if not (0 <= connection.i < self.node_count and 0 <= connection.j < self.node_count):
                raise ValueError(f"connection {connection.name} references an unknown node")
            if connection.name in names:
                raise ValueError(f"duplicate connection name {connection.name}")
            names.add(connection.name)

    def _node_pore_volume_from_connections(self) -> np.ndarray:
        node_pv = np.zeros(self.node_count, dtype=float)
        for connection in self.connections:
            half = 0.5 * connection.pore_volume_m3
            node_pv[connection.i] += half
            node_pv[connection.j] += half
        for index, node in enumerate(self.nodes):
            if node.pore_volume_m3 is not None:
                node_pv[index] = node.pore_volume_m3
        if np.any(node_pv <= 0.0):
            missing = [self.nodes[index].name for index in np.flatnonzero(node_pv <= 0.0)]
            raise ValueError(f"nodes without connected pore volume: {missing}")
        return node_pv

    def dynamic_node_pv(self, pressure_mpa: np.ndarray) -> np.ndarray:
        multiplier = 1.0 + self.options.rock_compressibility_per_mpa * (
            np.asarray(pressure_mpa, dtype=float) - self.options.reference_pressure_mpa
        )
        if np.any(multiplier <= 0.0):
            raise ValueError("rock-compressibility correction produced nonpositive pore volume")
        return self.node_pv0_m3 * multiplier

    def flash_node(self, pressure_mpa: float, components_per_pv: np.ndarray) -> NodeFlash:
        return flash_blackoil_components(
            pressure_mpa,
            components_per_pv,
            self.pvt,
            self.options,
        )

    def flash_all(self, state: BlackOilState | None = None) -> list[NodeFlash]:
        current = state or self._require_state()
        return [
            self.flash_node(current.pressure_mpa[index], current.components_per_pv[index])
            for index in range(self.node_count)
        ]

    def initialize(
        self,
        pressure_mpa,
        sw,
        sg=0.0,
        rs=None,
        rv=None,
        n2_fraction=0.0,
    ) -> BlackOilState:
        pressure = np.broadcast_to(np.asarray(pressure_mpa, dtype=float), (self.node_count,)).copy()
        sw_values = np.broadcast_to(np.asarray(sw, dtype=float), (self.node_count,)).copy()
        sg_values = np.broadcast_to(np.asarray(sg, dtype=float), (self.node_count,)).copy()
        if np.any(sw_values < 0.0) or np.any(sg_values < 0.0) or np.any(sw_values + sg_values > 1.0):
            raise ValueError("initial saturations must be nonnegative and sum to at most one")
        rs_values = None if rs is None else np.broadcast_to(np.asarray(rs, dtype=float), (self.node_count,))
        rv_values = None if rv is None else np.broadcast_to(np.asarray(rv, dtype=float), (self.node_count,))
        components = np.zeros((self.node_count, 3), dtype=float)
        n2_inventory = np.zeros(self.node_count, dtype=float) if self.options.n2tracer else None
        n2_values = np.broadcast_to(np.asarray(n2_fraction, dtype=float), (self.node_count,))
        if np.any(n2_values < 0.0) or np.any(n2_values > 1.0):
            raise ValueError("initial N2 fraction must lie in [0, 1]")

        for index in range(self.node_count):
            p = pressure[index]
            so = 1.0 - sw_values[index] - sg_values[index]
            base = self.pvt.evaluate(p, disgas=self.options.disgas, vapoil=self.options.vapoil)
            rs_value = 0.0 if not self.options.disgas else (
                base.rs_sat if sg_values[index] > 1e-12
                else (base.rs_sat if rs_values is None else rs_values[index])
            )
            rv_value = (
                base.rv_sat if sg_values[index] > 1e-12 and so > 1e-12 and self.options.vapoil
                else (0.0 if rv_values is None else rv_values[index])
            )
            props = self.pvt.evaluate(
                p, rs=rs_value, rv=rv_value,
                disgas=self.options.disgas, vapoil=self.options.vapoil,
            )
            b_w, b_o, b_g = props.inverse_fvf
            components[index] = (
                b_w * sw_values[index],
                b_o * so + rv_value * b_g * sg_values[index],
                b_g * sg_values[index] + rs_value * b_o * so,
            )
            if n2_inventory is not None:
                n2_inventory[index] = (
                    self.dynamic_node_pv(pressure)[index] * n2_values[index] * b_g * sg_values[index]
                )
        self.state = BlackOilState(pressure, components, n2_inventory)
        return self.state.copy()

    def _require_state(self) -> BlackOilState:
        if self.state is None:
            raise RuntimeError("initialize the black-oil network before simulation")
        return self.state

    def relative_permeabilities(self, flashes: list[NodeFlash]) -> np.ndarray:
        sw = np.asarray([flash.sw for flash in flashes])
        sg = np.asarray([flash.sg for flash in flashes])
        krw, kro, krg = self.relperm.evaluate(sw, sg)
        return np.column_stack([krw, kro, krg])

    def rate_control_sources(
        self,
        fixed_surface_component_source_m3d: np.ndarray,
        producer_total_liquid_rate_m3d: np.ndarray | None = None,
        state: BlackOilState | None = None,
        *,
        producer_total_liquid_group_matrix: np.ndarray | None = None,
        producer_total_liquid_group_rates_m3d: np.ndarray | None = None,
        peaceman_well_index_m3_cp_d_mpa: np.ndarray | None = None,
    ) -> RateControlResult:
        """Apply rate-controlled production using the local phase mobilities.

        ``producer_total_liquid_rate_m3d`` is a nonnegative stock-tank target
        for water plus oil.  When Peaceman well indices are supplied, the same
        phase-productivity calculation also predicts producer and injector BHP.
        Omitting them preserves the legacy rate-only behavior.
        """

        fixed_source = np.asarray(fixed_surface_component_source_m3d, dtype=float)
        if fixed_source.shape != (self.node_count, 3) or not np.all(np.isfinite(fixed_source)):
            raise ValueError("fixed surface component source must have shape (node_count, 3)")
        group_matrix, group_rates = self._prepare_total_liquid_controls(
            producer_total_liquid_rate_m3d,
            producer_total_liquid_group_matrix,
            producer_total_liquid_group_rates_m3d,
        )
        controlled_nodes = np.any(group_matrix[group_rates > 1e-12] > 0.0, axis=0)
        if np.any(np.abs(fixed_source[controlled_nodes]) > 1e-12):
            names = [self.nodes[index].name for index in np.flatnonzero(
                controlled_nodes & np.any(np.abs(fixed_source) > 1e-12, axis=1)
            )]
            raise ValueError(
                "a node cannot have fixed injection/component sources and total-liquid "
                f"production simultaneously: {names}"
            )

        current = state or self._require_state()
        flashes = self.flash_all(current)
        relative_permeability = self.relative_permeabilities(flashes)
        return self._rate_control_sources_from_properties(
            fixed_source, group_matrix, group_rates, flashes, relative_permeability,
            peaceman_well_index_m3_cp_d_mpa,
        )

    def _prepare_peaceman_well_indices(self, values: np.ndarray | None) -> np.ndarray | None:
        if values is None:
            return None
        well_index = np.asarray(values, dtype=float)
        if well_index.shape != (self.node_count,):
            raise ValueError("Peaceman well indices must contain one value per node")
        if np.any(~np.isfinite(well_index)) or np.any(well_index <= 0.0):
            raise ValueError("Peaceman well indices must be finite and positive")
        return well_index.copy()

    def _prepare_total_liquid_controls(
        self,
        per_node_rates: np.ndarray | None,
        group_matrix: np.ndarray | None,
        group_rates: np.ndarray | None,
    ) -> tuple[np.ndarray, np.ndarray]:
        if group_matrix is None and group_rates is None:
            rates = (
                np.zeros(self.node_count, dtype=float)
                if per_node_rates is None else np.asarray(per_node_rates, dtype=float)
            )
            if rates.shape != (self.node_count,) or not np.all(np.isfinite(rates)):
                raise ValueError("producer total-liquid controls must contain one finite rate per node")
            if np.any(rates < 0.0):
                raise ValueError("producer total-liquid controls must be nonnegative")
            active = np.flatnonzero(rates > 1e-12)
            matrix = np.zeros((len(active), self.node_count), dtype=float)
            if len(active):
                matrix[np.arange(len(active)), active] = 1.0
            return matrix, rates[active]
        if per_node_rates is not None:
            raise ValueError("use either per-node or grouped total-liquid controls, not both")
        if group_matrix is None or group_rates is None:
            raise ValueError("grouped total-liquid controls require both matrix and rates")

        matrix = np.asarray(group_matrix, dtype=float)
        rates = np.asarray(group_rates, dtype=float)
        if matrix.ndim != 2 or matrix.shape[1] != self.node_count:
            raise ValueError("producer group matrix must have shape (group_count, node_count)")
        if rates.shape != (matrix.shape[0],):
            raise ValueError("producer group rates must contain one rate per control group")
        if np.any(~np.isfinite(matrix)) or np.any(matrix < 0.0):
            raise ValueError("producer group matrix must be finite and nonnegative")
        if np.any(~np.isfinite(rates)) or np.any(rates < 0.0):
            raise ValueError("producer group rates must be finite and nonnegative")
        active_matrix = matrix[rates > 1e-12]
        if len(active_matrix) and np.any(active_matrix.sum(axis=1) <= 0.0):
            raise ValueError("every active producer group must contain a completion")
        if len(active_matrix) and np.any(np.count_nonzero(active_matrix > 0.0, axis=0) > 1):
            raise ValueError("a node cannot belong to more than one active producer group")
        return matrix.copy(), rates.copy()

    def _rate_control_sources_from_properties(
        self,
        fixed_source: np.ndarray,
        group_matrix: np.ndarray,
        group_rates: np.ndarray,
        flashes: list[NodeFlash],
        relative_permeability: np.ndarray,
        peaceman_well_index_m3_cp_d_mpa: np.ndarray | None = None,
    ) -> RateControlResult:
        source = fixed_source.copy()
        phase_production = np.zeros((self.node_count, 3), dtype=float)
        component_production = np.zeros((self.node_count, 3), dtype=float)
        well_index = self._prepare_peaceman_well_indices(
            peaceman_well_index_m3_cp_d_mpa
        )
        producer_bhp = None if well_index is None else np.full(self.node_count, np.nan)
        injector_bhp = None if well_index is None else np.full(self.node_count, np.nan)

        for group_index in np.flatnonzero(group_rates > 1e-12):
            completion_nodes = np.flatnonzero(group_matrix[group_index] > 0.0)
            group_phase = np.zeros((len(completion_nodes), 3), dtype=float)
            group_components = np.zeros((len(completion_nodes), 3), dtype=float)
            liquid_productivity = np.zeros(len(completion_nodes), dtype=float)
            for completion_index, node_index in enumerate(completion_nodes):
                flash = flashes[node_index]
                viscosity = np.asarray([flash.pvt.muw, flash.pvt.muo, flash.pvt.mug])
                productivity_scale = (
                    group_matrix[group_index, node_index]
                    if well_index is None
                    else group_matrix[group_index, node_index] * well_index[node_index]
                )
                mobility = (
                    productivity_scale
                    * relative_permeability[node_index]
                    * self.phase_mobility_multipliers[node_index]
                    / viscosity
                )
                components = surface_component_rates_from_phase_rates(
                    mobility[WATER], mobility[OIL], mobility[GAS], flash,
                )
                group_phase[completion_index] = mobility
                group_components[completion_index] = components
                liquid_productivity[completion_index] = components[WATER] + components[OIL]
            liquid_per_drawdown = float(liquid_productivity.sum())
            if liquid_per_drawdown <= 1e-20:
                names = [self.nodes[index].name for index in completion_nodes]
                raise RuntimeError(
                    f"total-liquid control for completion group {names} has zero mobile liquid"
                )
            if well_index is None:
                drawdowns = np.full(
                    len(completion_nodes), group_rates[group_index] / liquid_per_drawdown,
                )
            else:
                pressures = np.asarray([
                    flashes[node_index].pressure_mpa for node_index in completion_nodes
                ])
                active = liquid_productivity > 1e-20
                while True:
                    bhp = (
                        float(np.dot(liquid_productivity[active], pressures[active]))
                        - group_rates[group_index]
                    ) / float(liquid_productivity[active].sum())
                    next_active = active & (pressures > bhp)
                    if np.array_equal(next_active, active):
                        break
                    active = next_active
                    if not np.any(active):
                        active[np.argmax(pressures)] = True
                drawdowns = np.maximum(pressures - bhp, 0.0)
                producer_bhp[completion_nodes] = bhp
            for completion_index, node_index in enumerate(completion_nodes):
                produced_phase = drawdowns[completion_index] * group_phase[completion_index]
                produced_components = drawdowns[completion_index] * group_components[completion_index]
                phase_production[node_index] += produced_phase
                component_production[node_index] += produced_components
                source[node_index] -= produced_components

        if well_index is not None:
            for node_index in np.flatnonzero(fixed_source[:, WATER] > 1e-12):
                flash = flashes[node_index]
                water_productivity = (
                    well_index[node_index]
                    * relative_permeability[node_index, WATER]
                    * self.phase_mobility_multipliers[node_index, WATER]
                    / flash.pvt.muw
                )
                if water_productivity <= 1e-20:
                    raise RuntimeError(
                        f"water injector {self.nodes[node_index].name} has zero Peaceman productivity"
                    )
                reservoir_water_rate = fixed_source[node_index, WATER] * flash.pvt.bw
                injector_bhp[node_index] = flash.pressure_mpa + reservoir_water_rate / water_productivity

        return RateControlResult(
            source, phase_production, component_production, producer_bhp, injector_bhp,
        )

    def fluxes(self, state: BlackOilState | None = None) -> FluxResult:
        current = state or self._require_state()
        flashes = self.flash_all(current)
        kr = self.relative_permeabilities(flashes)
        return self._fluxes_from_properties(current, flashes, kr)

    def _fluxes_from_properties(
        self,
        current: BlackOilState,
        flashes: list[NodeFlash],
        kr: np.ndarray,
    ) -> FluxResult:
        phase_rates = np.zeros((len(self.connections), 3), dtype=float)
        component_fluxes = np.zeros((len(self.connections), 3), dtype=float)
        upstream = np.zeros((len(self.connections), 3), dtype=int)

        for edge_index, connection in enumerate(self.connections):
            i, j = connection.i, connection.j
            depth_delta = self.nodes[i].depth_m - self.nodes[j].depth_m
            for phase in (WATER, OIL, GAS):
                rho_average = 0.5 * (
                    (flashes[i].pvt.rho_w, flashes[i].pvt.rho_o, flashes[i].pvt.rho_g)[phase]
                    + (flashes[j].pvt.rho_w, flashes[j].pvt.rho_o, flashes[j].pvt.rho_g)[phase]
                )
                gravity_drop = (
                    rho_average * GRAVITY_MPA_PER_KGM3_M * depth_delta if self.options.gravity else 0.0
                )
                potential_difference = current.pressure_mpa[i] - current.pressure_mpa[j] - gravity_drop
                up = i if potential_difference >= 0.0 else j
                upstream[edge_index, phase] = up
                viscosity = (flashes[up].pvt.muw, flashes[up].pvt.muo, flashes[up].pvt.mug)[phase]
                phase_rates[edge_index, phase] = (
                    connection.conductance
                    * connection.phase_conductance_multipliers[phase]
                    * kr[up, phase]
                    * self.phase_mobility_multipliers[up, phase]
                    / viscosity
                    * potential_difference
                )

            up_w, up_o, up_g = upstream[edge_index]
            qw, qo, qg = phase_rates[edge_index]
            b_w = 1.0 / flashes[up_w].pvt.bw
            b_o = 1.0 / flashes[up_o].pvt.bo
            b_g = 1.0 / flashes[up_g].pvt.bg
            component_fluxes[edge_index, WATER] = b_w * qw
            component_fluxes[edge_index, OIL] = b_o * qo + flashes[up_g].rv * b_g * qg
            component_fluxes[edge_index, GAS] = b_g * qg + flashes[up_o].rs * b_o * qo

        return FluxResult(phase_rates, component_fluxes, upstream)

    def _pack(self, state: BlackOilState) -> np.ndarray:
        return np.column_stack([state.pressure_mpa, state.components_per_pv]).ravel()

    def _unpack(self, values: np.ndarray, n2_inventory=None) -> BlackOilState:
        matrix = np.asarray(values, dtype=float).reshape(self.node_count, 4)
        return BlackOilState(matrix[:, 0], matrix[:, 1:4], n2_inventory)

    def _jacobian_sparsity(self):
        size = 4 * self.node_count
        pattern = lil_matrix((size, size), dtype=int)
        neighbors = [{index} for index in range(self.node_count)]
        for connection in self.connections:
            neighbors[connection.i].add(connection.j)
            neighbors[connection.j].add(connection.i)
        for node in range(self.node_count):
            rows = slice(4 * node, 4 * node + 4)
            for neighbor in neighbors[node]:
                columns = slice(4 * neighbor, 4 * neighbor + 4)
                pattern[rows, columns] = 1
        return pattern.tocsr()

    def _raw_residual(
        self,
        candidate: BlackOilState,
        previous: BlackOilState,
        fixed_surface_component_source_m3d: np.ndarray,
        producer_total_liquid_group_matrix: np.ndarray,
        producer_total_liquid_group_rates_m3d: np.ndarray,
        dt_days: float,
        peaceman_well_index_m3_cp_d_mpa: np.ndarray | None = None,
    ) -> tuple[np.ndarray, np.ndarray, FluxResult, list[NodeFlash], RateControlResult]:
        previous_pv = self.dynamic_node_pv(previous.pressure_mpa)
        candidate_pv = self.dynamic_node_pv(candidate.pressure_mpa)
        previous_inventory = previous_pv[:, None] * previous.components_per_pv
        candidate_inventory = candidate_pv[:, None] * candidate.components_per_pv
        flashes = self.flash_all(candidate)
        relative_permeability = self.relative_permeabilities(flashes)
        flux = self._fluxes_from_properties(candidate, flashes, relative_permeability)
        divergence = np.zeros((self.node_count, 3), dtype=float)
        for edge_index, connection in enumerate(self.connections):
            component_flux = flux.component_surface_fluxes_m3d[edge_index]
            divergence[connection.i] += component_flux
            divergence[connection.j] -= component_flux
        rate_control = self._rate_control_sources_from_properties(
            fixed_surface_component_source_m3d,
            producer_total_liquid_group_matrix,
            producer_total_liquid_group_rates_m3d,
            flashes,
            relative_permeability,
            peaceman_well_index_m3_cp_d_mpa,
        )
        component_residual = (
            (candidate_inventory - previous_inventory) / dt_days
            + divergence
            - rate_control.component_source_surface_m3d
        )
        closure = np.asarray([flash.sw + flash.so + flash.sg - 1.0 for flash in flashes])
        return component_residual, closure, flux, flashes, rate_control

    def step(
        self,
        dt_days: float,
        surface_component_source_m3d: np.ndarray,
        n2_surface_source_m3d: np.ndarray | None = None,
        producer_total_liquid_rate_m3d: np.ndarray | None = None,
        producer_total_liquid_group_matrix: np.ndarray | None = None,
        producer_total_liquid_group_rates_m3d: np.ndarray | None = None,
        peaceman_well_index_m3_cp_d_mpa: np.ndarray | None = None,
    ) -> StepDiagnostics:
        if dt_days <= 0.0:
            raise ValueError("time step must be positive")
        previous = self._require_state().copy()
        fixed_source = np.asarray(surface_component_source_m3d, dtype=float)
        if fixed_source.shape != (self.node_count, 3) or not np.all(np.isfinite(fixed_source)):
            raise ValueError("surface component source must have shape (node_count, 3)")
        group_matrix, group_rates = self._prepare_total_liquid_controls(
            producer_total_liquid_rate_m3d,
            producer_total_liquid_group_matrix,
            producer_total_liquid_group_rates_m3d,
        )
        well_index = self._prepare_peaceman_well_indices(
            peaceman_well_index_m3_cp_d_mpa
        )
        initial_flashes = self.flash_all(previous)
        initial_control = self._rate_control_sources_from_properties(
            fixed_source,
            group_matrix,
            group_rates,
            initial_flashes,
            self.relative_permeabilities(initial_flashes),
            well_index,
        )
        previous_pv = self.dynamic_node_pv(previous.pressure_mpa)
        previous_inventory = previous_pv[:, None] * previous.components_per_pv
        scale = np.maximum.reduce([
            np.abs(previous_inventory) / dt_days,
            np.abs(initial_control.component_source_surface_m3d),
            np.ones_like(fixed_source),
        ])

        def normalized_residual(values: np.ndarray) -> np.ndarray:
            candidate = self._unpack(values, previous.n2_inventory_sc_m3)
            component, closure, _, _, _ = self._raw_residual(
                candidate, previous, fixed_source, group_matrix, group_rates, dt_days,
                well_index,
            )
            matrix = np.column_stack([component / scale, closure])
            return matrix.ravel()

        initial = self._pack(previous)
        lower = np.tile([self.options.pressure_min_mpa, 0.0, 0.0, 0.0], self.node_count)
        upper = np.tile([self.options.pressure_max_mpa, np.inf, np.inf, np.inf], self.node_count)
        proposal = getattr(self, "newton_proposal", None)
        solution = None
        if (proposal is not None and not np.any(group_rates) and well_index is None
                and n2_surface_source_m3d is None):
            trial = proposal.propose(self, initial, lower, upper, dt_days,
                                     previous_inventory, fixed_source, scale)
            # Authoritative acceptance uses the original scalar black-oil equations.
            if trial is not None and np.max(np.abs(normalized_residual(trial.x))) <= 1e-8:
                solution = trial
                proposal.accepted += 1
            else:
                proposal.fallback += 1
        if solution is None:
            solution = least_squares(
                normalized_residual,
                initial,
                bounds=(lower, upper),
                jac_sparsity=self._jacobian_sparsity(),
                tr_options=({"atol": 1e-13, "btol": 1e-13, "maxiter": max(80, 8*self.node_count)} if getattr(self,"precision_lsmr",False) else {}),
                x_scale="jac",
                ftol=self.options.nonlinear_tolerance,
                xtol=self.options.nonlinear_tolerance,
                gtol=self.options.nonlinear_tolerance,
                max_nfev=self.options.max_nfev,
            )
        residual_limit = max(2e-6, 20.0 * self.options.nonlinear_tolerance)

        def evaluate_solution(current_solution):
            current_candidate = self._unpack(
                current_solution.x, previous.n2_inventory_sc_m3
            )
            raw = self._raw_residual(
                current_candidate,
                previous,
                fixed_source,
                group_matrix,
                group_rates,
                dt_days,
                well_index,
            )
            current_component, current_closure, current_flux, current_flashes, current_control = raw
            current_normalized = np.column_stack(
                [current_component / scale, current_closure]
            )
            current_max = float(np.max(np.abs(current_normalized)))
            return (
                current_candidate,
                current_component,
                current_closure,
                current_flux,
                current_flashes,
                current_control,
                current_normalized,
                current_max,
            )

        evaluated = evaluate_solution(solution)
        max_residual = evaluated[-1]
        if not np.isfinite(max_residual) or max_residual > residual_limit:
            # Upwind and phase-appearance switches are nonsmooth. A tiny
            # default finite-difference perturbation can make their Jacobian
            # appear locally flat, so retry only failed states with transport-
            # scale perturbations and retain the lowest-residual solution.
            best_solution = solution
            best_evaluated = evaluated
            for retry_diff_step in (1e-5, 1e-3):
                retry = least_squares(
                    normalized_residual,
                    best_solution.x,
                    bounds=(lower, upper),
                    jac_sparsity=self._jacobian_sparsity(),
            tr_options=({"atol": 1e-13, "btol": 1e-13, "maxiter": max(80, 8*self.node_count)} if getattr(self,"precision_lsmr",False) else {}),
                    x_scale="jac",
                    diff_step=retry_diff_step,
                    ftol=self.options.nonlinear_tolerance,
                    xtol=self.options.nonlinear_tolerance,
                    gtol=self.options.nonlinear_tolerance,
                    max_nfev=self.options.max_nfev,
                )
                retry_evaluated = evaluate_solution(retry)
                if retry_evaluated[-1] < best_evaluated[-1]:
                    best_solution = retry
                    best_evaluated = retry_evaluated
                if best_evaluated[-1] <= residual_limit:
                    break
            solution = best_solution
            evaluated = best_evaluated

        (
            candidate,
            component_residual,
            closure,
            flux,
            flashes,
            rate_control,
            normalized,
            max_residual,
        ) = evaluated
        # SciPy can exhaust max_nfev after the physical equations have already
        # met the stricter conservation/closure criterion. The residual, not
        # the optimizer status flag, is the acceptance test for a state.
        converged = bool(np.isfinite(max_residual) and max_residual <= residual_limit)
        if not converged:
            raise RuntimeError(
                f"black-oil Newton solve did not converge: success={solution.success}, "
                f"max normalized residual={max_residual:.3e}, message={solution.message}"
            )

        old_total = previous_inventory.sum(axis=0)
        new_pv = self.dynamic_node_pv(candidate.pressure_mpa)
        new_total = (new_pv[:, None] * candidate.components_per_pv).sum(axis=0)
        effective_source = rate_control.component_source_surface_m3d
        source_total = dt_days * effective_source.sum(axis=0)
        imbalance = new_total - old_total - source_total
        relative_error = np.abs(imbalance) / np.maximum.reduce([
            np.abs(old_total), np.abs(new_total), np.abs(new_total - old_total),
            np.abs(source_total), np.ones(3),
        ])

        n2_error = None
        if self.options.n2tracer:
            candidate.n2_inventory_sc_m3, n2_error = self._advance_n2(
                previous, candidate, flashes, flux,
                dt_days, effective_source,
                np.zeros(self.node_count) if n2_surface_source_m3d is None else n2_surface_source_m3d,
            )
        self.state = candidate
        counts: dict[str, int] = {}
        for flash in flashes:
            counts[flash.phase_state] = counts.get(flash.phase_state, 0) + 1
        diagnostics = StepDiagnostics(
            converged=True,
            nonlinear_evaluations=int(solution.nfev),
            nonlinear_cost=float(solution.cost),
            max_normalized_residual=max_residual,
            component_balance_relative_error={name: float(relative_error[index]) for index, name in enumerate(COMPONENT_NAMES)},
            component_inventory_change_sc_m3={name: float(new_total[index] - old_total[index]) for index, name in enumerate(COMPONENT_NAMES)},
            component_source_sc_m3={name: float(source_total[index]) for index, name in enumerate(COMPONENT_NAMES)},
            phase_state_counts=counts,
            n2_balance_relative_error=n2_error,
            surface_component_source_rates_m3d=effective_source.copy(),
            producer_phase_rates_reservoir_m3d=(
                rate_control.producer_phase_rates_reservoir_m3d.copy()
            ),
            producer_component_rates_surface_m3d=(
                rate_control.producer_component_rates_surface_m3d.copy()
            ),
            producer_bhp_mpa=(
                None if rate_control.producer_bhp_mpa is None
                else rate_control.producer_bhp_mpa.copy()
            ),
            injector_bhp_mpa=(
                None if rate_control.injector_bhp_mpa is None
                else rate_control.injector_bhp_mpa.copy()
            ),
        )
        self.history.append({
            "pressure_mpa": candidate.pressure_mpa.copy(),
            "components_per_pv": candidate.components_per_pv.copy(),
            "saturations": np.asarray([flash.saturations for flash in flashes]),
            "rs": np.asarray([flash.rs for flash in flashes]),
            "rv": np.asarray([flash.rv for flash in flashes]),
            "phase_rates_m3d": flux.phase_reservoir_rates_m3d.copy(),
            "component_fluxes_m3d": flux.component_surface_fluxes_m3d.copy(),
            "surface_component_source_rates_m3d": effective_source.copy(),
            "producer_phase_rates_reservoir_m3d": (
                rate_control.producer_phase_rates_reservoir_m3d.copy()
            ),
            "producer_component_rates_surface_m3d": (
                rate_control.producer_component_rates_surface_m3d.copy()
            ),
            "producer_bhp_mpa": (
                None if rate_control.producer_bhp_mpa is None
                else rate_control.producer_bhp_mpa.copy()
            ),
            "injector_bhp_mpa": (
                None if rate_control.injector_bhp_mpa is None
                else rate_control.injector_bhp_mpa.copy()
            ),
            "diagnostics": diagnostics,
        })
        return diagnostics

    def _advance_n2(
        self,
        previous: BlackOilState,
        candidate: BlackOilState,
        flashes: list[NodeFlash],
        flux: FluxResult,
        dt_days: float,
        gas_component_source_m3d: np.ndarray,
        n2_surface_source_m3d: np.ndarray,
    ) -> tuple[np.ndarray, float]:
        source_n2 = np.asarray(n2_surface_source_m3d, dtype=float)
        if source_n2.shape != (self.node_count,):
            raise ValueError("N2 source must contain one surface rate per node")
        positive_gas = np.maximum(gas_component_source_m3d[:, GAS], 0.0)
        if np.any(source_n2 > positive_gas + 1e-10):
            raise ValueError("N2 injection cannot exceed total injected surface gas")
        old_inventory = (
            np.zeros(self.node_count, dtype=float)
            if previous.n2_inventory_sc_m3 is None else previous.n2_inventory_sc_m3
        )
        node_pv = self.dynamic_node_pv(candidate.pressure_mpa)
        capacity = np.asarray([
            node_pv[index] * (1.0 / flash.pvt.bg) * flash.sg
            for index, flash in enumerate(flashes)
        ])
        matrix = np.diag(capacity / dt_days)
        rhs = old_inventory / dt_days + source_n2

        for edge_index, connection in enumerate(self.connections):
            qg = flux.phase_reservoir_rates_m3d[edge_index, GAS]
            up = flux.phase_upstream_nodes[edge_index, GAS]
            free_gas_surface_flux = qg / flashes[up].pvt.bg
            i, j = connection.i, connection.j
            if free_gas_surface_flux >= 0.0:
                matrix[i, i] += free_gas_surface_flux
                matrix[j, i] -= free_gas_surface_flux
            else:
                matrix[i, j] += free_gas_surface_flux
                matrix[j, j] -= free_gas_surface_flux
            dispersion = connection.n2_dispersive_conductance
            matrix[i, i] += dispersion
            matrix[i, j] -= dispersion
            matrix[j, i] -= dispersion
            matrix[j, j] += dispersion

        inactive = (capacity <= 1e-14) & (np.abs(old_inventory) <= 1e-14) & (np.abs(source_n2) <= 1e-14)
        for index in np.flatnonzero(inactive):
            matrix[index, :] = 0.0
            matrix[index, index] = 1.0
            rhs[index] = 0.0
        fraction = np.linalg.solve(matrix, rhs)
        if np.any(fraction < -1e-8) or np.any(fraction > 1.0 + 1e-8):
            raise RuntimeError(f"N2 fraction left physical bounds: [{fraction.min():.3g}, {fraction.max():.3g}]")
        fraction = np.clip(fraction, 0.0, 1.0)
        inventory = capacity * fraction
        imbalance = inventory.sum() - old_inventory.sum() - dt_days * source_n2.sum()
        denominator = max(abs(inventory.sum() - old_inventory.sum()), abs(dt_days * source_n2.sum()), 1.0)
        return inventory, float(abs(imbalance) / denominator)

    def n2_fraction(self, state: BlackOilState | None = None) -> np.ndarray:
        current = state or self._require_state()
        if current.n2_inventory_sc_m3 is None:
            raise RuntimeError("N2TRACER is disabled")
        flashes = self.flash_all(current)
        node_pv = self.dynamic_node_pv(current.pressure_mpa)
        capacity = np.asarray([
            node_pv[index] * (1.0 / flash.pvt.bg) * flash.sg
            for index, flash in enumerate(flashes)
        ])
        return np.divide(
            current.n2_inventory_sc_m3, capacity,
            out=np.zeros_like(capacity), where=capacity > 1e-14,
        )


def surface_component_rates_from_phase_rates(
    qw_res_m3d: float,
    qo_res_m3d: float,
    qg_res_m3d: float,
    flash: NodeFlash,
) -> np.ndarray:
    """Convert reservoir phase rates to W/O/G surface-component rates."""
    b_w, b_o, b_g = flash.pvt.inverse_fvf
    return np.asarray([
        b_w * qw_res_m3d,
        b_o * qo_res_m3d + flash.rv * b_g * qg_res_m3d,
        b_g * qg_res_m3d + flash.rs * b_o * qo_res_m3d,
    ])
