"""Assemble the same tracked source on a native macOS or Windows builder."""
import hashlib,json,os,plistlib,re,shutil,subprocess,sys,tarfile,tempfile,zipfile
from pathlib import Path
here=Path(__file__).resolve().parent
root=here.parent
sys.path.insert(0,str(root))
import install
from office import brand

cache=Path(os.environ.get('BREMEN_CACHE',root/'cache')).resolve()
cache.mkdir(parents=True,exist_ok=True)
def run(*args,**kw):subprocess.run([str(x) for x in args],check=True,**kw)
def fetch(name,url,digest):
    f=cache/name
    if not f.exists():run('curl.exe' if os.name=='nt' else 'curl','-q','-fsSL','--proto','=https','--proto-redir','=https','--retry','3',url,'-o',f)
    with f.open('rb') as stream:install.need(hashlib.file_digest(stream,'sha256').hexdigest()==digest,'Dependency checksum mismatch: '+name)
    return f
def copy(src,dest):
    shutil.copytree(src,dest,ignore=shutil.ignore_patterns('__pycache__','*.pyc','.DS_Store','._*'))
def runtime(arch,dest):
    url,digest=install.load(here/'runtime.json')[arch]
    with tempfile.TemporaryDirectory() as t:
        with tarfile.open(fetch(arch+'.tgz',url,digest)) as a:a.extractall(t,filter='data')
        # Copy real files only. No archive symlinks or absolute paths on the user's machine.
        copy(Path(t)/'python',dest)
def mac(out,work):
    for arch in ('arm64','x86_64'):runtime(arch,out/'runtime'/arch)
    for name in ('mac','office','ui'):copy(root/name,work/name)
    for name in ('orchestrator','README.md'):shutil.copy2(root/name,work/name)
    run(sys.executable,'-B','mac/build.py',cwd=work)
    app=out/'BREMEN.app'
    copy(work/app.name,app)
    plist=app/'Contents/Info.plist'
    info=plistlib.loads(plist.read_bytes())
    info['BremenDistribution']=True
    plist.write_bytes(plistlib.dumps(info))
    run('codesign','--force','--sign','-',app)
    run('codesign','--verify','--deep','--strict',app)
    launcher=out/'Launcher.app/Contents'
    (launcher/'MacOS').mkdir(parents=True)
    (launcher/'Resources').mkdir()
    (launcher/'Resources/bremen-launcher').write_text('BREMEN\n')
    shutil.copy2(app/'Contents/Resources/Bremen.icns',launcher/'Resources')
    (launcher/'Info.plist').write_bytes(plistlib.dumps(dict(CFBundleIdentifier='local.bremen.distribution.launcher',
        CFBundleName='BREMEN',CFBundleDisplayName='BREMEN',CFBundleExecutable='Launcher',CFBundlePackageType='APPL',CFBundleIconFile='Bremen',
        CFBundleShortVersionString=brand.VERSION,CFBundleVersion=brand.BUILD,LSUIElement=True,LSMinimumSystemVersion='12.0')))
    for name,target in [('Launcher',launcher/'MacOS/Launcher'),('BremenUpdate',out/'BremenUpdate')]:
        bins=[]
        for arch in ('arm64','x86_64'):
            binary=work/(name+'-'+arch)
            run('xcrun','swiftc','-O','-target',arch+'-apple-macosx12.0',here/(name+'.swift'),'-o',binary)
            bins.append(binary)
        run('lipo','-create',*bins,'-output',target)
    run('codesign','--force','--sign','-',out/'BremenUpdate')
    run('codesign','--force','--sign','-',launcher.parent)
    run('codesign','--verify','--deep','--strict',launcher.parent)
    entry=out/'Install.command'
    entry.write_text('#!/bin/sh\nset -eu\ncd "$(dirname "$0")"\nexec "./runtime/$(uname -m)/bin/python3.13" -I -B install.py local\n')
    entry.chmod(0o755)
def windows(out,work):
    runtime('win64',out/'runtime')
    for name in ('office','ui'):copy(root/name,out/name)
    version='1.0.4370.26'
    pkg=fetch('webview.zip','https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/'+version+'/microsoft.web.webview2.'+version+'.nupkg',
              '1c0dacac84b70109b3fd42f90c53a0ba942abc3a87590d7a4e0ccd86e4a06cf4')
    dlls=['Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll']
    with zipfile.ZipFile(pkg) as z:
        for name in ['lib/net462/'+k for k in dlls]+['build/native/x64/WebView2Loader.dll','LICENSE.txt','NOTICE.txt']:
            (out/Path(name).name).write_bytes(z.read(name))
    csc=Path(os.environ['WINDIR'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    for name,source in [('BREMEN','Windows'),('Launcher','Launcher'),('BremenUpdate','BremenUpdate'),('Delivery','Delivery')]:
        refs=['System.dll','System.Core.dll','System.Drawing.dll','System.Windows.Forms.dll','System.Web.Extensions.dll']
        if name in ('BREMEN','Delivery'):refs+=dlls
        run(csc,'/nologo','/target:winexe','/platform:x64','/codepage:65001','/win32icon:ui/favicon.ico',
            '/out:'+name+'.exe',*['/reference:'+v for v in refs],here/(source+'.cs'),cwd=out)
    (out/'Install.cmd').write_bytes(b'@echo off\r\ncd /d "%~dp0"\r\nruntime\\python.exe -I -B -X utf8 install.py local\r\nif errorlevel 1 (\r\n  pause\r\n  exit /b 1\r\n)\r\n')
def build():
    osname=install.system()
    # Installed clients validate the public release tag against the public main branch.
    pin=here/'distribution-commit.txt'
    commit=pin.read_text(encoding='ascii').strip() if pin.exists() else subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()
    install.need(len(commit)==40 and all(c in '0123456789abcdef' for c in commit),'Invalid distribution commit')
    install.version(brand.VERSION)
    dist=root/'dist';dist.mkdir(exist_ok=True)
    archive=dist/install.archive_name(osname)
    with tempfile.TemporaryDirectory(prefix='br-') as t:
        work=Path(t);out=work/'payload';out.mkdir()
        (windows if osname=='Windows' else mac)(out,work)
        for src in (root/'install.py',here/'probe.py',root/'THIRD_PARTY.md',root/'LICENSE.md',root/'README.md',root/'RELEASE.md'):shutil.copy2(src,out)
        (out/'distribution.json').write_text(json.dumps(dict(repository=install.REPO,version=brand.VERSION,
             platform=osname,commit=commit),indent=2)+'\n',encoding='utf8')
        with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=5) as z:
            for f in sorted(out.rglob('*')):
                if f.is_symlink():raise ValueError('symlink '+str(f))
                if f.is_file() and f.name!='.DS_Store' and not f.name.startswith('._'):z.write(f,'BREMEN/'+f.relative_to(out).as_posix())
        test=work/'extracted';test.mkdir()
        install.unpack(archive,test)
        install.check(test,brand.VERSION,commit)
        if osname=='Windows':
            run(test/'BREMEN.exe','--smoke',cwd=test,timeout=95)
            print('PASS Windows UI and bridge')
        print('PASS unpacked installation',osname,brand.VERSION,archive.stat().st_size,flush=True)
if __name__=='__main__':build()
