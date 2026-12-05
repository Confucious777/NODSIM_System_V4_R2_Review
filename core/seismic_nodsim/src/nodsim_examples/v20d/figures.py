"""V2.0-D scientific figures and cumulative interval diagnostics."""
import argparse
import json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.collections import LineCollection
from matplotlib.colors import LogNorm
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from nodsim_examples.v20b.figures import COLORS,export
from nodsim_examples.v20c.figures import curves, PRIOR, RED, HOLD, TRUTH

PHASES=('water','oil','gas')
PAL=('#2779A4','#D96B4C','#368F8B')


def archived(path):
    with np.load(path,allow_pickle=False) as data:
        return dict(data)


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def cumulative_at(run,times):
    days=run['day']; prod=np.maximum(0.,-run['well_rate'][1:])
    left=days[:-1]; right=days[1:]
    weights=np.maximum(0.,np.minimum(np.asarray(times)[:,None],right)-left)
    return np.einsum('ts,swc->twc',weights,prod)


def forecast_plots(output,data,network,prior,posterior,truth,cut,end):
    figs=output/'figures'; wells=network['wells']
    for start in range(0,len(wells),8):
        block=wells[start:start+8]
        short=('oil','water','gas')
        fig,axes=plt.subplots(len(block),3,figsize=(13,13.7),layout='constrained',sharex=True,squeeze=False)
        for i,well in enumerate(block):
            for j,phase in enumerate(short):
                ax=axes[i,j]; table=data[(data.location==well)&(data.kind==phase+'_rate')].set_index('day')
                table=table.reindex(np.arange(3.,end+1.,3.)).rename_axis('day').reset_index()
                curves(ax,table,cut,end,legend=i==0 and j==0)
                if j==0: ax.set_ylabel(well,rotation=0,ha='right',va='center',labelpad=16,fontsize=8)
                if i==0: ax.set_title(phase.title()+' production (sm³/d)')
                if i==len(block)-1: ax.set_xlabel('Day')
        export(fig,figs,f'D04_井组产量_{start//8+1}','D01 · Well production rates averaged over reported intervals')
    fig,axes=plt.subplots(4,4,figsize=(13.2,8.8),layout='constrained',sharex=True)
    all_days=np.sort(data.day.unique())
    for i,(ax,well) in enumerate(zip(axes.flat,wells)):
        table=data[(data.location==well)&(data.kind=='bhp')].set_index('day').reindex(all_days).rename_axis('day').reset_index()
        curves(ax,table,cut,end,legend=i==0,unit='MPa' if i%4==0 else '')
        ax.set_title(well,fontsize=9)
        if i>=12: ax.set_xlabel('Day')
    export(fig,figs,'D05_井底压力','D01 · Flowing bottom-hole pressure under independent controls')

    time=np.arange(end+1)
    all_runs=[truth,prior,posterior]
    curves_data=np.stack([cumulative_at(x,time) for x in all_runs])
    ledger=[]
    for period,first,last in [('history',0,cut),('holdout',cut,end)]:
        tally=curves_data[:,last]-curves_data[:,first]
        for k,well in enumerate([*wells,'TOTAL']):
            selected=tally[:,k] if k<len(wells) else tally.sum(1)
            for j,phase in enumerate(PHASES):
                target,initial,fit=selected[:,j]
                ledger.append(dict(period=period,well=well,phase=phase,truth_sm3=target,prior_sm3=initial,posterior_sm3=fit,
                                   prior_signed_error_sm3=initial-target,posterior_signed_error_sm3=fit-target,
                                   prior_percent=100*(initial-target)/target if target>1e-8 else None,
                                   posterior_percent=100*(fit-target)/target if target>1e-8 else None))
    pd.DataFrame(ledger).to_csv(output/'cumulative_production_by_well.csv',index=False,encoding='utf-8-sig')
    totals=curves_data.sum(2)
    fig,axes=plt.subplots(1,3,figsize=(12,4.2),layout='constrained')
    for j,(ax,phase) in enumerate(zip(axes,('oil','water','gas'))):
        k=PHASES.index(phase); ax.axvspan(cut,end,color=HOLD,label='Withheld period')
        for index,color,style,name in [(0,TRUTH,':','Truth'),(1,PRIOR,'--','Nominal'),(2,RED,'-','Posterior point')]:
            ax.plot(time,totals[index,:,k],color=color,ls=style,lw=1.6,label=name)
        ax.set(title=phase.title(),xlabel='Day',ylabel='Cumulative production (sm³)')
    axes[0].legend(fontsize=8)
    export(fig,figs,'D06_累计油水气','D01 · Total cumulative stock-tank production across 16 wells')

    fig,ax=plt.subplots(figsize=(8,4.15),layout='constrained')
    ax.axvspan(cut,end,color=HOLD,label='Withheld period')
    for label,col,ls in [('prior',PRIOR,'--'),('posterior',RED,'-')]:
        error=((data[label+'_mean']-data.value)/data.sigma)**2
        values=np.sqrt(error.groupby(data.day).mean()); ax.plot(values.index,values,c=col,ls=ls,label=label.title())
    ax.set(xlabel='Day',ylabel='Weighted RMSE by reporting day',yscale='log'); ax.legend()
    export(fig,figs,'D07_独立预测误差','D01 · Dynamic misfit during history and withheld controls')

    chosen=[('W-A','oil_rate'),('W-B','gas_rate'),('W-C','bhp'),('37','pressure')]
    fig,axes=plt.subplots(2,2,figsize=(11,6.6),layout='constrained')
    for i,(ax,(well,kind)) in enumerate(zip(axes.flat,chosen)):
        table=data[(data.location==well)&(data.kind==kind)].set_index('day')
        days=np.arange(3.,end+1.,3.) if kind.endswith('_rate') else all_days
        curves(ax,table.reindex(days).rename_axis('day').reset_index(),cut,end,legend=i==0,band=True,
               unit='sm³/d' if kind.endswith('_rate') else 'MPa')
        ax.set(xlabel='Day',title=f'{well} · {kind}')
    export(fig,figs,'D08_集合不确定性','D01 · Conditional P05–P95 predictive intervals')


