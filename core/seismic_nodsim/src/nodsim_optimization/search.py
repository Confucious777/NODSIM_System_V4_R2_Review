"""Reserved experiment interface for an external optimization driver."""

def choose(candidates, evaluate, verify):
    trials=[]
    for choice in candidates:
        result=evaluate(choice)
        trials.append(dict(choice=choice,**result))
    feasible=[row for row in trials if row['feasible']]
    if not feasible:
        raise ValueError('No feasible control scenario')
    preferred=max(feasible,key=lambda row:row['objective'])
    independent=verify(preferred['choice'])
    return dict(preferred=preferred,independent=independent,trials=trials,
                status='VERIFIED_SMOKE' if independent['feasible'] else 'REJECTED_IN_VERIFICATION')
