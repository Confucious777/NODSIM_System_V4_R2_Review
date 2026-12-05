"""Validate and bind a saved S03 forward setup to its registered network."""

from math import isfinite

from core.s03 import solver_options
from .s03_models import job_binding, validate_user_config, verify_input_sources
from .scientific_models import load_model
from .store import Fault, dumps, sha

MODULE = 'v3-forward-plan'
ENGINE = 'seismic_nodsim.s03_forward'
FIELDS = {'parameters', 'schedule', 'options', 'synthetic_pvt', 'input_sources'}


def finite_number(value):
    return type(value) in (float, int) and isfinite(value)


def prepare(store, model, parameters):
    from nodsim_core.network import validate as validate_network
    from nodsim_solver.engine import Engine
    from nodsim_solver.simulation import OPTIONS

    binding = job_binding(store, model, ENGINE)
    if not isinstance(parameters, dict) or set(parameters) - FIELDS:
        raise Fault(422, 'FORWARD_PLAN', '正演方案包含未知字段')
    validate_user_config(model, ENGINE, parameters)
    try:
        config = {**parameters, 'input_sources': verify_input_sources(store, model['project_id'], parameters.get('input_sources', []))}
        if not isinstance(config['parameters']['initial'], dict):
            raise ValueError('初始状态必须内嵌为 JSON 对象')
        if 'synthetic_pvt' in config and type(config['synthetic_pvt']) is not bool:
            raise ValueError('合成 PVT 选项必须为布尔值')
        if not isinstance(config.get('options', {}), dict):
            raise ValueError('求解参数必须为 JSON 对象')
        options = OPTIONS | solver_options(config)
        timestep, minimum, tolerance = (options[key] for key in ('dt', 'min_dt', 'tol'))
        if (not all(finite_number(value) for value in (timestep, minimum, tolerance))
                or not (0 < minimum <= timestep and 0 < tolerance < 1)
                or type(options['max_newton']) is not int or options['max_newton'] < 1):
            raise ValueError('时间步长或收敛设置无效')
        schedule = config['schedule']
        events = schedule['events']
        end = schedule['end_day']
        if (set(schedule) - {'events', 'end_day', 'provenance'} or not isinstance(events, list)
                or not events or not finite_number(end)):
            raise ValueError('井控制度无效')
        stages = [event['day'] for event in events]
        if (not all(finite_number(day) for day in stages) or stages[0] != 0
                or any(left >= right for left, right in zip(stages, stages[1:])) or end <= stages[-1]):
            raise ValueError('制度须从第 0 天开始，事件严格递增，结束日晚于最后一个事件日')
        network = load_model(store, model)
        sizes = validate_network(network)
        backend = options['backend']
        if backend == 'auto':
            backend = 'cpu_dense' if sizes['nodes'] <= 120 else 'cpu_sparse'
        simulator = Engine(network, config['parameters'], backend)
        for event in events:
            simulator.controls(event)
        if not simulator.admissible(simulator.x):
            raise ValueError('油藏初始状态超出物理范围')
        fingerprint = sha(dumps({'model_id': model['id'], 'engine_id': ENGINE, 'binding': binding, 'config': config}).encode())
    except (ValueError, KeyError, TypeError, IndexError, OverflowError) as error:
        raise Fault(422, 'FORWARD_PLAN', str(error)) from error
    checks = {'status': 'validated', 'plan_sha256': fingerprint, 'engine_id': ENGINE,
                    'model_id': model['id'], 'backend': backend, 'timestep': timestep,
                    'tolerance': tolerance, 'end_day': end, 'events': len(events), 'wells': len(network['wells']),
                    'synthetic_pvt': config.get('synthetic_pvt', False)}
    return config, checks, network, simulator


def validate(store, model, parameters):
    config, checks, _, _ = prepare(store, model, parameters)
    return config, checks


def check(store, body):
    model = store.obj(body.get('model_id'), 'models', body.get('project_id', 'yingmai'))
    return validate(store, model, body.get('parameters'))[1]


def validate_record(store, project, body):
    model = store.obj(body.get('model_id'), 'models', project)
    parent = store.obj(body['parent_id'], 'configs', project) if body.get('parent_id') else None
    if parent and (parent.get('module') != MODULE or parent.get('model_id') != model['id']):
        raise Fault(409, 'FORWARD_PLAN', '父方案与当前模型不一致')
    config, checks = validate(store, model, body.get('parameters'))
    body.update(parameters=config, plan_sha256=checks['plan_sha256'], checks=checks,
                revision=parent['revision'] + 1 if parent else 1)


def prepare_plan(store, project, model, plan_id):
    plan = store.obj(plan_id, 'configs', project)
    if plan.get('module') != MODULE or plan.get('model_id') != model['id']:
        raise Fault(409, 'FORWARD_PLAN', '正演方案须归属当前模型')
    config, checks, network, simulator = prepare(store, model, plan['parameters'])
    if checks['plan_sha256'] != plan['plan_sha256']:
        raise Fault(409, 'FORWARD_PLAN', '正演方案摘要与当前输入不一致')
    return config, {'id': plan_id, 'sha256': checks['plan_sha256']}, network, simulator


def resolve(store, project, model, plan_id):
    config, reference, _, _ = prepare_plan(store, project, model, plan_id)
    return config, reference


