"""CSV/XLSX adapters with explicit dates, units and control/observation roles."""
import csv
from datetime import datetime
import math
from pathlib import Path
import re
from copy import deepcopy

from nodsim_history.observations import FACTORS, UNITS

MODES = {'shut', 'produce_bhp', 'produce_oil_rate', 'produce_gas_rate', 'produce_liquid_rate',
         'inject_water_bhp', 'inject_water_rate', 'inject_gas_bhp', 'inject_gas_rate'}


def rows(source):
    if isinstance(source, dict):
        path, sheet = Path(source['path']), source.get('sheet')
    else:
        path, sheet = Path(source), None
    if path.suffix.lower() == '.csv':
        with path.open(encoding='utf-8-sig', newline='') as stream:
            return list(csv.DictReader(stream))
    if path.suffix.lower() == '.xlsx':
        from openpyxl import load_workbook
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            values = book[sheet].values if sheet else book.active.values
            headers = next(values)
            if any(not isinstance(key,str) or not key for key in headers) or len(set(headers)) != len(headers):
                raise ValueError(f'worksheet requires unique column names: {path}')
            return [dict(zip(headers, line)) for line in values if any(v is not None for v in line)]
        finally:
            book.close()
    raise ValueError(f'unsupported data table {path}')


def day(value, origin):
    def stamp(v):
        if isinstance(v, datetime):
            return v
        return datetime.fromisoformat(str(v))
    return (stamp(value)-stamp(origin)).total_seconds()/86400.


def token(value):
    return re.sub(r'[^A-Z0-9]', '', str(value).strip().upper())


def matcher(model, aliases=None):
    keys = {}
    for name in model['wells']:
        key = token(name)
        if key in keys:
            raise ValueError('ambiguous canonical well labels')
        keys[key] = name
    for alias, name in (aliases or {}).items():
        key = token(alias)
        if name not in model['wells'] or (key in keys and keys[key] != name):
            raise ValueError(f'invalid well alias {alias}')
        keys[key] = name
    def match(value):
        key = token(value)
        if key not in keys:
            raise ValueError(f'unknown well {value}')
        return keys[key]
    return match


def convert(value, unit, canonical):
    u = str(unit).strip()
    u = {'sm3/day':'sm3/d','m3/d':'sm3/d','m3/day':'sm3/d','mpa':'MPa'}.get(u,u)
    if u not in FACTORS or FACTORS[u][0] != canonical:
        raise ValueError(f'cannot convert {u} to {canonical}')
    answer = float(value)*FACTORS[u][1]
    if not math.isfinite(answer):
        raise ValueError('nonfinite well value')
    return answer


def blank(value):
    return value is None or str(value).strip().lower() in {'','na','nan','null','none'}


def make_schedule(source, model, origin, end, aliases=None):
    match = matcher(model, aliases)
    days = {0.:{}}
    limit = day(end,origin)
    if limit <= 0.:
        raise ValueError('end date must be after start date')
    for row in source:
        t=day(row['date'],origin)
        if not 0.<=t<limit:
            raise ValueError(f'control date outside schedule: {row["date"]}')
        name=match(row['well'])
        mode=str(row['mode']).strip().lower()
        entry=days.setdefault(t,{})
        if mode not in MODES or name in entry:
            raise ValueError(f'invalid or duplicate control for {name} on day {t}')
        ctl={'mode':mode}
        if mode!='shut':
            ctl['target']=convert(row['target'],row['unit'],'MPa' if mode.endswith('_bhp') else 'sm3/d')
            if ctl['target']<0.: raise ValueError('negative control target')
            if not blank(row.get('bhp_limit')):
                ctl['bhp_limit']=convert(row['bhp_limit'],row['bhp_limit_unit'],'MPa')
            if not blank(row.get('reference_depth_m')):
                ctl['reference_depth_m']=float(row['reference_depth_m'])
        entry[name]=ctl
    current={name:{'mode':'shut'} for name in model['wells']}
    events=[]
    for t,change in sorted(days.items()):
        current.update(change)
        if not events or events[-1]['wells'] != current:
            events.append({'day':t,'wells':deepcopy(current)})
    return {'events':events,'end_day':limit}


