"""Three-phase Corey and Stone-II relative permeability."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class ThreePhaseRelPerm:
    swc: float = 0.20
    sorw: float = 0.20
    sorg: float = 0.15
    sgc: float = 0.02
    krw_end: float = 0.60
    krg_end: float = 0.80
    krow_end: float = 1.00
    krog_end: float = 1.00
    nw: float = 2.0
    ng: float = 2.0
    now: float = 2.0
    nog: float = 2.0
    gas_linear_fraction: float = 0.0
    hyperbolic_oil_product: bool = False

    def __post_init__(self) -> None:
        values = (self.swc, self.sorw, self.sorg, self.sgc)
        if any(value < 0.0 or value >= 1.0 for value in values):
            raise ValueError("residual and connate saturations must be in [0, 1)")
        if 1.0 - self.swc - self.sorw - self.sgc <= 0.0:
            raise ValueError("water-oil effective-saturation interval must be positive")
        if 1.0 - self.swc - self.sorg - self.sgc <= 0.0:
            raise ValueError("gas-oil effective-saturation interval must be positive")
        if not 0.0 <= self.gas_linear_fraction <= 1.0:
            raise ValueError("gas_linear_fraction must be in [0, 1]")

    def evaluate(self, sw, sg):
        sw = np.asarray(sw, dtype=float)
        sg = np.asarray(sg, dtype=float)
        sw_star = np.clip(
            (sw - self.swc) / (1.0 - self.swc - self.sorw - self.sgc), 0.0, 1.0,
        )
        sg_star = np.clip(
            (sg - self.sgc) / (1.0 - self.swc - self.sorg - self.sgc), 0.0, 1.0,
        )
        krw = self.krw_end * sw_star ** self.nw
        beta_g = self.gas_linear_fraction
        krg = self.krg_end * (
            beta_g * sg_star + (1.0 - beta_g) * sg_star ** self.ng
        )
        krow = self.krow_end * (1.0 - sw_star) ** self.now
        krog = self.krog_end * (1.0 - sg_star) ** self.nog
        if self.hyperbolic_oil_product:
            mobile_oil = np.clip(1.0 - sw_star - sg_star, 0.0, 1.0)
            kro = (
                np.sqrt(self.krow_end * self.krog_end)
                * mobile_oil
                * (1.0 - sw_star) ** max(self.now - 1.0, 0.0)
                * (1.0 - sg_star) ** max(self.nog - 1.0, 0.0)
            )
        else:
            krocw = max(self.krow_end, 1e-14)
            kro = krocw * (
                (krow / krocw + krw) * (krog / krocw + krg)
                - krw
                - krg
            )
        kro = np.clip(kro, 0.0, max(self.krow_end, self.krog_end))
        return krw, kro, krg

    def evaluate_with_derivatives(
        self, sw: float, sg: float
    ) -> tuple[np.ndarray, np.ndarray]:
        """Return relative permeabilities and local d(kr)/d(Sw,Sg)."""

        sw_width = 1.0 - self.swc - self.sorw - self.sgc
        sg_width = 1.0 - self.swc - self.sorg - self.sgc
        sw_raw = (float(sw) - self.swc) / sw_width
        sg_raw = (float(sg) - self.sgc) / sg_width
        sw_star = float(np.clip(sw_raw, 0.0, 1.0))
        sg_star = float(np.clip(sg_raw, 0.0, 1.0))
        dsw = 1.0 / sw_width if 0.0 < sw_raw < 1.0 else 0.0
        dsg = 1.0 / sg_width if 0.0 < sg_raw < 1.0 else 0.0

        krw = self.krw_end * sw_star ** self.nw
        dkrw_dsw = (
            self.krw_end * self.nw * sw_star ** (self.nw - 1.0) * dsw
            if sw_star > 0.0
            else 0.0
        )
        beta_g = self.gas_linear_fraction
        krg = self.krg_end * (
            beta_g * sg_star + (1.0 - beta_g) * sg_star ** self.ng
        )
        dkrg_dsg = self.krg_end * (
            beta_g
            + (
                (1.0 - beta_g) * self.ng * sg_star ** (self.ng - 1.0)
                if sg_star > 0.0
                else 0.0
            )
        ) * dsg

        krow = self.krow_end * (1.0 - sw_star) ** self.now
        krog = self.krog_end * (1.0 - sg_star) ** self.nog
        dkrow_dsw = (
            -self.krow_end
            * self.now
            * (1.0 - sw_star) ** (self.now - 1.0)
            * dsw
        )
        dkrog_dsg = (
            -self.krog_end
            * self.nog
            * (1.0 - sg_star) ** (self.nog - 1.0)
            * dsg
        )

        if self.hyperbolic_oil_product:
            oil_exponent_w = max(self.now - 1.0, 0.0)
            oil_exponent_g = max(self.nog - 1.0, 0.0)
            mobile_raw = 1.0 - sw_star - sg_star
            mobile_oil = float(np.clip(mobile_raw, 0.0, 1.0))
            mobile_derivative = -1.0 if 0.0 < mobile_raw < 1.0 else 0.0
            water_factor = (1.0 - sw_star) ** oil_exponent_w
            gas_factor = (1.0 - sg_star) ** oil_exponent_g
            water_factor_derivative = (
                -oil_exponent_w
                * (1.0 - sw_star) ** (oil_exponent_w - 1.0)
                if oil_exponent_w > 0.0 and sw_star < 1.0
                else 0.0
            )
            gas_factor_derivative = (
                -oil_exponent_g
                * (1.0 - sg_star) ** (oil_exponent_g - 1.0)
                if oil_exponent_g > 0.0 and sg_star < 1.0
                else 0.0
            )
            endpoint = np.sqrt(self.krow_end * self.krog_end)
            kro_raw = endpoint * mobile_oil * water_factor * gas_factor
            dkro_dsw = endpoint * gas_factor * (
                mobile_derivative * water_factor
                + mobile_oil * water_factor_derivative
            ) * dsw
            dkro_dsg = endpoint * water_factor * (
                mobile_derivative * gas_factor
                + mobile_oil * gas_factor_derivative
            ) * dsg
        else:
            krocw = max(self.krow_end, 1e-14)
            water_term = krow / krocw + krw
            gas_term = krog / krocw + krg
            kro_raw = krocw * (
                water_term * gas_term - krw - krg
            )
            dkro_dsw = krocw * (
                (dkrow_dsw / krocw + dkrw_dsw) * gas_term
                - dkrw_dsw
            )
            dkro_dsg = krocw * (
                water_term * (dkrog_dsg / krocw + dkrg_dsg)
                - dkrg_dsg
            )

        kro_limit = max(self.krow_end, self.krog_end)
        kro = float(np.clip(kro_raw, 0.0, kro_limit))
        if not 0.0 < kro_raw < kro_limit:
            dkro_dsw = 0.0
            dkro_dsg = 0.0
        values = np.asarray([krw, kro, krg], dtype=float)
        derivatives = np.asarray(
            [
                [dkrw_dsw, 0.0],
                [dkro_dsw, dkro_dsg],
                [0.0, dkrg_dsg],
            ],
            dtype=float,
        )
        return values, derivatives


@dataclass(frozen=True)
class RegionalThreePhaseRelPerm:
    """Node-indexed SATNUM relative-permeability registry.

    Pressure and well calculations evaluate the table assigned to each node.
    Edge transport receives a deterministic interface table through
    :meth:`for_connection`; identical endpoint SATNUM values preserve the
    original deck table exactly, while unlike endpoints use a transparent
    arithmetic coarse-interface reduction.
    """

    regions: tuple[ThreePhaseRelPerm, ...]
    node_region_index: np.ndarray

    def __post_init__(self) -> None:
        if not self.regions:
            raise ValueError("regional relative permeability requires tables")
        indices = np.asarray(self.node_region_index, dtype=int)
        if indices.ndim != 1 or indices.size == 0:
            raise ValueError("node SATNUM index must be a nonempty vector")
        if np.any(indices < 0) or np.any(indices >= len(self.regions)):
            raise ValueError("node SATNUM index references an unknown table")
        object.__setattr__(self, "node_region_index", indices.copy())

    @property
    def node_count(self) -> int:
        return int(self.node_region_index.size)

    def for_node(self, node_index: int) -> ThreePhaseRelPerm:
        return self.regions[int(self.node_region_index[int(node_index)])]

    def for_connection(
        self,
        left_node: int,
        right_node: int,
    ) -> ThreePhaseRelPerm:
        left = self.for_node(left_node)
        right = self.for_node(right_node)
        if left == right:
            return left
        return blend_three_phase_relperm(left, right)

    def evaluate(self, sw, sg):
        water = np.asarray(sw, dtype=float)
        gas = np.asarray(sg, dtype=float)
        water, gas = np.broadcast_arrays(water, gas)
        if water.ndim == 0:
            return self.regions[0].evaluate(water, gas)
        if water.shape != (self.node_count,):
            raise ValueError(
                "regional relative permeability expects one saturation per node"
            )
        krw = np.empty_like(water)
        kro = np.empty_like(water)
        krg = np.empty_like(water)
        for region_index, table in enumerate(self.regions):
            selected = self.node_region_index == region_index
            if not np.any(selected):
                continue
            one_krw, one_kro, one_krg = table.evaluate(
                water[selected],
                gas[selected],
            )
            krw[selected] = one_krw
            kro[selected] = one_kro
            krg[selected] = one_krg
        return krw, kro, krg


@dataclass(frozen=True)
class EdgewiseThreePhaseRelPerm:
    """Node relperm plus explicit connection-local oil/water tables.

    The node table remains the deck-derived SATNUM table used by pressure and
    well calculations.  ``connection_tables`` only changes transport on the
    named coarse connection, so a strong injection response can be represented
    without assigning the same effective Corey curve to every edge incident on
    a well.
    """

    node_relperm: ThreePhaseRelPerm | RegionalThreePhaseRelPerm
    connection_tables: dict[tuple[int, int], ThreePhaseRelPerm]
    node_tables: dict[int, ThreePhaseRelPerm] = field(default_factory=dict)

    def __post_init__(self) -> None:
        normalized: dict[tuple[int, int], ThreePhaseRelPerm] = {}
        for raw_pair, table in self.connection_tables.items():
            if len(raw_pair) != 2:
                raise ValueError("edge relperm keys must contain two node indices")
            left, right = (int(raw_pair[0]), int(raw_pair[1]))
            if left < 0 or right < 0 or left == right:
                raise ValueError("edge relperm keys must reference two distinct nodes")
            if not isinstance(table, ThreePhaseRelPerm):
                raise TypeError("edge relperm values must be ThreePhaseRelPerm tables")
            key = (min(left, right), max(left, right))
            if key in normalized:
                raise ValueError(f"duplicate edge relperm table for nodes {key}")
            normalized[key] = table
        object.__setattr__(self, "connection_tables", normalized)
        normalized_nodes: dict[int, ThreePhaseRelPerm] = {}
        for raw_index, table in self.node_tables.items():
            node_index = int(raw_index)
            if node_index < 0:
                raise ValueError("node relperm keys must be nonnegative")
            if not isinstance(table, ThreePhaseRelPerm):
                raise TypeError("node relperm values must be ThreePhaseRelPerm tables")
            normalized_nodes[node_index] = table
        object.__setattr__(self, "node_tables", normalized_nodes)

    def for_node(self, node_index: int) -> ThreePhaseRelPerm:
        explicit = self.node_tables.get(int(node_index))
        if explicit is not None:
            return explicit
        if isinstance(self.node_relperm, RegionalThreePhaseRelPerm):
            return self.node_relperm.for_node(node_index)
        return self.node_relperm

    def for_connection(
        self,
        left_node: int,
        right_node: int,
    ) -> ThreePhaseRelPerm:
        key = (min(int(left_node), int(right_node)), max(int(left_node), int(right_node)))
        if key in self.connection_tables:
            return self.connection_tables[key]
        if isinstance(self.node_relperm, RegionalThreePhaseRelPerm):
            return self.node_relperm.for_connection(left_node, right_node)
        return self.node_relperm

    def evaluate(self, sw, sg):
        return self.node_relperm.evaluate(sw, sg)


def blend_three_phase_relperm(
    left: ThreePhaseRelPerm,
    right: ThreePhaseRelPerm,
) -> ThreePhaseRelPerm:
    """Return the symmetric coarse-interface table for unlike SATNUM ends."""

    def mean(name: str) -> float:
        return 0.5 * (float(getattr(left, name)) + float(getattr(right, name)))

    return ThreePhaseRelPerm(
        swc=mean("swc"),
        sorw=mean("sorw"),
        sorg=mean("sorg"),
        sgc=mean("sgc"),
        krw_end=mean("krw_end"),
        krg_end=mean("krg_end"),
        krow_end=mean("krow_end"),
        krog_end=mean("krog_end"),
        nw=mean("nw"),
        ng=mean("ng"),
        now=mean("now"),
        nog=mean("nog"),
        gas_linear_fraction=mean("gas_linear_fraction"),
        hyperbolic_oil_product=(
            left.hyperbolic_oil_product and right.hyperbolic_oil_product
        ),
    )


def relperm_for_node(relperm, node_index: int) -> ThreePhaseRelPerm:
    if isinstance(relperm, (RegionalThreePhaseRelPerm, EdgewiseThreePhaseRelPerm)):
        return relperm.for_node(node_index)
    return relperm


def relperm_for_connection(
    relperm,
    left_node: int,
    right_node: int,
) -> ThreePhaseRelPerm:
    if isinstance(relperm, (RegionalThreePhaseRelPerm, EdgewiseThreePhaseRelPerm)):
        return relperm.for_connection(left_node, right_node)
    return relperm
