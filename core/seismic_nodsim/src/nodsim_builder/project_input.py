"""Validate co-registered SEG-Y depth cubes and prepare inputs for the existing Builder."""

import csv
import struct
from pathlib import Path

import numpy as np
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from .build import adjacency, skeleton, table
from .segy_words import IBM_FACTORS, _decode
from .stage_a_figures import export_vtp
from .stage_a_network import candidate
from .stage_a_source import classify, face_pairs, tile_labels

ROLES = ('cavity', 'vug', 'fracture', 'fault')
THRESHOLDS = {'cavity_min', 'vug_min', 'fracture_high', 'fracture_joint', 'fault_joint'}


def cache_cube(path, output):
    with Path(path).open('rb') as stream:
        header = stream.read(3600)
        if len(header) != 3600:
            raise ValueError('SEG-Y 文件头不完整')
        interval, samples, encoding = (struct.unpack_from('>H', header, offset)[0]
                                       for offset in (3216, 3220, 3224))
        layout = struct.unpack_from('>HHh', header, 3500)
        if layout != (256, 1, 0) or encoding not in (1, 5) or not interval or not samples:
            raise ValueError('需使用 SEG-Y Rev 1 大端定长格式，IBM/IEEE 浮点，无扩展文本头')
        size = 240 + 4 * samples
        count, tail = divmod(Path(path).stat().st_size - 3600, size)
        if tail or not 4 <= count or count*samples > 32_000_000 or count > 250_000:
            raise ValueError('道记录长度错误，或体数据超过本地建模上限')
    records = np.memmap(path, mode='r', dtype=np.uint8, offset=3600, shape=(count, size))

    def words(offset, length, kind):
        return np.ascontiguousarray(records[:, offset:offset+length]).view(kind).ravel()

    inlines, crosslines = words(188, 4, '>i4'), words(192, 4, '>i4')
    row, ri = np.unique(inlines, return_inverse=True)
    col, ci = np.unique(crosslines, return_inverse=True)
    slots = ri*len(col)+ci
    if (len(row)<2 or len(col)<2 or len(row)*len(col)!=count
            or len(np.unique(slots))!=count or np.any(words(114,2,'>u2') != samples)
            or np.any(words(116,2,'>u2') != interval)):
        raise ValueError('SEG-Y 道必须组成无缺失、无重复的二维 IL/XL 网格')
    if struct.unpack_from('>H', header, 3254)[0] != 1 or np.any(words(88,2,'>u2') != 1):
        raise ValueError('SEG-Y 须声明米制长度坐标')
    delays = np.unique(words(108,2,'>i2'))
    if len(delays)!=1:
        raise ValueError('同一体须具有统一首样点位置')
    scalar = words(70, 2, '>i2').astype(float)
    scale = np.where(scalar<0, 1/np.maximum(np.abs(scalar),1.), np.maximum(1.,scalar))
    points = np.column_stack((words(180, 4, '>i4')*scale, words(184, 4, '>i4')*scale))
    origin = points[slots.argmin()]
    vectors = np.array([points[np.flatnonzero(slots==len(col))[0]]-origin,
                        points[np.flatnonzero(slots==1)[0]]-origin])
    norms = np.linalg.norm(vectors,axis=1)
    if min(norms)<=0 or abs(vectors[0]@vectors[1]) > 1e-3*norms.prod():
        raise ValueError('需使用规则正交平面网格')
    if not np.allclose(points, origin + np.column_stack((ri,ci))@vectors, rtol=0, atol=max(.01, 1e-3*min(norms))):
        raise ValueError('道坐标与规则网格不一致')
    shape=(len(row),len(col),samples)
    cube=np.lib.format.open_memmap(output,mode='w+',dtype='float32',shape=shape)
    for first in range(0,count,2048):
        group=records[first:first+2048]
        if encoding==1:
            values=_decode(group, IBM_FACTORS)
        else:
            values=np.ascontiguousarray(group[:,240:]).view('>f4')
        if not np.isfinite(values).all() or np.max(np.abs(values))>np.finfo('float32').max:
            raise ValueError('地震体包含非法样值')
        cube[ri[first:first+len(group)],ci[first:first+len(group)]]=values
    cube.flush()
    del cube
    return np.load(output,allow_pickle=False), {'shape':list(shape),'inline':row.tolist(),'crossline':col.tolist(),'origin':origin.tolist(),
                  'vectors':vectors.tolist(),'interval_header':interval,'first_sample_header':int(delays[0])}


