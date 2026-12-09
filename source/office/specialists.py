"""Work owned by BREMEN. Providers receive the same authorized job inputs and checks."""
import collections
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from . import workflow as wf
from . import recovery, test_packages
from .files import MAX_FILE, check_tree, merge_edits, run_checks, safe_path

MODES = {"auto", "team", "development", "operations", "document", "original"}
LABELS = {"development": "개발", "operations": "운영 분석", "document": "문서 제작", "original":"원본 문서 편집"}
NEW_BUILD_BRIEF = "요청과 채택한 기획을 바탕으로 작업 사본에 새 소스 파일을 작성하고 동작을 확인합니다."
EDIT_BRIEF = "첨부한 작업 사본에서 요구사항을 구현하고 확인합니다."
SOURCE = re.compile(r"\.(?:py|[cm]?js|jsx|tsx?|swift|go|rs|java|kt|vue|svelte|css|html?)$", re.I)
CHANGE = re.compile(r"수정해|수정하|고쳐|고치|구현해|추가해|바꿔|변경해|고쳐줘|\b(?:fix|implement|refactor)\b", re.I)
COMPLEX = re.compile(r"병렬|나눠|분담|마이그레이션|아키텍처|검산|자료\s*조사|조사해|검색해|분석한\s*(?:뒤|후)|분석하고|각각|\b(?:parallel|research|migration)\b", re.I)
RISK = re.compile(r"운영\s*(?:배포|환경.{0,6}(?:변경|수정|삭제))|프로덕션|결제|인증\s*(?:로직|방식)|권한\s*(?:변경|수정)|보안\s*(?:감사|검토)|데이터\s*삭제|\b(?:production|payment|authentication|authorization|deploy)\b", re.I)
LOG = re.compile(r"\.(?:log|jsonl|ndjson)$|(?:^|[/_.-])logs?(?:[/_.-]|$)", re.I)
LOG_LEVEL = re.compile(r"\b(FATAL|CRITICAL|ERROR|WARN(?:ING)?|INFO|DEBUG)\b",re.I)
LOG_DAY = re.compile(r"\b(\d{4}-\d{2}-\d{2})(?=[ T]|$)")


def select_mode(requested, job):
    if requested not in MODES:
        raise ValueError("업무 담당자를 다시 선택해 주세요.")
    if job["watch"] or requested=="team":
        return None
    if requested != "auto":
        group={"development":"code","operations":"qa","document":"design","original":"design"}[requested]
        if requested!="original" and any(s["group"] not in ("auto",group) for s in job["skillPack"].values()):
            return None
        if requested in ("development","operations") and job["requiredFormats"] and job["artifactSelection"]!="auto":
            return None
        return requested
    direct_file = len(job["requiredFormats"])==1 and all(s["group"] in ("auto","design") for s in job["skillPack"].values())
    if not direct_file and (job["skillPack"] or job["evidence"]["status"] in ("pending","searching")):
        return None
    command = job["command"]
    if COMPLEX.search(command) or RISK.search(command):
        return None
    if job["files"] and not job["requiredFormats"]:
        if any(LOG.search(path) for path in job["files"]) and re.search(r"로그|운영|장애|logs?", command, re.I):
            return "operations"
        if any(SOURCE.search(path) for path in job["files"]) and CHANGE.search(command):
            return "development"
    if len(job["requiredFormats"])==1:
        if job["artifactSelection"] not in ("file", "auto"):
            return "document"
        if (job.get("autonomy")!="manual" and not wf.requests_file_review(command)
                and not re.search(r"여행|일정|동선|계획을\s*세|짜\s*주|하고\s|한\s*(?:뒤|후)",command)):
            return "document"
    if (job.get("assignee") and not job["requiredFormats"] and job["artifactSelection"]=="auto"
            and not CHANGE.search(command) and job.get("autonomy")!="manual"):
        return "department"
    return None


