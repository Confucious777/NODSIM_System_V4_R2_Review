"""Reproducible scientific graphics sourced from accepted History artifacts."""
import argparse
import json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.lines import Line2D
from matplotlib.colors import TwoSlopeNorm, LogNorm
import numpy as np
import pandas as pd
from nodsim_examples.v20b.figures import export, COLORS
from .run import OUT

RED='#d62728'; PRIOR='#788da5'; HOLD='#e8f1fa'; TRUTH='#1a2028'; POST_BAND='#f3bbb0'
CASES=('C01','C02','C03')
RATE=[('oil_rate','Oil rate'),('water_rate','Water rate'),('gas_rate','Gas rate')]
COL=[COLORS['cavity'],COLORS['well'],COLORS['vug']]


def load(root, key):
    p=root/key
    summary=json.loads((p/'summary.json').read_text('utf8'))
    params=pd.read_csv(p/'parameter_summary.csv')
    data=pd.read_csv(p/'responses.csv',dtype={'location':str})
    return summary,params,data


def base_figures(root,out,cases):
    fig,ax=plt.subplots(figsize=(8,4.7),layout='constrained')
    for key,summary,_,_ in cases:
        steps=summary['iterations']
        ax.plot([v['iteration'] for v in steps],[v['mean_model_nrmse'] for v in steps],'-o',label=key,color=COL[CASES.index(key)])
    ax.axhline(1.,color='#8a95a1',lw=1,ls=':',label='1 σ benchmark')
    ax.set(yscale='log',xlabel='ES-MDA update count',ylabel='Observation-error-weighted RMSE',xticks=range(5)); ax.legend()
    export(fig,out,'C01_iteration_error','History misfit by ES-MDA update')

    fig,axes=plt.subplots(1,3,figsize=(15,7.3),layout='constrained')
    for ax,(key,summary,p,_) in zip(axes,cases):
        y=np.arange(len(p))
        ax.hlines(y-.13,p.prior_p05,p.prior_p95,color=PRIOR,lw=2)
        ax.hlines(y+.13,p.posterior_p05,p.posterior_p95,color=RED,lw=2)
        ax.scatter(p.prior_median,y-.13,s=15,color=PRIOR,label='Prior median and P05–P95')
        ax.scatter(p.posterior_median,y+.13,s=15,color=RED,label='Posterior median and P05–P95')
        ax.scatter(p.truth,y,s=22,color=TRUTH,marker='D',label='Synthetic truth',zorder=4)
        ax.axvline(1.,c='#8a95a1',lw=1,ls=':'); ax.set(yticks=y,yticklabels=p.name,xlabel='Physical multiplier',title=f"{key} · {summary['parameters']} groups")
        ax.tick_params(axis='y',labelsize=8); ax.invert_yaxis()
    axes[0].legend(loc='lower right',fontsize=8)
    export(fig,out,'C02_multipliers','Initial ensemble, reference truth and posterior parameter ranges')

    with np.load(root/'C03/ensemble_arrays.npz') as data:
        prior=np.exp(data['prior_log']); post=np.exp(data['posterior_log'])
    p=cases[2][2]
    names=['PV_C','PV_F','PV_Mv','PV_local','Tflow_west','Tflow_east','Tex','WI_W-A']
    fig,axes=plt.subplots(2,4,figsize=(12,6.6),layout='constrained',sharex=True)
    for ax,name in zip(axes.flat,names):
        i=p.index[p.name==name][0]
        edges=np.linspace(p.lower[i],p.upper[i],18)
        ax.hist(prior[:,i],bins=edges,histtype='step',color=PRIOR,ls='--',lw=1.5,label='Prior')
        ax.hist(post[:,i],bins=edges,histtype='stepfilled',color=RED,alpha=.5,label='Posterior')
        ax.axvline(p.truth[i],color=TRUTH,ls=':',label='Synthetic truth'); ax.set_title(name)
    axes[0,0].legend(fontsize=8)
    fig.supxlabel('Multiplier'); fig.supylabel('Ensemble members')
    export(fig,out,'C03_parameter_distributions','C03 parameter distributions before and after calibration')