def initial_state(store, query):
    import numpy as np
    from .scientific_view import FIELDS as state_fields, PHASES, network_scene

    project = query.get('project_id', 'yingmai')
    model = store.obj(query.get('model_id'), 'models', project)
    plan_id = query.get('plan_id')
    field = query.get('field', 'pressure')
    if field not in state_fields:
        raise Fault(422, 'FORWARD_PLAN', '请选择压力或三相饱和度')
    config, reference, network, simulator = prepare_plan(store, project, model, plan_id)
    pressure = simulator.x[:, 0]
    saturation = simulator.props(simulator.x)[:, :3]
    inventory = simulator.stock(simulator.x)
    if not np.isfinite(pressure).all() or not np.isfinite(saturation).all() or not np.isfinite(inventory).all():
        raise Fault(422, 'FORWARD_PLAN', '求解器生成的初态包含无效值')
    closure = saturation.sum(axis=1) - 1
    ids = [node['id'] for node in network['nodes']]
    _, component, unit = state_fields[field]
    values = pressure if component is None else saturation[:, component]
    scale = [float(values.min()), float(values.max())] if component is None else [0, 1]
    scene, objects = network_scene(network, model['id'], values=values.tolist(), scale=scale, field=field)
    scene.update(source=plan_id, legend={'label': field, 'unit': unit, 'min': scale[0], 'max': scale[1]})
    rows = [{'id': node, 'pressure': float(pressure[index]), 'closure': float(closure[index]),
             **dict(zip(PHASES, saturation[index].tolist()))} for index, node in enumerate(ids)]
    return {'model_id': model['id'], 'plan_id': plan_id, 'plan_sha256': reference['sha256'], 'day': 0,
            'coordinate_status': network['coordinate_status'], 'gravity': simulator.gravity,
            'depth_status': config['parameters']['physics'].get('depth_status') if simulator.gravity else None,
            'scene': scene, 'objects': objects, 'rows': rows, 'max_closure': float(abs(closure).max()),
            'inventory': {'unit': 'sm³', 'volume_reference': 'surface',
                          'rows': [{'id': node, **dict(zip(PHASES, amounts.tolist()))}
                                   for node, amounts in zip(ids, inventory)],
                          'total_sm3': dict(zip(PHASES, inventory.sum(axis=0).tolist()))}}



def plan_properties(store, query):
    import numpy as np
    from nodsim_solver.constitutive import DEFAULT, corey, pvt_table

    project = query.get('project_id', 'yingmai')
    model = store.obj(query.get('model_id'), 'models', project)
    plan_id = query.get('plan_id')
    parameters, reference, network, simulator = prepare_plan(store, project, model, plan_id)
    fluid = parameters['parameters']['physics']
    node_regions = fluid.get('node_relperm_regions', [''] * len(network['nodes']))
    groups = [{'id': index, 'medium': network['nodes'][ids[0]]['medium'],
               'region': node_regions[ids[0]], 'nodes': len(ids)}
              for index, (ids, _, _) in enumerate(simulator.regions)]
    try:
        selected = int(query.get('group', 0))
        if not 0 <= selected < len(groups):
            raise ValueError()
    except (ValueError, TypeError) as error:
        raise Fault(422, 'FORWARD_PLAN', '请选择方案中实际使用的物性分区') from error
    group = groups[selected]
    ids, law, _ = simulator.regions[selected]
    overrides = fluid.get('regions', {}).get(group['medium'], {})
    effective = {**DEFAULT, **fluid, **overrides}
    data = pvt_table(effective)
    pressure = simulator.x[ids, 0]
    phase = simulator.props(simulator.x)[ids, :3]
    oil = [{'rs': branch.rs, 'pressure': branch.pressure_mpa.tolist(),
            'volume': branch.formation_volume_factor.tolist(), 'viscosity': branch.viscosity_cp.tolist()}
           for branch in data.oil.branches]
    pvt_source = 'table' if 'pvt_tables' in effective else 'synthetic'
    tables = fluid.get('relperm_tables', {})
    if tables:
        sw, sg = tables[group['region']]['SWOF'], tables[group['region']]['SGOF']
        relperm = {'source': 'table', 'water': sw, 'gas': sg}
    else:
        sw, sg = [], []
        for value in np.linspace(0, 1, 41):
            saturation = float(value)
            kw, ko, _, pw, _ = corey(saturation, 1 - saturation, 0, law)
            sw.append([saturation, float(kw), float(ko), float(pw)])
            _, ko, kg, _, pg = corey(0, 1 - saturation, saturation, law)
            sg.append([saturation, float(kg), float(ko), float(pg)])
        relperm = {'source': 'corey', 'water': sw, 'gas': sg}
    return {
        'model_id': model['id'], 'plan_id': plan_id, 'plan_sha256': reference['sha256'],
        'groups': groups, 'selected': selected, 'property_source': pvt_source, 'oil': oil,
        'relative_permeability': relperm, 'rock_compressibility': effective['rock_cr'],
        'disgas': simulator.flags[0], 'vapoil': simulator.flags[1],
        'initial_pressure_range': [float(pressure.min()), float(pressure.max())],
        'oil_pressure_range': [min(branch['pressure'][0] for branch in oil),
                               max(branch['pressure'][-1] for branch in oil)],
        'gas_pressure_range': [float(data.gas.pressures[0]), float(data.gas.pressures[-1])],
        'initial_water_range': [float(phase[:, 0].min()), float(phase[:, 0].max())],
        'initial_gas_range': [float(phase[:, 2].min()), float(phase[:, 2].max())],
    }
