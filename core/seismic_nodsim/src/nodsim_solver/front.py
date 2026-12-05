"""Optional sharp-front reference for a single prescribed-flux plug-flow edge.

The edge uses pore volume as its coordinate. A water fraction is advected as
an ideal piston carrier. Black-oil mechanics are solved by the main engine.
"""
from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class PlugFlowEdge:
    pore_volume: float
    slabs: tuple[tuple[float,float], ...]

    def __post_init__(self):
        if (not isfinite(self.pore_volume) or self.pore_volume <= 0. or not self.slabs
                or any(not isfinite(width) or not isfinite(fraction) or width <= 0. or not 0. <= fraction <= 1.
                       for width,fraction in self.slabs)
                or abs(sum(width for width,_ in self.slabs)-self.pore_volume) > 1e-12*self.pore_volume):
            raise ValueError('invalid edge pore volume or slab volume/fraction')

    @property
    def water(self):
        return sum(width*fraction for width,fraction in self.slabs)

    def advance(self, rate, dt, water_fraction):
        """Advance prescribed signed reservoir rate and return inlet/outlet ledgers."""
        if not all(isfinite(x) for x in (rate,dt,water_fraction)) or dt < 0. or not 0. <= water_fraction <= 1.:
            raise ValueError('invalid signed flow, timestep or inlet fraction')
        moved = abs(rate)*dt
        if not isfinite(moved):
            raise ValueError('displaced volume overflow')
        forward = rate>=0.
        slabs = self.slabs if forward else self.slabs[::-1]
        filled = min(moved,self.pore_volume)
        survivors = [(filled,water_fraction)] if filled else []
        remaining = self.pore_volume-filled
        discharged = (moved-filled)*water_fraction
        for width,fraction in slabs:
            keep = min(remaining,width)
            if keep:
                if survivors and survivors[-1][1]==fraction:
                    survivors[-1]=(survivors[-1][0]+keep,fraction)
                else:
                    survivors.append((keep,fraction))
            remaining -= keep
            discharged += (width-keep)*fraction
        edge = PlugFlowEdge(self.pore_volume,tuple(survivors if forward else survivors[::-1]))
        return edge,dict(water_in=moved*water_fraction,water_out=discharged,
                         oil_in=moved*(1.-water_fraction),oil_out=moved-discharged)