def assign(job, mode):
    if mode == "department":
        selected=job["assignee"]
        stage=wf.stage("expert-answer",selected["function"],selected["name"]+" 답변","지정된 부서가 질문에 답합니다.")
        stage["reportOnly"]=True
        job["mode"]="answer"
    elif mode == "development":
        stage = wf.stage("code", "code", "구현과 테스트", EDIT_BRIEF if job["files"] else NEW_BUILD_BRIEF)
        job["mode"] = "change" if job["files"] else "build"
    elif mode == "operations":
        stage = wf.stage("expert-answer", "qa", "운영 자료 분석", "제공된 자료에서 시점별 변화와 오류 근거를 찾습니다.")
        stage["reportOnly"] = True
        job["mode"] = "answer"
    else:
        stage = wf.stage("artifact", "design", "문서 제작", "요청 형식의 파일을 제작하고 검사합니다.")
        job["mode"] = "artifact"
        if mode=="original":
            stage.update(originalEdit=True,title="원본 문구 수정",skills=list(job["skillPack"]))
    stage["skills"]=list(job["skillPack"])
    job.update(specialist=mode, tier="standard", stages=[stage],
               route=dict(rationale=(job.get("assignee") or {}).get("name",LABELS.get(mode,"전문"))+" 담당자에게 직접 배정했습니다.", answer="", answerStyle="direct"))


def log_observations(files):
    result = []
    for name, body in files.items():
        if not LOG.search(name):
            continue
        levels = collections.Counter()
        dates = {}
        for line in body.splitlines():
            record=None
            if name.lower().endswith((".jsonl",".ndjson")) and line.lstrip().startswith("{"):
                try:
                    record=json.loads(line)
                except (ValueError,RecursionError):
                    pass
            if isinstance(record,dict):
                if "level" in record or "severity" in record:
                    value=record.get("level",record.get("severity"))
                    level=LOG_LEVEL.fullmatch(value.strip()) if isinstance(value,str) else None
                else:
                    level=LOG_LEVEL.search(str(record.get("message","")))
                date=LOG_DAY.match(str(record.get("timestamp") or record.get("date") or ""))
            else:
                level=LOG_LEVEL.search(line)
                date=LOG_DAY.search(line)
            if not level:
                continue
            key = level[1].upper().replace("WARNING", "WARN")
            levels[key] += 1
            if date:
                dates.setdefault(date[1], collections.Counter())[key] += 1
        result.append(dict(file=name, lines=len(body.splitlines()), byLevel=dict(levels), byDay=dates))
    return result


