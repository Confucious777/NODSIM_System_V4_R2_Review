"""Read-only summaries of an already computed engineering history."""

import numpy as np

PHASES = ('water', 'oil', 'gas')


def history_statistics(network, arrays):
    day = arrays['day']
    pressure = arrays['pressure']
    saturation = arrays['saturation']
    pv = arrays['pv']
    concentration = arrays['component_concentration']
    dt = np.diff(day)
    rates = arrays['well_rate'][1:]
    well_total = {
        'produced': np.sum(np.maximum(0., -rates) * dt[:, None, None], axis=(0, 1)),
        'injected': np.sum(np.maximum(0., rates) * dt[:, None, None], axis=(0, 1)),
    }
    edge_phase = arrays['edge_phase_rate'][1:]
    exchange = arrays['exchange_phase_rate'][1:]
    node_inventory = []
    for i, node in enumerate(network['nodes']):
        original = float(pv[0, i] * concentration[0, i, 1])
        ending = float(pv[-1, i] * concentration[-1, i, 1])
        node_inventory.append({
            'node': node['id'], 'medium': node['medium'],
            'pressure_start_MPa': float(pressure[0, i]), 'pressure_end_MPa': float(pressure[-1, i]),
            'initial_oil_component_sm3': original, 'final_oil_component_sm3': ending,
            'net_oil_inventory_change_sm3': ending - original,
            'final_oil_saturation': float(saturation[-1, i, 1]),
        })
    edge_throughput = []
    for i, (a, b) in enumerate(arrays['edge_index']):
        main = edge_phase[:, i] - exchange[:, i]
        edge_throughput.append({
            'a': int(a), 'b': int(b),
            **{f'main_total_abs_{phase}_sm3': float(np.abs(main[:, k]) @ dt) for k, phase in enumerate(PHASES)},
            **{f'exchange_total_abs_{phase}_sm3': float(np.abs(exchange[:, i, k]) @ dt) for k, phase in enumerate(PHASES)},
        })
    summary = {
        'first_day': float(day[0]), 'final_day': float(day[-1]),
        'pressure_history_range_MPa': [float(pressure.min()), float(pressure.max())],
        'component_total_sm3': {kind: dict(zip(PHASES, values.tolist())) for kind, values in well_total.items()},
        'final_node_oil_stock_sm3': sum(row['final_oil_component_sm3'] for row in node_inventory),
    }
    return {**summary, 'node_inventory': node_inventory, 'edge_throughput': edge_throughput}