def network_plots(output,network,post,tracks):
    figs=output/'figures'; xyz=np.array([node['xyz'] for node in network['nodes']]); origin=xyz[:,:2].min(0)
    locations=xyz.copy(); locations[:,:2]=(locations[:,:2]-origin)/1000.
    tracks=tracks[tracks.well.isin(network['wells'])].copy()
    tracks['x']=(tracks.x_deck-origin[0])/1000.; tracks['y']=(tracks.y_deck-origin[1])/1000.
    shape=go.Figure()
    fig,a=plt.subplots(1,2,figsize=(12.6,5.2),layout='constrained',subplot_kw={'projection':'3d'})
    for idx,ax in enumerate(a):
        for well in network['wells']:
            one=tracks[tracks.well==well].sort_values('md_deck')
            if idx: one=one[(one.z_deck>xyz[:,2].min()-65)&(one.z_deck<xyz[:,2].max()+65)]
            ax.plot(one.x,one.y,one.z_deck,color=COLORS['well'],alpha=.62,lw=.8)
            if idx==0:
                shape.add_scatter3d(x=one.x,y=one.y,z=one.z_deck,mode='lines',name=well,line=dict(color=COLORS['well'],width=1.6),opacity=.6,legendgroup='wells',showlegend=False)
        for kind in ('Tflow','Tex'):
            color='#8b94a2' if kind=='Tflow' else COLORS['vug']; line='-' if kind=='Tflow' else '--'
            vertices=[[],[],[]]
            for edge in network['links']:
                if edge[kind]<=0: continue
                points=locations[[edge['a'],edge['b']]]
                ax.plot(*points.T,c=color,ls=line,lw=.85)
                for j,q in enumerate(vertices): q.extend([*points[:,j],None])
            if not idx:
                shape.add_scatter3d(x=vertices[0],y=vertices[1],z=vertices[2],mode='lines',name=kind,line=dict(color=color,width=3,dash='solid' if kind=='Tflow' else 'dash'))
        for medium,color in COLORS.items():
            mask=[n['medium']==medium for n in network['nodes']]
            if not any(mask): continue
            ax.scatter(*locations[mask].T,c=color,s=15,label=medium)
            if not idx:
                shape.add_scatter3d(x=locations[mask,0],y=locations[mask,1],z=locations[mask,2],mode='markers',name=medium,
                    text=[str(n['id']) for n in network['nodes'] if n['medium']==medium],marker=dict(color=color,size=4),hovertemplate='Node %{text}<extra></extra>')
        for completion in network['completions']:
            pair=np.array([completion['xyz_in'],completion['xyz_out']]); pair[:,:2]=(pair[:,:2]-origin)/1000.
            ax.plot(*pair.T,c='#cf3758',lw=1.)
        ax.set(xlabel='Easting (km)',ylabel='Northing (km)',zlabel='Deck Z (m)',title='Full project well tracks' if not idx else 'Reservoir interval and completions')
        ax.invert_zaxis(); ax.view_init(elev=25,azim=-59)
    a[1].legend(fontsize=8,loc='upper left')
    export(fig,figs,'D01_三维储渗与井轨迹','Frozen seismic geometry and 16 project well tracks · nominal shared datum')
    xyz_perf=[[],[],[]]; text=[]
    for completion in network['completions']:
        pair=np.array([completion['xyz_in'],completion['xyz_out']]); pair[:,:2]=(pair[:,:2]-origin)/1000.
        for j,q in enumerate(xyz_perf): q.extend([*pair[:,j],None])
        text.extend([completion['id'],completion['id'],None])
    shape.add_scatter3d(x=xyz_perf[0],y=xyz_perf[1],z=xyz_perf[2],mode='lines',name='103 open intervals',text=text,
                        line=dict(color='#cf3758',width=4),hovertemplate='%{text}<extra></extra>')
    shape.update_layout(title='NODSIM V2.0 · Frozen 48-node network and project well tracks',template='plotly_white',
        scene=dict(xaxis_title='Local easting (km)', yaxis_title='Local northing (km)',zaxis=dict(title='Nominal deck Z (m)',autorange='reversed')))
    shape.write_html(figs/'D01_三维网络.html',include_plotlyjs=True,div_id='nodsim-d-network')

    p=np.asarray([[a['pv'] for a in n['nodes']] for n in (network,post)]); norm=LogNorm(vmin=p.min(),vmax=p.max())
    fig,axes=plt.subplots(1,3,figsize=(13,4.8),layout='constrained')
    for ax,values,lab in zip(axes,[p[0],p[1],p[1]/p[0]],['Nominal PV (m³)','Posterior PV (m³)','Posterior / nominal']):
        for edge in network['links']:
            points=locations[[edge['a'],edge['b']]]
            ax.plot(*points[:,:2].T,c='#c1cbd2',lw=.8)
        scatter=ax.scatter(*locations[:,:2].T,c=values,norm=norm if 'm³' in lab else None,cmap='cividis',s=30,edgecolors='#23314a',lw=.3)
        ax.set(xlabel='Easting (km)',ylabel='Northing (km)',aspect='equal',title=lab)
        fig.colorbar(scatter,ax=ax,shrink=.65)
    export(fig,figs,'D02_PV分布','D01 · Pore-volume distribution on the 48-node geometry')

    fig,axes=plt.subplots(1,3,figsize=(13,4.75),layout='constrained')
    for ax,kind in zip(axes[:2],['Tflow','Tex']):
        q=[(a,b) for a,b in zip(network['links'],post['links']) if a[kind]>0]
        segments=[locations[[a['a'],a['b']],:2] for a,b in q]
        line=LineCollection(segments,cmap='coolwarm',array=np.array([b[kind]/a[kind] for a,b in q]),linewidths=2.3)
        ax.add_collection(line); ax.scatter(*locations[:,:2].T,s=10,c=COLORS['well'])
        ax.set(xlabel='Easting (km)',ylabel='Northing (km)',aspect='equal',title=kind+' posterior / nominal'); fig.colorbar(line,ax=ax,shrink=.65)
    wells=network['wells']; y=np.arange(len(wells))
    for i,net in enumerate([network,post]):
        vals=[sum(p['WI'] for p in net['completions'] if p['well']==w) for w in wells]
        axes[2].barh(y+(.17 if i else -.17),vals,.32,color=RED if i else PRIOR,label='Posterior' if i else 'Nominal')
    axes[2].set(yticks=y,yticklabels=wells,title='Completion WI sum by well',xlabel='m³/(d·MPa)'); axes[2].tick_params(axis='y',labelsize=7); axes[2].invert_yaxis(); axes[2].legend(fontsize=8)
    export(fig,figs,'D03_Tflow_Tex_WI','D01 · Main-flow, exchange and well-index calibration')


