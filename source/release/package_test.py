"""Use the actual generated archive with a local release response and a disposable existing database."""
from pathlib import Path
import contextlib,hashlib,json,os,sqlite3,sys,tempfile,zipfile,shutil,subprocess
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from unittest.mock import patch
import install
from office import mcp_native
archive=Path(sys.argv[1]) if len(sys.argv)>1 else root/'dist'/install.archive_name(install.system())
with zipfile.ZipFile(archive) as z:meta=json.loads(z.read('BREMEN/distribution.json'))
v=meta['version'];commit=meta['commit']
with archive.open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
class Client:
    def json(self,path,work):
        if path=='commits/v'+v:return dict(sha=commit)
        if path=='compare/'+commit+'...main?per_page=1':return dict(status='identical')
        assert path=='releases/latest'
        return dict(immutable=True,tag_name='v'+v,draft=False,prerelease=False,published_at='test',target_commitish=commit,
            assets=[dict(name=archive.name,id=44,state='uploaded',size=archive.stat().st_size,digest='sha256:'+digest)])
    def fetch(self,path,file,binary):
        assert path=='/repos/dandanlee/BREMEN/releases/assets/44' and binary
        shutil.copyfile(archive,file)
with tempfile.TemporaryDirectory(prefix='br-install-') as t:
    path=Path(t);store=path/'user';store.mkdir()
    old=path/'versions/2.33.1';old.mkdir(parents=True)
    install.save(path/'current','2.33.1\n')
    with contextlib.closing(sqlite3.connect(store/'office.sqlite3')) as db:
        db.execute('create table sample(value)');db.execute("insert into sample values ('keep')");db.commit()
    with patch.object(install,'ask_update',return_value=False) as prompt:
        assert not install.update(path,store,Client()) and install.read_current(path)=='2.33.1'
        prompt.assert_called_once()
        assert not (path/'backups').exists()
    with patch.object(install,'ask_update',return_value=True):
        assert install.update(path,store,Client()) and install.read_current(path)==v
    assert old.exists() and not install.update(path,store,Client())
    backup,=(path/'backups').glob('*.sqlite3')
    for f in (backup,store/'office.sqlite3'):
        with contextlib.closing(sqlite3.connect(f)) as db:
            assert db.execute('select value from sample').fetchone()==('keep',)
    folder=path/'versions'/v
    install.check(folder,v,commit)
    assert install.prompt_tool(folder).is_file()
    if install.system()=='macOS':
        import plistlib
        app=folder/'BREMEN.app'
        info=plistlib.loads((app/'Contents/Info.plist').read_bytes())
        assert not any(key.startswith('NSCalendars') for key in info)
        rights=subprocess.check_output(['codesign','-d','--entitlements','-','--xml',app])
        assert 'com.apple.security.personal-information.calendars' not in (plistlib.loads(rights) if rights else {})
        assert not (app/'Contents/Resources/ui/calendar.js').exists()
        print('PASS packaged app has no built-in calendar UI, permission prompts or entitlement')
    print('PASS real archive upgrade, repeat check, launch probe, old version, user data and backup',v,digest)

# Package from the installed resources, with no developer tools on the export path.
with tempfile.TemporaryDirectory(prefix='br-delivery-') as t:
    stage=Path(t)/'stage';stage.mkdir()
    install.unpack(archive,stage)
    code="""import sys,zipfile,subprocess,os
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from office import desktop_package as dp
items={dp.MANIFEST:'{"name":"Example","id":"test-app"}','desktop/index.html':'<button>Test</button>',
       'desktop/backend.py':'def handle(request):return request','notes.txt':'private'}
out=Path('test.zip')
dp.archive(out,items)
with zipfile.ZipFile(out) as z:
    assert not any(n.endswith('/notes.txt') for n in z.namelist())
    assert ('Example.app/Contents/MacOS/Application' if sys.platform=='darwin' else 'Example/Example.exe') in z.namelist()
app=dp.assemble(Path('.'),items)
r=(app/'Contents/Resources' if sys.platform=='darwin' else app).resolve()
python=r/('runtime/bin/python3.13' if sys.platform=='darwin' else 'runtime/python.exe')
assert b'OK' in subprocess.check_output([python,'-I','-B',r/'worker.py'],input=b'{"test":"OK"}',timeout=30)
"""
    subprocess.run([install.python(stage),'-I','-B','-c',code,install.resources(stage)],cwd=t,check=True,timeout=240)
    print('PASS generated application ZIP, native executable, private file exclusion and isolated Python callback')