def next_steps(job, earlier_commands):
    if job["status"]!="done":
        return []
    steps=[]

    def add(label, command, worker="auto", fmt="auto"):
        if command not in earlier_commands:
            steps.append(dict(label=label,command=command,worker=worker,format=fmt))

    mode=job.get("specialist")
    files=job.get("artifacts") or []
    if mode=="original":
        steps.append(dict(label="수정 전후 비교",action="compare"))
    if mode=="development" or job.get("mode") in ("build","change"):
        checks=[c for stage in job["stages"] for c in stage.get("check") or [] if c["check"]=="프로젝트 테스트"]
        if any(c["status"]=="skipped" for c in checks):
            add("미실행 테스트 보완","직전 업무에서 미실행으로 표시된 테스트의 원인을 확인하고, 사본에 필요한 회귀 테스트를 보완해 실행 결과를 알려 주세요.","development")
        else:
            add("경계 조건 테스트","직전 변경에서 아직 검증하지 않은 경계 조건을 찾아 해당 회귀 테스트를 추가하고 실행해 주세요.","development")
        add("변경 사항 정리","직전 작업 사본의 변경 사항과 실제 검사 결과를 인수인계용 Markdown 문서로 정리해 주세요.","document","md")
    elif mode=="operations" or job.get("watch"):
        add("운영 점검표 작성","직전 운영 분석에서 확인한 근거를 바탕으로 증상, 확인 순서, 정상화 기준을 점검표로 작성해 주세요.","document","md")
        add("추가로 필요한 로그","직전 분석에서 아직 확정할 수 없는 원인별로, 확인할 로그 항목과 시간 범위를 알려 주세요.","operations")
    elif files:
        first=files[0]
        if first["kind"]=="pptx":
            add("발표자 노트 작성",first["name"]+"의 슬라이드별 핵심 메시지와 발표 멘트를 별도 Markdown 문서로 작성해 주세요.","document","md")
        elif first["kind"]=="html":
            add("화면 점검표 작성",first["name"]+"의 실제 화면 요소를 기준으로 모바일 표시, 키보드 조작과 버튼 동작을 확인할 점검표를 만들어 주세요.","document","md")
        else:
            add("핵심 내용 요약",first["name"]+"의 핵심 내용과 필요한 결정을 한 페이지 분량의 Markdown 문서로 정리해 주세요.","document","md")
    else:
        if (job.get("evidence") or {}).get("coverage"):
            add("부족한 근거 보완","직전 답변의 출처 확보 범위를 확인하고 근거가 부족했던 쟁점에 한해 공개 원문을 추가로 조사해 주세요.")
        add("실제 사례로 적용","직전 답변을 실제 사례 하나에 적용해 입력, 수행 과정과 결과를 보여 주세요.")
        add("실행 순서 정리","직전 답변에서 직접 할 수 있는 작업을 우선순위와 완료 기준이 있는 목록으로 정리해 주세요.")
    return steps[:2]


def runner_error(suite, detail):
    return dict(path=suite, check="프로젝트 테스트", status="runner_error", detail=detail)


