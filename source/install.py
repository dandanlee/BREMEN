"""BREMEN per-user installer and launch-time updater. Python 3.11+, standard library."""
from __future__ import annotations
import unicodedata
import argparse, contextlib, hashlib, json, os, platform, re, shutil, sqlite3, stat, subprocess, sys, tempfile, time, zipfile
from pathlib import Path

REPO="dandanlee/BREMEN"
API="https://api.github.com"
MAX=420*1024**2
HERE=Path(__file__).resolve().parent

def need(condition,message):
    if not condition:raise ValueError(message)

def version(s):
    need(isinstance(s,str) and re.fullmatch(r'(?:0|[1-9]\d{0,5})(?:\.(?:0|[1-9]\d{0,5})){2}',s),'버전 형식 오류')
    return tuple(map(int,s.split('.')))

def system(name=None,machine=None):
    name=name or sys.platform
    arch=(machine or platform.machine()).lower()
    if name=='darwin' and arch in ('arm64','x86_64'):return 'macOS'
    if name=='win32' and arch in ('amd64','x86_64','arm64','aarch64'):return 'Windows'
    raise ValueError('Mac 또는 64비트 Windows가 필요합니다.')

def home():
    if system()=='macOS':return Path.home()/'Library/Application Support/BREMEN Distribution'
    return Path(os.environ['LOCALAPPDATA'])/'BREMEN Distribution'

def data():
    if system()=='macOS':return Path.home()/'Library/Application Support/OrchestratorOffice'
    return Path(os.environ['LOCALAPPDATA'])/'BREMEN/Office'

def python(folder):
    if system()=='Windows':return folder/'runtime/python.exe'
    return folder/'runtime'/platform.machine()/'bin/python3.13'

def app(folder):
    return folder/('BREMEN.app' if system()=='macOS' else 'BREMEN.exe')

def resources(folder):
    return app(folder)/'Contents/Resources' if system()=='macOS' else folder

def load(f):return json.loads(f.read_text(encoding='utf8'))
def read_current(root):
    f=root/'current'
    if not f.exists():return None
    v=f.read_text(encoding='ascii').strip()
    version(v)
    return v

def save(f,text):
    with tempfile.NamedTemporaryFile(dir=f.parent,delete=False) as tmp:
        tmp.write(text.encode());tmp.flush();os.fsync(tmp.fileno())
    os.replace(tmp.name,f)

def log(root,text):
    with (root/'updates.log').open('a',encoding='utf8') as out:
        print(time.strftime('%Y-%m-%d %H:%M:%S'),text,file=out)

@contextlib.contextmanager
def lock(path):
    with path.open('a+b') as f:
        if os.name=='nt':
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield

def tool(name):
    if sys.platform=='darwin':
        for base in ('/opt/homebrew/bin','/usr/local/bin','/usr/bin'):
            f=Path(base)/name
            if f.is_file():return str(f)
    return shutil.which(name)

class GitHub:
    """Use anonymous HTTPS first. Private releases use the user's existing GitHub CLI login."""
    def __init__(self):self.private=False
    def fetch(self,path,out,binary=False):
        need(path.startswith('/repos/'+REPO+'/'),'저장소 주소 오류')
        accept='application/octet-stream' if binary else 'application/vnd.github+json'
        limit=MAX if binary else 5*1024**2
        timeout=240 if binary else 12
        if not self.private:
            curl='/usr/bin/curl' if sys.platform=='darwin' else str(Path(os.environ['SystemRoot'])/'System32/curl.exe')
            result=subprocess.run([curl,'-q','-sS','--proto','=https','--proto-redir','=https','--max-redirs','5',
                '--max-filesize',str(limit),'-L','--max-time',str(timeout),'-H','Accept: '+accept,
                '-o',str(out),'-w','%{http_code}',API+path],capture_output=True,timeout=timeout+2)
            if result.returncode==0 and result.stdout==b'200':return
            need(result.stdout in (b'401',b'403',b'404'),'GitHub 연결 실패. 설치된 버전을 유지합니다.')
            self.private=True
        gh=tool('gh')
        need(gh,'비공개 버전은 GitHub CLI에서 gh auth login을 먼저 실행하세요. 또는 Releases의 설치 파일을 사용하세요.')
        env={**os.environ,'GH_PROMPT_DISABLED':'1','GH_NO_UPDATE_NOTIFIER':'1','GH_PAGER':'cat'}
        with out.open('wb') as stream:
            result=subprocess.run([gh,'api','--hostname','github.com','-H','Accept: '+accept,path],
                stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.DEVNULL,env=env,timeout=timeout)
        need(result.returncode==0 and out.stat().st_size<=limit,'GitHub 접근 권한 또는 정식 버전을 확인해 주세요.')
    def json(self,path,work):
        f=work/'metadata'
        self.fetch('/repos/'+REPO+'/'+path,f)
        return load(f)

