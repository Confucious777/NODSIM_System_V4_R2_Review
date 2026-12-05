"""Read raw seismic caches and checkpoint geometric evidence, without assigning hydraulics."""

import argparse
import csv
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import psutil
import yaml
from scipy.ndimage import generate_binary_structure, label
from scipy.spatial import cKDTree

from nodsim_core.network import write
from .build import sha, table


def classify(cave, vug, fracture, fault, thresholds):
    out = np.zeros(fracture.shape, np.uint8)
    out[np.isfinite(vug) & (vug >= thresholds['vug_min'])] = 3
    high = fracture >= thresholds['fracture_high']
    joint = (fracture >= thresholds['fracture_joint']) & (fault >= thresholds['fault_joint'])
    out[np.isfinite(fracture) & (high | joint)] = 2
    out[np.isfinite(cave) & (cave >= thresholds['cavity_min'])] = 1
    return out


def tile_labels(classes, width):
    out = np.zeros(classes.shape, np.int32)
    mediums, counts, centers = [], [], []
    current = 0
    face = generate_binary_structure(3, 1)
    for i in range(0, classes.shape[0], width):
        for j in range(0, classes.shape[1], width):
            for k in range(0, classes.shape[2], width):
                tile = np.s_[i:i+width,j:j+width,k:k+width]
                local = classes[tile]
                labels = out[tile]
                for medium in (1,2,3):
                    work, count = label(local==medium, structure=face)
                    if not count:
                        continue
                    occupied = np.nonzero(work)
                    owner = work[occupied]
                    volume = np.bincount(owner,minlength=count+1)[1:]
                    centroid = [np.bincount(owner,weights=loc,minlength=count+1)[1:]/volume+offset
                                for offset,loc in zip((i,j,k),occupied)]
                    counts.append(volume)
                    mediums.append(np.full(count,medium,dtype=np.uint8))
                    centers.append(np.column_stack(centroid))
                    labels[occupied] = owner + current
                    current += count
    return out,np.concatenate(mediums),np.concatenate(counts),np.vstack(centers)


