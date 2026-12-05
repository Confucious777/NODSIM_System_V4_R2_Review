"""Rerun the transfer acceptance cases from an installed, extracted package."""
from hashlib import sha256
from pathlib import Path
import json,os,subprocess,sys
import numpy as np

root=Path.cwd()
outputs=root/'test_run'
outputs.mkdir(exist_ok=False)

def launch(name,*args):
    env={k:v for k,v in os.environ.items() if k.upper()!='PYTHONPATH'}
    env['PYTHONIOENCODING']='utf-8'
    with (outputs/(name+'.log')).open('wb') as log:
        subprocess.run([sys.executable,*args],cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
    if name!='unit':
        assert load(outputs/name/'status.json')['status']=='success'
    print(name,'passed',flush=True)

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'))

for manifest_line in (root/'MANIFEST.sha256').read_text('utf8').splitlines():
    digest,file=manifest_line.split('  ',1)
    assert sha256((root/file).read_bytes()).hexdigest()==digest,file
launch('unit','-m','unittest','discover','-s','tests','-v')
launch('small','-m','nodsim_handover','run','configs/small.json','--output',str(outputs/'small'))
launch('static','-m','nodsim_handover','run','configs/static.json','--output',str(outputs/'static'))
assert (outputs/'static/builder/B_fracture_carrier/network.json').read_bytes()==(root/'examples/yingmai/network/network.json').read_bytes()
launch('blackoil60','-m','nodsim_handover','run','configs/blackoil60.json','--output',str(outputs/'blackoil60'))
with np.load(outputs/'blackoil60/baseline_forward.npz') as run,np.load(root/'reference_results/blackoil60/raw.npz') as reference:
    for key in ('pressure','saturation','well_rate','completion_rate'):
        np.testing.assert_array_equal(run[key],reference[key])
launch('history96','-m','nodsim_handover','run','configs/history96.json','--output',str(outputs/'history96'))
for key in ('history','prediction'):
    a=load(outputs/'history96/forecast_summary.json')[key]['posterior']['mean_model_nrmse']
    b=load(root/'reference_results/history96/forecast_summary.json')[key]['posterior']['mean_model_nrmse']
    np.testing.assert_allclose(a,b,rtol=0.,atol=1e-10)
assert len(list((outputs/'history96/figures').glob('*.png')))==13
launch('predict','-m','nodsim_handover','run','configs/predict.json','--output',str(outputs/'predict'))
with np.load(outputs/'predict/baseline_forward.npz') as run,np.load(root/'reference_results/history96/posterior_point.npz') as reference:
    for key in ('pressure','saturation','well_rate','completion_rate'):
        np.testing.assert_array_equal(run[key],reference[key])
print('Archive reproduction: installed package, tests, static digest, 60-day results, 96-day fit and forecast passed.',flush=True)
