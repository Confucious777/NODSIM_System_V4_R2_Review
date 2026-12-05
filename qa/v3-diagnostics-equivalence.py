"""Compare engineering-history views with the earlier verified S04 export."""

import argparse
import csv
import json
from math import isclose
from pathlib import Path


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('browser_output', type=Path)
parser.add_argument('s04_reference', type=Path)
args = parser.parse_args()
report = {}
for kind in ('node_inventory', 'edge_throughput'):
    with (args.s04_reference / f'{kind}.csv').open(encoding='utf-8-sig', newline='') as stream:
        baseline = list(csv.DictReader(stream))
    published = json.loads((args.browser_output / f'{kind}.json').read_text(encoding='utf-8'))
    if len(baseline) != len(published):
        raise AssertionError(f'{kind}: row count changed')
    maximum_delta = 0.0
    for index, (expected, actual) in enumerate(zip(baseline, published)):
        if actual.keys() != expected.keys():
            raise AssertionError(f'{kind}: field set changed')
        for name, value in actual.items():
            if isinstance(value, (int, float)):
                before = float(expected[name])
                if not isclose(value, before, rel_tol=1e-12, abs_tol=1e-10):
                    raise AssertionError(f'{kind}/{index}/{name}: {before} != {value}')
                maximum_delta = max(maximum_delta, abs(value - before))
            elif value != expected[name]:
                raise AssertionError(f'{kind}/{index}/{name}: {expected[name]} != {value}')
    report[kind] = {'rows': len(published), 'maximum_absolute_difference': maximum_delta}
result = {'source': str(args.s04_reference), 'tables': report, 'passed': True}
(args.browser_output / 's04-equivalence.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps(result, ensure_ascii=False))
