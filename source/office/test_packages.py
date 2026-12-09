"""Prepare declared PyPI wheels for a saved project's isolated test interpreter."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from .files import merge_edits


def pending(job):
    if job["status"] != "blocked":
        return None
    return next((s for s in job["stages"] if s.get("retryTests") and s.get("draft") and
                 any(c["status"]=="runner_error" and "테스트 의존성 누락" in c["detail"] for c in s.get("check") or [])), None)


def requirements(job, stage):
    files = merge_edits(job["files"], stage["draft"]["files"], stage["paths"])
    return package_specs(files, stage.get("check") or [])


def package_specs(files, checks):
    specs = []
    name = r"[a-zA-Z0-9][a-zA-Z0-9._-]*"
    version = r"(?:===|==|!=|~=|<=|>=|<|>)\s*[a-zA-Z0-9*][a-zA-Z0-9.*+!_-]*"
    pattern = rf"{name}(?:\[{name}(?:,{name})*\])?(?:\s*{version}(?:\s*,\s*{version})*)?"
    for line in files.get("requirements.txt","").splitlines():
        spec = line.split("#",1)[0].strip()
        if not spec:
            continue
        if not re.fullmatch(pattern,spec):
            raise ValueError("자동 설치는 PyPI 패키지 이름과 버전 범위를 지원합니다. 이 requirements.txt는 업무 전용 가상환경에 직접 설치해 주세요.")
        specs.append(spec)
    # pytest is a runner dependency even when it is not a project runtime dependency.
    if any("pytest" in c.get("missingPackages", []) for c in checks) and not any(
            re.match(name, spec)[0].lower() == "pytest" for spec in specs):
        specs.append("pytest")
    if not specs:
        raise ValueError("저장된 초안의 requirements.txt에 설치할 패키지가 없습니다.")
    errors = [c for c in checks if c.get("status") == "runner_error"]
    if errors and all(c.get("missingPackages") for c in errors):
        names = {name.lower() for c in errors for name in c["missingPackages"]}
        selected = [spec for spec in specs if re.match(name, spec)[0].lower() in names]
        if names == {re.match(name, spec)[0].lower() for spec in selected}:
            return selected
        raise ValueError("누락된 패키지를 requirements.txt에서 확인하세요.")
    return specs


def install(env_dir, specs):
    # Only the host interpreter prepares the environment. Never run the project's
    # build, setup.py, editable installs, or requirements-file directives here.
    env_dir = Path(env_dir)
    with tempfile.TemporaryDirectory(prefix="bremen-packages-") as work:
        env = {"HOME":work, "TMPDIR":work, "PATH":os.defpath,
               "PIP_CONFIG_FILE":os.devnull, "PYTHONNOUSERSITE":"1"}
        def run(args):
            res = subprocess.run(args, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, timeout=240)
            if res.returncode:
                raise ValueError("테스트 패키지를 준비하지 못했습니다.\n"+res.stdout[-1400:])
        if not (env_dir/"pyvenv.cfg").is_file():
            run([sys.executable,"-I","-m","venv",str(env_dir)])
        # Start pip from the host's bundled wheel. Do not execute .pth startup
        # hooks from previously installed project packages on the host.
        try:
            import ensurepip
        except ImportError as exc:
            raise ValueError("현재 Python에 내장 pip가 없습니다.") from exc
        bundled = Path(ensurepip.__file__).parent / "_bundled"
        wheels = sorted(bundled.glob("pip-*.whl"))
        if not wheels:
            import sysconfig
            distro = sysconfig.get_config_var("WHEEL_PKG_DIR")
            wheels = sorted(Path(distro).glob("pip-*.whl")) if distro else []
        if not wheels:
            raise ValueError("현재 Python의 내장 pip wheel을 확인할 수 없습니다.")
        bootstrap = ("import sys,sysconfig,runpy;sys.prefix=sys.exec_prefix=sys.argv.pop(1);"
                     "sys.path.insert(0,sys.argv.pop(1));"
                     "sys.path.append(sysconfig.get_path('purelib'));runpy.run_module('pip',run_name='__main__')")
        run([str(env_dir/"bin/python"),"-I","-S","-c",bootstrap,str(env_dir),str(wheels[-1]),
             "--isolated","--no-cache-dir","--disable-pip-version-check","install","--no-compile",
             "--index-url","https://pypi.org/simple","--only-binary=:all:","--no-input","--retries","1","--timeout","15",*specs])


# Only these fixed Homebrew/core formulas can be installed after a human decision.
# Other changes (including services, permissions and privileged installers) stay manual.
SYSTEM_TOOLS = {"node": "node", "git": "git", "cmake": "cmake", "ffmpeg": "ffmpeg"}


def executable(name):
    import shutil
    found = shutil.which(name)
    if found:
        return found
    for prefix in ("/opt/homebrew/bin", "/usr/local/bin"):
        path = Path(prefix) / name
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def system_request(runtime, reason):
    if runtime not in (*SYSTEM_TOOLS, "manual") or not isinstance(reason, str) or not reason.strip():
        raise ValueError("필요한 환경과 변경 이유를 지정하세요.")
    formula = SYSTEM_TOOLS.get(runtime)
    if formula and executable(runtime):
        return None
    if formula and any(p.is_file() for p in (Path("/opt/homebrew/bin/brew"), Path("/usr/local/bin/brew"))):
        impact = f"공유 Homebrew 환경에 {formula}와 필요한 종속 패키지를 설치하고 실행 파일을 연결합니다. 명령: brew install --formula homebrew/core/{formula}."
    else:
        formula = None
        impact = "요청한 시스템 변경을 확인해 직접 적용한 뒤 재검사를 승인하세요."
    return dict(formula=formula, reason=reason.strip()[:600] + "\n" + impact)


def install_system(formula):
    if formula not in SYSTEM_TOOLS.values():
        raise ValueError("승인된 공식 런타임 목록에 없습니다.")
    if executable(formula):
        return
    brew = next((p for p in (Path("/opt/homebrew/bin/brew"), Path("/usr/local/bin/brew")) if p.is_file()), None)
    if not brew:
        raise ValueError("Homebrew가 없습니다. 시스템 환경을 직접 준비하세요.")
    env = {k:v for k,v in os.environ.items() if k in ("HOME","USER","LOGNAME","TMPDIR","LANG")}
    env.update(PATH=f"{brew.parent}:/usr/bin:/bin:/usr/sbin:/sbin", HOMEBREW_NO_AUTO_UPDATE="1",
               HOMEBREW_NO_INSTALL_CLEANUP="1", HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK="1",
               HOMEBREW_NO_ANALYTICS="1", NONINTERACTIVE="1")
    proc = subprocess.run([str(brew),"install","--formula","homebrew/core/"+formula], env=env, cwd="/",
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=600)
    if proc.returncode or not executable(formula):
        raise ValueError("런타임 설치를 확인하지 못했습니다. " + proc.stdout[-600:])