def curves(ax,table,cutoff,end,*,interval=False,unit='',legend=False,band=False):
    ax.axvspan(cutoff,end,color=HOLD,label='Withheld period')
    if len(table):
        g=table.sort_values('day').set_index('day')
        times=g.index.to_numpy(float)
        # Reindex daily reports so controlled or shut spans are visible as gaps.
        if interval:
            g=g.reindex(np.arange(1.,end+1.)); times=g.index.to_numpy(float)
        ax.plot(times,g.prior_mean,c=PRIOR,lw=1.35,ls='--',label='Prior mean')
        ax.plot(times,g.posterior_mean,c=RED,lw=1.45,label='Posterior mean')
        if band:
            ax.fill_between(times,g.prior_p05.to_numpy(float),g.prior_p95.to_numpy(float),color=PRIOR,alpha=.19,label='Prior P05–P95')
            ax.fill_between(times,g.posterior_p05.to_numpy(float),g.posterior_p95.to_numpy(float),color=POST_BAND,alpha=.58,label='Posterior P05–P95')
        history=g[g.index<=cutoff]
        unseen=g[g.index>cutoff]
        ax.scatter(history.index,history.value,c=TRUTH,s=7,marker='o',label='History observation',zorder=4)
        ax.scatter(unseen.index,unseen.value,facecolors='none',edgecolors=TRUTH,s=13,marker='o',lw=.8,label='Withheld truth',zorder=4)
    ax.set_xlim(0.,end); ax.yaxis.set_major_locator(plt.MaxNLocator(3))
    if unit: ax.set_ylabel(unit,fontsize=8)
    if legend: ax.legend(fontsize=6,loc='best',ncol=2)


def well_curves(root,out,cases):
    for key,summary,_,data in cases:
        wells=json.loads((root/key/'network.json').read_text('utf8'))['wells']
        end=summary['end_day']; cut=summary['history_end']
        for start in range(0,len(wells),8):
            block=wells[start:start+8]
            fig,axes=plt.subplots(len(block),3,figsize=(13,1.48*len(block)+1.4),layout='constrained',sharex=True,squeeze=False)
            for i,w in enumerate(block):
                for j,(kind,lab) in enumerate(RATE):
                    ax=axes[i,j]; f=data[(data.location==w)&(data.kind==kind)]
                    curves(ax,f,cut,end,interval=True,legend=i==0 and j==0)
                    if i==0: ax.set_title(lab+' (sm³/d)')
                    if i==len(block)-1: ax.set_xlabel('Day')
                    if j==0: ax.set_ylabel(w,rotation=0,ha='right',va='center',labelpad=16,fontsize=8)
            export(fig,out,f'C04-C06_{key}_well_rates_{start//8+1}',f'{key} · Daily oil, water and gas rates by well')
    key,summary,_,data=cases[2]
    wells=json.loads((root/key/'network.json').read_text('utf8'))['wells']; end=summary['end_day']; cut=summary['history_end']
    for number,(kind,lab) in enumerate(RATE,4):
        fig,axes=plt.subplots(4,4,figsize=(13,8.5),layout='constrained',sharex=True)
        for i,(ax,w) in enumerate(zip(axes.flat,wells)):
            curves(ax,data[(data.location==w)&(data.kind==kind)],cut,end,interval=True,legend=i==0,unit='sm³/d' if i%4==0 else '')
            ax.set_title(w,fontsize=9)
            if i>=12: ax.set_xlabel('Day')
        export(fig,out,f'C{number:02}_C03_{kind}',f'C03 · {lab} · 16-well observations and withheld truth')
    for key,summary,_,data in cases:
        wells=json.loads((root/key/'network.json').read_text('utf8'))['wells']; end=summary['end_day']; cut=summary['history_end']
        count=min(len(wells),4); height=int(np.ceil(len(wells)/count))
        fig,axes=plt.subplots(height,count,figsize=(count*3.4,height*2.15+.7),layout='constrained',sharex=True,squeeze=False)
        for i,(ax,w) in enumerate(zip(axes.flat,wells)):
            bhp=data[(data.location==w)&(data.kind=='bhp')]
            # Break lines at controlled points by using schedule snapshots for possible reporting dates.
            if len(bhp):
                days=np.sort(data.day.unique()); table=bhp.set_index('day').reindex(days).rename_axis('day').reset_index()
                curves(ax,table,cut,end,legend=i==int(next((j for j,v in enumerate(wells) if ((data.location==v)&(data.kind=='bhp')).any()),0)),unit='MPa' if i%count==0 else '')
            else:
                ax.axvspan(cut,end,color=HOLD); ax.text(.5,.5,'BHP prescribed or unavailable',ha='center',va='center',transform=ax.transAxes,fontsize=8); ax.set_xlim(0,end)
            ax.set_title(w,fontsize=9)
            if i//count==height-1: ax.set_xlabel('Day')
        for ax in list(axes.flat)[len(wells):]: ax.axis('off')
        export(fig,out,f'C07_{key}_BHP',f'{key} · Independent flowing bottom-hole pressure')


