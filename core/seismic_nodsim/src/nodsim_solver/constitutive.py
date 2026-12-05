"""Table PVT and node-region constitutive laws, using MPa and cP."""
import numpy as np
from numba import njit

from .pvt.pvt import WaterPVT, OilPVT, GasPVT, OilBranch, GasBranch, BlackOilPVT
from .pvt.fast_pvt import CompiledBlackOilPVT, _evaluate_one_kernel


def pvt_table(config):
    if 'pvt_tables' in config:
        table = config['pvt_tables']
        validate_table(table)
        water = WaterPVT(**table['water'])
        oil = OilPVT([OilBranch(v['rs'], np.array(v['p_MPa']), np.array(v['B']),
                                np.array(v['mu_cP'])) for v in table['oil']])
        gas = GasPVT([GasBranch(v['p_MPa'], np.array(v['rv']), np.array(v['B']),
                                np.array(v['mu_cP'])) for v in table['gas']])
        return BlackOilPVT(water=water, oil=oil, gas=gas, **table['densities'])
    water = WaterPVT(config['p_ref'], config['water_B_ref'], config['water_cr'], config['water_mu'])
    pressures = [8., 20., 35., 60.]
    oil, gas = [], []
    for i, p in enumerate(pressures):
        branch = np.array([p, p + 10., p + 35.])
        oil.append(OilBranch([.5, 5., 8., 14.][i], branch,
                             (1.03 + .035*i) * np.exp(-.002*(branch-p)),
                             config['oil_mu'] * (1-.08*i) * np.exp(.003*(branch-p))))
        gas.append(GasBranch(p, np.array([.001 + .00015*i, 0.]),
                             np.array([.075, .074])*(20./p)**.75,
                             np.array([1., .96])*config['gas_mu']*(1 + .04*i)))
    return BlackOilPVT(water=water, oil=OilPVT(oil), gas=GasPVT(gas),
                       rho_w_sc=1000., rho_o_sc=790., rho_g_sc=1.15)



def validate_table(table):
    """Prevent inherited interpolation floors from hiding malformed input PVT."""
    w = table['water']
    if (not np.isfinite(list(w.values())).all() or w['reference_pressure_mpa'] <= 0
            or w['formation_volume_factor'] <= 0 or w['viscosity_cp'] <= 0
            or w['compressibility_per_mpa'] < 0):
        raise ValueError('invalid water PVT table values')
    densities = np.array(list(table['densities'].values()),float)
    if not np.isfinite(densities).all() or np.any(densities <= 0.):
        raise ValueError('stock-tank densities must be positive')
    for phase, grid_key in (('oil','p_MPa'),('gas','rv')):
        if not table[phase]:
            raise ValueError(f'empty {phase} PVT table')
        for branch in table[phase]:
            grid,volume,viscosity = (np.asarray(branch[key],float) for key in (grid_key,'B','mu_cP'))
            if (grid.ndim != 1 or not len(grid) or grid.shape!=volume.shape or grid.shape!=viscosity.shape
                    or not np.isfinite(np.r_[grid,volume,viscosity]).all() or len(np.unique(grid))!=len(grid)
                    or np.any(volume<=0.) or np.any(viscosity<=0.)):
                raise ValueError(f'invalid {phase} branch tables')
            if phase=='oil' and (not np.isfinite(branch['rs']) or branch['rs']<0 or np.any(grid<=0.)):
                raise ValueError('invalid oil composition or pressure')
            if phase=='gas' and (not np.isfinite(branch['p_MPa']) or branch['p_MPa']<=0 or np.any(grid<0.) or grid[0]!=grid.max()):
                raise ValueError('PVTG first entry must be saturated (maximum Rv)')
    bubble = [min(v['p_MPa']) for v in sorted(table['oil'],key=lambda v:v['rs'])]
    if np.any(np.diff(bubble)<=0.):
        raise ValueError('bubble pressure must increase with the PVTO Rs branch')


DEFAULT = dict(p_ref=20., rock_cr=.008, water_B_ref=1.02, water_cr=.0004,
               water_mu=.53, oil_mu=1.55, gas_mu=.08, swc=.12, sor=.14, sgr=0.,
               krw_end=.75, kro_end=1., krg_end=.85, nw=1.8, no=1.8, ng=1.5,
               pcow_mpa=0., pcgo_mpa=0.)
ROCK, SWC, SOR, SGR, KW, KO, KG, NW, NO, NG, PCW, PCG = range(12)
KEYS = ('rock_cr','swc','sor','sgr','krw_end','kro_end','krg_end','nw','no','ng','pcow_mpa','pcgo_mpa')


