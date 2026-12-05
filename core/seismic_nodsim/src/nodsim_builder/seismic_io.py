"""Read audited NPY volumes and convert the original Yingmai fixed-layout SEG-Y files."""
import argparse
import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from os import replace

import numpy as np

from .segy_words import iter_trace_blocks


def _json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


class CacheCatalog:
    def __init__(self,index):
        self.index=Path(index).resolve()
        self.cubes=_json(self.index)['cubes']

    def cube_info(self,name):
        return dict(self.cubes[name])

    def open_cube(self,name):
        metadata=self.cube_info(name)
        folder=self.index.parent
        path=(folder / metadata['array']).resolve()
        if not path.is_relative_to(folder):
            raise ValueError(f'volume path must be under the cache directory: {name}')
        data=np.load(path,mmap_mode='r',allow_pickle=False)
        if list(data.shape)!=metadata['shape'] or data.dtype.str!=metadata['dtype']:
            raise ValueError(f'array shape or dtype differs from the cache manifest: {name}')
        return data


def create_cache(source_dir,audit_json,cache_dir):
    """Convert audited IBM SEG-Y inputs to NPY and verify each cached sample."""
    source_dir,cache_dir=Path(source_dir).resolve(),Path(cache_dir).resolve()
    records=_json(audit_json)
    if len(records)!=8 or len({meta['filename'] for meta in records})!=8:
        raise ValueError('the Yingmai source manifest requires eight unique cubes')
    cache_dir.mkdir(parents=True,exist_ok=False)
    cubes={}
    for meta in records:
        source=(source_dir/meta['filename']).resolve()
        if not source.is_relative_to(source_dir):
            raise ValueError(f'invalid source path: {source}')
        with source.open('rb') as raw:
            source_hash=hashlib.file_digest(raw,'sha256').hexdigest()
        if source_hash!=meta['file_sha256']:
            raise ValueError(f'SEG-Y source checksum differs: {source.name}')
        shape=tuple(meta['shape'])
        name=source.stem
        dtype=np.dtype('<f8' if name=='各向异性反演微裂缝' else '<f4')
        dest=cache_dir/f'{name}_{source_hash[:12]}.npy'
        temp=None
        checksum=hashlib.sha256()
        try:
            with NamedTemporaryFile(dir=cache_dir,suffix='.part',delete=False) as save:
                temp=Path(save.name)
                np.lib.format.write_array_header_1_0(save,dict(descr=dtype.str,fortran_order=False,shape=shape))
                values=0
                for _,_,samples in iter_trace_blocks(source):
                    if samples.shape[1]!=shape[2]:
                        raise ValueError(f'sample length differs from audit: {source}')
                    stored=samples.astype(dtype,copy=False)
                    if not np.array_equal(samples.view('u8'),stored.astype('f8',copy=False).view('u8')):
                        raise ValueError(f'conversion loses precision: {source}')
                    payload=memoryview(stored).cast('B')
                    save.write(payload)
                    checksum.update(payload)
                    values+=samples.size
                if values!=int(np.prod(shape)):
                    raise ValueError(f'source sample count differs from audit: {source}')
            disk=np.load(temp,mmap_mode='r',allow_pickle=False).reshape(-1,shape[2])
            for first,_,samples in iter_trace_blocks(source):
                stored=disk[first:first+len(samples)].astype('f8',copy=True)
                if not np.array_equal(stored.view('u8'),samples.view('u8')):
                    raise ValueError(f'persisted array mismatch at trace {first}: {source}')
            del disk
            replace(temp,dest)
            temp=None
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
        info=dict(meta,name=name,array=dest.name,source=str(source),source_sha256=source_hash,dtype=dtype.str,
                  array_bytes=dest.stat().st_size,array_data_sha256=checksum.hexdigest(),verified_samples=values)
        cubes[name]=info
    manifest=dict(format_version=1,cubes=cubes,total_verified_samples=sum(x['verified_samples'] for x in cubes.values()))
    index=cache_dir/'索引.json'
    index.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf8')
    (cache_dir/'复制校验.json').write_text(json.dumps({'main_array_count':len(cubes),'verified_samples':manifest['total_verified_samples']},indent=2),encoding='utf8')
    return index
