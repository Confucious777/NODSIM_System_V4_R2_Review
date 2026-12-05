"""Render V2.0-A evidence from raw arrays and the exported geometry ledger."""

import argparse
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.colors import Normalize
from mpl_toolkits.mplot3d.art3d import Line3DCollection
import numpy as np
import plotly.graph_objects as go

from nodsim_core.network import load, write
from .build import sha
from .stage_a_source import readcsv

COLORS={'W':'#283C63','C':'#D96B4C','F':'#D8A13C','Mv':'#368F8B','Mm':'#A9B8C8'}
STATE_COLORS={'retained_representative':'#283C63','merged_near_connected':'#368F8B','equivalent_far_connected':'#D8A13C',
              'excluded_detached_far':'#a9b8c8','unresolved':'#D96B4C'}
STATE_NAMES={'retained_representative':'Representative','merged_near_connected':'Near, assigned',
             'equivalent_far_connected':'Far, connected','excluded_detached_far':'Far, detached','unresolved':'Unresolved'}


def run(source, stage, output, cache):
    info=json.loads((stage/'selection.json').read_text(encoding='utf-8-sig'))
    budget=info['recommended_budget']
    rec=stage/info.get('recommended_candidate',f'n{budget:03d}')
    network=load(rec/'network.json')
    data=dict(np.load(rec/'source_mapping.npz',allow_pickle=False))
    raw=dict(np.load(source/'geometric_support.npz',allow_pickle=False))
    catalog=json.loads((cache/'索引.json').read_text(encoding='utf-8-sig'))['cubes']
    geometry_meta=catalog['洞穴识别']
    track=readcsv(source/'well_trajectory.csv')
    contacts=readcsv(source/'open_completion_geometry.csv')
    origin=np.r_[geometry_meta['origin_xy_scaled'],0.]
    local=lambda x:(np.asarray(x,float)-origin)/1000.
    patch=local(raw['xyz'])
    roles=raw['role']
    xy_scope=[float(patch[:,0].min()),float(patch[:,0].max()),float(patch[:,1].min()),float(patch[:,1].max())]
    camera=(27,-64)
    center=np.array([node['xyz'] for node in network['nodes']])
    supported=[r for r in contacts if int(r['patch'])>=0]
    open_xyz=np.array([[[float(r[f'{a}_{side}']) for a in 'xyz'] for side in ('in','out')] for r in supported])
    paths=json.loads((rec/'main_paths.json').read_text(encoding='utf-8-sig'))['paths']
    output.mkdir(parents=True,exist_ok=False)
    recorded=[]
    plt.rcParams.update({'font.family':'sans-serif','font.size':10,'axes.spines.top':False,'axes.spines.right':False})

    def finish(fig,name,title,inputs):
        fig.suptitle(title,fontsize=15,fontweight='semibold',ha='left',x=.025)
        fig.savefig(output/f'{name}.png',dpi=340,facecolor='white')
        plt.close(fig)
        recorded.append(dict(figure=name,title=title,inputs=inputs))

    def xy(ax):
        ax.set(xlabel='Nominal east offset (km)',ylabel='Nominal north offset (km)',xlim=xy_scope[:2],ylim=xy_scope[2:])
        ax.set_aspect('equal')
        ax.grid(color='#e2e8f0',linewidth=.5)

    def pick(mask,maximum=16000):
        ids=np.flatnonzero(mask)
        step=max(1,int(np.ceil(len(ids)/maximum)))
        return ids[::step]

    def plan(ax, idx, color, size=1, **opts):
        ax.scatter(patch[idx,0],patch[idx,1],s=size,c=color,linewidths=0,**opts)

    def three(ax,depth=None):
        ax.view_init(elev=camera[0],azim=camera[1]); ax.set(xlabel='East offset (km)',ylabel='North offset (km)',zlabel='Nominal depth (km)')
        if depth is not None:
            ax.set_zlim(*depth)
        else:
            ax.invert_zaxis()
        ax.set_xlim(*xy_scope[:2]); ax.set_ylim(*xy_scope[2:]); ax.set_box_aspect((1,1,.65))

    def data_slice(name, nominal_k=75):
        meta=catalog[name]
        k=nominal_k+(4740-meta['delay_unique'][0])//4
        arr=np.load(cache/meta['array'],mmap_mode='r',allow_pickle=False)
        im=np.asarray(arr[:,:,k])
        origin0=(np.asarray(meta['origin_xy_scaled'])-origin[:2])/1000.
        sy,sx=meta['shape'][:2]
        x0,y0=origin0-.0075
        return im,[x0,x0+sx*.015,y0,y0+sy*.015]

    def raster(ax,name,percentile=(2,98), cmap='viridis'):
        image,ext=data_slice(name)
        minimum=0.0000101 if name in ('洞穴识别','孔洞') else 0.
        eligible=image[np.isfinite(image)&(image>minimum)]
        lo,hi=np.percentile(eligible,percentile)
        if hi<=lo:
            lo=0.
        return ax.imshow(image,extent=ext,origin='lower',norm=Normalize(lo,hi,clip=True),cmap=cmap,interpolation='nearest')

    def network_axes(ax, net, what='all', in3d=True):
        coords=local([node['xyz'] for node in net['nodes']])
        for name,c,linestyle in [('Tflow','#6c7580','solid'),('Tex',COLORS['Mv'],'dashed')]:
            lines=[coords[[e['a'],e['b']]] for e in net['links'] if e[name]>0 and what in ('all',name)]
            if lines:
                ax.add_collection3d(Line3DCollection(lines,linewidths=.85,colors=c,linestyles=linestyle,alpha=.72)) if in3d else \
                    ax.add_collection(__import__('matplotlib').collections.LineCollection([l[:,:2] for l in lines],linewidths=.7,colors=c,linestyles=linestyle,alpha=.7))
        for role, color in COLORS.items():
            if role=='W':
                continue
            indices=[i for i,n in enumerate(net['nodes']) if n['role']==role]
            ax.scatter(*coords[indices,:3 if in3d else 2].T,s=22,color=color,alpha=.95,label=role,depthshade=False) if in3d else \
                ax.scatter(*coords[indices,:2].T,s=11,color=color,alpha=.95,label=role)
        if in3d:
            ax.add_collection3d(Line3DCollection(local(open_xyz.reshape(-1,3)).reshape(-1,2,3),colors=COLORS['W'],linewidths=1.1)); three(ax,(6.4,4.7))
        else:
            xy(ax)

    labels=list(catalog)
    fig,axes=plt.subplots(2,4,figsize=(14,7),layout='constrained')
    ordered=['Large fault','Fracture','Cavity','Vug','Porosity attribute','Micro-fracture','Impedance','Vp/Vs']
    for ax,name,label in zip(axes.flat,labels,ordered):
        plot=raster(ax,name); fig.colorbar(plot,ax=ax,shrink=.67); ax.set_title(label); ax.set_xticks([]); ax.set_yticks([])
    finish(fig,'A01','Eight raw seismic attributes | nominal depth 5.040 km', ['01_地震体数据/索引.json','raw_attribute_statistics.csv','2–98th positive percentile display limits; cavity/vug background floor omitted from percentile estimation; raw samples unchanged'])

    fig=plt.figure(figsize=(10.5,7),layout='constrained'); ax=fig.add_subplot(111,projection='3d')
    for name in network['wells']:
        vertices=[(float(r['x_deck']),float(r['y_deck']),float(r['z_deck'])) for r in track if r['well']==name]
        arr=local(vertices); ax.plot(*arr.T,linewidth=.9,label=name,alpha=.82)
        ax.scatter(*arr[0],color=COLORS['W'],s=8)
    three(ax); ax.legend(ncol=2,fontsize=7,loc='upper left',frameon=False)
    finish(fig,'A02','16 well trajectories | source survey vertices', ['well_trajectory.csv'])

    fig,ax=plt.subplots(figsize=(8,6.1),layout='constrained'); plot=raster(ax,'裂缝识别-final'); fig.colorbar(plot,ax=ax,shrink=.7,label='Raw fracture attribute')
    loc=local(open_xyz.reshape(-1,3)); ax.scatter(loc[:,0],loc[:,1],color='#e76458',s=8,label='Supported open MD pieces, projected')
    xy(ax); ax.legend(loc='lower right',frameon=True); finish(fig,'A03','Open completions projected on a raw fracture slice', ['open_completion_geometry.csv','裂缝识别-final array, nominal 5.040 km'])

    fig,axes=plt.subplots(1,2,figsize=(11,4.6),layout='constrained'); near=raw['distance_m']<=500
    for ax,mask,title in zip(axes,[np.ones(len(near),bool),near],['All interpreted support','Within 500 m of open MD']):
        for k,r in [(1,'C'),(2,'F'),(3,'Mv')]: plan(ax,pick(mask & (roles==k)),COLORS[r],label=r)
        xy(ax); ax.set_title(title); ax.legend(markerscale=5,frameon=False)
    finish(fig,'A04','500 m well-proximity screen | patch centres sampled for display',['source_mapping.npz','distance_sensitivity.csv'])

    caves=readcsv(rec/'cavity_systems.csv'); cids=np.array([int(r['representative']) for r in caves]); select=np.array([int(r['representative']) for r in caves if r['selected_anchor']=='True']); cnodes=local([x['xyz'] for x in network['nodes'] if x['role']=='C'])
    fig,axes=plt.subplots(1,2,figsize=(11,4.6),layout='constrained')
    plan(axes[0],pick(roles==1),COLORS['C'],1,alpha=.65); axes[0].set_title('Original cavity-supported patches')
    plan(axes[1],cids,'#a9b8c8',2); plan(axes[1],select,COLORS['C'],45,label='Priority cavity system'); axes[1].set_title('Cavity-only components and priority anchors')
    for ax in axes: xy(ax)
    axes[1].legend(frameon=False); finish(fig,'A05','Cavity classification and connected-component selection',['geometric_support.npz','cavity_systems.csv'])

    fig,axes=plt.subplots(1,2,figsize=(11,4.6),layout='constrained'); plan(axes[0],cids,COLORS['C'],3); axes[0].set_title(f'{len(cids):,} contacted-domain cavity groups'); axes[1].scatter(*cnodes[:,:2].T,color=COLORS['C'],s=45); axes[1].set_title(f'{len(cnodes)} explicit cavity nodes')
    for ax in axes: xy(ax)
    finish(fig,'A06','Spatial cavity support and the explicit C network',['cavity_systems.csv','network.json'])

    fig,axes=plt.subplots(1,2,figsize=(11,4.6),layout='constrained')
    plan(axes[0],pick(roles==2),COLORS['F']); axes[0].set_title('Original fracture-supported patches')
    for route in paths:
        here=patch[route['patches']]
        axes[1].plot(*here[:,:2].T,color='#AD6B15',linewidth=.65,alpha=.75)
    axes[1].set_title('Original face-constrained paths from well contacts')
    for ax in axes: xy(ax)
    finish(fig,'A07','Original fracture support and geometric transport paths',['geometric_support.npz','main_paths.json'])

    fig,ax=plt.subplots(figsize=(8,6),layout='constrained'); ids=pick(roles==3,24000); ax.scatter(*patch[ids[data['owner'][ids]<0],:2].T,s=2,color=COLORS['Mm'],label='Detached vug support')
    positive=ids[data['owner'][ids]>=0]; plot=ax.scatter(*patch[positive,:2].T,s=2,c=data['owner'][positive],cmap='viridis',label='Assigned vug support'); fig.colorbar(plot,ax=ax,shrink=.75,label='Reservoir owner ID')
    nodes=local([n['xyz'] for n in network['nodes'] if n['role']=='Mv']); ax.scatter(*nodes[:,:2].T,s=55,marker='D',c=COLORS['Mv'],edgecolors='black',linewidths=.55,label='Explicit Mv'); xy(ax); ax.legend(frameon=False,loc='lower right')
    finish(fig,'A08','Vug storage assignment | effective matrix awaiting evidence',['source_mapping.npz','network.json'])

    fig,ax=plt.subplots(figsize=(8.6,6),layout='constrained')
    for name,color in STATE_COLORS.items(): plan(ax,pick(data['state']==name),color,8 if 'representative' in name else 1,label=STATE_NAMES[name])
    xy(ax); ax.legend(markerscale=4,frameon=False); finish(fig,'A09','Source ownership, exclusions and unresolved space',['source_mapping.npz'])

    for num,title,mode in [('A10','Wells and explicit reservoir objects','nodes'),('A11','Well completion intervals and reservoir assignments','wells'),
                           ('A12','Main flow links','Tflow'),('A13','Exchange links','Tex'),('A14','Complete candidate network','all')]:
        fig=plt.figure(figsize=(10.2,6.6),layout='constrained'); ax=fig.add_subplot(111,projection='3d'); network_axes(ax,network,mode)
        if mode=='wells':
            dashed=[[local(c['xyz_in']), local(center[c['node']])] for c in network['completions']]
            ax.add_collection3d(Line3DCollection(dashed,colors=COLORS['W'],linestyles='dotted',alpha=.65,linewidths=.6))
        key=[Line2D([0],[0],marker='o',ms=5,color=c,linestyle='none',label=r) for r,c in COLORS.items() if r!='Mm']
        if mode in ('all','Tflow'): key.append(Line2D([0],[0],color='#6c7580',label='Flow'))
        if mode in ('all','Tex'): key.append(Line2D([0],[0],color=COLORS['Mv'],linestyle='--',label='Exchange'))
        if mode=='wells': key.append(Line2D([0],[0],color=COLORS['W'],linestyle=':',label='Assignment'))
        ax.legend(handles=key,ncol=len(key),loc='upper left',frameon=False,fontsize=9)
        finish(fig,num,title+f' | 16 wells, {budget} reservoir nodes',['network.json','open_completion_geometry.csv'])

    fig,ax=plt.subplots(figsize=(8.3,6.2),layout='constrained'); plot=raster(ax,'裂缝识别-final',cmap='cividis'); fig.colorbar(plot,ax=ax,shrink=.7,label='Raw fracture attribute'); network_axes(ax,network,in3d=False); ax.legend(frameon=True,fontsize=8)
    finish(fig,'A15','Candidate network projected on a raw fracture slice',['network.json','裂缝识别-final array, nominal 5.040 km'])

    fig,axes=plt.subplots(2,3,figsize=(12,8),layout='constrained')
    panels=['n020','n027',rec.name,'n060','n080','n100']
    for ax,label in zip(axes.flat,panels):
        net=load(stage/label/'network.json')
        network_axes(ax,net,in3d=False)
        ax.set_title(f'{net["budget"]} reservoir nodes'+(' · path anchors' if label.startswith('branch_') else ''))
    finish(fig,'A16','Reservoir node budgets | identical nominal coordinate window',['candidate_summary.csv','candidate network.json files'])

    dist=readcsv(stage/'distance_sensitivity.csv'); loads=np.array([[float(r[key]) for key in ('radius_m','near_voxels','near_contacted','near_detached','far_connected')] for r in dist])
    fig,ax=plt.subplots(figsize=(8.5,4.4),layout='constrained')
    for y,lab,c in [(1,'All nearby support',COLORS['W']),(2,'Nearby, well connected',COLORS['Mv']),(3,'Nearby, detached',COLORS['C']),(4,'Distant, connected',COLORS['F'])]: ax.plot(loads[:,0],loads[:,y]/1e6,marker='o',label=lab,color=c)
    ax.set(xlabel='Search radius (m)',ylabel='Classified voxels (million)'); ax.grid(alpha=.25); ax.legend(frameon=False)
    finish(fig,'A17','Well-distance sensitivity across six tested radii',['distance_sensitivity.csv'])

    summaries=[r for r in readcsv(stage/'candidate_summary.csv') if r['C']]; alternatives=readcsv(stage/'clustering_sensitivity.csv'); fixed=next(r for r in summaries if int(r['reservoir'])==info.get('base_minimum_budget',budget)); variant=sorted([fixed]+[r for r in alternatives if r['radius_m']=='500'],key=lambda x:int(x['near_cavity_min_voxels']))
    fig,axes=plt.subplots(1,2,figsize=(11,4.5),layout='constrained'); d=[int(r['near_cavity_min_voxels']) for r in variant]
    axes[0].plot(d,[int(r['candidate_major_cavities']) for r in variant],marker='o',color=COLORS['C'],label='Priority groups'); axes[0].plot(d,[int(r['explicit_major_cavities']) for r in variant],marker='s',linestyle='--',color=COLORS['W'],label=f'Explicit at {info.get("base_minimum_budget",budget)} cells'); axes[0].set(xlabel='Nearby cavity cutoff (voxels)',ylabel='Cavity groups'); axes[0].legend(frameon=False)
    axes[1].plot([int(r['reservoir']) for r in summaries],[int(r['explicit_components_and_media']) for r in summaries],marker='o',color=COLORS['Mv']); axes[1].axhline(23,color=COLORS['W'],linestyle='--'); axes[1].set(xlabel='Reservoir node budget',ylabel='Explicit component–medium combinations')
    finish(fig,'A18','Cavity grouping sensitivity and complexity comparison',['candidate_summary.csv','clustering_sensitivity.csv'])

    fig,axes=plt.subplots(1,2,figsize=(10,4.5),layout='constrained'); med=['C','F','Mv','Mm']; color=[COLORS[x] for x in med]
    axes[0].bar(med,[sum(n['role']==k for n in network['nodes']) for k in med],color=color); axes[0].set_ylabel('Explicit reservoir nodes')
    medium=['cavity','fracture','vug','matrix']; axes[1].bar(med,[sum(n['pv_by_medium'][m] for n in network['nodes'])/1e6 for m in medium],color=color); axes[1].set_ylabel('Synthetic PV prior (million m³)')
    finish(fig,'A19','Explicit classes and prior inventory by source medium',['network.json'])

    fig,axes=plt.subplots(1,2,figsize=(10.6,4.4),layout='constrained'); cc=readcsv(stage/'contacted_components.csv'); axes[0].bar(np.arange(1,len(cc)+1),[int(r['voxels']) for r in cc],color=COLORS['W']); axes[0].set(xlabel='Independent contacted component',ylabel='Classified voxels',yscale='log')
    for key,c in [('Tflow',COLORS['F']),('Tex',COLORS['Mv'])]:
        vals=[r[key] for r in network['links'] if r[key]>0]; axes[1].hist(np.log10(vals),bins=10,alpha=.65,label=key,color=c)
    axes[1].set(xlabel='Log₁₀ synthetic T prior',ylabel='Connections'); axes[1].legend(frameon=False); finish(fig,'A20','Connectivity spectrum and provisional transmissibility',['contacted_components.csv','edges.csv'])

    fig,ax=plt.subplots(figsize=(8.5,4.9),layout='constrained'); keys=list(STATE_COLORS); y=[int(data['voxels'][data['state']==k].sum()) for k in keys]; ax.barh([STATE_NAMES[k] for k in keys],np.array(y)/1e6,color=[STATE_COLORS[k] for k in keys]); ax.set_xlabel('Classified voxels (million)'); ax.invert_yaxis(); finish(fig,'A21','Mutually exclusive classified-space accounting',['source_mapping.npz','excluded_storage.csv','unresolved_storage.csv'])

    export_3d(network, rec, local)
    for candidate in stage.iterdir():
        if candidate!=rec and (candidate/'network.json').is_file():
            export_vtp(load(candidate/'network.json'),candidate/'network.vtp')
    write(output/'figure_sources.json',dict(figures=recorded,visual_display='original support shown as deterministic sampled centroids where noted',
          selection_sha256=sha(stage/'selection.json'), model_sha256=sha(rec/'network.json'), dpi=340))