def compile_region(config):
    values = np.array([config[k] for k in KEYS], float)
    if (not np.isfinite(values).all() or np.any(values < 0) or
            values[SWC:SOR+2].sum() >= 1 or np.any(values[NW:NG+1] <= 0) or
            np.any(values[KW:KG+1] > 1)):
        raise ValueError('invalid rock, Corey or capillary parameters')
    coefficients = np.array([config[k] for k in ('water_B_ref','water_mu','oil_mu','gas_mu','water_cr')])
    if not np.isfinite(coefficients).all() or np.any(coefficients[:4] <= 0) or coefficients[4] < 0:
        raise ValueError('invalid fluid parameters')
    if 'relperm_table' in config:
        table = config['relperm_table']
        if set(table) != {'SWOF', 'SGOF'}:
            raise ValueError('relative permeability requires SWOF and SGOF')
        swof, sgof = [np.asarray(table[key], dtype=float) for key in ('SWOF', 'SGOF')]
        for rows in (swof, sgof):
            if (rows.ndim != 2 or rows.shape[1] != 4 or len(rows) < 2 or not np.isfinite(rows).all()
                    or np.any(np.diff(rows[:, 0]) <= 0.) or np.any(rows[:, :3] < 0.)
                    or np.any(rows[:, :3] > 1.)):
                raise ValueError('invalid saturation function table')
        if swof[0, 2] <= 0. or not np.isclose(swof[0, 2], sgof[0, 2]):
            raise ValueError('incompatible SWOF and SGOF oil endpoints')
        values = np.r_[values, len(swof), swof.T.ravel(), sgof.T.ravel()]
    return values, CompiledBlackOilPVT(pvt_table(config)).scalar_kernel_args


@njit(cache=True)
def initial_point(p, sw, sg, fraction, flags, pvt):
    saturated = _evaluate_one_kernel(p, np.nan, np.nan, flags[0], flags[1], *pvt)
    so = 1. - sw - sg
    rs = saturated[6] * (1. if sg > 0 else fraction) if so > 0 else 0.
    rv = saturated[7] if so > 0 and sg > 0 else 0.
    props = _evaluate_one_kernel(p, rs, rv, flags[0], flags[1], *pvt)
    return np.array([p, sw/props[0], so/props[1] + rv*sg/props[2], sg/props[2] + rs*so/props[1]])


@njit(cache=True)
def point(state, flags, law, pvt):
    """Recover exact phase volumes from the conservatively stored components."""
    p, w, o, g = state
    props = _evaluate_one_kernel(p, np.nan, np.nan, flags[0], flags[1], *pvt)
    rs_sat, rv_sat = props[6], props[7]
    if rs_sat*rv_sat >= 1.:
        raise ValueError('PVT requires Rs*Rv < 1')
    rs, rv = 0., 0.
    so, sg = 0., 0.
    if o > 0 and g <= o * rs_sat:
        rs = g / o
        props = _evaluate_one_kernel(p, rs, 0., flags[0], flags[1], *pvt)
        so = o * props[1]
    elif g > 0 and o <= g * rv_sat:
        rv = o / g
        props = _evaluate_one_kernel(p, 0., rv, flags[0], flags[1], *pvt)
        sg = g * props[2]
    elif o > 0 or g > 0:
        rs, rv = rs_sat, rv_sat
        determinant = 1. - rs*rv
        so = props[1] * (o-rv*g) / determinant
        sg = props[2] * (g-rs*o) / determinant
    sw = w*props[0]
    if len(law) > len(KEYS):
        nw = int(law[12])
        water = law[13:13+4*nw].reshape((4, nw))
        gas = law[13+4*nw:].reshape((4, -1))
        kw = np.interp(sw, water[0], water[1])
        kg = np.interp(sg, gas[0], gas[1])
        krow = np.interp(sw, water[0], water[2])
        krog = np.interp(sg, gas[0], gas[2])
        ko0 = water[2, 0]
        ko = min(ko0, max(0., ko0*((krow/ko0+kw)*(krog/ko0+kg)-kw-kg))) if so > 0 else 0.
        pcw = np.interp(sw, water[0], water[3])
        pcg = np.interp(sg, gas[0], gas[3])
    else:
        kw, ko, kg, pcw, pcg = corey(sw, so, sg, law)
    pure = _evaluate_one_kernel(p, 0., 0., flags[0], flags[1], *pvt)
    return np.array([sw, so, sg, kw/props[3], ko/props[4], kg/props[5],
                     1./props[0], 1./props[1], 1./props[2], props[8], props[9], props[10],
                     rs, rv, 1./(pure[0]*pure[3]), 1./(pure[2]*pure[5]),
                     p-pcw, p, p+pcg, pure[8], pure[10], 1./pure[0], 1./pure[2]])


@njit(cache=True)
def corey(sw, so, sg, law):
    water = min(1., max(0., (sw-law[SWC])/(1.-law[SWC]-law[SOR])))
    gas = min(1., max(0., (sg-law[SGR])/(1.-law[SWC]-law[SOR]-law[SGR])))
    kw = law[KW]*water**law[NW]
    kg = law[KG]*gas**law[NG]
    ko = 0.
    if so > 0 and law[KO] > 0:
        kw_o = law[KO]*(1.-water)**law[NO]
        kg_o = law[KO]*(1.-gas)**law[NO]
        ko = min(law[KO], max(0., law[KO]*((kw_o/law[KO]+kw)*(kg_o/law[KO]+kg)-kw-kg)))
    return kw, ko, kg, law[PCW]*(1.-min(1.,max(0.,sw))), law[PCG]*(1.-min(1.,max(0.,sg)))


@njit(cache=True)
def region_points(states, indices, flags, law, pvt):
    result = np.empty((len(indices), 23))
    for i in range(len(indices)):
        result[i] = point(states[indices[i]], flags, law, pvt)
    return result