def archive_name(osname):
    # Older launchers auto-install the old filename. They must never find an
    # unattended update when looking up a release from the consent-based line.
    return 'BREMEN-'+osname+'-Setup.zip'

def release(info,osname):
    tag=info.get('tag_name','')
    need(not info.get('draft',True) and not info.get('prerelease',True) and info.get('published_at') and tag.startswith('v'),'정식 버전만 설치할 수 있습니다.')
    need(info.get('immutable') is True,'변경 방지가 확인된 정식 버전만 설치할 수 있습니다.')
    v=tag[1:];version(v)
    commit=info.get('target_commitish','')
    need(re.fullmatch('[0-9a-f]{40}',commit),'배포 원본 커밋을 확인할 수 없습니다.')
    matches=[a for a in info['assets'] if a['name']==archive_name(osname)]
    need(len(matches)==1,'운영체제에 맞는 배포 파일을 확인하지 못했습니다.')
    a=matches[0]
    need(a.get('state')=='uploaded' and type(a.get('id')) is int and 0<a['size']<=MAX and
         re.fullmatch('sha256:[0-9a-f]{64}',a.get('digest') or ''),'배포 파일 검증 정보가 없습니다.')
    return v,commit,a

def verify(file,asset):
    need(file.stat().st_size==asset['size'],'다운로드 크기가 다릅니다.')
    with file.open('rb') as f:actual=hashlib.file_digest(f,'sha256').hexdigest()
    need('sha256:'+actual==asset['digest'],'배포 파일 지문이 다릅니다.')

def unpack(file,dest):
    seen=set()
    with zipfile.ZipFile(file) as z:
        members=z.infolist()
        need(len(members)<=35000 and sum(m.file_size for m in members)<=1300*1024**2,'압축 크기 제한 초과')
        for m in members:
            need(m.orig_filename==m.filename,'변형된 압축 경로')
            parts=m.filename.rstrip('/').split('/')
            need(parts[0]=='BREMEN' and all(k and k not in ('.','..') and not re.search(r'[\\:\x00-\x1f]|[. ]$',k)
                and k.split('.')[0].upper() not in {'CON','PRN','AUX','NUL',*('COM'+str(i) for i in range(10)),*('LPT'+str(i) for i in range(10))} for k in parts),'안전하지 않은 압축 경로')
            key=m.filename.casefold()
            mode=m.external_attr>>16
            need(key not in seen and stat.S_IFMT(mode) in (0,stat.S_IFREG,stat.S_IFDIR),'중복 파일 또는 링크')
            seen.add(key)
            if m.is_dir():continue
            destfile=dest.joinpath(*parts[1:])
            destfile.parent.mkdir(parents=True,exist_ok=True)
            with z.open(m) as src,destfile.open('xb') as out:shutil.copyfileobj(src,out)
            if os.name!='nt':destfile.chmod(0o755 if mode&0o111 else 0o644)

def check(folder,v,commit=None):
    info=load(folder/'distribution.json')
    need(info['version']==v and info['platform']==system() and info['repository']==REPO and
         (not commit or info['commit']==commit),'설치 파일과 버전 정보가 일치하지 않습니다.')
    need(python(folder).is_file() and app(folder).exists() and (folder/'install.py').is_file(),'설치 파일 누락')
    has_dialog=version(v)>=(2,41,0)
    if has_dialog:need(prompt_tool(folder).is_file(),'업데이트 알림 프로그램 누락')
    if system()=='macOS':
        if has_dialog:
            subprocess.run(['/usr/bin/codesign','--verify','--strict',prompt_tool(folder)],check=True,timeout=30)
        subprocess.run(['/usr/bin/codesign','--verify','--deep','--strict',app(folder)],check=True,timeout=30)
    env={**os.environ,'PYTHONUTF8':'1','PYTHONNOUSERSITE':'1'}
    env.pop('PYTHONPATH',None);env.pop('PYTHONHOME',None)
    subprocess.run([python(folder),'-I','-B',folder/'probe.py',resources(folder),v],env=env,
                   stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,check=True,timeout=45)