def export_vtp(network, path):
    points=[n['xyz'] for n in network['nodes']]
    line_roles=[]
    connectivity=[]
    for edge in network['links']:
        for role,name in [(1,'Tflow'),(2,'Tex')]:
            if edge[name]>0:
                connectivity.extend([edge['a'],edge['b']]); line_roles.append(role)
    for row in network['completions']:
        connectivity.extend([len(points),len(points)+1]); points.extend([row['xyz_in'],row['xyz_out']]); line_roles.append(3)
    role_map={'C':1,'F':2,'Mv':3,'Mm':4}
    node_roles=[role_map[n['role']] for n in network['nodes']]+[0]*(len(points)-len(network['nodes']))
    root=ET.Element('VTKFile',type='PolyData',version='0.1',byte_order='LittleEndian'); poly=ET.SubElement(root,'PolyData')
    n=len(network['nodes'])
    block=ET.SubElement(poly,'Piece',NumberOfPoints=str(len(points)),NumberOfVerts=str(n),NumberOfLines=str(len(line_roles)),NumberOfStrips='0',NumberOfPolys='0')
    coords=ET.SubElement(block,'Points'); ET.SubElement(coords,'DataArray',type='Float64',NumberOfComponents='3',format='ascii').text=' '.join(str(v) for p in points for v in p)
    verts=ET.SubElement(block,'Verts')
    ET.SubElement(verts,'DataArray',type='Int32',Name='connectivity',format='ascii').text=' '.join(map(str,range(n)))
    ET.SubElement(verts,'DataArray',type='Int32',Name='offsets',format='ascii').text=' '.join(map(str,range(1,n+1)))
    lines=ET.SubElement(block,'Lines'); ET.SubElement(lines,'DataArray',type='Int32',Name='connectivity',format='ascii').text=' '.join(map(str,connectivity)); ET.SubElement(lines,'DataArray',type='Int32',Name='offsets',format='ascii').text=' '.join(str(i*2) for i in range(1,len(line_roles)+1))
    pointdata=ET.SubElement(block,'PointData'); ET.SubElement(pointdata,'DataArray',type='Int32',Name='reservoir_role',format='ascii').text=' '.join(map(str,node_roles))
    celldata=ET.SubElement(block,'CellData'); ET.SubElement(celldata,'DataArray',type='Int32',Name='connection_role',format='ascii').text=' '.join(map(str,[0]*n+line_roles))
    ET.ElementTree(root).write(path,encoding='utf-8',xml_declaration=True)


