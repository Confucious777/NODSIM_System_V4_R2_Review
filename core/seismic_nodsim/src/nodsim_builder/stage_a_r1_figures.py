"""Render R1 review figures from run manifests and raw geometry evidence."""

import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
import numpy as np
import yaml

from nodsim_core.network import load, write
from .build import sha
from .stage_a_figures import COLORS, export_vtp, export_3d
from .stage_a_source import readcsv


def run(root, config, batch, output):
    cfg=yaml.safe_load(config.read_text(encoding='utf-8-sig'))
    with np.load(root/cfg['inputs']['source_geometry'],allow_pickle=False) as archive:
        coords=archive['xyz']; voxels=archive['voxels']
    origin=np.r_[coords[:,:2].min(axis=0),0.]
    local=lambda x:(np.asarray(x,float)-origin)/1000.
    raw=local(coords)
    net=load(batch/'B_fracture_carrier/network.json')
    original=load(batch/'A_reference/network.json')
    node=local([r['xyz'] for r in net['nodes']]); main=np.array([r['scope']!='local_completion' for r in net['nodes']])
    micro=readcsv(batch/'local_completion_components.csv'); owners=[int(r['proposed_active_node']) for r in micro]
    with np.load(batch/'B_fracture_carrier/source_mapping.npz',allow_pickle=False) as archive:
        comp=archive['component']; mapping=archive['owner']
    output.mkdir(parents=True,exist_ok=False)
    records=[]
    plt.rcParams.update({'font.family':'sans-serif','font.size':10,'axes.spines.top':False,'axes.spines.right':False})

    def done(fig,name,title,inputs):
        fig.suptitle(title,fontsize=15,fontweight='semibold',ha='left',x=.025)
        fig.savefig(output/f'{name}.png',dpi=340,facecolor='white'); plt.close(fig)
        records.append(dict(name=name,title=title,sources=inputs))

    def xy(ax,limits=None):
        ax.set(xlabel='Nominal east offset (km)',ylabel='Nominal north offset (km)'); ax.set_aspect('equal')
        ax.grid(color='#e2e8f0',linewidth=.5)
        if limits is not None:
            ax.set_xlim(*limits[0]);ax.set_ylim(*limits[1])

    extent=[(raw[:,i].min(),raw[:,i].max()) for i in range(2)]
    focused=[(node[main,i].min()-.3,node[main,i].max()+.3) for i in range(2)]
    def draw(ax, mode='all', fine=False, local_unit=False, label_id=False, limits=None):
        for name,c,linestyle in [('Tflow','#6c7580','solid'),('Tex',COLORS['Mv'],'dashed')]:
            lines=[node[[e['a'],e['b']],:2] for e in net['links'] if e[name]>0 and mode in ('all',name)]
            if lines:
                ax.add_collection(LineCollection(lines,linewidths=0.9,colors=c,linestyles=linestyle,alpha=.72))
        for role in ('C','F','Mv'):
            ids=np.array([r['role']==role for r in net['nodes']])
            ids &= ~main if local_unit else main
            ax.scatter(*node[ids,:2].T,s=30,c=COLORS[role],label=role,edgecolors='white',linewidths=.5,zorder=3)
        if label_id:
            for i in np.flatnonzero(main):
                ax.annotate(str(i),node[i,:2],xytext=(4,4+4*(i%3)),textcoords='offset points',fontsize=8,color='#283c63')
        xy(ax,limits if limits is not None else focused)

    fig,ax=plt.subplots(figsize=(11,6.7),layout='constrained'); draw(ax,label_id=True)
    ax.legend(ncol=3,frameon=False); done(fig,'R01','Main reservoir network and model node IDs',['B_fracture_carrier/network.json'])

    fig=plt.figure(figsize=(10.7,7),layout='constrained'); ax=fig.add_subplot(111,projection='3d')
    m=np.isin(comp,[int(r['component']) for r in micro]); ax.scatter(*raw[m].T,s=8,c='#a9b8c8',label='Original geometric patches')
    ax.scatter(*node[owners].T,s=[20+3*np.sqrt(float(r['voxels'])) for r in micro],c=COLORS['W'],label='Local completion storage state',depthshade=False)
    ax.set(xlabel='Nominal east offset (km)',ylabel='Nominal north offset (km)',zlabel='Nominal depth (km)'); ax.invert_zaxis(); ax.view_init(elev=27,azim=-65)
    ax.legend(frameon=False,loc='upper left'); done(fig,'R02','18 small connected systems at open completions',['local_completion_components.csv','source_geometry'])

    fig,axes=plt.subplots(1,2,figsize=(11.6,5.2),layout='constrained'); draw(axes[0]); draw(axes[1],mode='nodes',local_unit=True)
    axes[0].set_title('30 main reservoir units'); axes[1].set_title('18 local completion storage units'); axes[0].legend(ncol=3,frameon=False)
    done(fig,'R03','Main reservoir and local completion storage | same coordinate window',['B_fracture_carrier/network.json'])

    fig,ax=plt.subplots(figsize=(13,5.6),layout='constrained'); x=np.arange(len(net['nodes'])); inventory=np.array([[r['pv_by_medium'].get(m,0.) for m in ('cavity','fracture','vug')] for r in net['nodes']]); shares=inventory/inventory.sum(axis=1,keepdims=True)
    bottom=np.zeros(len(x))
    for i,role in enumerate(('C','F','Mv')): ax.bar(x,shares[:,i],bottom=bottom,color=COLORS[role],label=role); bottom+=shares[:,i]
    ax.axvline(29.5,color='#283c63',linewidth=.9,linestyle='--'); ax.text(1,1.04,'Main reservoir',color='#283c63'); ax.text(31,1.04,'Local completion storage',color='#283c63'); ax.set_xticks(x); ax.set(xlabel='Model node ID',ylabel='Share of synthetic PV',ylim=(0,1.13)); ax.tick_params(axis='x',labelsize=7); ax.legend(ncol=3,loc='lower center',bbox_to_anchor=(.5,-.28),frameon=False)
    done(fig,'R04','Source-medium composition in every explicit state',['B_fracture_carrier/nodes.csv'])

    fig,axes=plt.subplots(1,2,figsize=(10.4,4.7),layout='constrained'); lookup=('C','F','Mv')
    for ax,model,title in zip(axes,(original,net),('V2.0-A before revision','R1 proposed structure')):
        matrix=np.array([[sum(row['pv_by_medium'].get(m,0.) for row in model['nodes'] if row['role']==k) for m in ('cavity','fracture','vug')] for k in lookup]); shares=matrix/matrix.sum(axis=0)
        display=ax.imshow(shares,vmin=0,vmax=1,cmap='Blues'); ax.set_xticks(range(3),lookup); ax.set_yticks(range(3),lookup); ax.set(xlabel='Original medium',ylabel='Assigned model role',title=title)
        for i,j in np.ndindex(3,3): ax.text(j,i,f'{100*shares[i,j]:.1f}%',ha='center',va='center',color='white' if shares[i,j]>.6 else '#172033')
    fig.colorbar(display,ax=axes,shrink=.75,label='Share of each source-medium PV'); done(fig,'R05','Changes in source-medium allocation',['A_reference/network.json','B_fracture_carrier/network.json'])

    fig,axes=plt.subplots(1,3,figsize=(13,4.9),layout='constrained')
    for ax,name,title in zip(axes,['B_full','B_near_corridors','B_near_remote'],['Complete connected space','Near well and corridors','Corridors plus remote storage']):
        with np.load(batch/name/'source_mapping.npz',allow_pickle=False) as a: s=a['state']
        for mask,c,label in [(s=='connected_far_dynamic_unknown','#a9b8c8','Deferred connected'),(np.char.startswith(s,'active')&(s!='active_remote_equivalent'),COLORS['F'],'Active'),(s=='active_remote_equivalent',COLORS['C'],'Remote equivalent')]:
            i=np.flatnonzero(mask); i=i[::max(1,int(np.ceil(len(i)/18000)))]; ax.scatter(*raw[i,:2].T,s=1.5,color=c,linewidths=0,label=label)
        xy(ax,extent); ax.set_title(title); ax.legend(frameon=False,markerscale=3,fontsize=8)
    done(fig,'R06','Three treatments of distant storage | original geometry footprint',['B_full/source_mapping.npz','B_near_corridors/source_mapping.npz','B_near_remote/source_mapping.npz'])

    fig,axes=plt.subplots(1,2,figsize=(11.6,4.8),layout='constrained'); draw(axes[0],mode='Tflow'); draw(axes[1],mode='Tex'); axes[0].set_title('Bulk flow (solid)'); axes[1].set_title('Intermedium exchange (dashed)'); axes[0].legend(ncol=3,frameon=False)
    done(fig,'R07','One effective coefficient per pair of reservoir states',['B_fracture_carrier/edges.csv'])

    fig,ax=plt.subplots(figsize=(12.2,5.5),layout='constrained'); wells=readcsv(batch/'well_open_completion_support.csv'); total=np.array([float(w['total_md']) for w in wells]); baseline=np.zeros(len(wells))
    for key,label,c in [('supported_md','Seismic support',COLORS['Mv']),('unclassified_md','Inside, unclassified','#9eb1c5'),('outside_md','Outside volume',COLORS['F']),('missing_md','Survey interval missing',COLORS['C'])]:
        vals=np.array([float(w[key]) for w in wells])/total*100; ax.bar([w['well'] for w in wells],vals,bottom=baseline,label=label,color=c); baseline+=vals
    ax.tick_params(axis='x',rotation=38); ax.set(ylabel='Share of open measured depth (%)',ylim=(0,100)); ax.legend(frameon=False,ncol=4,loc='upper center',bbox_to_anchor=(.5,-.28))
    done(fig,'R08','Per-well open-completion support under the nominal datum',['well_open_completion_support.csv'])

    fig,axes=plt.subplots(1,2,figsize=(12,5.3),layout='constrained'); rows=[v for v in readcsv(batch/'candidate_comparison.csv') if v['case']!='sensitivity_low_penalty']; x=np.arange(len(rows)); names=['Original','All connected','Near + corridors','Near + remote','Micro exclusion','Carrier + storage']; bottom=np.zeros(len(x));
    for key,c,lab in [('main_nodes',COLORS['F'],'Main units'),('local_completion_nodes',COLORS['W'],'Local completion units'),('remote_nodes',COLORS['C'],'Remote units')]:
        n=np.array([int(r[key]) for r in rows]); axes[0].bar(x,n,bottom=bottom,color=c,label=lab); bottom+=n
    axes[0].set(ylabel='Online pressure states'); axes[0].legend(frameon=False,fontsize=8); axes[1].bar(x,[float(r['total_prior_pv'])/1e6 for r in rows],color=COLORS['Mv']); axes[1].set(ylabel='Synthetic PV (million m³)')
    for ax in axes: ax.set_xticks(x,names,rotation=35,ha='right')
    done(fig,'R09','Online reservoir states and synthetic storage across candidates',['candidate_comparison.csv'])
    write(output/'figure_sources.json',dict(figures=records,network_sha256=sha(batch/'B_fracture_carrier/network.json'),dpi=340))
    for where in batch.iterdir():
        if (where/'network.json').is_file():
            export_vtp(load(where/'network.json'),where/'network.vtp')
    preview = dict(net,nodes=[dict(row,geometry_volume_m3=row['geometric_volume_m3']) for row in net['nodes']])
    export_3d(preview,batch/'B_fracture_carrier',local)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('batch',type=Path); parser.add_argument('output',type=Path)
    parser.add_argument('--config',type=Path,default=Path('configs/builder_r1.yaml'))
    args=parser.parse_args()
    run(Path.cwd(),args.config,args.batch,args.output)
