"""Build a standalone desktop ZIP without executing any generated project code."""
import ast
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

from .files import check_tree, safe_path

MANIFEST = "desktop/app.json"
RULE = """사용자가 직접 쓸 데스크톱 프로그램을 만들 때는 더블클릭으로 여는 창과 실제 조작 기능을 제공한다. 명령 입력, 터미널, 별도 서버 시작을 사용자에게 요구하지 않는다.
실행 앱 저장에 필요한 desktop/app.json에 {"name":"앱 이름","id":"고유한-영문-식별자"}를 작성한다. id는 영문 소문자로 시작하는 소문자·숫자·하이픈 3~48자다. desktop/index.html과 필요한 로컬 CSS·JS·자료만 desktop 아래에 둔다. 다른 파일과 테스트는 그 밖에 둔다. 외부 CDN이나 설치 단계 없이 동작해야 한다.
필요하면 desktop/backend.py에 handle(request)를 구현한다. 화면에서 await window.bremenCall(JSON객체)을 부르면 호출마다 새 Python 3.13 프로세스에서 실행해 JSON 결과를 받는다. 표준 라이브러리와 동봉 모듈만 쓰고 stdout에는 출력하지 않는다. 현재 작업 폴더는 앱 전용 영구 데이터 위치이고 동봉 파일은 __file__ 기준으로 읽는다. 사용자가 폴더를 고를 때는 await window.bremenFolder()로 경로 또는 빈 문자열을 받는다. 예외를 화면에 표시한다.
브레멘이 현재 운영체제에 맞게 앱 ZIP을 만든다. 사용자는 실행 앱 저장 후 압축을 풀어 앱을 연다. 실제 실행과 패키지 생성 여부를 구분해 보고한다. 사용자가 명시한 다른 플랫폼·웹·라이브러리·코드만 요청은 그 형식을 우선한다."""
PRODUCT = re.compile(r'프로그램|데스크톱\s*앱|애플리케이션|어플리케이션|실행\s*파일|(?<!웹)앱(?:을|으로|처럼|\s|$)|desktop app|standalone app',re.I)
CREATE = re.compile(r'만들|만드|만들어|제작|구현|개발해|패키징|빌드해|build|create|package',re.I)
OTHER = re.compile(r'웹\s*(?:앱|사이트|서비스)|모바일|안드로이드|아이폰|iOS\b|브라우저용|명령행|커맨드라인|CLI(?:만|용|로|\b)|(?:코드|소스|설계|기획|설명|스크립트)만|라이브러리로|만들지\s*마|구현하지\s*마',re.I)

def requested(job):
    command=job.get('command','')
    if re.search(r'(?:기존|현재|이미 만든)\s*[^.?!\n]{0,35}(?:앱|프로그램)(?:에|의|에서)|(?:아이디어|개발 방법|만드는 법|기획안|설계안)(?:을|를|만)?\s*(?:알려|제안|만들|정리|설명)',command) and not re.search('패키징|실행 파일|실행파일',command):
        return False
    return bool(job.get('editCode') is not False and not OTHER.search(command) and
                PRODUCT.search(command) and CREATE.search(command))

def manifest(files):
    try:
        meta=json.loads(files[MANIFEST])
        name,ident=meta['name'],meta['id']
        if not isinstance(name,str) or not re.fullmatch(r'[\w가-힣][\w가-힣 -]{0,47}',name) or name!=name.strip():
            raise ValueError
        if not isinstance(ident,str) or not re.fullmatch('[a-z][a-z0-9-]{2,47}',ident):
            raise ValueError
        if name.upper() in {'CON','PRN','AUX','NUL',*[f'{s}{n}' for s in ('COM','LPT') for n in range(10)]}:
            raise ValueError
        if not files['desktop/index.html'].strip():
            raise ValueError
    except (KeyError,TypeError,ValueError) as exc:
        raise ValueError('실행 앱에 desktop/app.json의 name과 id, desktop/index.html 화면이 필요합니다.') from exc
    return name,ident

def payload(files):
    name,ident=manifest(files)
    data={k[8:]:v for k,v in files.items() if k.startswith('desktop/')}
    check_tree(data)
    import unicodedata
    seen=set()
    for path,body in data.items():
        key=unicodedata.normalize('NFC',safe_path(path)).casefold()
        if key in seen or any(part.endswith((' ','.')) for part in path.split('/')):
            raise ValueError('앱 안에서 모호한 파일 이름입니다. '+path)
        seen.add(key)
        if key.endswith('.py'):ast.parse(body,filename=path)
    return name,ident,data

