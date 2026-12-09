"""Exercise the packaged worker in a fresh store. Never open an existing account or ask a model."""
import json,os,subprocess,sys,tempfile
from pathlib import Path
root=Path(sys.argv[1]).resolve()
sys.path.insert(0,str(root))
from office import brand
if brand.VERSION!=sys.argv[2]:raise ValueError("version mismatch")
with tempfile.TemporaryDirectory(prefix="bremen-probe-") as tmp:
    env=dict(os.environ,HOME=tmp,USERPROFILE=tmp,CODEX_HOME=tmp,CLAUDE_CONFIG_DIR=tmp,
             APPDATA=tmp,LOCALAPPDATA=tmp,PYTHONUTF8='1',PYTHONNOUSERSITE='1',PATH=str(Path(tmp)/'empty'))
    for k in ('PYTHONHOME','PYTHONPATH','ORCHESTRATOR_DATA_DIR'):env.pop(k,None)
    py=Path(sys.executable)
    if py.name.lower()=='pythonw.exe':py=py.with_name('python.exe')
    messages=[dict(id='one',method='snapshot',params={}),dict(method='close')]
    # Account tools can outlive the worker and write into its temporary home
    # during cleanup. Verify startup without launching those background checks.
    out=subprocess.run([py,'-B','-u','-m','office.desktop','--no-account-poll','--data',str(Path(tmp)/'data')],cwd=root,env=env,
        input=''.join(json.dumps(m)+'\n' for m in messages),encoding='utf8',capture_output=True,timeout=35)
    if out.returncode:raise RuntimeError(out.stderr[-1500:])
    messages=[json.loads(line) for line in out.stdout.splitlines()]
    if not any(x.get('id')=='one' and 'profiles' in x.get('value',{}) for x in messages):
        raise RuntimeError('No initial workspace snapshot: '+out.stderr[-500:]+str([x.get('error') for x in messages])[:350])
print('PASS packaged worker, empty local workspace, no model calls')