def face_pairs(labels, n, spacing):
    chunks = []
    for axis in range(3):
        cell_area = float(np.prod(np.delete(spacing,axis)))
        for start in range(0,labels.shape[0]-(axis==0),16):
            stop = min(start+16,labels.shape[0]-(axis==0))
            window = [slice(start,stop),slice(None),slice(None)]
            other = window.copy()
            if axis == 0:
                other[0] = slice(start+1,stop+1)
            else:
                window[axis] = slice(None,-1)
                other[axis] = slice(1,None)
            p,q = labels[tuple(window)], labels[tuple(other)]
            ok = (p>0)&(q>0)&(p!=q)
            p,q = p[ok].astype(np.int64)-1,q[ok].astype(np.int64)-1
            key, count = np.unique(np.minimum(p,q)*n+np.maximum(p,q),return_counts=True)
            chunks.append((key,count*cell_area))
    keys, inverse = np.unique(np.concatenate([c[0] for c in chunks]),return_inverse=True)
    areas = np.bincount(inverse,weights=np.concatenate([c[1] for c in chunks]))
    return np.column_stack((keys//n,keys%n)).astype(np.int32), areas


def nominal(indices, meta):
    indices=np.asarray(indices)
    xy=np.asarray(meta['origin_xy_scaled'])+indices[:,:2]@np.asarray([meta['row_step_xy'],meta['col_step_xy']])
    return np.column_stack((xy,meta['delay_unique'][0]+4.*indices[:,2]))


def all_distances(labels, n, starts, ends, meta, maximum_radius):
    vector=ends-starts
    step=np.maximum(1,np.ceil(np.linalg.norm(vector,axis=1)/4.).astype(int))
    samples=np.vstack([start+v*((np.arange(k)+.5)/k)[:,None] for start,v,k in zip(starts,vector,step)])
    tree=cKDTree(samples)
    lower=samples.min(axis=0)-maximum_radius-4.
    upper=samples.max(axis=0)+maximum_radius+4.
    smallest=np.full(n+1,np.inf)
    for first in range(0,labels.shape[0],12):
        tile=labels[first:first+12]
        ijk=np.column_stack(np.nonzero(tile))
        points=nominal(ijk+[first,0,0],meta)
        acute=np.all((points>=lower)&(points<=upper),axis=1)
        if acute.any():
            ind=ijk[acute]
            distance,_=tree.query(points[acute],distance_upper_bound=maximum_radius+3.,workers=2)
            np.minimum.at(smallest,tile[tuple(ind.T)],distance)
    return smallest[1:]


def readcsv(path):
    with path.open(encoding='utf-8-sig',newline='') as stream:
        return list(csv.DictReader(stream))


def run(root, output, config):
    tick=perf_counter()
    params=yaml.safe_load(config.read_text(encoding='utf-8-sig'))
    paths = params['seismic_sources']
    def source_path(key):
        return (config.parent / Path(paths[key])).resolve()
    cache = source_path('cache_dir')
    index = cache / '索引.json'
    from .seismic_io import CacheCatalog
    source = CacheCatalog(index)
    catalog = source.cubes
    verified = json.loads((cache / '复制校验.json').read_text(encoding='utf-8-sig'))
    if len(catalog)!=8 or verified['main_array_count']!=8:
        raise ValueError('Eight audited raw volumes are required')
    cubes = {key: source.open_cube(key) for key in catalog}
    for key,volume in cubes.items():
        assert list(volume.shape)==catalog[key]['shape'] and volume.dtype.str==catalog[key]['dtype']
    base=catalog['洞穴识别']
    fault=catalog['大尺度断裂']
    shift=base['delay_unique'][0]-fault['delay_unique'][0]
    if shift != 16 or base['interval_unique']!=[4000] or fault['interval_unique']!=[4000]:
        raise ValueError('Expected the audited nominal vertical grid offset of four samples')
    shape=tuple(base['shape'])
    classes=np.empty(shape,np.uint8)
    for begin in range(0,shape[0],16):
        end=min(begin+16,shape[0])
        aligned=np.full((end-begin,*shape[1:]),np.nan,np.float32)
        src_start=max(begin,1)
        aligned[src_start-begin:]=cubes['大尺度断裂'][src_start-1:end-1,10:981,4:412]
        classes[begin:end]=classify(cubes['洞穴识别'][begin:end],cubes['孔洞'][begin:end],
                                     cubes['裂缝识别-final'][begin:end],aligned,params['thresholds'])
    labels, roles, voxels, center=tile_labels(classes,params['geometry_tile_cells'])
    pairs, area=face_pairs(labels,len(roles),params['geometry_support_m'])
    if voxels.sum()!=np.count_nonzero(classes):
        raise ValueError('All classified voxels require exactly one geometry owner')
    segments_path = source_path('completion_voxel_segments')
    trajectories_path = source_path('well_trajectory')
    seg=[r for r in readcsv(segments_path) if r['completion_status']=='OPEN' and float(r['assumed_z_shift'])==0.]
    trajectory=readcsv(trajectories_path)
    starts=np.array([[float(r[f'entry_{k}']) if r[f'entry_{k}'] else np.nan for k in ['x','y','z_deck']] for r in seg])
    ends=np.array([[float(r[f'exit_{k}']) if r[f'exit_{k}'] else np.nan for k in ['x','y','z_deck']] for r in seg])
    if len(set(r['well'] for r in seg))!=16:
        raise ValueError('Unexpected well scope')
    check={name:0 for name in cubes}
    contacts=[]
    for idx,r in enumerate(seg):
        coord=[int(r['inline'])-base['inline_min'],int(r['crossline'])-base['crossline_min'],int(r['k'])] if r['inline'] and r['k'] else None
        patch=-1
        status='trajectory_missing' if not np.isfinite(starts[idx]).all() else 'outside_cube'
        if coord is not None and np.all((np.array(coord)>=0)&(np.array(coord)<shape)):
            patch=int(labels[tuple(coord)])-1
            status='raw_supported_nominal' if patch>=0 else 'inside_unclassified'
            for name,array in cubes.items():
                if r.get(name,''):
                    meta=catalog[name]
                    address=(int(r['inline'])-meta['inline_min'],int(r['crossline'])-meta['crossline_min'],coord[2]+(4740-meta['delay_unique'][0])//4)
                    if 0<=address[0]<array.shape[0] and 0<=address[1]<array.shape[1] and 0<=address[2]<array.shape[2]:
                        if not np.isclose(float(r[name]),float(array[address]),rtol=1e-8,atol=1e-12):
                            raise ValueError(f'Raw cache/nominal geometry mismatch for {name}, {r["well"]}, {idx}')
                        check[name]+=1
        out=dict(piece=idx,well=r['well'],schedule_line=r['schedule_line'],md_in=float(r['md_start']),md_out=float(r['md_end']),
            md_length=float(r['md_length']),inline=r['inline'],crossline=r['crossline'],k=r['k'],
            patch=patch,status=status)
        out.update(dict(zip(('x_in','y_in','z_in'),starts[idx])))
        out.update(dict(zip(('x_out','y_out','z_out'),ends[idx])))
        out.update({name:r.get(name,'') for name in cubes})
        contacts.append(out)
    print('geometry patches',len(roles),'face interfaces',len(pairs),'classified',int(voxels.sum()),flush=True)
    valid_segments=np.isfinite(starts).all(axis=1)&np.isfinite(ends).all(axis=1)
    distance=all_distances(labels,len(roles),starts[valid_segments],ends[valid_segments],base,max(params['radius_candidates_m']))
    output.mkdir(parents=True,exist_ok=False)
    np.save(output/'geometry_labels.npy',labels)
    np.savez_compressed(output/'geometric_support.npz',xyz=nominal(center,base),center=center,role=roles,
                       voxels=voxels,pairs=pairs,face_area=area,distance_m=distance)
    np.savez_compressed(output/'geometry_slices.npz',
        horizontal_classes=classes[:,:,204],vertical_classes=classes[shape[0]//2],
        near_depth_classes=classes[:,:,75])
    table(output/'open_completion_geometry.csv',contacts)
    table(output/'well_trajectory.csv',trajectory)
    reports = {'attribute_statistics': 'raw_attribute_statistics.csv',
               'header_geometry': 'raw_header_and_geometry.csv',
               'attribute_definitions': 'raw_attribute_definitions.csv'}
    for key, filename in reports.items():
        (output / filename).write_bytes(source_path(key).read_bytes())
    regular = [index, config, segments_path, trajectories_path, cache / '复制校验.json']
    regular.extend(source_path(key) for key in ('welltrack_source', 'schedule_source') if key in paths)
    qa=dict(source_files={str(p):sha(p) for p in regular},
        raw_cubes={key:{'shape':meta['shape'],'source_sha256':meta['source_sha256'],'source':meta['source'],
                       'cache':meta['array'],'raw_vertical_start':meta['delay_unique'],'raw_interval_field':meta['interval_unique']} for key,meta in catalog.items()},
        cached_sample_equality_on_open_well_positions=check,raw_positive_support_voxels=int(voxels.sum()),
        unsupported_background_voxels=int(classes.size-voxels.sum()), raw_grid_shape=shape,
        independent_effective_matrix_definition='unknown',physical_crs_status='unconfirmed',
        vertical_status='nominal 4 m depth and common datum working assumption',raw_fault_offset_samples=4,
        geometry_tile_cells=params['geometry_tile_cells'],geometric_patches=len(roles),interfaces=len(pairs),
        open_well_pieces=len(contacts),wells=16,track_vertices=len(trajectory),
        source_method='sample evidence and original positive six-face contacts',
        sample_mesh_distance_uncertainty_upper_m=2.,elapsed_s=perf_counter()-tick,peak_working_set_bytes=getattr(mem := psutil.Process().memory_info(), "peak_wset", mem.rss))
    write(output/'raw_data_quality.json',qa)
    print('completed source QA and raw geometry checkpoint',flush=True)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('--config',type=Path,default=Path('configs/builder_config.yaml'))
    args=parser.parse_args()
    run(Path.cwd(),args.output,args.config)
