"""Preview the observations and parameter groups accepted by the S03 history engine."""

from collections import Counter
from os import cpu_count

from core.s03 import bounded
from .forward_plans import FIELDS as FORWARD_FIELDS, finite_number, prepare as prepare_forward
from .s03_models import job_binding, validate_user_config
from .store import Fault

ENGINE = 'seismic_nodsim.s03_history'


def history_preflight(store, body):
    from nodsim_history.observations import prepare as prepare_observations, schedule_for
    from nodsim_history.parameterization import Parameterization

    project = body.get('project_id', 'yingmai')
    model = store.obj(body.get('model_id'), 'models', project)
    job_binding(store, model, ENGINE)
    config = body.get('parameters')
    if not isinstance(config, dict):
        raise Fault(422, 'HISTORY_PREFLIGHT', '拟合参数须为 JSON 对象')
    validate_user_config(model, ENGINE, config)
    forward, _, network, _ = prepare_forward(store, model, {key: config[key] for key in FORWARD_FIELDS if key in config})
    plan = forward['schedule']
    cutoff = plan['end_day']
    fit = config['fit']
    try:
        members = bounded(fit['members'], 3, 250, '集合成员', True)
        workers = bounded(fit['workers'], 1, min(members, cpu_count() or 1), 'CPU 进程', True)
        iterations = bounded(fit['iterations'], 1, 16, 'ES-MDA 轮数', True)
        bounded(fit['seed'], 0, 2**32-1, '随机种子', True)
        if fit.get('threads', 1) != 1 or forward['parameters'].get('multipliers'):
            raise ValueError('集合使用单 BLAS 线程，基础倍率须保存到网络参数版本')
        groups = config['groups']
        if not isinstance(groups, list):
            raise ValueError('参数组须为 JSON 数组')
        Parameterization(network, groups)
        observations = config['observations']
        if not isinstance(observations, list) or not observations or any(
            not isinstance(row, dict) or not finite_number(row.get('day')) or not 0 <= row['day'] <= cutoff
            for row in observations
        ):
            raise ValueError('历史观测必须位于所选起算日与截止日之间')
        used, audit = prepare_observations(observations, network, schedule_for(plan, cutoff, []), cutoff)
        if not used:
            raise ValueError('当前输入缺少可独立用于历史同化的观测')
    except (ValueError, KeyError, TypeError, IndexError, OverflowError) as error:
        raise Fault(422, 'HISTORY_PREFLIGHT', str(error)) from error
    return {'status': 'validated', 'model_id': model['id'], 'engine_id': ENGINE, 'history_end': cutoff,
            'mode': 'all_history', 'members': members, 'workers': workers, 'iterations': iterations,
            'groups': groups, 'observations': audit, 'counts': dict(Counter(row['status'] for row in audit))}


def ensemble_health(job, audit):
    iterations = audit.get('iterations', [])
    attempts = audit.get('attempts')
    stages = []
    if isinstance(attempts, list) and len(attempts) == len(iterations):
        for metrics, records in zip(iterations, attempts):
            failed = {record['member'] for record in records if record['reason']}
            recovered = {record['member'] for record in records if not record['reason']} & failed
            stages.append({'iteration': metrics['iteration'], 'attempts': records,
                           'failed_attempts': sum(bool(record['reason']) for record in records),
                           'recovered': len(recovered), 'unrecovered': len(failed - recovered),
                           'forward_seconds': metrics.get('forward_seconds'),
                           'mean_model_nrmse': metrics.get('mean_model_nrmse')})
    return {'job_id': job['id'], 'model_id': job['model_id'], 'stages': stages,
            'attempts_available': bool(stages), 'iterations': iterations}