def pytest_dependency_error(detail, requirements):
    """Only route explicit missing-package skips for declared project dependencies."""
    declared = {}
    for line in requirements.splitlines():
        match = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)(?=[<>=~!;\s\[]|$)", line.strip())
        if match:
            name = match[1]
            declared[re.sub(r"[-_.]+", "-", name.lower())] = name
    missing = set()
    for line in detail.splitlines():
        reason = re.match(r"^SKIPPED \[\d+\] .+?:\d+: (.+)$", line)
        if not reason:
            continue
        for pattern in (r"(?:No module named|could not import) ['\"]([\w.-]+)['\"]",
                        r"\b([\w.-]+(?:\s*[,·/]\s*[\w.-]+)*)\s+(?:미설치|설치 필요|(?:is )?not installed)"):
            for group in re.findall(pattern, reason[1], re.I):
                for name in re.split(r"\s*[,·/]\s*", group):
                    key = re.sub(r"[-_.]+", "-", name.lower())
                    if key in declared:
                        missing.add(declared[key])
    if missing:
        packages = sorted(missing)
        return {**runner_error("pytest", "테스트 의존성 누락 · " + ", ".join(packages) + "\n" + detail),
                "missingPackages": packages}


def uses_pytest(files):
    if {"pytest.ini", ".pytest.ini"} & files.keys() or re.search(r"(?m)^\s*\[tool\.pytest(?:\.ini_options)?\]\s*$", files.get("pyproject.toml","")):
        return True
    return any(re.search(r"(?m)^(?:[ \t]*(?:from\s+pytest\b|import\s+pytest\b)|def\s+test_\w*\s*\()", body)
               for name,body in files.items() if Path(name).name == "conftest.py" or
               re.fullmatch(r"(?:test.*|.*_test)\.py",Path(name).name))


def _test_process(root, command, stop):
    with tempfile.TemporaryFile() as output:
        proc = subprocess.Popen(command, cwd=root, env={"PATH":"/usr/bin:/bin", "TMPDIR":str(root), "LANG":"en_US.UTF-8"},
                                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        deadline = time.monotonic() + 18
        timed_out = False
        try:
            while proc.poll() is None and not stop.wait(.1):
                if time.monotonic() >= deadline:
                    timed_out = True
                    break
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        if stop.is_set():
            raise ValueError("테스트가 중단되었습니다.")
        output.seek(0, 2)
        output.seek(max(0, output.tell()-6500))
        detail = output.read().decode("utf-8","replace").replace(str(root),".").strip()
    if timed_out:
        detail = "실행 시간 한도 18초 초과" + (" · "+detail if detail else "")
    elif proc.returncode:
        code = (signal.Signals(-proc.returncode).name if proc.returncode < 0 else f"종료 코드 {proc.returncode}")
        detail = code + (" · "+detail if detail else "")
    return proc.returncode, detail


def _contained_tests(root, suite, argv, stop):
    """Run a trusted startup probe and then the suite under the same no-network profile."""
    if sys.platform != "darwin":
        return dict(path=suite, check="프로젝트 테스트", status="skipped", detail="macOS 격리 실행기를 사용할 수 없습니다.")
    sandbox = "/usr/bin/sandbox-exec"
    if not Path(sandbox).is_file():
        return runner_error(suite, "macOS 격리 실행기를 찾을 수 없습니다.")
    launcher = Path(argv[0]).absolute()
    binary = str(launcher.resolve())
    runtime = ["/System", "/usr", "/bin", "/private/var/db/dyld", "/Library/Apple", "/Library/Developer/CommandLineTools"]
    # /usr/share/zoneinfo and /etc/localtime resolve outside /usr on macOS.
    # Give the standard library read access to the system timezone database only.
    zoneinfo = Path("/usr/share/zoneinfo").resolve()
    zone_read = ""
    if str(zoneinfo).startswith("/private/var/db/timezone/"):
        zone_read = " (subpath " + json.dumps(str(zoneinfo)) + ")"
    if binary.startswith("/Library/Frameworks/"):
        runtime.append("/Library/Frameworks/"+Path(binary).parts[3])
    if binary.startswith("/opt/homebrew/"):
        runtime.extend(["/opt/homebrew/Cellar","/opt/homebrew/opt","/opt/homebrew/lib"])
    if binary.startswith("/usr/local/Cellar/"):
        runtime.extend(["/usr/local/Cellar","/usr/local/opt","/usr/local/lib"])
    environment = launcher.parent.parent
    python_libs = ""
    if suite in ("unittest","pytest") and (environment/"pyvenv.cfg").is_file():
        runtime.append(str(environment.resolve()))
        # A venv borrows its base interpreter's standard library. Its executable
        # may be a copy, so resolving bin/python alone cannot identify the base.
        settings=(environment/"pyvenv.cfg").read_text(encoding="utf-8").splitlines()
        config={k.strip():v.strip() for k,_,v in (line.partition("=") for line in settings)}
        home=Path(config.get("home",""))
        version=re.fullmatch(r"(\d+\.\d+)(?:\.\d+.*)?",config.get("version",""))
        if home.is_absolute() and version:
            lib=(home.parent/"lib").resolve()
            stdlib=lib/("python"+version[1])
            if (stdlib/"encodings/__init__.py").is_file():
                runtime.append(str(stdlib.resolve()))
                # Conda extension modules load shared libraries alongside the stdlib.
                python_libs=' (require-all (subpath '+json.dumps(str(lib))+') (regex #"[.]dylib$"))'
    else:
        launcher=Path(binary)
    # The relocatable app interpreter lives outside the system Python roots.
    # Only grant its standard library, never the distribution or account directory.
    if suite in ("unittest","pytest") and Path(binary)==Path(sys.executable).resolve():
        stdlib=Path(sys.base_prefix).resolve()/"lib"/f"python{sys.version_info.major}.{sys.version_info.minor}"
        if (stdlib/"encodings/__init__.py").is_file():
            runtime.append(str(stdlib.resolve()))
    runtime_paths = " ".join("(subpath "+json.dumps(p)+")" for p in runtime) + " (literal "+json.dumps(binary)+")"+python_libs
    work_path = "(subpath "+json.dumps(str(root.resolve()))+")"
    dyld = Path("/System/Library/Sandbox/Profiles/dyld-support.sb")
    bootstrap = '(import "'+str(dyld)+'")' if dyld.is_file() else '(allow file-read* (literal "/"))'
    profile = ('(version 1)(deny default)'+bootstrap+
               '(allow process-exec)(allow process-fork)(allow signal (target self))'
               '(allow sysctl-read)(allow file-read-metadata)(allow file-map-executable '+runtime_paths+')'
               '(allow file-read* '+runtime_paths+' '+work_path+zone_read+' (literal "/dev/null" "/dev/urandom"))'
               '(allow file-read-data (literal "/private/etc/apache2/mime.types" "/private/etc/mime.types"))'
               '(allow file-write* '+work_path+')(allow file-write-data (literal "/dev/null"))')
    # Apply limits in the trusted launcher before exec. Only the runtime and
    # suite enter Seatbelt; a Homebrew Python is not a bootstrap dependency for Node.
    limiter = ('import os,resource,sys;'
               'resource.setrlimit(resource.RLIMIT_CPU,(12,12));'
               'resource.setrlimit(resource.RLIMIT_FSIZE,(16777216,16777216));'
               'os.execv(sys.argv[1],sys.argv[1:])')
    launch = [sys.executable,"-I","-B","-c",limiter,sandbox,"-p",profile,str(launcher)]
    probe = ["-e","require('node:test')"] if suite == "node:test" else ["-I","-B","-c","import "+suite]
    try:
        code, detail = _test_process(root, launch+probe, stop)
        if code:
            if suite=="pytest" and "No module named 'pytest'" in detail:
                return {**runner_error(suite,"테스트 의존성 누락 · pytest\n"+detail), "missingPackages":["pytest"]}
            return runner_error(suite, "격리 실행기 시작 실패 · "+detail)
        code, detail = _test_process(root, launch+argv[1:], stop)
    except OSError as exc:
        return runner_error(suite, "격리 실행기 호출 실패 · "+str(exc))
    if code and (code < 0 and detail == signal.Signals(-code).name or
                 "sandbox-exec: sandbox_apply:" in detail or "dyld[" in detail and "Library not loaded:" in detail):
        return runner_error(suite, "테스트 결과 수집 전 실행 중단 · "+detail)
    if suite == "pytest" and code == 3 and "INTERNALERROR>" in detail and "_pytest/logging.py" in detail and "'/dev/null'" in detail:
        return runner_error(suite, "pytest 로그 초기화 실패 · "+detail)
    empty = re.search(r"Ran 0 tests?\b",detail) if suite=="unittest" else re.search(r"(?:ℹ|#) tests 0\b",detail)
    if suite in ("pytest","unittest"):
        module=re.search(r"ModuleNotFoundError: No module named ['\"]([^'\"]+)['\"]",detail)
        if code and module:
            package=module[1].split(".")[0]
            requirements=root/"requirements.txt"
            declared=requirements.read_text(encoding="utf-8").splitlines() if requirements.is_file() and not requirements.is_symlink() else []
            if package=="pytest" or any(re.match(re.escape(package.replace("_","-"))+r"(?:\s|[<=>!~;\[]|$)",line.strip().replace("_","-"),re.I) for line in declared):
                return {**runner_error(suite,"테스트 의존성 누락 · "+module[1]+"\n"+detail), "missingPackages":[package.replace("_","-")]}
        missing=re.search(r"^BREMEN_DEPENDENCY: (.+)$",detail,re.M)
        if missing and not code:
            result = runner_error(suite,"테스트 의존성 누락 · "+missing[1]+"\n"+detail.split("BREMEN_DEPENDENCY:")[0].strip())
            manifest = root/"requirements.txt"
            if manifest.is_file() and not manifest.is_symlink():
                declared = re.findall(r"(?m)^([a-zA-Z0-9][a-zA-Z0-9._-]*)(?=[<>=~!;\s\[]|$)", manifest.read_text())
                packages = [name for name in declared if re.search(r"(?<![\w.-])" + re.escape(name) + r"(?![\w.-])", missing[1], re.I)]
                if packages:
                    result["missingPackages"] = packages
            return result
    if suite == "pytest" and code in (0, 1, 5) and "skipped" in detail:
        requirements = root / "requirements.txt"
        if requirements.is_file() and not requirements.is_symlink():
            error = pytest_dependency_error(detail, requirements.read_text(encoding="utf-8"))
            if error:
                return error
    skipped=(suite=="unittest" and re.search(r"\bskipped=[1-9]\d*",detail)
             or suite=="pytest" and re.search(r"\b[1-9]\d* skipped\b",detail))
    status = "fail" if code else "skipped" if empty or skipped else "pass"
    return dict(path=suite, check="프로젝트 테스트", status=status, detail=detail or "완료")


class WorkingCopy:
    def __init__(self, files, owned, stop, progress, project_tests=True, test_env=None, checkpoint=None, base=None,
                 prepare_packages=None):
        check_tree(files)
        self.files, self.owned, self.stop, self.progress = dict(files), list(owned), stop, progress
        self.last_edits, self.last_checks = None, None
        self.project_tests = project_tests
        self.test_env = test_env
        self.system_request = None
        self.prepare_packages = prepare_packages
        self.checkpoint = checkpoint
        self.saved_revision = 0
        self.screen_plan_saved = False
        self.base = base if base is not None else self.files

    @property
    def tools(self):
        return [*CHECKPOINT_TOOLS, REPLACE_TEXT] if self.checkpoint else WORK_TOOLS

    def save_edits(self, edits):
        wf.validate(edits, wf.IMPLEMENT["properties"]["files"])
        edits = recovery.candidate_edits(self.base, self.files, edits, self.owned)
        candidate = merge_edits(self.files, edits, self.owned)
        if candidate != self.files:
            self.checkpoint(candidate, edits[-1]["path"])
            self.files = candidate
            self.saved_revision += 1
            self.last_edits, self.last_checks = None, None

    def checks(self, edits):
        if self.system_request:
            return [{**runner_error("시스템 환경", self.system_request["reason"]), "systemRequest":self.system_request}]
        if self.last_edits == edits:
            return self.last_checks
        candidate = merge_edits(self.files, edits, self.owned)
        self.progress("변경 파일과 구문 검사 중")
        checks = run_checks(candidate if self.project_tests else {p:candidate[p] for p in self.owned if p in candidate})
        if self.project_tests and not any(c["status"] == "fail" for c in checks):
            self.progress("작업 사본에서 테스트 확인 중")
            with tempfile.TemporaryDirectory(prefix="bremen-job-") as tmp:
                root = Path(tmp)
                for name, body in candidate.items():
                    path=root/name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(body,encoding="utf-8")
                python_tests = sorted({str(Path(name).parent) for name in candidate if re.fullmatch(r"test.*\.py",Path(name).name)})
                python=self.test_env/"bin/python" if self.test_env and (self.test_env/"pyvenv.cfg").is_file() else sys.executable
                pytest_project = uses_pytest(candidate)
                if pytest_project:
                    runner = ("import os,sys,pytest;os.environ['PYTEST_DISABLE_PLUGIN_AUTOLOAD']='1';"
                              "sys.path.insert(0,'.');sys.exit(pytest.main(sys.argv[1:]))")
                    with tempfile.TemporaryDirectory(dir=root) as test_tmp:
                        checks.append(_contained_tests(root,"pytest",[str(python),"-I","-B","-c",runner,"-q","-rs","--tb=short","--basetemp",test_tmp],self.stop))
                    python_tests = []
                for directory in python_tests:
                    runner = ("import sys,unittest,re;sys.path.insert(0,'.');"
                              "r=unittest.main(module=None,exit=False).result;"
                              "reasons=sorted({reason for _,reason in r.skipped if re.search("
                              "r'requirements\\.txt|설치 필요|not installed|missing dependenc|No module named',reason,re.I)});"
                              "print('BREMEN_DEPENDENCY: '+' / '.join(reasons)[:350]) if reasons else None;"
                              "sys.exit(not r.wasSuccessful())")
                    checks.append(_contained_tests(root,"unittest",[str(python),"-I","-B","-c",runner,"discover","-s",directory],self.stop))
                js_tests = sorted(name for name in candidate if re.search(r"(?:^|[./_-])(?:test|spec)\.[cm]?js$",name))
                if js_tests:
                    node = test_packages.executable("node")
                    checks.append(_contained_tests(root,"node:test",[node,"--test",*["./"+n for n in js_tests]],self.stop) if node else
                                  {**runner_error("node:test","Node.js 실행 파일을 찾을 수 없습니다."),
                                   "systemRequest":test_packages.system_request("node", "프로젝트 JavaScript 테스트를 실행하려면 Node.js가 필요합니다.")})
                if not python_tests and not pytest_project and not js_tests:
                    checks.append(dict(path="프로젝트",check="프로젝트 테스트",status="skipped",detail="가져온 파일에 Python 또는 Node 테스트가 없습니다."))
        self.last_edits, self.last_checks = edits, checks
        return checks

    def check_with_packages(self, edits):
        checks = self.checks(edits)
        if not self.prepare_packages:
            return checks
        candidate = merge_edits(self.files, edits, self.owned)
        while any(row.get("missingPackages") for row in checks):
            try:
                if not self.prepare_packages(candidate, checks):
                    break
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                for row in checks:
                    if row.get("missingPackages"):
                        row["detail"] = "테스트 의존성 누락 · 업무 전용 환경 준비 실패 · " + str(exc)
                break
            self.last_edits = self.last_checks = None
            checks = self.checks(edits)
        return checks

    def tool(self, name, args):
        if name == "request_system_environment":
            runtime = args["runtime"]
            if runtime == "project_python":
                return json.dumps(self.check_with_packages([]), ensure_ascii=False)
            if runtime == "manual" and not str(args.get("systemChange") or "").strip():
                return ("프로젝트 Python 패키지는 requirements.txt에 선언하고 check_work_edits로 검사하세요. "
                        "브레멘이 업무 가상환경을 준비합니다. 공유 시스템 변경이 필요한 경우 "
                        "systemChange에 변경할 시스템 자원과 작업을 명시해 다시 요청하세요.")
            self.system_request = test_packages.system_request(runtime, args["reason"])
            if runtime == "manual":
                self.system_request["reason"] = str(args["systemChange"])[:350] + "\n" + self.system_request["reason"]
            return "현재 저장한 초안과 함께 승인 요청을 제출하세요." if self.system_request else "이 런타임은 이미 설치되어 있습니다."
        if name == "replace_work_text" and self.checkpoint:
            wf.validate(args,REPLACE_TEXT["inputSchema"])
            path=safe_path(args["path"])
            if self.stop.is_set() or path not in self.files or (self.owned and path not in self.owned):
                raise ValueError("현재 수정할 수 있는 저장 파일을 선택하세요.")
            changes=args["changes"]
            if not changes:
                raise ValueError("수정할 부분을 지정하세요.")
            # Resolve the entire batch in memory. A bad match must never leave half an edit.
            body=self.files[path]
            for i,change in enumerate(changes,1):
                if self.stop.is_set():raise ValueError("저장 전에 작업이 중단되었습니다.")
                old,new=change["before"],change["after"]
                start=body.find(old)
                if not old or start<0 or start!=body.rfind(old):
                    raise ValueError(f"{i}번째 원문이 정확히 한 곳과 일치해야 합니다. 저장하지 않았습니다. 최신 부분을 다시 읽으세요.")
                body=body[:start]+new+body[start+len(old):]
                if len(body.encode())>MAX_FILE:raise ValueError("부분 수정 결과가 파일 크기 한도를 초과했습니다.")
            if body==self.files[path]:
                return "기존 내용과 동일 · "+path
            self.save_edits([dict(path=path,operation="write",content=body)])
            return f"부분 수정 저장 완료 · {path} · {len(changes)}곳"
        if name == "write_work_file" and self.checkpoint:
            self.save_edits([args])
            return "초안 저장 완료 · " + args["path"]
        if name == "read_work_file":
            path=safe_path(args["path"])
            self.progress("파일 읽는 중 · "+path)
            if path not in self.files:
                raise ValueError(f"{path} · 작업 사본에 없는 파일입니다. 현재 파일 목록을 확인하세요.")
            body=self.files[path]
            if len(body)<=6500 and not args.get("find") and not args.get("offset"):
                return body
            offset=args.get("offset",0)
            needle=args.get("find","")
            if type(offset) is not int or not 0<=offset<=len(body) or not isinstance(needle,str):
                raise ValueError("읽을 위치나 검색 문자열을 확인해 주세요.")
            if needle:
                pos=body.find(needle,offset)
                if pos<0:return "지정한 위치 이후에 일치하는 문자열이 없습니다."
                offset=max(offset,body.rfind("\n",0,pos)+1,pos-250)
            end=min(len(body),offset+6500)
            return f"{path} · 문자 {offset}–{end} / {len(body)}\n"+body[offset:end]
        if name == "check_work_edits":
            edits=args["files"]
            wf.validate(edits,wf.IMPLEMENT["properties"]["files"])
            if self.checkpoint:
                self.save_edits(edits)
                edits = []
            return json.dumps(self.check_with_packages(edits),ensure_ascii=False)
        raise ValueError("지원하지 않는 작업 도구입니다.")


WORK_TOOLS = [
    dict(type="function", name="read_work_file", description="Read a file excerpt. Use find to locate an exact symbol or text, or offset to continue at the reported character position.",
         inputSchema={**wf.obj(path=wf.STR,find=wf.STR,offset={"type":"integer"}),"required":["path"]}),
    dict(type="function", name="check_work_edits", description="Apply candidate edits to a disposable copy and run available checks. Return the identical or corrected edits in the final response.", inputSchema=wf.obj(files=wf.IMPLEMENT["properties"]["files"])),
]

REPLACE_TEXT = dict(type="function",name="replace_work_text",
    description="Save small edits to an existing source file without repeating it. Supply ordered exact before/after pairs. Each nonempty before must occur exactly once after prior replacements. All changes save together or none do. Read the current excerpt first.",
    inputSchema=wf.obj(path=wf.STR,changes=wf.arr(wf.obj(before=wf.STR,after=wf.STR))))

CHECKPOINT_TOOLS = [WORK_TOOLS[0],
    dict(type="function", name="write_work_file",
         description="Durably save one complete source file or deletion to this milestone draft immediately. It is readable and survives interruption. For delete use empty content.",
         inputSchema=wf.IMPLEMENT["properties"]["files"]["items"]),
    {**WORK_TOOLS[1], "description":"Check the saved draft with files: []. Any supplied edits are saved to the draft before checking."},
]

ENVIRONMENT_TOOL = dict(type="function", name="request_system_environment",
    description="Use project_python to check the saved source and prepare missing declared PyPI packages in its job environment. For a shared runtime request, explain the impact. For manual OS changes also supply systemChange, naming the shared resource and operation that need user approval.",
    inputSchema={**wf.obj(runtime={"type":"string","enum":["project_python",*test_packages.SYSTEM_TOOLS,"manual"]},
                          reason=wf.STR, systemChange=wf.STR), "required":["runtime","reason"]})
WORK_TOOLS.append(ENVIRONMENT_TOOL)
CHECKPOINT_TOOLS.append(ENVIRONMENT_TOOL)
