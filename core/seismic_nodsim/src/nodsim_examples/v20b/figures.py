"""Create figures only from the accepted-step outputs saved by validate.py."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator
import numpy as np
import plotly.graph_objects as go

from .cases import ROOT

COLORS={'well':'#283C63','cavity':'#D96B4C','fracture':'#D8A13C','vug':'#368F8B','matrix':'#A9B8C8'}
PHASES=('Water','Oil','Gas')
PHASE_COLOR=('#2779A4','#D96B4C','#368F8B')
MAPS=('cividis','Blues','Oranges','viridis')
SCENE_FIELDS=('Pressure (MPa)','Water saturation','Oil saturation','Gas saturation')
plt.rcParams.update({'font.family':'DejaVu Sans','axes.spines.top':False,'axes.spines.right':False,
    'axes.labelcolor':'#23314A','axes.titlecolor':'#23314A','text.color':'#23314A','grid.color':'#D8E0EA',
    'axes.grid':True,'grid.alpha':.65,'axes.axisbelow':True,'legend.frameon':False,'font.size':10,
    'savefig.facecolor':'white','svg.fonttype':'none'})


def run(root,case):
    with np.load(root/case/'raw.npz',allow_pickle=False) as archive:
        raw=dict(archive)
    meta=json.loads((root/case/'run.json').read_text(encoding='utf-8'))
    return raw,meta


def export(fig,directory,name,title):
    fig.suptitle(title,fontsize=15,fontweight='semibold',ha='left',x=.025)
    for extension in ('png','svg'):
        fig.savefig(directory/f'{name}.{extension}',dpi=205,bbox_inches='tight',pad_inches=.18)
    plt.close(fig)


def add_time(ax,ylabel):
    ax.set(xlabel='Time (d)',ylabel=ylabel)


def quick(root,out):
    r,_=run(root,'B01')
    fig,a=plt.subplots(1,2,figsize=(10,3.8),layout='constrained')
    a[0].plot(r['day'],20+.25*r['day'],ls='--',c='#657483',label='Analytical solution')
    a[0].scatter(r['day'],r['pressure'][:,0],c=COLORS['cavity'],label='NODSIM',zorder=4)
    a[0].legend()
    a[1].plot(r['day'],r['inventory'][:,0]-r['inventory'][0,0],c=PHASE_COLOR[0],label='Water inventory increase')
    a[1].scatter(r['day'],r['cumulative_net'][:,0],color=COLORS['cavity'],marker='+',s=55,label='Cumulative water injection')
    a[1].legend()
    add_time(a[0],'Pressure (MPa)'); add_time(a[1],'Stock-tank volume (m³)')
    export(fig,out,'01_single_node','B01  Single-node pressure and material balance')

    r,_=run(root,'B02')
    fig,a=plt.subplots(1,2,figsize=(10,3.8),layout='constrained')
    for i,c in enumerate(PHASE_COLOR[:2]):
        a[0].plot(r['day'],r['pressure'][:,i],color=c,label=f'Node {i}')
        expected=20.+(1.-2*i)*1.5**(-np.arange(len(r['day'])))
        a[0].scatter(r['day'],expected,color=c,marker='x',s=20,zorder=4,label='Backward Euler reference' if not i else None)
    a[1].plot(r['day'],r['edge_phase_rate'][:,0,0],color=PHASE_COLOR[0],label='Node 0 → 1')
    a[0].legend(); a[1].legend(); add_time(a[0],'Pressure (MPa)'); add_time(a[1],'Water flux (sm³/d)')
    export(fig,out,'02_pressure_transfer','B02  Pressure transfer between two nodes')

    r,_=run(root,'B04')
    fig,a=plt.subplots(1,2,figsize=(10,3.8),layout='constrained')
    for i,c in enumerate(PHASE_COLOR):
        a[0].plot(r['day'],r['saturation'][:,i,0],color=c,label=f'Node {i}')
    for i in range(2):
        a[1].step(r['day'],-r['well_rate'][:,1,i],where='pre',color=PHASE_COLOR[i],label=PHASES[i])
    a[0].legend(); a[1].legend(); add_time(a[0],'Water saturation'); add_time(a[1],'Production (sm³/d)')
    export(fig,out,'03_oil_water_displacement','B04  Oil–water displacement across three nodes')

    r,_=run(root,'B06')
    fig,a=plt.subplots(2,2,figsize=(10,6.6),layout='constrained')
    a[0,0].plot(r['day'],r['pressure'][:,0],c=COLORS['well']); add_time(a[0,0],'Pressure (MPa)')
    for i in (0,1):
        a[0,1].plot(r['day'],r['saturation'][:,0,i],c=PHASE_COLOR[i],label=PHASES[i])
    a[0,1].legend(); add_time(a[0,1],'Liquid saturation')
    a[1,0].plot(r['day'],r['saturation'][:,0,2],c=PHASE_COLOR[2]); add_time(a[1,0],'Free-gas saturation')
    a[1,1].plot(r['day'],r['rs'][:,0],c=PHASE_COLOR[1],label='Rs')
    rv=a[1,1].twinx(); rv.plot(r['day'],r['rv'][:,0],c=PHASE_COLOR[2],ls='--',label='Rv'); rv.grid(False)
    rv.set_ylabel('Rv (sm³ oil / sm³ gas)',color=PHASE_COLOR[2]); add_time(a[1,1],'Rs (sm³ gas / sm³ oil)')
    for ax in a.flat:
        ax.axvline(5.,ls=':',lw=1,c='#657483')
    a[0,0].set_title('Gas injection to day 5, then water injection',loc='left',fontsize=10)
    export(fig,out,'04_black_oil_phase_switch','B06  Black-oil phase appearance and disappearance')

    r,_=run(root,'B07')
    fig,a=plt.subplots(1,2,figsize=(10,3.8),layout='constrained')
    for i,medium in enumerate(('cavity','fracture','vug')):
        a[0].plot(r['day'],r['pressure'][:,i],label=medium.title(),color=COLORS[medium])
    for i in range(2):
        a[1].step(r['day'],r['exchange_component_rate'][:,1,i],where='pre',color=PHASE_COLOR[i],label=PHASES[i])
    a[1].axhline(0.,c='#657483',lw=.8)
    for p,lab in zip(a,('Pressure (MPa)','Exchange component flux (sm³/d)')):
        p.axvline(4,ls=':',c='#657483'); p.legend(); add_time(p,lab)
    a[1].set_title('Positive from fracture to vug',loc='left',fontsize=10)
    export(fig,out,'05_intermedia_exchange','B07  Bidirectional fracture–vug exchange')

    r,m=run(root,'B08')
    fig,a=plt.subplots(1,2,figsize=(10,3.9),layout='constrained')
    for j,k in enumerate(m['completion_ids']):
        a[0].step(r['day'],r['completion_rate'][:,j,0],where='pre',color=PHASE_COLOR[j],label=k)
    a[0].axhline(0.,lw=.8,c='#657483'); a[0].legend()
    a[1].step(r['day'],r['well_bhp'][:,0],where='pre',c=COLORS['well'])
    for ax in a:
        for d in (2,4,6): ax.axvline(d,ls=':',c='#657483',lw=1)
    a[1].set_title('Rate → BHP limit → shut → water injection',loc='left',fontsize=10)
    add_time(a[0],'Water per completion (sm³/d)'); add_time(a[1],'Well BHP (MPa)')
    export(fig,out,'06_completions_and_control','B08  Well controls and individual completion rates')


def local_geometry(network):
    xyz=np.array([node['xyz'] for node in network['nodes']]); origin=xyz[:,:2].min(0)
    local=xyz.copy(); local[:,:2]=(local[:,:2]-origin)/1000.
    return local,origin


def map_unit(ax,xyz,model,val,title,cmap):
    for e in model['links']:
        q=xyz[[e['a'],e['b']]]
        ax.plot(q[:,0],q[:,1],ls='--' if e['Tex'] else '-',lw=.85,
                color=COLORS['vug'] if e['Tex'] else '#8b94a2',alpha=.6,zorder=1)
    vmin,vmax=float(val.min()),float(val.max())
    for medium,marker in [('cavity','o'),('fracture','^'),('vug','s'),('matrix','D')]:
        mask=np.array([n['medium']==medium for n in model['nodes']])
        points=ax.scatter(*xyz[mask,:2].T,c=val[mask],marker=marker,s=47,cmap=cmap,
                          vmin=vmin,vmax=vmax,lw=.5,edgecolors='#23314A',zorder=3)
    ax.figure.colorbar(points,ax=ax,shrink=.8)
    ax.set(xlabel='Local easting (km)',ylabel='Local northing (km)',title=title,aspect='equal')


def frozen(root,out):
    r,m=run(root,'B10_black_oil')
    model=json.loads((root/'B10_black_oil/network.json').read_text(encoding='utf-8'))
    xyz,origin=local_geometry(model)
    symbols=[Line2D([0],[0],marker=g,color='#23314A',mfc='white',ls='none',label=lab)
             for g,lab in [('o','Cavity'),('^','Fracture'),('s','Vug')]]
    symbols.extend([Line2D([0],[0],color='#8b94a2',label='Main flow'),Line2D([0],[0],color=COLORS['vug'],ls='--',label='Exchange')])
    fig,a=plt.subplots(2,2,figsize=(11,9),layout='constrained')
    for ax,val,title,style in zip(a.flat,[r['pressure'][-1],*r['saturation'][-1].T],SCENE_FIELDS,MAPS):
        map_unit(ax,xyz,model,val,title,style)
    a[0,0].legend(handles=symbols,loc='upper left',fontsize=7,ncol=2)
    export(fig,out,'07_frozen_network_fields','B10  Day 60 pressure and saturations · synthetic black-oil case')

    for part in range(2):
        fig,a=plt.subplots(8,3,figsize=(12,13),layout='constrained',sharex=True)
        for i,row in enumerate(a):
            j=8*part+i
            for k,ax in enumerate(row):
                values=r['well_rate'][:,j,k]
                ax.step(r['day'],np.maximum(-values,0.),where='pre',c=PHASE_COLOR[k],lw=1.5,label='Production')
                if np.any(values>0.):
                    ax.step(r['day'],np.maximum(values,0.),where='pre',c=COLORS['well'],ls='--',label='Injection')
                for d in (21,39): ax.axvline(d,color='#8490A0',ls=':',lw=.75)
                ax.yaxis.set_major_locator(MaxNLocator(3))
                if k==0: ax.set_ylabel(m['well_names'][j],rotation=0,ha='right',va='center',labelpad=20,fontsize=8)
                if i==0: ax.set_title(f'{PHASES[k]} (sm³/d)')
                if i==7: ax.set_xlabel('Time (d)')
                if np.any(values>0.): ax.legend(loc='upper right',fontsize=6)
        export(fig,out,f'08_well_dynamics_{part+1}',f'B10  Synthetic well component rates · wells {part*8+1}–{part*8+8}')

    fig,a=plt.subplots(1,2,figsize=(10,3.8),layout='constrained')
    for k,color in enumerate(PHASE_COLOR):
        values=r['relative_balance'][:,k]
        positive=values>0
        a[0].scatter(r['day'][positive],values[positive],color=color,s=12,label=f'{PHASES[k]}')
        a[1].plot(r['day'],r['absolute_balance'][:,k],color=color,label=PHASES[k])
    a[0].set_yscale('log'); a[0].axhline(1e-6,c='#778291',ls='--',label='1e−6 gate')
    a[1].axhline(0.,c='#778291',lw=.6)
    for ax,lab in zip(a,('Relative component error (nonzero values)','Signed component closure (sm³)')): ax.legend(); add_time(ax,lab)
    export(fig,out,'09_component_balances','B10  Material balance over 60 days')

    fig,a=plt.subplots(1,2,figsize=(10,3.8),layout='constrained')
    a[0].step(r['day'][1:],r['dt'][1:],where='pre',c=COLORS['well'],label='Accepted step')
    rejected=[v for v in m['attempts'] if not v['accepted']]
    if rejected:
        a[0].scatter([v['start_day'] for v in rejected],[v['dt'] for v in rejected],marker='x',color=COLORS['cavity'],s=42,label='Rejected attempt')
    a[0].legend()
    a[1].scatter(r['day'][1:],r['iterations'][1:],color=COLORS['vug'],s=14)
    a[1].yaxis.set_major_locator(MaxNLocator(integer=True))
    add_time(a[0],'Step length (d)'); add_time(a[1],'Accepted Newton iterations')
    export(fig,out,'10_time_steps_and_newton','B10  Adaptive steps and Newton convergence')
    interactive(out,model,r,xyz,origin)


def interactive(out,model,r,xyz,origin):
    fig=go.Figure()
    for label,field,style in [('Main flow','Tflow','#8995A2'),('Exchange','Tex',COLORS['vug'])]:
        path=[[] for _ in range(3)]
        for edge in model['links']:
            if edge[field]>0.:
                for j,axis in enumerate(path): axis.extend([xyz[edge['a'],j],xyz[edge['b'],j],None])
        fig.add_scatter3d(x=path[0],y=path[1],z=path[2],mode='lines',name=label,
                          line=dict(color=style,width=3,dash='dash' if field=='Tex' else 'solid'),hoverinfo='skip')
    path=[[] for _ in range(3)]
    for perf in model['completions']:
        if 'xyz_in' not in perf: continue
        vertices=np.array([perf['xyz_in'],perf['xyz_out']]); vertices[:,:2]=(vertices[:,:2]-origin)/1000.
        for j,axis in enumerate(path): axis.extend([*vertices[:,j],None])
    fig.add_scatter3d(x=path[0],y=path[1],z=path[2],mode='lines',name='Open completion segments',
                      line=dict(color=COLORS['well'],width=5),hoverinfo='skip')
    well_xyz=np.array([np.mean([(np.array(c['xyz_in'])+np.array(c['xyz_out']))/2.
                            for c in model['completions'] if c['well']==w],axis=0) for w in model['wells']])
    well_xyz[:,:2]=(well_xyz[:,:2]-origin)/1000.
    fig.add_scatter3d(x=well_xyz[:,0],y=well_xyz[:,1],z=well_xyz[:,2],mode='markers',name='Well completion centres',
                      marker=dict(color=COLORS['well'],size=4,symbol='x'),text=model['wells'],hovertemplate='%{text}<extra></extra>')
    fields=[r['pressure'],*np.moveaxis(r['saturation'],2,0)]
    markers=[{'cavity':'circle','fracture':'diamond','vug':'square','matrix':'cross'}[node['medium']] for node in model['nodes']]
    trace_start=len(fig.data)
    for j,(label,values) in enumerate(zip(SCENE_FIELDS,fields)):
        style=('Cividis','Blues','Oranges','Viridis')[j]
        fig.add_scatter3d(x=xyz[:,0],y=xyz[:,1],z=xyz[:,2],mode='markers',name=label,
            legendgroup='field',visible=j==0,showlegend=False,
            marker=dict(size=6,symbol=markers,color=values[0],colorscale=style,
                cmin=float(values.min()),cmax=float(values.max()),colorbar=dict(title=label)),
            text=[f"Node {i} · {n['medium']}" for i,n in enumerate(model['nodes'])],customdata=values[0],
            hovertemplate='%{text}<br>'+label+': %{customdata:.5g}<extra></extra>')
    frames=[]
    for i,t in enumerate(r['day']):
        frames.append(go.Frame(name=str(i),traces=list(range(trace_start,trace_start+4)),
                        data=[go.Scatter3d(marker=dict(color=val[i]),customdata=val[i]) for val in fields]))
    fig.frames=frames
    fig.update_layout(title='B10 · 48-node synthetic black-oil dynamics',template='plotly_white',
        height=800,margin=dict(l=20,r=40,b=80,t=115),legend=dict(x=0,y=1.04,orientation='h'),
        scene=dict(xaxis_title='Local easting (km)',yaxis_title='Local northing (km)',
                   zaxis=dict(title='Nominal depth (m)',autorange='reversed'),aspectmode='manual',aspectratio=dict(x=1.05,y=1,z=.45)),
        updatemenus=[dict(x=0,y=1.15,buttons=[dict(label=k,method='update',args=[{'visible':[True]*trace_start+[i==j for i in range(4)]}]) for j,k in enumerate(SCENE_FIELDS)]),
                     dict(x=.43,y=1.15,type='buttons',buttons=[dict(label='Play',method='animate',args=[None,{'frame':{'duration':120,'redraw':True},'transition':{'duration':0},'fromcurrent':True}])])],
        sliders=[dict(active=0,currentvalue=dict(prefix='Day '),steps=[dict(label=f'{float(t):.4g}',method='animate',args=[[str(i)],{'mode':'immediate','transition':{'duration':0},'frame':{'duration':0,'redraw':True}}]) for i,t in enumerate(r['day'])])])
    fig.write_html(out/'B10_3D_dynamic_network.html',include_plotlyjs=True,div_id='nodsim-blackoil')


def optional(root,out):
    data=json.loads((root/'performance.json').read_text(encoding='utf-8'))['runs']
    fig,a=plt.subplots(1,2,figsize=(10,3.8),layout='constrained')
    items=[x for x in data if x['backend']!='cpu_ensemble' and x['status']=='success']
    for axis,values,labels,title in [(a[0],items,[x['backend'] for x in items],'60 d model · one run'),
                (a[1],[x for x in data if x['backend']=='cpu_ensemble'],['1 worker','2 workers','4 workers'],'Eight independent 60 d models')]:
        bars=axis.bar(labels,[x['duration_s'] for x in values],color=[COLORS['well'],COLORS['vug'],COLORS['fracture']][:len(values)])
        axis.bar_label(bars,fmt='%.2f s',padding=3); axis.set(ylabel='Elapsed time (s)',title=title)
        axis.set_ylim(0,1.18*max(x['duration_s'] for x in values))
    export(fig,out,'11_backend_benchmarks','B10  CPU processes and CUDA linear solve · elapsed wall time')
    r,_=run(root,'X01_N2')
    fig,a=plt.subplots(1,2,figsize=(10,3.8),layout='constrained')
    for j,col in enumerate(PHASE_COLOR): a[0].plot(r['day'],r['n2_fraction'][:,j],c=col,label=f'Node {j}')
    a[1].plot(r['day'],r['n2_inventory'].sum(1),c=COLORS['vug'],label='Marker inventory')
    a[1].scatter(r['day'],r['n2_cumulative_net'],marker='+',color=COLORS['cavity'],label='Cumulative net input')
    a[0].legend(); a[1].legend(); add_time(a[0],'Fraction in free gas'); add_time(a[1],'Marker volume (sm³)')
    export(fig,out,'12_N2_passive_marker','X01  Passive N₂ marker transport in free gas')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results',type=Path,default=ROOT/'outputs/v20b')
    args=parser.parse_args()
    output=args.results/'figures'; output.mkdir(exist_ok=True)
    quick(args.results,output)
    frozen(args.results,output)
    optional(args.results,output)
