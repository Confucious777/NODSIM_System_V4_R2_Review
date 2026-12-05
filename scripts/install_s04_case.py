"""Register the packaged Yingmai case in a clean local workspace."""

import argparse
from pathlib import Path

from scripts.run_tnav_engineering_forward import register_forward
from server.field_review import register
from server.store import DEFAULT_STATE, ROOT, Store


def install(workspace):
    store = Store(workspace)
    initial = ROOT/'evidence/s04-ab'
    for phase in ('candidate-final','tn-initial-review'):
        register(store,'yingmai',initial/phase)
    return register_forward(ROOT/'evidence/s04-final/yingmai-history-verified', workspace)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace',type=Path,default=DEFAULT_STATE)
    print(install(parser.parse_args().workspace))
