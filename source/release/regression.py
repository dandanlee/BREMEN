"""Run the shared test suites with a fresh, isolated office and the preserved model fixture."""
import os,sys,subprocess,tempfile,shutil
from pathlib import Path
root=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix='br20-assist-check-') as tmp:
    home=Path(tmp)
    # Test against the exact packaged PDF helpers, never an unrelated installed app.
    src=root
    sys.path.insert(0,str(src))
    import install
    package=home/'package';package.mkdir()
    install.unpack(src/'dist/BREMEN-macOS-Setup.zip',package)
    root=home/'source';root.mkdir()
    for d in ('office','ui','mac','tests','release'):
        shutil.copytree(src/d,root/d,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    for f in ('install.py','orchestrator','README.md'):shutil.copy2(src/f,root/f)
    (package/'BREMEN.app').rename(root/'BREMEN.app')
    codex=home/'.codex'
    codex.mkdir(mode=0o700)
    shutil.copy2(root/'tests/fixtures/models.json',codex/'models_cache.json')
    env=dict(os.environ,HOME=str(home),CODEX_HOME=str(codex),ORCHESTRATOR_DATA_DIR=str(home/'test'),PYTHONDONTWRITEBYTECODE='1')
    for k in ('PYTHONPATH','PYTHONOPTIMIZE'):env.pop(k,None)
    count=0
    for script in sorted((root/'tests').glob('*.js')):
        if script.name=='ui_dom.js':continue
        subprocess.run(['node',script],cwd=root,env=env,check=True)
        count+=1
        print(script.name,'PASS',flush=True)
    print(count,'JavaScript suites passed',flush=True)
    subprocess.run([sys.executable,'-B','-m','unittest','discover','-s','tests','-v'],cwd=root,env=env,check=True)