def csv_input(path, columns):
    with Path(path).open(encoding='utf-8-sig',newline='') as stream:
        rows = list(csv.DictReader(stream))
    if not rows or len(rows)>20_000 or any(not columns<=row.keys() or not row['well'].strip() for row in rows):
        raise ValueError('井轨迹或完井 CSV 的列和记录数无效')
    return rows


def well_segments(trajectories, completions, origin, vectors, z0, dz, labels):
    wells={}
    for row in csv_input(trajectories,{'well','md','x','y','z'}):
        wells.setdefault(row['well'],[]).append([float(row[k]) for k in ('md','x','y','z')])
    tracks={name:np.asarray(sorted(entries)) for name,entries in wells.items()}
    for tr in tracks.values():
        if len(tr)<2 or not np.isfinite(tr).all() or np.any(np.diff(tr[:,0])<=0):
            raise ValueError('每口井的 MD 须严格递增，至少提供两个有限坐标点')
    inv = np.linalg.inv(vectors)
    pieces=[]
    audit=[]
    intervals={}
    for line,row in enumerate(csv_input(completions,{'well','md_in','md_out'}),2):
        name=row['well']
        if name not in tracks:
            raise ValueError(f'完井缺少井轨迹 {name}')
        track=tracks[name]
        start,finish=float(row['md_in']),float(row['md_out'])
        if not track[0,0]<=start<finish<=track[-1,0] or any(max(a,start)<min(b,finish) for a,b in intervals.get(name,[])):
            raise ValueError(f'完井 MD 区间重叠或超出井轨迹 {name}')
        intervals.setdefault(name,[]).append((start,finish))
        markers=np.r_[start,track[(track[:,0]>start)&(track[:,0]<finish),0],finish]
        xyzk=np.column_stack([np.interp(markers,track[:,0],track[:,i]) for i in range(1,4)])
        indices=np.column_stack(((xyzk[:,:2]-origin)@inv,(xyzk[:,2]-z0)/dz))
        covered=0.
        for i in range(len(markers)-1):
            a,b=indices[i:i+2]
            delta=b-a
            cuts=[0.,1.]
            for k,size in enumerate(labels.shape):
                if abs(delta[k])>1e-12:
                    edges=(np.arange(size+1)-.5-a[k])/delta[k]
                    cuts.extend(edges[(edges>0)&(edges<1)].tolist())
            ends=np.unique(cuts)
            for begin,end in zip(ends[:-1],ends[1:]):
                if end-begin < 1e-10:
                    continue
                ijk=np.floor(a+delta*(.5+.5*(begin+end-1))+.5).astype(int)
                valid=np.all((ijk>=0)&(ijk<labels.shape))
                patch=int(labels[tuple(ijk)])-1 if valid else -1
                row_out={'piece':len(pieces),'well':name,'patch':patch,'schedule_line':str(line)}
                for side,fraction in (('in',begin),('out',end)):
                    row_out['md_'+side]=float(markers[i]+fraction*(markers[i+1]-markers[i]))
                    xyz=xyzk[i]+fraction*(xyzk[i+1]-xyzk[i])
                    row_out.update({k+'_'+side:float(v) for k,v in zip('xyz',xyz)})
                pieces.append(row_out)
                if patch>=0:
                    covered+=row_out['md_out']-row_out['md_in']
        audit.append({'well':name,'csv_line':line,'md_in':start,'md_out':finish,'supported_length_m':covered})
        if covered<=1e-8:
            raise ValueError(f'完井区间未穿过已识别的储渗体 {name}，CSV 第 {line} 行')
    return pieces,audit