def runtime_root():
    if sys.platform=='win32':
        return Path(__file__).resolve().parents[1]/'runtime'
    if sys.platform!='darwin':raise ValueError('실행 앱 저장은 Mac과 Windows에서 지원합니다.')
    base=Path(sys.base_prefix).resolve()
    if base.parent.name=='runtime' and base.name in ('arm64','x86_64'):
        return base
    # A development bundle can use the already installed, self-contained runtime.
    root=Path.home()/'Library/Application Support/BREMEN Distribution'
    v=(root/'current').read_text().strip()
    if not re.fullmatch(r'\d+\.\d+\.\d+',v):raise ValueError('설치 버전을 확인할 수 없습니다.')
    return root/'versions'/v/'runtime'/platform.machine()

def assemble(folder,files,*,host=None,runtime=None,icon=None):
    name,ident,data=payload(files)
    root=Path(__file__).resolve().parents[1]
    mac=sys.platform=='darwin'
    if not mac and sys.platform!='win32':raise ValueError('Mac 또는 Windows에서 저장해 주세요.')
    app=folder/(name+'.app' if mac else name)
    resources=app/'Contents/Resources' if mac else app
    project=resources/'project'
    project.mkdir(parents=True)
    for path,body in data.items():
        f=project/path
        f.parent.mkdir(parents=True,exist_ok=True)
        f.write_text(body,encoding='utf8')
    if 'backend.py' in data:
        src=runtime or runtime_root()
        exe='bin/python3.13' if mac else 'python.exe'
        if not (src/exe).is_file() or not src.is_dir():raise ValueError('앱에 포함할 Python 실행 환경이 없습니다.')
        shutil.copytree(src,resources/'runtime',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        shutil.copy2(root/'office/package_worker.py',resources/'worker.py')
    if mac:
        binary=app/'Contents/MacOS/Application'
        binary.parent.mkdir()
        shutil.copy2(host or root.parent/'Helpers/Delivery',binary)
        info=dict(CFBundleName=name,CFBundleDisplayName=name,CFBundleIdentifier='local.generated.'+ident,
                  CFBundleExecutable='Application',CFBundlePackageType='APPL',CFBundleShortVersionString='1.0',
                  CFBundleVersion='1',LSMinimumSystemVersion='12.0',NSHighResolutionCapable=True)
        if icon:
            shutil.copy2(icon,resources/'App.icns')
            info['CFBundleIconFile']='App'
        (app/'Contents/Info.plist').write_bytes(plistlib.dumps(info))
        subprocess.run(['/usr/bin/codesign','--force','--sign','-',app],check=True,timeout=90)
        subprocess.run(['/usr/bin/codesign','--verify','--strict',app],check=True,timeout=60)
    else:
        shutil.copy2(host or root/'Delivery.exe',app/(name+'.exe'))
        for file in ('Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll','WebView2Loader.dll','LICENSE.txt','NOTICE.txt'):
            shutil.copy2(root/file,app/file)
    return app

def archive(path,files,**options):
    dest=Path(path)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        folder=Path(tmp)
        app=assemble(folder,files,**options)
        output=folder/'output.zip'
        with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED,compresslevel=3) as z:
            for file in sorted(app.rglob('*')):
                if file.is_symlink():raise ValueError('패키지에 링크를 포함할 수 없습니다.')
                if file.is_file():z.write(file,file.relative_to(folder).as_posix())
        with zipfile.ZipFile(output) as z:
            if z.testzip() is not None:raise ValueError('실행 앱 압축 검사 실패')
        os.replace(output,dest)

def verify_delivery(files):
    """Exercise the packager without launching model-written code on the user's machine."""
    if MANIFEST not in files:return []
    row=dict(path=MANIFEST,check="실행 앱 패키지")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            archive(Path(tmp)/'app.zip',files)
        return [dict(row,status='pass',detail='실행 앱 ZIP 생성 및 압축 검사 통과. 앱 실행과 실제 기능은 별도 확인이 필요합니다.')]
    except (ValueError,SyntaxError) as exc:
        return [dict(row,status='fail',detail=str(exc))]
    except (OSError,subprocess.SubprocessError,zipfile.BadZipFile) as exc:
        return [dict(row,status='runner_error',detail='실행 앱 패키지를 만들지 못했습니다. '+str(exc))]
