"""Show actual well intervals and solver-neutral network links."""

import argparse
from pathlib import Path

import numpy as np
import plotly.graph_objects as go
from nodsim_core.network import load

COLORS={'C':'#981e53','F':'#175c8f','M':'#c46c13'}


def triples(value):
    if not value:
        return [[],[],[]]
    return list(zip(*value))


def run(root, html):
    candidates=[load(p/'network.json') for p in sorted(root.glob('n[0-9][0-9][0-9]'))]
    origin=np.array(candidates[-1]['nodes'][0]['xyz'])
    origin[2]=0.
    def local(value):
        return (np.asarray(value)-origin)/1000.
    fig=go.Figure()
    groups=[]
    for i,net in enumerate(candidates):
        start=len(fig.data)
        coord=local([node['xyz'] for node in net['nodes']])
        for name,color,dash in [('Flow','#6289a3','solid'),('Exchange','#a77654','dot')]:
            lines=[]
            attr='Tflow' if name=='Flow' else 'Tex'
            for edge in net['links']:
                if edge[attr]>0:
                    lines.extend([coord[edge['a']],coord[edge['b']],[None,None,None]])
            x,y,z=triples(lines)
            fig.add_trace(go.Scatter3d(x=x,y=y,z=z,mode='lines',name=name,visible=(i==1),
                            line=dict(color=color,width=3,dash=dash),hoverinfo='skip'))
        for role,color in COLORS.items():
            ids=[j for j,node in enumerate(net['nodes']) if node['role']==role]
            subset=[net['nodes'][j] for j in ids]
            x,y,z=coord[ids].T
            fig.add_trace(go.Scatter3d(x=x,y=y,z=z,mode='markers',name=role,visible=(i==1),
                marker=dict(color=color,size=6,symbol={'C':'circle','F':'diamond','M':'square'}[role]),
                text=[f"Node {node['id']} · {node['source_objects']} original objects" for node in subset],hovertemplate='%{text}<extra></extra>'))
        intervals=[]
        for c in net['completions']:
            intervals.extend([local(c['xyz_in']),local(c['xyz_out']),[None,None,None]])
        x,y,z=triples(intervals)
        fig.add_trace(go.Scatter3d(x=x,y=y,z=z,mode='lines',name='Open completion',visible=(i==1),line=dict(color='#111827',width=6)))
        anchor = np.stack([local(next(c['xyz_in'] for c in net['completions'] if c['well']==w)) for w in net['wells']])
        fig.add_trace(go.Scatter3d(x=anchor[:,0],y=anchor[:,1],z=anchor[:,2],mode='markers',name='Well',visible=(i==1),
            marker=dict(color='#111827',size=4,symbol='x'),text=net['wells'],hovertemplate='%{text}<extra></extra>'))
        groups.append((net['budget'],list(range(start,len(fig.data)))))
    buttons=[dict(label=str(n),method='update',args=[{'visible':[j in ix for j in range(len(fig.data))]},
                {'title':f'Yingmai 2-8 | {n} reservoir nodes · 16 wells'}]) for n,ix in groups]
    fig.update_layout(title='Yingmai 2-8 | 40 reservoir nodes · 16 wells',font=dict(family='Arial',size=14),
        scene=dict(xaxis_title='Nominal east offset (km)',yaxis_title='Nominal north offset (km)',
                   zaxis=dict(title='Nominal depth (km)',autorange='reversed'),aspectmode='data'),
        updatemenus=[dict(buttons=buttons,active=1,x=0.,y=1.12)],
        margin=dict(l=5,r=15,t=95,b=5),legend=dict(x=.92,y=.95))
    fig.write_html(html,include_plotlyjs=True,full_html=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',type=Path)
    parser.add_argument('html',type=Path)
    args=parser.parse_args()
    run(args.stage,args.html)
