import contextlib,hashlib,json,os,sqlite3,stat,sys,tempfile,threading,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
import install as i
from office import mcp_native

COMMIT='1'*40
class StartupCheck(unittest.TestCase):
    def test_installation_snapshot_skips_tools_but_regular_startup_polls(self):
        from office.desktop import Bridge
        from office.engine import Office
        with tempfile.TemporaryDirectory() as tmp, patch("office.desktop.connection",return_value={}) as login, patch.object(Bridge,"refresh") as refresh:
            office=Office(Path(tmp),start=False)
            try:
                check=Bridge(office,poll_accounts=False)
                self.assertIn("profiles",check.request("snapshot",{}))
                login.assert_not_called()
                refresh.assert_not_called()
                regular=Bridge(office)
                self.assertIn("profiles",regular.request("snapshot",{}))
                login.assert_called_once_with()
                refresh.assert_called_once_with()
            finally:
                office.close()


class Server:
    def __init__(self,z):
        self.z=z
        self.tag=COMMIT
        self.branch='identical'
        self.fetched=False
        self.asset=dict(name=i.archive_name(i.system()),size=z.stat().st_size,state='uploaded',id=12,digest='sha256:'+hashlib.sha256(z.read_bytes()).hexdigest())
        self.info=dict(immutable=True,published_at='today',draft=False,prerelease=False,target_commitish=COMMIT,tag_name='v2.34.0',assets=[self.asset])
    def json(self,path,work):
        if path=='releases/latest':return self.info
        if path=='commits/v2.34.0':return dict(sha=self.tag)
        if path=='compare/'+COMMIT+'...main?per_page=1':return dict(status=self.branch)
        raise AssertionError(path)
    def fetch(self,path,file,binary):
        assert binary and path=='/repos/dandanlee/BREMEN/releases/assets/12'
        self.fetched=True
        file.write_bytes(self.z.read_bytes())

