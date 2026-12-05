"""Read observation-aligned production and member responses from a published fit."""

import numpy as np

RATES = {"water_rate", "oil_rate", "gas_rate"}
KEYS = ("kind", "location", "day", "start_day", "unit", "period")


def keys(rows):
    ordered = [tuple(row[key] for key in KEYS) for row in rows]
    if len(set(ordered)) != len(ordered):
        raise ValueError("Duplicate observation coordinates")
    return ordered


def historical_scores(members, rows):
    observation = np.asarray([row["value"] for row in rows], dtype=float)
    sigma = np.asarray([row["sigma"] for row in rows], dtype=float)
    if not len(rows) or not np.isfinite(observation).all() or not (np.isfinite(sigma) & (sigma > 0)).all():
        raise ValueError("Invalid historical observation score axis")
    return np.mean(np.square((members - observation) / sigma), axis=-1)


def history_plot_payload(rows, training_rows, rounds, forecast, well):
    if rounds.ndim != 3 or not all(rounds.shape) or rounds.shape[2] != len(training_rows) or not np.isfinite(rounds).all():
        raise ValueError("ES-MDA training responses do not match the observation axis")
    training_index = {key: i for i, key in enumerate(keys(training_rows))}
    response_keys = keys(rows)
    historical_columns = [i for i, row in enumerate(rows) if row["period"] == "history"]
    if ({response_keys[i] for i in historical_columns} != set(training_index)
            or any(row["period"] != "history" for row in training_rows)):
        raise ValueError("Historical and forecast observation axes disagree")
    round_winners = historical_scores(rounds, training_rows).argmin(axis=1)
    winner_curves = rounds[np.arange(len(rounds)), round_winners]
    if forecast is None:
        best_index = int(round_winners[-1])
    else:
        if forecast.shape != (rounds.shape[1], len(rows)) or not np.isfinite(forecast).all():
            raise ValueError("Held-out responses do not match the forecast axis")
        best_index = int(historical_scores(forecast[:, historical_columns], [rows[i] for i in historical_columns]).argmin())
    result = []
    for i, (row, key) in enumerate(zip(rows, response_keys)):
        if row["location"] != well or row["kind"] not in RATES:
            continue
        training_col = training_index.get(key)
        if forecast is not None:
            members = forecast[:, i].tolist()
        elif training_col is not None:
            members = rounds[-1, :, training_col].tolist()
        else:
            members = None
        result.append({**row, "members": members,
                       "prior_members": rounds[0, :, training_col].tolist() if training_col is not None else None,
                       "round_best": winner_curves[:, training_col].tolist() if training_col is not None else [None] * len(rounds)})
    return {"well": well, "rows": result, "member_count": rounds.shape[1], "round_count": rounds.shape[0],
            "best_index": best_index, "coverage": "history_and_holdout" if forecast is not None else "history"}
''


def history_iteration_payload(training_rows, rounds, well, row_ids):
    if rounds.ndim != 3 or not all(rounds.shape) or rounds.shape[2] != len(training_rows):
        raise ValueError('同化轮次与观测数组轴不一致')
    if len(row_ids) not in (1, 2) or len(set(row_ids)) != len(row_ids):
        raise ValueError('请选择一条产量观测或同一窗口的油水观测')
    by_id = {row['row_id']: i for i, row in enumerate(training_rows)}
    if len(by_id) != len(training_rows) or any(row_id not in by_id for row_id in row_ids):
        raise ValueError('观测编号缺失或重复')
    columns = [by_id[row_id] for row_id in row_ids]
    selected = [training_rows[i] for i in columns]
    if any(row['location'] != well or row['period'] != 'history' or row['kind'] not in RATES for row in selected):
        raise ValueError('观测与选定井或历史同化时段不一致')
    if len(selected) == 2:
        left, right = selected
        window = ('day', 'start_day', 'unit')
        if {left['kind'], right['kind']} != {'oil_rate', 'water_rate'} or any(left[k] != right[k] for k in window):
            raise ValueError('两相响应必须使用相同时间窗和单位')
    values = rounds[:, :, columns].transpose(0, 2, 1)
    if not np.isfinite(values).all():
        raise ValueError('所选窗口存在无效成员响应')
    fields = (*KEYS, 'row_id', 'value')
    return {
        'well': well,
        'member_count': rounds.shape[1],
        'observations': [{key: row[key] for key in fields} for row in selected],
        'rounds': [{'iteration': i, 'members': stage.tolist()} for i, stage in enumerate(values)],
    }
