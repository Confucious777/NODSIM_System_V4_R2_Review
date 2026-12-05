"""Launch a NODSIM V2.0 configured run."""
import argparse
from pathlib import Path
from .pipeline import execute,FieldBlocked

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config',type=Path)
    parser.add_argument('--output',type=Path)
    arguments=parser.parse_args()
    try:
        print(execute(arguments.config,arguments.output))
    except FieldBlocked as error:
        print(error)
        raise SystemExit(2)
