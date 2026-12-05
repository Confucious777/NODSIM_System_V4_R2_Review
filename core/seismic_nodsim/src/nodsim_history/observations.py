"""Canonical observation table and conservative response operators."""
from bisect import bisect_left
import csv
from copy import deepcopy
import math
from pathlib import Path
import numpy as np

RATE={'water_rate':0,'oil_rate':1,'gas_rate':2}
UNITS={'water_rate':'sm3/d','oil_rate':'sm3/d','gas_rate':'sm3/d','bhp':'MPa','pressure':'MPa',
       'water_cut':'fraction','gor':'sm3/sm3'}
FACTORS={'sm3/d':('sm3/d',1.),'stb/d':('sm3/d',.158987294928),'scf/d':('sm3/d',.028316846592),
         'MPa':('MPa',1.),'bar':('MPa',.1),'kPa':('MPa',.001),'psi':('MPa',.006894757293),
         'fraction':('fraction',1.),'%':('fraction',.01),'sm3/sm3':('sm3/sm3',1.),
         'scf/stb':('sm3/sm3',.028316846592/.158987294928)}


def controlled(kind, mode):
    if mode=='shut':
        return True
    if mode.startswith('inject_') and kind!='bhp':
        return True
    if kind=='bhp':
        return mode.endswith('_bhp')
    if mode=='produce_liquid_rate' and kind in ('water_rate','oil_rate','water_cut'):
        return True
    return mode=={'oil_rate':'produce_oil_rate','gas_rate':'produce_gas_rate'}.get(kind)


def schedule_for(schedule, end, rows):
    """Add unchanged-control events so both point and interval endpoints are exact saved times."""
    source=[e for e in schedule['events'] if e['day']<end]
    if not source or source[0]['day']!=0.:
        raise ValueError('schedule must start at day zero')
    switches={float(e['day']):e['wells'] for e in source}
    dates=set(switches)
    dates.update(t for row in rows for t in (row['day'],row.get('start_day')) if t is not None and 0.<t<end)
    control=None
    events=[]
    for t in sorted(dates):
        control=switches.get(t,control)
        events.append({'day':t,'wells':deepcopy(control)})
    result=deepcopy(schedule)
    result.update(end_day=end,events=events)
    return result


def production_average(days, rate, start, end):
    overlap=np.maximum(0.,np.minimum(days[1:],end)-np.maximum(days[:-1],start))
    return float(np.maximum(-rate[1:],0.)@overlap/(end-start))


def schedule_modes(schedule, well, start, end):
    events=schedule['events']; times=[float(e['day']) for e in events]
    if start is None:
        return [events[max(0,bisect_left(times,end)-1)]['wells'][well]['mode']]
    return [ev['wells'][well]['mode'] for i,ev in enumerate(events)
            if ev['day']<end and (i+1==len(events) or events[i+1]['day']>start)]


def prepare(source, network, schedule, history_end):
    if isinstance(source,(str,Path)):
        with Path(source).open(encoding='utf-8-sig',newline='') as stream:
            source=list(csv.DictReader(stream))
    used, audit, keys = [], [], set()
    for i,raw in enumerate(source):
        kind=raw['kind']; day=float(raw['day']); location=str(raw['location']); unit=raw['unit']
        period=raw.get('start_day'); start=None if period in (None,'') else float(period)
        is_pressure=kind=='pressure'
        if (kind not in UNITS or unit not in FACTORS or FACTORS[unit][0]!=UNITS[kind]
                or not math.isfinite(day) or not 0.<=day<=schedule['end_day']
                or (is_pressure and location not in {str(n['id']) for n in network['nodes']})
                or (not is_pressure and location not in network['wells'])
                or (start is not None and (not 0.<=start<day or kind not in RATE))):
            raise ValueError(f'invalid observation row {i+1}')
        key=(kind,location,day,start)
        if key in keys:
            raise ValueError(f'duplicate observation row {i+1}')
        keys.add(key)
        modes=[] if is_pressure else schedule_modes(schedule,location,start,day)
        raw_value=raw.get('value')
        if raw_value is not None and str(raw_value).strip().lower() not in ('','nan','na','null'):
            value=float(raw_value)*FACTORS[unit][1]
            sigma=float(raw['sigma'])*FACTORS[unit][1]
            if not math.isfinite(value) or not math.isfinite(sigma) or sigma<=0.:
                raise ValueError(f'invalid value or uncertainty at row {i+1}')
            reason=('crosses_split' if start is not None and start<history_end<day else
                    'controlled_or_shut' if any(controlled(kind,mode) for mode in modes) else 'used')
        else:
            value=sigma=None
            reason='missing'
        row=dict(row_id=i,kind=kind,day=day,start_day=start,location=location,value=value,sigma=sigma,
                 unit=UNITS[kind],period='history' if day<=history_end else 'prediction',status=reason,
                 mode='|'.join(modes))
        audit.append(row)
        if reason=='used':
            used.append(row)
    return used,audit


def vector(result, rows):
    days=result['day']; columns=[]
    wells={name:i for i,name in enumerate(result['well_names'])}
    for row in rows:
        t=row['day']; i=int(np.searchsorted(days,t-2e-10))
        if i==len(days) or abs(days[i]-t)>2e-10:
            raise ValueError(f'missing exact saved day {t:g}')
        kind=row['kind']; location=row['location']
        if kind=='pressure':
            q=result['pressure'][i,int(location)]
        else:
            w=wells[location]
            if kind=='bhp':
                q=result['well_bhp'][i,w]
            elif kind in RATE:
                rate=result['well_rate'][:,w,RATE[kind]]
                q=max(0.,-rate[i]) if row.get('start_day') is None else production_average(days,rate,row['start_day'],t)
            else:
                water,oil,gas=np.maximum(0.,-result['well_rate'][i,w])
                denom=(water+oil) if kind=='water_cut' else oil
                # The reporting convention declares ratios undefined at negligible production.
                q=(water if kind=='water_cut' else gas)/denom if denom>1e-8 else np.nan
        columns.append(q)
    result=np.asarray(columns,float)
    if not np.isfinite(result).all():
        raise ValueError('undefined modeled response (check ratio observations and control modes)')
    return result