def prediction(root,out,cases):
    fig,axes=plt.subplots(1,3,figsize=(13,4.1),layout='constrained')
    for i,(ax,(key,s,_,data)) in enumerate(zip(axes,cases)):
        cut=s['history_end']; end=s['end_day']
        ax.axvspan(cut,end,color=HOLD,label='Withheld period')
        for label,col,ls in [('prior',PRIOR,'--'),('posterior',RED,'-')]:
            errors=((data[f'{label}_mean']-data.value)/data.sigma)**2
            x=np.sqrt(errors.groupby(data.day).mean()); ax.plot(x.index,x,c=col,ls=ls,lw=1.5,label=label.title())
        ax.set(xlabel='Day',title=key,yscale='log');
        if not i: ax.set_ylabel('Daily error-weighted RMSE'); ax.legend(fontsize=8)
    export(fig,out,'C08_held_out_error','History and withheld forecast under changed well controls')

    _,s,_,data=cases[2]
    fig,axes=plt.subplots(2,2,figsize=(12,7),layout='constrained')
    definitions=[('W-A','oil_rate','Oil rate (sm³/d)'),('W-B','gas_rate','Gas rate (sm³/d)'),
                 ('W-C','bhp','BHP (MPa)'),('37','pressure','Node pressure (MPa)')]
    for i,(ax,(name,k,label)) in enumerate(zip(axes.flat,definitions)):
        t=data[(data.location==name)&(data.kind==k)]
        curves(ax,t,s['history_end'],s['end_day'],unit=label,interval=k.endswith('_rate'),legend=i==0,band=True)
        ax.set(xlabel='Day',title=f"{'Node ' if k=='pressure' else ''}{name}")
    export(fig,out,'C09_uncertainty','C03 · Prior and posterior predictive intervals')

    _,_,p,_=cases[2]
    corr=pd.read_csv(root/'C03/posterior_correlations.csv',index_col=0)
    direct=pd.read_csv(root/'C03/history_only_direct_sensitivity.csv').set_index('parameter').loc[p.name]
    order=np.argsort(direct.rms_full_swing_sigma.to_numpy())
    fig,axes=plt.subplots(1,2,figsize=(13,8.4),layout='constrained',width_ratios=[.7,1.3])
    axes[0].scatter(direct.rms_full_swing_sigma.iloc[order],np.arange(len(p)),s=21,color=COLORS['vug'])
    axes[0].axvline(1.,color=PRIOR,ls=':',label='1 σ RMS'); axes[0].legend(fontsize=8)
    axes[0].set(yticks=np.arange(len(p)),yticklabels=p.name.iloc[order],xlabel='RMS response swing / observation σ',
                xscale='log',title='One-group perturbation (0.833× to 1.2×)')
    axes[0].tick_params(axis='y',labelsize=8)
    m=axes[1].imshow(corr.to_numpy(),vmin=-1,vmax=1,cmap='RdBu_r'); axes[1].set(xticks=range(len(p)),yticks=range(len(p)),xticklabels=p.name,yticklabels=p.name,title='Posterior log-parameter correlation')
    axes[1].tick_params(axis='x',labelrotation=90,labelsize=7); axes[1].tick_params(axis='y',labelsize=7)
    fig.colorbar(m,ax=axes[1],shrink=.8,label='Correlation')
    export(fig,out,'C10_identifiability','C03 parameter sensitivity and posterior correlations')