def backup(root,store):
    dbfile=store/'office.sqlite3'
    if not dbfile.exists():return
    dest=root/'backups';dest.mkdir(exist_ok=True)
    with contextlib.closing(sqlite3.connect(dbfile.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)) as db, \
         contextlib.closing(sqlite3.connect(dest/(str(time.time_ns())+'.sqlite3'))) as copy:
        db.backup(copy)
        need(copy.execute('pragma quick_check').fetchone()==('ok',),'기존 기록 백업 검사 실패')

def activate(root,src,v,commit,store):
    version(v)
    old=read_current(root)
    if old and version(v)<=version(old):return False
    check(src,v,commit)
    store.mkdir(mode=0o700,parents=True,exist_ok=True)
    with lock(store/'office.lock'):
        backup(root,store)
        target=root/'versions'/v
        target.parent.mkdir(exist_ok=True)
        if target.exists():check(target,v,commit)
        else:src.rename(target)
        if old:save(root/'previous',old+'\n')
        save(root/'current',v+'\n')
        log(root,'installed '+v)
    return True

def notes(body):
    """Show plain release notes as data. Limit text and discard control and direction overrides."""
    if not isinstance(body,str):return ''
    body=re.sub(r'\[([^\]\n]+)\]\([^\n)]*\)',r'\1',body)
    lines=[]
    for raw in body[:4096].splitlines():
        line=' '.join(''.join(c for c in raw if unicodedata.category(c)[0]!='C').split())
        if not line or line.startswith('#'):continue
        lines.append(line.replace('**','').replace('`',''))
        if len(lines)==4:break
    text='\n'.join(lines)
    return text if len(text)<=240 else text[:239].rstrip()+'…'

def prompt_tool(folder):
    return folder/('BremenUpdate.exe' if system()=='Windows' else 'BremenUpdate')

def ask_update(folder,current,new,body):
    version(current);version(new)
    summary=notes(body)
    tool=prompt_tool(folder)
    if tool.is_file():
        # Only the dedicated Install button returns 10. Closing, errors, Escape
        # and the default button must always leave the current version intact.
        return subprocess.run([tool,'offer',current,new,summary],cwd=folder,
                              stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL).returncode==10
    # A standalone install.py can be used from a terminal on a pre-dialog version.
    if sys.stdin and sys.stdin.isatty():
        print('BREMEN',current,'→',new,summary,sep='\n')
        return input('업데이트를 설치하려면 y를 입력하세요. [y/N] ').strip().lower()=='y'
    return False

class AcceptedUpdateError(RuntimeError):
    """The user chose to install but the update could not be applied."""

def update(root,store,client=None):
    current=read_current(root)
    client=client or GitHub()
    with tempfile.TemporaryDirectory(prefix='update-',dir=root) as tmp:
        work=Path(tmp)
        info=client.json('releases/latest',work)
        v,commit,asset=release(info,system())
        if current and version(v)<=version(current):return False
        tag=client.json('commits/v'+v,work)
        need(tag.get('sha')==commit,'버전 태그가 배포 원본과 다릅니다.')
        state=client.json('compare/'+commit+'...main?per_page=1',work)
        need(state.get('status') in ('ahead','identical'),'운영 브랜치에서 확인되지 않는 버전입니다.')
        if (store/'office.lock').exists():
            with lock(store/'office.lock'):pass
        if current and not ask_update(root/'versions'/current,current,v,info.get('body','')):
            return False
        try:
            need(read_current(root)==current,'설치 버전이 변경되었습니다.')
            file=work/'download.zip'
            client.fetch('/repos/'+REPO+'/releases/assets/'+str(asset['id']),file,True)
            verify(file,asset)
            stage=work/'stage';stage.mkdir()
            unpack(file,stage)
            return activate(root,stage,v,commit,store)
        except Exception as exc:
            if current:raise AcceptedUpdateError(str(exc)) from exc
            raise

