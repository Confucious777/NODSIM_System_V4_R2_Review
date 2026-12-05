"""Exact synthetic plug-flow breakthrough and reversal reference."""
import argparse
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from nodsim_solver.front import PlugFlowEdge
from .cases import ROOT
from .validate import table,dump
from .figures import export,PHASE_COLOR


def run():
    edges=PlugFlowEdge(10.,((10.,0.),))
    rows=[]
    water_net=0.
    for i in range(1,21):
        rate,fraction=(2.,1.) if i<=12 else (-2.,0.)
        edges,ledger=edges.advance(rate,.5,fraction)
        water_net += ledger['water_in']-ledger['water_out']
        rows.append(dict(day=i*.5,signed_total_rate=rate,water_inventory=edges.water,
                         water_residual=edges.water-water_net,**ledger))
    checks=dict(breakthrough_at_5_days=all(row['water_out']==0. for row in rows[:10]) and rows[10]['water_out']==1.,
                reversal_exports_water=rows[12]['water_out']==1.,
                water_conservation=max(abs(row['water_residual']) for row in rows)<=1e-12)
    return rows,checks


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results',type=Path,default=ROOT/'outputs/v20b')
    options=parser.parse_args()
    root=options.results
    figure=root/'figures'; figure.mkdir(parents=True,exist_ok=True)
    rows,checks=run()
    table(root/'X02_ideal_edge_front.csv',rows)
    dump(root/'X02_ideal_edge_front_checks.json',checks)
    print(checks)
    fig,a=plt.subplots(1,2,figsize=(10,3.8),layout='constrained')
    t=[0.,*[row['day'] for row in rows]]
    a[0].plot(t,[0.,*[row['water_inventory'] for row in rows]],c=PHASE_COLOR[0]); a[0].set(xlabel='Time (d)',ylabel='Water in edge (rm³)')
    a[1].step(t,[0.,*[2.*row['water_out'] for row in rows]],where='pre',c=PHASE_COLOR[0]); a[1].set(xlabel='Time (d)',ylabel='Water produced at outlet (rm³/d)')
    for ax in a:
        ax.axvline(5.,ls='--',c='#657483',label='Breakthrough')
        ax.axvline(6.,ls=':',c='#657483',label='Flow reversal')
    a[0].legend()
    export(fig,figure,'13_ideal_edge_front','X02  Ideal plug flow · prescribed rate and pore volume')
    if not all(checks.values()):
        raise SystemExit(1)
