"""NODSIM portable command line."""
import argparse
from pathlib import Path
import os
import sys

from . import run_config
from nodsim_integration.pipeline import FieldBlocked,read,raw,write


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    run=commands.add_parser('run',help='run a static, forward, history, predict or integrated configuration')
    run.add_argument('config',type=Path); run.add_argument('--output',type=Path)
    service=commands.add_parser('serve',help='serve configured jobs on the local workstation')
    service.add_argument('registry',type=Path); service.add_argument('--runs',type=Path,required=True)
    service.add_argument('--port',type=int,default=5080);service.add_argument('--max-active',type=int,default=1)
    cache=commands.add_parser('segy-cache',help='build an audited memory-mapped cache')
    cache.add_argument('source',type=Path);cache.add_argument('metadata',type=Path);cache.add_argument('cache',type=Path)
    field=commands.add_parser('field-replay',help='replay the archived phase-selective field fit in a separate process')
    field.add_argument('network',type=Path);field.add_argument('parameters',type=Path);field.add_argument('schedule',type=Path)
    field.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(argv)
    try:
        if args.command=='run':
            result=run_config(args.config,args.output)
            print('success',result,flush=True)
        elif args.command=='serve':
            from .service import create_app
            registry={name: args.registry.parent/Path(path) for name,path in read(args.registry).items()}
            create_app(registry,args.runs,args.max_active).run(host='127.0.0.1',port=args.port)
        elif args.command=='segy-cache':
            from nodsim_builder.seismic_io import create_cache
            print(create_cache(args.source,args.metadata,args.cache),flush=True)
        else:
            from nodsim_core.network import load
            from nodsim_field.profile_engine import simulate_profiles
            args.output.mkdir(parents=True,exist_ok=False)
            params=read(args.parameters)
            result=simulate_profiles(load(args.network),params,read(args.schedule),dict(dt=7.,tol=2e-8,max_newton=28,min_dt=1e-5))
            raw(args.output/'raw.npz',result)
            write(args.output/'run.json',{k:result[k] for k in ('status','reason','metrics','well_names','completion_ids','attempts') if k in result})
            return 0 if result['status']=='success' else 1
    except FieldBlocked as error:
        print(str(error),file=sys.stderr,flush=True)
        return 2
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,IndexError) as error:
        print(f'{type(error).__name__}: {error}',file=sys.stderr,flush=True)
        return 1
    return 0