def shortcut(root):
    folder=root/'versions'/read_current(root)
    if system()=='macOS':
        target=Path.home()/'Applications/BREMEN.app'
        if target.exists():
            need((target/'Contents/Resources/bremen-launcher').is_file(),'같은 이름의 앱이 있습니다. 기존 앱은 보존했습니다.')
            return
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copytree(folder/'Launcher.app',target)
        subprocess.run(['/usr/bin/open','-R',target],check=True)
    else:
        # A dedicated, signed-in user's Start menu entry. No registry or administrator changes.
        menu=Path(os.environ['APPDATA'])/'Microsoft/Windows/Start Menu/Programs'
        menu.mkdir(parents=True,exist_ok=True)
        target=menu/'BREMEN.exe'
        if target.exists():
            need(target.read_bytes()==(root/'launcher-original.exe').read_bytes(),'동일한 시작 메뉴 파일을 보존했습니다.')
            return
        shutil.copy2(folder/'Launcher.exe',root/'launcher-original.exe')
        shutil.copy2(folder/'Launcher.exe',target)

def launch(root):
    folder=root/'versions'/read_current(root)
    need(app(folder).exists(),'설치된 버전을 찾을 수 없습니다.')
    if system()=='macOS':subprocess.run(['/usr/bin/open',app(folder)],check=True)
    else:subprocess.Popen([app(folder)],cwd=folder)

def main():
    parser=argparse.ArgumentParser(description='BREMEN 설치 및 실행')
    parser.add_argument('action',nargs='?',choices=['install','local','launch','offline','previous','status'],default='install')
    args=parser.parse_args()
    os.umask(0o077)
    root=home();root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if args.action=='status':
        print(read_current(root),root);return
    with lock(root/'install.lock'):
        if args.action=='local':
            info=load(HERE/'distribution.json')
            current=read_current(root)
            if current and version(info['version'])>version(current):
                note=HERE/'RELEASE.md'
                if not ask_update(HERE,current,info['version'],note.read_text(encoding='utf8') if note.exists() else ''):
                    launch(root)
                    return
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                stage=Path(tmp)/'stage'
                shutil.copytree(HERE,stage,ignore=shutil.ignore_patterns('.DS_Store','__MACOSX','._*'))
                if activate(root,stage,info['version'],info['commit'],data()):
                    (root/'pause-updates').unlink(missing_ok=True)
        elif args.action=='previous':
            previous=(root/'previous').read_text().strip();version(previous)
            check(root/'versions'/previous,previous)
            with lock(data()/'office.lock'):
                backup(root,data())
                current=read_current(root)
                save(root/'current',previous+'\n');save(root/'previous',current+'\n')
                save(root/'pause-updates','rollback\n')
        elif args.action!='offline' and (args.action=='install' or not (root/'pause-updates').exists()):
            try:
                # Do not delay or replace an active office. Recheck the lock again at activation.
                if (data()/'office.lock').exists():
                    with lock(data()/'office.lock'):pass
                installed=update(root,data())
                if installed and args.action=='install':(root/'pause-updates').unlink(missing_ok=True)
            except Exception as exc:
                log(root,'update deferred '+type(exc).__name__+' '+str(exc)[:240])
                if args.action!='launch' or not read_current(root):raise
                if isinstance(exc,AcceptedUpdateError):
                    tool=prompt_tool(root/'versions'/read_current(root))
                    with contextlib.suppress(OSError):
                        subprocess.run([tool,'failed'],cwd=tool.parent)
        if args.action in ('install','local'):
            shortcut(root)
            if sys.stdout:print("BREMEN",read_current(root),"(현재 버전)")
        launch(root)

if __name__=='__main__':
    try:main()
    except Exception as exc:
        if sys.platform=='win32' and not sys.stderr:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,str(exc),'BREMEN',16)
        elif sys.stderr:
            sys.stderr.reconfigure(errors='backslashreplace')
            print('BREMEN:',exc,file=sys.stderr)
        raise SystemExit(1)
