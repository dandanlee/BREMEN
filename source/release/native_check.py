"""Real first installation in a disposable GitHub-hosted desktop. Never run against a user's store."""
import os,sys,tempfile,time,subprocess,sqlite3,contextlib,shutil
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
import install as i
if os.environ.get('GITHUB_ACTIONS')!='true' or os.environ.get('RUNNER_ENVIRONMENT')!='github-hosted':
    raise SystemExit('Hosted runner required')
store=i.data()
assert not store.exists() and not i.home().exists()
def wait_store():
    for _ in range(45):
        if (store/'office.sqlite3').exists():
            try:
                with i.lock(store/'office.lock'):pass
            except OSError:
                with contextlib.closing(sqlite3.connect(store/'office.sqlite3')) as db:
                    if db.execute("select count(*) from sqlite_master where name='jobs'").fetchone()[0]:return
        time.sleep(1)
    raise AssertionError('installed desktop did not open workspace')
def stop():
    if os.name=='nt':
        subprocess.run(['powershell','-NoProfile','-Command',
            "$p=Get-Process -Name BREMEN -ErrorAction Stop; if (!$p.MainWindowHandle -or !$p.CloseMainWindow()) {exit 1}; $p.WaitForExit(15000)"],check=True,timeout=30)
    else:
        # Ask only this CI copy to close. No Apple Events automation consent needed.
        subprocess.run(['xcrun','swift','-e','import AppKit; for app in NSRunningApplication.runningApplications(withBundleIdentifier:"local.orchestrator.office"){ app.terminate() }'],check=True)
    for _ in range(30):
        try:
            with i.lock(store/'office.lock'):return
        except OSError:time.sleep(.5)
    raise RuntimeError('app is still using the test store')
with tempfile.TemporaryDirectory() as t:
    stage=Path(t)/'BREMEN';stage.mkdir()
    i.unpack(root/'dist'/i.archive_name(i.system()),stage)
    subprocess.run([i.prompt_tool(stage),'--self-test'],cwd=stage,check=True,timeout=45)
    print('PASS native update prompt, defer and accept buttons')
    entry=['cmd','/d','/c','Install.cmd'] if os.name=='nt' else [stage/'Install.command']
    subprocess.run(entry,cwd=stage,check=True,timeout=150,stdin=subprocess.DEVNULL)
    wait_store();time.sleep(2);stop()
    i.save(i.home()/'pause-updates','CI offline restart\n')
    if os.name=='nt':
        launcher=Path(os.environ['APPDATA'])/'Microsoft/Windows/Start Menu/Programs/BREMEN.exe'
        subprocess.run([launcher],check=True,timeout=20)
    else:
        subprocess.run(['open',Path.home()/'Applications/BREMEN.app'],check=True)
    wait_store();time.sleep(2);stop()
    print('PASS native installation and restart via the installed launcher',i.system())