def observations(source, kind, model, origin, aliases=None):
    match=matcher(model,aliases)
    result=[]
    for line,row in enumerate(source,2):
        if kind=='production':
            items=[(f'{phase}_rate',row.get(phase),row.get(f'{phase}_sigma'),row['unit']) for phase in ('oil','water','gas')]
        else:
            obs_kind=row.get('kind') or ('bhp' if kind=='pressure' else kind)
            items=[(obs_kind,row.get('value'),row.get('sigma'),row['unit'])]
        t=day(row['date'],origin)
        for obs_kind,value,sigma,unit in items:
            canonical=UNITS[obs_kind]
            key=str(row.get('node')) if obs_kind=='pressure' else match(row['well'])
            if not blank(value) and blank(sigma):
                raise ValueError(f'observation {line} needs explicit sigma')
            interval=row.get('interval_start')
            result.append(dict(day=t,start_day=None if blank(interval) else day(interval,origin),location=key,
                kind=obs_kind,value=None if blank(value) else convert(value,unit,canonical),
                sigma=None if blank(value) else convert(sigma,unit,canonical),unit=canonical,input_line=line))
    return result


def physics_tables(base, sources, model):
    """Use validated workbook sections in the Solver's own physical schema."""
    base=deepcopy(base)
    if 'initial' in sources:
        entries={}
        for row in rows(sources['initial']):
            node=int(row['node']);
            if node in entries: raise ValueError('duplicate initial node')
            entries[node]=row
        ids=[n['id'] for n in model['nodes']]
        if set(ids)!=set(entries): raise ValueError('initial table must cover each reservoir node')
        base['initial']={'pressure':[convert(entries[i]['pressure'],entries[i]['pressure_unit'],'MPa') for i in ids],
                         **{k:[float(entries[i][k]) for i in ids] for k in ('sw','sg','rs_fraction')
                            if all(not blank(entries[i].get(k)) for i in ids)}}
    if 'relperm' in sources:
        zones=base['physics'].setdefault('regions',{})
        physical=('rock_cr','swc','sor','sgr','krw_end','kro_end','krg_end','nw','no','ng','pcow_mpa','pcgo_mpa')
        for row in rows(sources['relperm']):
            zones.setdefault(row['medium'],{}).update({k:float(row[k]) for k in physical if not blank(row.get(k))})
    if 'pvt' in sources:
        table={'oil':[],'gas':[],'water':{},'densities':{}}
        branches={}
        for row in rows(sources['pvt']):
            phase=row['phase']
            if phase in ('water','densities'):
                table[phase][row['key']]=float(row['value'])
            elif phase in ('oil','gas'):
                p=convert(row['pressure'],row['pressure_unit'],'MPa'); rsrv=float(row['rs_rv'])
                group=(phase,rsrv if phase=='oil' else p)
                branches.setdefault(group,[]).append((p,rsrv,float(row['B']),float(row['mu_cP'])))
            else:
                raise ValueError(f'unknown PVT row type {phase}')
        for (phase,key),data in branches.items():
            if phase=='oil':
                data.sort()
                table['oil'].append(dict(rs=key,p_MPa=[v[0] for v in data],B=[v[2] for v in data],mu_cP=[v[3] for v in data]))
            else:
                data.sort(key=lambda v:-v[1])
                table['gas'].append(dict(p_MPa=key,rv=[v[1] for v in data],B=[v[2] for v in data],mu_cP=[v[3] for v in data]))
        base['physics']['pvt_tables']=table
    return base


def group_table(source):
    groups={}
    for row in rows(source):
        identity=row['name']
        values={k:float(row[k]) for k in ('lower','upper','log_std')}
        group=groups.setdefault(identity,dict(name=identity,kind=row['kind'],ids=[],**values))
        if group['kind']!=row['kind'] or any(group[k]!=v for k,v in values.items()):
            raise ValueError(f'inconsistent definition of {identity}')
        group['ids'].append(str(row['id']))
    return list(groups.values())


def injection_controls(source):
    """Convert explicit injection-role changes from separate, user-verified controls."""
    controls=[]
    for row in source:
        state=str(row['status']).upper().strip()
        fluid=str(row['fluid']).lower().strip()
        if state not in ('OPEN','SHUT') or fluid not in ('water','gas'):
            raise ValueError(f'unsupported injection role at {row["date"]}')
        mode='shut' if state=='SHUT' else f'inject_{fluid}_rate'
        controls.append(dict(date=row['date'],well=row['well'],mode=mode,target=row.get('rate'),unit=row.get('unit'),
                  bhp_limit=row.get('bhp_limit'),bhp_limit_unit=row.get('bhp_limit_unit')))
    return controls
