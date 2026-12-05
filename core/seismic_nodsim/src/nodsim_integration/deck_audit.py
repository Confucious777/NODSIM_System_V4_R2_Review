"""Read explicit historical deck records and produce auditable candidate inputs."""
import argparse
from collections import Counter
import csv
from datetime import datetime
import hashlib
from pathlib import Path
import re
import shlex
from .pipeline import write
from nodsim_core.network import load

MONTHS={v:i for i,v in enumerate('JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC'.split(),1)}


def history_records(path):
    keyword=None
    current=None
    for number,raw in enumerate(path.read_text(encoding='utf-8-sig',errors='replace').splitlines(),1):
        line=raw.split('--',1)[0].strip()
        if line in ('DATES','WCONHIST','WCONINJH'):
            keyword=line
            continue
        if not line: continue
        if line=='/':
            keyword=None
            continue
        if not keyword: continue
        if re.fullmatch('[A-Z][A-Z_0-9]+',line):
            keyword=None
            continue
        tokens=shlex.split(line.removesuffix('/').strip())
        if keyword=='DATES':
            if len(tokens)<3: raise ValueError(f'bad date at line {number}')
            current=datetime(int(tokens[2]),MONTHS[tokens[1].upper()],int(tokens[0])).date().isoformat()
            continue
        if current is None: raise ValueError(f'history record has no date at line {number}')
        expanded=[]
        for word in tokens:
            match=re.fullmatch(r'(\d+)\*(.*)',word)
            if match: expanded.extend([match[2] or None]*int(match[1]))
            else: expanded.append(word)
        padded=expanded+[None]*12
        def value(i): return float(padded[i]) if padded[i] is not None else None
        if keyword=='WCONHIST':
            yield dict(date=current,well=padded[0],status=padded[1],mode=padded[2],oil=value(3),water=value(4),gas=value(5),
                       bhp_deck_bar=value(9),thp_deck_bar=value(8),keyword=keyword,source_line=number,raw=line)
        else:
            yield dict(date=current,well=padded[0],fluid=padded[1],status=padded[2],rate=value(3),bhp_deck_bar=value(4),
                       thp_deck_bar=value(5),mode=padded[11],keyword=keyword,source_line=number,raw=line)


def csv_out(path,lines,fields=None):
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields or list(dict.fromkeys(k for row in lines for k in row)))
        writer.writeheader(); writer.writerows(lines)


def audit(project,network,output):
    output.mkdir(parents=True,exist_ok=False)
    include=project/'INCLUDE'
    schedule=include/'2-8_SCHEDULE.inc'
    network_wells=load(network)['wells']; per_well=[]; sources=[]
    files={'schedule':schedule,'track':include/'2-8_WELLTRACK.inc','pvt':include/'2-8_PVT.inc','relperm':include/'2-8_RP.inc',
           'rock':include/'2-8_PROPS.inc','solution':include/'2-8_SOLUTION.inc','unit':project/'2-8.data'}
    history=list(history_records(schedule)); pr=[r for r in history if r['keyword']=='WCONHIST']; inj=[r for r in history if r['keyword']=='WCONINJH']
    assert 'METRIC' in (files['unit']).read_text(encoding='utf-8-sig')
    for key,source in files.items():
        sources.append(dict(key=key,path=str(source.resolve()),bytes=source.stat().st_size,sha256=hashlib.sha256(source.read_bytes()).hexdigest()))
    for key,records in [('production',pr),('injection',inj)]:
        csv_out(output/f'deck_{key}_records.csv',records)
    for name in network_wells:
        a=[r for r in pr if r['well']==name]; b=[r for r in inj if r['well']==name]
        if not a and not b: raise ValueError(f'deck has no dynamics for {name}')
        per_well.append(dict(well=name,production_rows=len(a),production_from=min((r['date'] for r in a),default=''),production_to=max((r['date'] for r in a),default=''),
            injection_rows=len(b),injection_from=min((r['date'] for r in b),default=''),injection_to=max((r['date'] for r in b),default=''),
            production_bhp_values_bar='|'.join(str(v) for v in sorted({r['bhp_deck_bar'] for r in a if r['bhp_deck_bar'] is not None})),
            injection_bhp_values_bar='|'.join(str(v) for v in sorted({r['bhp_deck_bar'] for r in b if r['bhp_deck_bar'] is not None})),
            verified_bhp_observations=0))
    csv_out(output/'per_well_coverage.csv',per_well)
    prod_open={(r['well'],r['date']):r for r in pr if r['status']=='OPEN'}
    inj_open={(r['well'],r['date']):r for r in inj if r['status']=='OPEN'}
    conflicts=[]
    for key in sorted(prod_open.keys() & inj_open.keys()):
        well,date=key
        conflicts.append(dict(well=well,date=date,production_line=prod_open[key]['source_line'],
                              injection_line=inj_open[key]['source_line'],injection_fluid=inj_open[key]['fluid']))
    csv_out(output/'deck_role_conflicts.csv',conflicts,
            ('well','date','production_line','injection_line','injection_fluid'))

    stats={'production_rows':len(pr),'production_wells':len({r['well'] for r in pr}),
           'production_start':min(r['date'] for r in pr),'production_end':max(r['date'] for r in pr),
           'production_status':dict(Counter(r['status'] for r in pr)),'production_control':dict(Counter(r['mode'] for r in pr)),
           'production_bhp_values_bar':dict(Counter(str(r['bhp_deck_bar']) for r in pr)),
           'potential_gas_responses_open_lrat':sum(r['status']=='OPEN' and r['mode']=='LRAT' and r['gas'] is not None for r in pr),
           'injection_rows':len(inj),'injection_wells':len({r['well'] for r in inj}),
           'injection_start':min(r['date'] for r in inj),'injection_end':max(r['date'] for r in inj),
           'injection_status':dict(Counter(r['status'] for r in inj)),'injection_fluids':dict(Counter(r['fluid'] for r in inj)),
           'injection_bhp_values_bar':dict(Counter(str(r['bhp_deck_bar']) for r in inj)),
           'relative_permeability_keywords':re.findall(r'(?m)^\s*(SWOF|SGOF)\s*$',files['relperm'].read_text(encoding='utf-8-sig')),
           'pvt_keywords':re.findall(r'(?m)^\s*(PVDO|PVDG|PVTW|DENSITY|PVTO|PVTG)\s*$',files['pvt'].read_text(encoding='utf-8-sig')),
           'open_production_and_injection_same_date':len(conflicts),
           'injection_well_date_keys_with_multiple_rows':sum(n>1 for n in Counter((r['well'],r['date']) for r in inj).values()),
           'field_verified_pressure_rows':0,'units':{'rates':'sm3/d','BHP':'bar','deck':'METRIC'},'field_assimilated_rows':0,'status':'BLOCKED_FIELD_INPUTS'}
    write(output/'source_manifest.json',sources); write(output/'field_status.json',stats)
    return stats


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('project','network','output'): parser.add_argument(name,type=Path)
    a=parser.parse_args(); print(audit(a.project,a.network,a.output))