def diagnostics(output,network,result,cut,end):
    figs=output/'figures'; metrics=read(output/'history_audit.json')['iterations']; screen=read(output/'sensitivity_screen.json')['groups']
    with np.load(output/'history_ensembles.npz') as run:
        prior=np.exp(run['prior']); after=np.exp(run['posterior'])
    groups=read(output/'active_groups.json'); labels=[x['name'] for x in groups]; names=[s['name'] for s in screen]
    fig,axes=plt.subplots(1,2,figsize=(12,8),layout='constrained')
    order=sorted(screen,key=lambda s:s['rms_response_sigma'])
    axes[0].barh(np.arange(len(order)),[e['rms_response_sigma'] for e in order],color=[COLORS['vug'] if e['active'] else '#a9b5c3' for e in order]);
    axes[0].set(yticks=np.arange(len(order)),yticklabels=[e['name'] for e in order],xscale='log',xlabel='Response swing / σ',title='History-only sensitivity'); axes[0].axvline(.2,c='#23314a',ls='--')
    axes[1].hlines(np.arange(len(labels))-.12,*np.quantile(prior,[.05,.95],axis=0),color=PRIOR,label='Prior P05–P95'); axes[1].hlines(np.arange(len(labels))+.12,*np.quantile(after,[.05,.95],axis=0),color=RED,label='Posterior P05–P95');
    axes[1].set(yticks=np.arange(len(labels)),yticklabels=labels,xlabel='Multiplier',title='Conditional parameter ranges'); axes[1].legend(fontsize=8)
    for ax in axes: ax.tick_params(axis='y',labelsize=8)
    export(fig,figs,'D09_敏感性及参数区间','D01 · Parameter screening and conditional uncertainty')

    fig,axes=plt.subplots(2,2,figsize=(10,6.7),layout='constrained',sharex=True)
    for j,ax in enumerate(axes.flat):
        data=result['pressure'] if j==0 else result['saturation'][:,:,j-1]
        p10,p50,p90=np.quantile(data,[.1,.5,.9],axis=1)
        ax.axvspan(cut,end,color=HOLD); ax.fill_between(result['day'],p10,p90,color=PAL[j%3],alpha=.22,label='Spatial P10–P90')
        ax.plot(result['day'],p50,color=PAL[j%3],label='Spatial median')
        ax.plot(result['day'],data[:,37],ls='--',color=COLORS['well'],label='Node 37')
        ax.set(ylabel=['Pressure (MPa)','Water saturation','Oil saturation','Gas saturation'][j],xlabel='Day')
    axes[0,0].legend(fontsize=8)
    export(fig,figs,'D10_节点压力与饱和度','D01 · Posterior point node dynamics')

    fig,axes=plt.subplots(1,2,figsize=(10,4.4),layout='constrained',sharex=True)
    flow=np.asarray([e['Tflow']>0. for e in network['links']]);
    for kind,ax,values in [('Main flow',axes[0],result['edge_phase_rate'][:,flow]),('Exchange',axes[1],result['exchange_phase_rate'])]:
        ax.axvspan(cut,end,color=HOLD)
        for j,phase in enumerate(PHASES): ax.step(result['day'],abs(values[:,:,j]).sum(1),where='pre',c=PAL[j],label=phase.title())
        ax.set(xlabel='Day',ylabel='Sum of absolute phase rates (sm³/d)',title=kind); ax.legend(fontsize=8)
    export(fig,figs,'D11_主流动与介质交换','D01 · Main-flow and intermedium phase flux magnitudes')
    fig,axes=plt.subplots(1,2,figsize=(9,4),layout='constrained')
    x=[m['iteration'] for m in metrics];
    axes[0].plot(x,[m['mean_model_nrmse'] for m in metrics],'-o',color=RED); axes[0].set(xlabel='ES-MDA updates',ylabel='Weighted RMSE',xticks=x)
    axes[1].bar(x,[m['forward_seconds'] for m in metrics],color=COLORS['well']); axes[1].set(xlabel='ES-MDA updates',ylabel='40-member forward wall time (s)',xticks=x)
    export(fig,figs,'D12_迭代曲线与效率','D01 · Calibration misfit and computation time')


def make_figures(output,input_case,tracks):
    (output/'figures').mkdir(exist_ok=True)
    network=read(output/'network_input.json'); posterior=read(output/'posterior_network.json')
    result=archived(output/'posterior_point.npz'); prior=archived(output/'prior_point.npz'); truth=archived(input_case/'truth_forward.npz')
    summary=read(output/'forecast_summary.json'); cut=int(summary['history_end']); end=int(summary['end_day']);
    data=pd.read_csv(output/'responses.csv',dtype={'location':str}); frames=pd.read_csv(tracks)
    network_plots(output,network,posterior,frames); forecast_plots(output,data,network,prior,result,truth,cut,end)
    diagnostics(output,posterior,result,cut,end)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for k in ('result','input_case','trajectories'): parser.add_argument(k,type=Path)
    args=parser.parse_args(); make_figures(args.result,args.input_case,args.trajectories)