def build_case(paths, config, out, emit):
    crs=config['crs'].strip()
    z0,dz=map(float,(config['z0_m'],config['dz_m']))
    thresholds=config['thresholds']
    if not crs or not np.isfinite([z0,dz]).all() or dz<=0 or set(thresholds)!=THRESHOLDS or not np.isfinite(list(thresholds.values())).all():
        raise ValueError('须明确坐标投影、深度首样点、采样间距和物性解释阈值')
    cubes={}
    geometry=None
    for role in ROLES:
        emit('cache', f'Reading SEG-Y attribute {role}')
        value,meta=cache_cube(paths[role],out.directory/(role+'.npy'))
        if geometry is not None and meta!=geometry:
            raise ValueError('四个地震属性须使用同一规则网格与首样点采样头')
        geometry=meta
        cubes[role]=value
        out.register('cache_'+role,role+'.npy')
    origin=np.asarray(geometry['origin'])
    vectors=np.asarray(geometry['vectors'])
    spacing=[*np.linalg.norm(vectors,axis=1).tolist(),dz]
    classes=classify(*(cubes[k] for k in ROLES),thresholds)
    if not np.count_nonzero(classes):
        raise ValueError('解释阈值未识别出储渗体')
    labels,roles,voxels,ijk=tile_labels(classes,8)
    pairs,area=face_pairs(labels,len(roles),spacing)
    if not len(pairs):
        raise ValueError('当前解释结果未形成可用于 Builder 的邻接界面')
    xyz=np.column_stack((origin+ijk[:,:2]@vectors,z0+dz*ijk[:,2]))
    pieces,audit=well_segments(paths['trajectory'],paths['completion'],origin,vectors,z0,dz,labels)
    hosts=np.array(sorted({r['patch'] for r in pieces if r['patch']>=0}))
    a,b=pairs.T
    graph=adjacency(a,b,np.maximum(4.,np.linalg.norm(xyz[a]-xyz[b],axis=1)),len(roles))
    _,components=connected_components(graph,directed=False)
    contacted=np.unique(components[hosts]); live=np.isin(components,contacted)
    budget=config['nodes']
    groups=len(np.unique(np.column_stack((components[live],roles[live])),axis=0))
    if not groups<=budget<=int(live.sum()):
        raise ValueError(f'当前几何要求节点预算在 {groups} 至 {live.sum()} 之间')
    geom={'role':roles,'xyz':xyz,'voxels':voxels,'pairs':pairs,'face_area':area,
          'distance_m':cKDTree(xyz[hosts]).query(xyz)[0]}
    from tempfile import TemporaryDirectory
    from shutil import copyfile
    from core.io import read_json
    from nodsim_core.network import validate

    with TemporaryDirectory(dir=out.directory,prefix='builder-input-') as name:
        scratch=Path(name)
        np.savez_compressed(scratch/'geometric_support.npz',**geom)
        table(scratch/'open_completion_geometry.csv',pieces)
        spec={'geometry_support_m':spacing,'partition_cross_medium_cost':8.,'near_cavity_min_voxels':500,
              'provisional_parameters':{'porosity_fraction':{'C':.05,'F':.001,'Mv':.02},
              'permeability_mD':{'flow':10.,'exchange':.1},'WI_per_contact_m':.01,'sensitivity_multiplier':[.1,10.]}}
        source=(geom,pieces,sorted({r['well'] for r in pieces}),contacted,components,live,skeleton(graph,hosts,components))
        emit('builder','Partitioning the uploaded geometry with Stage A Builder')
        report=candidate(spec,scratch,scratch/'built',budget,500.,source)
        if report['status']!='PASS':
            raise ValueError('Builder 未通过介质代表性或通道保留检查，请调整节点预算或解释阈值')
        resolved=scratch/'built'
        network=read_json(resolved/'network.json')
        validate(network)
        for role,filename in (('network','network.json'),('source_mapping','source_mapping.npz')):
            copyfile(resolved/filename,out.directory/filename)
            out.register(role,filename,coordinate_domain='nominal_m')
        for role in ('trajectory','completion'):
            filename=role+'.csv'
            copyfile(paths[role],out.directory/filename)
            out.register('well_'+role,filename,coordinate_domain='nominal_m')
        export_vtp(network,out.directory/'network.vtp')
        out.register('network_vtp','network.vtp',coordinate_domain='nominal_m')
    out.json('grid','grid.json',{**geometry,'crs':crs,'z0_m':z0,'dz_m':dz,'thresholds':thresholds,'builder':report})
    out.csv('completion_trace','completion_trace.csv',audit)
    return validate(network)