class Installation(unittest.TestCase):
    def setUp(self):
        # Linux CI exercises the same disposable macOS fixture. Explicit OS
        # detection tests and both native package jobs still use real detection.
        if sys.platform.startswith('linux'):
            detect=i.system
            target=patch.object(i,'system',lambda name=None,machine=None:detect(name or 'darwin',machine or 'x86_64'))
            target.start()
            self.addCleanup(target.stop)
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.store=self.root/'office'
        self.store.mkdir()
        self.z=self.root/'release.zip'
        with zipfile.ZipFile(self.z,'w') as z:z.writestr('BREMEN/example','new')
        self.remote=Server(self.z)
        (self.root/'versions/2.33.1').mkdir(parents=True)
        i.save(self.root/'current','2.33.1\n')
        with contextlib.closing(sqlite3.connect(self.store/'office.sqlite3')) as db:
            db.execute('create table jobs(text)');db.execute("insert into jobs values ('preserve')");db.commit()
    def update(self):
        with patch.object(i,'check'),patch.object(i,'ask_update',return_value=True):return i.update(self.root,self.store,self.remote)
    def test_later_does_not_download_change_or_backup_and_can_accept_next_launch(self):
        self.remote.info['body']='## 변경\n\n새 기능'
        with patch.object(i,'check'),patch.object(i,'ask_update',side_effect=[False,True]) as ask:
            self.assertFalse(i.update(self.root,self.store,self.remote))
            ask.assert_called_once_with(self.root/'versions/2.33.1','2.33.1','2.34.0',self.remote.info['body'])
            self.assertFalse(self.remote.fetched)
            self.assertFalse((self.root/'backups').exists())
            self.assertEqual(i.read_current(self.root),'2.33.1')
            self.assertTrue(i.update(self.root,self.store,self.remote))
            self.assertFalse(i.update(self.root,self.store,self.remote))
            self.assertEqual(ask.call_count,2)
            self.assertEqual(i.read_current(self.root),'2.34.0')

    def test_only_explicit_install_accepts_and_untrusted_notes_are_plain_text(self):
        tool=i.prompt_tool(self.root)
        tool.touch()
        with patch.object(i.subprocess,'run') as run:
            for code in (0,1,-1,9,10,11):
                run.return_value.returncode=code
                self.assertEqual(i.ask_update(self.root,'2.33.1','2.34.0','## 제목\n**항목** [예시](https://example.org)\u202e\x00'),code==10)
                self.assertEqual(run.call_args.args[0],[tool,'offer','2.33.1','2.34.0','항목 예시'])
        self.assertLessEqual(len(i.notes('가'*500)),240)

    def test_mutable_missing_or_legacy_release_never_prompts_or_fetches(self):
        with patch.object(i,'ask_update') as ask:
            del self.remote.info['immutable']
            with self.assertRaises(ValueError):i.update(self.root,self.store,self.remote)
            self.remote.info['immutable']=True
            self.remote.asset['name']='BREMEN-'+i.system()+'.zip'
            with self.assertRaises(ValueError):i.update(self.root,self.store,self.remote)
            ask.assert_not_called()
            self.assertFalse(self.remote.fetched)

    def test_later_launch_and_failed_update_both_open_existing_version(self):
        folder=self.root/'versions/2.33.1'
        with patch.object(i,'home',return_value=self.root),patch.object(i,'data',return_value=self.store),patch.object(i,'GitHub',return_value=self.remote),patch.object(i,'launch') as launch,patch.object(i.subprocess,'run') as dialog,patch.object(i,'ask_update',side_effect=[False,True]),patch.object(sys,'argv',['install.py','launch']):
            old=os.umask(0o077)
            try:
                i.main()
                self.assertFalse(self.remote.fetched)
                dialog.assert_not_called()
                self.remote.asset['digest']='sha256:'+'a'*64
                i.main()
                dialog.assert_called_once_with([i.prompt_tool(folder),'failed'],cwd=folder)
                self.assertEqual(launch.call_count,2)
                self.assertEqual(i.read_current(self.root),'2.33.1')
            finally:os.umask(old)

    def test_local_archive_update_also_waits_for_consent(self):
        i.save(self.root/'distribution.json',json.dumps(dict(version='2.34.0',commit=COMMIT)))
        with patch.object(i,'HERE',self.root),patch.object(i,'home',return_value=self.root),patch.object(i,'data',return_value=self.store),patch.object(i,'launch') as launch,patch.object(i,'activate') as activate,patch.object(i,'ask_update',return_value=False),patch.object(sys,'argv',['install.py','local']):
            old=os.umask(0o077)
            try:i.main()
            finally:os.umask(old)
            activate.assert_not_called()
            launch.assert_called_once_with(self.root)
            self.assertEqual(i.read_current(self.root),'2.33.1')

    def test_os(self):
        for s,a,expected in [('darwin','arm64','macOS'),('darwin','x86_64','macOS'),('win32','AMD64','Windows'),('win32','ARM64','Windows')]:
            self.assertEqual(i.system(s,a),expected)
        with self.assertRaises(ValueError):i.system('linux','x86_64')
    def test_install_preserves_data_and_no_repeat(self):
        self.assertTrue(self.update())
        self.assertEqual(i.read_current(self.root),'2.34.0')
        self.assertEqual((self.root/'previous').read_text().strip(),'2.33.1')
        self.assertTrue((self.root/'versions/2.33.1').is_dir())
        saved,=(self.root/'backups').glob('*.sqlite3')
        for file in [saved,self.store/'office.sqlite3']:
            with contextlib.closing(sqlite3.connect(file)) as db:self.assertEqual(db.execute('select text from jobs').fetchone(),('preserve',))
        self.remote.fetched=False
        self.assertFalse(self.update())
        self.remote.info['tag_name']='v2.1.9'
        self.assertFalse(self.update())
        self.assertFalse(self.remote.fetched)
    def test_release_guards(self):
        for key,val in [('immutable',False),('draft',True),('prerelease',True),('published_at',None),('tag_name','v2.35.0-beta'),('target_commitish','dev'),('assets',[])]:
            with patch.dict(self.remote.info,{key:val}),self.assertRaises(ValueError):self.update()
        self.remote.branch='diverged'
        with self.assertRaises(ValueError):self.update()
        self.remote.branch='ahead';self.remote.tag='2'*40
        with self.assertRaises(ValueError):self.update()
        self.assertFalse(self.remote.fetched)
        self.assertEqual(i.read_current(self.root),'2.33.1')
    def test_tampering_busy_and_failed_probe_keep_current(self):
        with patch.dict(self.remote.asset,digest='sha256:'+'a'*64),self.assertRaises(i.AcceptedUpdateError):self.update()
        with i.lock(self.store/'office.lock'),self.assertRaises(OSError):self.update()
        with patch.object(i,'check',side_effect=RuntimeError('bad')),patch.object(i,'ask_update',return_value=True),self.assertRaises(i.AcceptedUpdateError):
            i.update(self.root,self.store,self.remote)
        self.assertEqual(i.read_current(self.root),'2.33.1')
    def test_unsafe_zip(self):
        for name in ['../bad','BREMEN/../bad','BREMEN/C:/bad','BREMEN/dir\\bad','BREMEN/CON.txt','BREMEN/link']:
            with zipfile.ZipFile(self.z,'w') as z:
                entry=zipfile.ZipInfo(name)
                # Windows normalizes backslashes on construction. Write the actual adversarial bytes.
                entry.filename=name
                if name.endswith('/link'):entry.external_attr=(stat.S_IFLNK|0o777)<<16
                z.writestr(entry,'bad')
            with self.assertRaises(ValueError):i.unpack(self.z,self.root/'stage')
    def test_offline_still_starts_and_rollback_pauses(self):
        self.update()
        with patch.object(i,'home',return_value=self.root),patch.object(i,'data',return_value=self.store),patch.object(i,'launch') as launch,patch.object(i,'check'),patch.object(i,'update',side_effect=OSError('offline')) as fetch,patch.object(sys,'argv',['install.py','launch']):
            old=os.umask(0o077)
            try:
                i.main();launch.assert_called_once()
                sys.argv[-1]='previous';i.main()
                self.assertEqual(i.read_current(self.root),'2.33.1')
                sys.argv[-1]='launch';i.main();self.assertEqual(fetch.call_count,1)
            finally:os.umask(old)
    def test_private_tool_roundtrip(self):
        class Tools:
            specs=[];entries={}
            def fork(self,stop):return self
            def call(self,name,args):return {'text':args['word']}
            def close(self):pass
        session=mcp_native.NativeSession(Tools())
        try:self.assertEqual(mcp_native.invoke(session.root,'example',dict(word='서울'))['text'],'서울')
        finally:session.close()
