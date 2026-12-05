"""CLI: python -m nodsim_solver network.json parameters.json schedule.json --output DIR."""
import argparse
import json
from pathlib import Path
import numpy as np
from . import simulate
from .simulation import contents


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('network','parameters','schedule'):
        p.add_argument(key,type=Path)
    p.add_argument('--options',type=Path)
    p.add_argument('--restart',type=Path)
    p.add_argument('--checkpoint',type=Path)
    p.add_argument('--stop-day',type=float)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    settings=contents(args.options) or {}
    for k in ('restart','checkpoint','stop_day'):
        if getattr(args,k) is not None:
            settings[k]=getattr(args,k)
    args.output.mkdir(parents=True,exist_ok=False)
    result=simulate(args.network,args.parameters,args.schedule,settings)
    data={k:v for k,v in result.items() if isinstance(v,np.ndarray)}
    if data:
        np.savez_compressed(args.output/'raw.npz',**data)
    metadata={k:v for k,v in result.items() if k not in data}
    (args.output/'run.json').write_text(json.dumps(metadata,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    print(result['status'],result.get('metrics',result.get('reason')))
    return 0 if result['status']=='success' else 1


if __name__=='__main__':
    raise SystemExit(main())
