"""Portable integration and service entry points for the frozen numerical core."""
from pathlib import Path
import yaml

from nodsim_cpu.pool import PersistentForwardPool
from nodsim_integration.pipeline import execute,read


def run_config(config_path,destination=None):
    config_path=Path(config_path).resolve()
    config=read(config_path) if config_path.suffix.lower()=='.json' else yaml.safe_load(config_path.read_text(encoding='utf-8-sig'))
    fit=config.get('fit',{})
    if config.get('mode') in ('history','integrated') and fit.get('persistent_pool') and fit.get('workers',1)>1:
        with PersistentForwardPool(fit['workers']) as pool:
            return execute(config_path,destination,forward_batch=pool)
    return execute(config_path,destination)