def spatial(root,out):
    pre=json.loads((root/'C03/network.json').read_text('utf8'))
    post=json.loads((root/'C03/posterior_network.json').read_text('utf8'))
    xy=np.array([n['xyz'][:2] for n in pre['nodes']]); xy=(xy-xy.min(0))/1000
    before=np.array([n['pv'] for n in pre['nodes']]); after=np.array([n['pv'] for n in post['nodes']]); norm=LogNorm(vmin=min(before.min(),after.min()),vmax=max(before.max(),after.max()))
    fig,axes=plt.subplots(1,3,figsize=(15,4.6),layout='constrained')
    markers={'cavity':'o','fracture':'^','vug':'s','matrix':'D'}
    for ax,title,pv in zip(axes,['Nominal PV','Posterior point PV','Posterior / nominal PV'],[before,after,after/before]):
        for medium,marker in markers.items():
            ids=np.array([n['medium']==medium for n in pre['nodes']]);
            if not np.any(ids): continue
            scale=norm if ' / ' not in title else TwoSlopeNorm(vmin=.4,vcenter=1.,vmax=2.5)
            pts=ax.scatter(*xy[ids].T,s=47,marker=marker,c=pv[ids],norm=scale,cmap='viridis' if ' / ' not in title else 'RdBu_r',edgecolors='#23314A',lw=.45,label=medium)
        ax.set(title=title,xlabel='Local easting (km)',ylabel='Local northing (km)',aspect='equal')
        fig.colorbar(pts,ax=ax,shrink=.7,label='m³' if ' / ' not in title else 'Multiplier')
    axes[0].legend(fontsize=7)
    export(fig,out,'C11_pv_network','C03 · Nominal and posterior point pore-volume maps')

    fig,axes=plt.subplots(1,3,figsize=(14,4.6),layout='constrained',width_ratios=[1,1,1.3])
    ratio_norm=TwoSlopeNorm(vmin=.4,vcenter=1.,vmax=2.5)
    for ax,kind in zip(axes[:2],['Tflow','Tex']):
        edges=[(a,b) for a,b in zip(pre['links'],post['links']) if a[kind]>0]
        segs=np.array([xy[[a['a'],a['b']]] for a,_ in edges]); values=np.array([b[kind]/a[kind] for a,b in edges])
        edgeset=LineCollection(segs,cmap='RdBu_r',norm=ratio_norm,lw=2.5,array=values)
        ax.add_collection(edgeset); ax.scatter(*xy.T,c='#374960',s=9,zorder=3)
        ax.set(title=f'{kind} posterior / nominal',xlabel='Local easting (km)',ylabel='Local northing (km)',aspect='equal'); fig.colorbar(edgeset,ax=ax,shrink=.7)
    wi0=np.array([sum(q['WI'] for q in pre['completions'] if q['well']==w) for w in pre['wells']])
    wi1=np.array([sum(q['WI'] for q in post['completions'] if q['well']==w) for w in pre['wells']])
    y=np.arange(len(wi0)); axes[2].barh(y-.16,wi0,.3,color=PRIOR,label='Nominal'); axes[2].barh(y+.16,wi1,.3,color=RED,label='Posterior point'); axes[2].set(yticks=y,yticklabels=pre['wells'],xlabel='Sum of completion WI [m³/(d·MPa)]',title='Well-index distribution'); axes[2].invert_yaxis(); axes[2].tick_params(axis='y',labelsize=7); axes[2].legend(fontsize=8)
    export(fig,out,'C12_transmissibility_and_WI','C03 · Transmissibility and well index before and after calibration')


def performance(out,cases):
    fig,axes=plt.subplots(1,2,figsize=(10,4.1),layout='constrained')
    for i,(key,s,_,_) in enumerate(cases):
        axes[0].plot(range(5),[v['forward_seconds'] for v in s['iterations']],'-o',color=COL[i],label=f"{key} · {s['members']} members")
    axes[0].set(xlabel='ES-MDA update count',ylabel='Forward batch wall time (s)',xticks=range(5)); axes[0].legend(fontsize=8)
    hist=np.array([s['history_wall_seconds'] for _,s,_,_ in cases]); pred=np.array([sum(s['forecast_wall_seconds'].values()) for _,s,_,_ in cases]); total=np.array([s['total_wall_seconds'] for _,s,_,_ in cases]);
    for values,offset,color,label in [(hist,np.zeros(3),COL[1],'History'),(pred,hist,COL[2],'Prediction ensembles'),(total-hist-pred,hist+pred,COL[0],'Truth and outputs')]:
        axes[1].bar(CASES,values,bottom=offset,color=color,label=label)
    axes[1].set(ylabel='Wall time (s)'); axes[1].legend(fontsize=8)
    export(fig,out,'C13_wall_time','CPU ensemble runtime and end-to-end calibration time')


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__); cli.add_argument('--results',type=Path,default=OUT); args=cli.parse_args()
    root=args.results; out=root/'figures'; out.mkdir(parents=True,exist_ok=True)
    cases=[(key,*load(root,key)) for key in CASES]
    base_figures(root,out,cases); well_curves(root,out,cases); prediction(root,out,cases); spatial(root,out); performance(out,cases)