def export_3d(network, folder, local):
    export_vtp(network,folder/'network.vtp')
    points=local([n['xyz'] for n in network['nodes']]); f=go.Figure()
    for title,key,col,dash in [('Flow','Tflow','#637389','solid'),('Exchange','Tex',COLORS['Mv'],'dash')]:
        v=[]
        for edge in network['links']:
            if edge[key]>0:
                v.extend([points[edge['a']],points[edge['b']],(None,None,None)])
        coords=np.array(v,dtype=object).reshape(-1,3)
        f.add_trace(go.Scatter3d(x=coords[:,0],y=coords[:,1],z=coords[:,2],mode='lines',line=dict(color=col,dash=dash),name=title))
    for role in ('C','F','Mv','Mm'):
        subset=[n for n in network['nodes'] if n['role']==role]
        if subset:
            coord=local([n['xyz'] for n in subset]); f.add_trace(go.Scatter3d(x=coord[:,0],y=coord[:,1],z=coord[:,2],mode='markers',name=role,
                marker=dict(color=COLORS[role],size=7),text=[f"Node {n['id']} | {n['geometry_volume_m3']:,.0f} nominal m³" for n in subset],hovertemplate='%{text}<extra></extra>'))
    for well in network['wells']:
        data=[]
        for c in network['completions']:
            if c['well']==well:
                data.extend([local(c['xyz_in']),local(c['xyz_out']),(None,None,None)])
        coords=np.array(data,dtype=object).reshape(-1,3)
        f.add_trace(go.Scatter3d(x=coords[:,0],y=coords[:,1],z=coords[:,2],mode='lines',line=dict(color=COLORS['W'],width=5),name=well,showlegend=False,
                                 hovertemplate=well+'<extra></extra>'))
    f.update_layout(title=f'Yingmai 2-8 | {network["budget"]} reservoir cells · 16 wells',
        scene=dict(xaxis_title='East offset (km)',yaxis_title='North offset (km)',zaxis=dict(title='Nominal depth (km)',autorange='reversed'),aspectmode='data'))
    f.write_html(folder/'network.html',include_plotlyjs=True,full_html=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('source','stage','output'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--cache',type=Path,default=Path('01_地震体数据'))
    args=parser.parse_args()
    run(args.source,args.stage,args.output,args.cache)
