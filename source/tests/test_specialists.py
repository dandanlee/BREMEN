import base64
import io
import json
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

from office import accounts, artifacts, originals, specialists, test_packages, workflow as wf
from office.codex_runtime import Session, partial_text
from office.desktop import Bridge
from historical_office import HistoricalOffice as Office
from office.provider import ModelProvider
from test_office import ScriptedProvider, approve, reports, wait_for, write


class SpecialistTests(unittest.TestCase):
    def test_pytest_discovery_keeps_unittest_projects_on_their_runner(self):
        simple={"tests/test_math.py":"import unittest\nclass Tests(unittest.TestCase):\n    def test_x(self): pass"}
        self.assertFalse(specialists.uses_pytest(simple))
        for files in ({"math_test.py":"def test_two(): pass"},
                      {**simple,"pyproject.toml":"[tool.pytest.ini_options]\ntestpaths=['tests']"}):
            with patch.object(specialists,"_contained_tests",return_value={"status":"pass"}) as runner:
                work=specialists.WorkingCopy(files,[],threading.Event(),lambda *_:None)
                work.checks([])
                self.assertEqual(runner.call_count,1)
                self.assertEqual(runner.call_args.args[1],"pytest")

    def test_pytest_skips_missing_declared_dependency_route_to_package_recovery(self):
        detail = ("SKIPPED [4] tests/test_warehouse.py:129: duckdb 미설치: make setup으로 requirements.txt를 설치하세요\n"
                  "90 passed, 20 skipped, 1 warning in 0.70s")
        specs = "duckdb>=1.0 # mock\nsnowflake-connector-python>=3.6"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"requirements.txt").write_text(specs)
            with patch.object(specialists.sys,"platform","darwin"), patch.object(specialists,"_test_process",side_effect=[(0,""),(0,detail)]):
                result = specialists._contained_tests(root,"pytest",[sys.executable,"-m","pytest"],threading.Event())
        self.assertEqual(result["status"],"runner_error")
        job = {"status":"blocked","files":{}}
        stage = {"paths":[],"retryTests":True,"draft":{"files":[write("requirements.txt",specs)]},"check":[result]}
        job["stages"] = [stage]
        self.assertIs(test_packages.pending(job),stage)
        self.assertEqual(test_packages.requirements(job,stage),["duckdb>=1.0"])
        self.assertIsNone(specialists.pytest_dependency_error(detail, "pytest>=8"))
        self.assertIsNone(specialists.pytest_dependency_error(detail.replace("duckdb 미설치","실계정 미제공"),specs))

    def test_developer_checks_prepare_project_packages_before_returning_to_model(self):
        office = self.office(lambda *_: reports())
        job = office.jobs[office.submit("패키지 검사", search_mode="off")]
        stage = job["stages"][0]
        work = specialists.WorkingCopy({"requirements.txt":"fastapi>=0.1\nhttpx>=0.27",
                                      "test_flow.py":"def test_flow(): pass"}, [], threading.Event(), lambda *_:None,
             prepare_packages=lambda files, rows: office.prepare_work_packages(job, stage, files, rows, office.halt))
        missing = specialists.pytest_dependency_error("SKIPPED [2] tests/test_api.py:10: fastapi·httpx 미설치", work.files["requirements.txt"])
        self.assertEqual(missing["missingPackages"], ["fastapi", "httpx"])
        passed = dict(path="pytest", check="프로젝트 테스트", status="pass", detail="2 passed")
        with patch.object(specialists, "_contained_tests", side_effect=[missing, passed]) as suite, patch.object(test_packages,"install") as install:
            notice = work.tool("request_system_environment", {"runtime":"manual", "reason":"업무 전용 venv에서 pytest를 설치해 주세요."})
            self.assertIn("check_work_edits", notice)
            self.assertIsNone(work.system_request)
            result = json.loads(work.tool("check_work_edits", {"files":[]}))
            self.assertIn(passed, result)
            self.assertEqual(json.loads(work.tool("check_work_edits", {"files":[]})), result)
            self.assertEqual(suite.call_count, 2)
            install.assert_called_once_with(office.directory/"test-envs"/job["id"], ["fastapi>=0.1","httpx>=0.27"])
        work.tool("request_system_environment", {"runtime":"manual", "reason":"실행에 서비스 설정이 필요합니다.",
                                                  "systemChange":"시스템 서비스 설정 변경"})
        self.assertIsNotNone(work.checks([])[0]["systemRequest"])

    def test_checker_errors_and_failed_installs_keep_saved_source_out_of_rewriting(self):
        office = self.office(lambda *_: reports())
        job = office.jobs[office.submit("환경 점검", search_mode="off")]
        stage = job["stages"][0]
        missing = {**specialists.runner_error("pytest","테스트 의존성 누락 · pytest"), "missingPackages":["pytest"]}
        files = {"test_flow.py":"def test_flow(): pass"}
        work = specialists.WorkingCopy(files, [], threading.Event(), lambda *_:None,
             prepare_packages=lambda tree, rows: office.prepare_work_packages(job, stage, tree, rows, office.halt))
        with patch.object(specialists, "_contained_tests", return_value=missing), patch.object(test_packages,"install",side_effect=ValueError("offline")) as install:
            self.assertIn("offline", work.tool("request_system_environment", {"runtime":"project_python", "reason":"pytest"}))
            self.assertIn("runner_error", work.tool("check_work_edits", {"files":[]}))
            install.assert_called_once()
            self.assertEqual(work.files, files)

    def test_only_confirmed_packages_from_saved_draft_can_be_installed(self):
        office=self.office(lambda *_: reports())
        ident=office.submit("테스트 준비",search_mode="off")
        job=office.jobs[ident]
        with office.lock:
            job["status"]="blocked"
            stage=job["stages"][0]
            stage.update(retryTests=True,draft={"files":[write("requirements.txt","fastapi>=0.110,<1\npytest>=8 # tests")]},
                         check=[specialists.runner_error("pytest","테스트 의존성 누락 · pytest")])
        bridge=Bridge(office)
        specs=bridge.request("testPackageList",{"id":ident})
        self.assertEqual(specs,["fastapi>=0.110,<1","pytest>=8"])
        with patch.object(test_packages,"install") as install, patch.object(office,"control") as resume:
            with self.assertRaises(ValueError):
                bridge.request("installTestPackages",{"id":ident,"packages":[]})
            install.assert_not_called()
            install.side_effect=ValueError("offline")
            with self.assertRaisesRegex(ValueError,"offline"):
                bridge.request("installTestPackages",{"id":ident,"packages":specs})
            resume.assert_not_called()
            install.side_effect=None
            bridge.request("installTestPackages",{"id":ident,"packages":specs})
            resume.assert_called_once_with(ident,"resume")
        for spec in ("-r another.txt","--index-url http://other","foo @ file:///tmp/pkg","../project"):
            stage["draft"]["files"][0]["content"]=spec
            with self.assertRaises(ValueError):
                test_packages.requirements(job,stage)

    def office(self, callback):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        office=Office(tmp.name,ScriptedProvider(callback))
        self.addCleanup(office.close)
        return office

    def test_preview_uses_only_top_level_deliverable_text(self):
        self.assertEqual(partial_text('{"items":[{"summary":"내부 자료"}],"report":"첫 본'),"첫 본")
        self.assertEqual(partial_text('{"items":[{"summary":"내부 자료"}'),"")
        self.assertEqual(partial_text('{"report":"one\\ntwo'),"one\ntwo")

    def test_simple_html_and_selected_continuation_reuse_the_actual_file(self):
        calls=[]
        def writer(data,schema,stop):
            calls.append(data)
            self.assertIs(schema,wf.ARTIFACT)
            if len(calls)==1:
                return dict(summary="완성",artifacts=[dict(name="timer.html",content="<main><button>시작</button></main>")])
            self.assertEqual(data["previousArtifacts"][0]["content"],"<main><button>시작</button></main>")
            return dict(summary="점검표",artifacts=[dict(name="점검표.md",content="# 시작 버튼\n키보드로 선택합니다.")])
        office=self.office(writer)
        first=office.send_chat("버튼이 있는 타이머를 HTML로 만들어 주세요",search_mode="off",message_id="simple-html-first")
        wait_for(lambda:office.jobs[first["job"]]["status"]=="done")
        turn=office.conversation(first["thread"])["turns"][0]
        step=turn["nextSteps"][0]
        self.assertEqual(len(calls),1)
        self.assertEqual(step["label"],"화면 점검표 작성")
        next_job=office.send_chat(step["command"],thread=first["thread"],worker=step["worker"],artifact_format=step["format"],
                                 search_mode="off",message_id="simple-html-second")
        wait_for(lambda:office.jobs[next_job["job"]]["status"]=="done")
        self.assertEqual(next_job["thread"],first["thread"])
        self.assertEqual(len(calls),2)

    def test_developer_retests_real_candidate_and_keeps_original_inputs(self):
        attempts=[]
        source={"counter.py":"def count(): return 0\n","tests/test_counter.py":"import unittest\nfrom counter import count\nclass Counter(unittest.TestCase):\n def test_count(self): self.assertEqual(count(),2)\n"}
        def writer(data,schema,stop):
            if schema is wf.REPORT:
                return reports("함수 반환값 변경 기획")
            self.assertIs(schema,wf.IMPLEMENT)
            attempts.append(data)
            n=len(attempts)
            return {**reports("수정"),"files":[write("counter.py",f"def count(): return {n}\n")]}
        office=self.office(writer)
        # CI may itself run inside Seatbelt. Run only this known arithmetic fixture
        # through the real suite/limiter while testing sandbox refusal separately.
        real_popen=subprocess.Popen
        def fixture_process(argv,**kwargs):
            sandbox = argv.index("/usr/bin/sandbox-exec")
            self.assertIn("(deny default)",argv[sandbox+2])
            self.assertNotIn("allow network",argv[sandbox+2])
            return real_popen([*argv[:sandbox],*argv[sandbox+3:]],**kwargs)
        real_is_file=Path.is_file
        with patch("office.specialists.subprocess.Popen",side_effect=fixture_process), patch("office.specialists.sys.platform","darwin"), patch.object(Path,"is_file",lambda p:p==Path("/usr/bin/sandbox-exec") or real_is_file(p)):
            job=office.submit("함수가 2를 반환하도록 수정해 주세요.",source,worker="development",search_mode="off")
            wait_for(lambda:office.jobs[job]["status"] in ("done","blocked","failed"))
        detail=office.detail(job)
        self.assertEqual(detail["status"],"done",detail["error"])
        self.assertEqual(len(attempts),2)
        self.assertIn("AssertionError",attempts[1]["feedback"])
        self.assertEqual(office.jobs[job]["files"]["counter.py"],"def count(): return 2\n")
        self.assertIn("return 0",source["counter.py"])
        self.assertEqual([s["id"] for s in detail["stages"]],["draft-claude","draft-codex","review-claude","review-codex","product-plan","code"])
        self.assertIn("Ran 1 test",detail["result"])
        self.assertIn("프로젝트 테스트 · 통과",detail["result"])
        steps=office.conversation(detail["thread"])["turns"][-1]["nextSteps"]
        self.assertEqual(steps[0]["label"],"경계 조건 테스트")

    def test_explicit_peer_operations_and_no_unrelated_project_file(self):
        seen=[]
        def writer(data,schema,stop):
            seen.append(data)
            if schema is wf.REVIEW:
                return approve()
            self.assertIs(schema,wf.REPORT)
            facts=data["logObservations"][0]
            self.assertEqual(facts["byDay"]["2026-11-24"]["ERROR"],1)
            return reports("첨부 로그에서 오류 1건을 확인했습니다.")
        office=self.office(writer)
        ident=office.submit("첨부 로그에서 영향 범위를 분석하고 독립 검토해 주세요.",{"api.log":"2026-11-24 09:12 ERROR timeout\n"},worker="operations",search_mode="off")
        wait_for(lambda:office.jobs[ident]["status"]=="done")
        self.assertEqual([d["role"] for d in seen],["author","reviewer"])
        self.assertEqual(office.jobs[ident]["stages"][0]["validation"],"peer")
        turn=office.conversation(office.jobs[ident]["thread"])["turns"][-1]
        checks=turn["nextSteps"]
        self.assertEqual(checks[0]["worker"],"document")
        self.assertEqual(len(seen),2)
        self.assertNotIn(checks[0],specialists.next_steps(office.jobs[ident],{checks[0]["command"]}))

    def test_document_edits_keep_template_and_prior_version_through_normal_chat(self):
        source=artifacts.prepare([{"name":"기획.pptx","content":"# 출시 계획\n담당자는 민재입니다.\n# 운영\n매일 점검합니다."}],["pptx"])[0]
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"기획.pptx";path.write_bytes(base64.b64decode(source["data"]))
            raw=path.read_bytes();words=["민재","지민","유진"]
            def edit(data,schema,stop):
                self.assertIs(schema,wf.ORIGINAL_EDIT)
                n=1 if "지민으로" in data["command"] else 2
                key=next(k for k,v in data["originalParagraphs"].items() if words[n-1] in v)
                return dict(summary="담당자 수정",edits=[dict(block=key,before=words[n-1],after=words[n])])
            office=self.office(edit);bridge=Bridge(office)
            picked=bridge.request("import",{"paths":[str(path)]})
            first=bridge.request("chatSend",dict(command="담당자를 지민으로",attachment=picked["key"],worker="original",searchMode="off",messageId="edit-native-ppt-1"))
            wait_for(lambda:office.jobs[first["job"]]["status"]=="done")
            second=bridge.request("chatSend",dict(command="담당자를 유진으로",thread=first["thread"],worker="original",searchMode="off",messageId="edit-native-ppt-2"))
            wait_for(lambda:office.jobs[second["job"]]["status"]=="done")
            self.assertEqual(raw,path.read_bytes())
            with zipfile.ZipFile(io.BytesIO(raw)) as old:
                for n,job in enumerate((first,second),1):
                    result=bridge.request("artifactData",dict(id=job["job"],name="기획.pptx"))
                    data=base64.b64decode(result["data"])
                    with zipfile.ZipFile(io.BytesIO(data)) as z:
                        self.assertEqual(set(old.namelist()),set(z.namelist()))
                        self.assertEqual([k for k in old.namelist() if old.read(k)!=z.read(k)],["ppt/slides/slide1.xml"])
                    self.assertIn(words[n]," ".join(originals.inventory(data,"기획.pptx").values()))
            completed=office.conversation(first["thread"])["turns"][-1]
            self.assertEqual(completed["nextSteps"][0]["action"],"compare")
            self.assertIn("유진",office.jobs[second["job"]]["files"]["기획.pptx.txt"])
            self.assertNotIn("민재",office.jobs[second["job"]]["files"]["기획.pptx.txt"])
            following=office.previous_artifacts({"parent":second["job"],"command":"발표 멘트"})
            self.assertIn("유진",following[0]["content"])

    def test_missing_test_runner_is_reported_and_offers_action_without_an_extra_model_call(self):
        calls=[]
        def writer(data,schema,stop):
            if schema is wf.REPORT:
                return reports("구문 수정 기획")
            calls.append(data["role"])
            return {**reports("구문 수정"),"files":[write("sample.py","VALUE = 2\n")]}
        office=self.office(writer)
        files={"sample.py":"VALUE = 1\n","test_sample.py":"import unittest\n"}
        with patch("office.specialists.sys.platform","linux"):
            job=office.submit("값을 2로 수정해 주세요.",files,search_mode="off")
            wait_for(lambda:office.jobs[job]["status"]=="done")
        turn=office.conversation(office.jobs[job]["thread"])["turns"][0]
        self.assertIn("프로젝트 테스트 · 미실행",turn["result"])
        self.assertEqual(turn["nextSteps"][0]["label"],"미실행 테스트 보완")
        self.assertEqual(calls,["author"])

    def test_venv_profile_includes_its_own_base_stdlib(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            base=root/"conda"
            stdlib=base/"lib/python3.14"
            (stdlib/"encodings").mkdir(parents=True)
            (stdlib/"encodings/__init__.py").touch()
            env=root/"job env"
            (env/"bin").mkdir(parents=True)
            launcher=env/"bin/python"
            launcher.touch()
            (env/"pyvenv.cfg").write_text(f"home = {base}/bin\nversion = 3.14.6\n")
            real_is_file=Path.is_file
            with patch.object(specialists.sys,"platform","darwin"),patch.object(Path,"is_file",lambda p:p==Path("/usr/bin/sandbox-exec") or real_is_file(p)),patch.object(specialists,"_test_process",side_effect=[(0,""),(0,"Ran 1 test")]) as run:
                result=specialists._contained_tests(root/"work","unittest",[str(launcher),"-m","unittest"],threading.Event())
            self.assertEqual(result["status"],"pass")
            for call in run.call_args_list:
                cmd=call.args[1]
                self.assertEqual(cmd[8],str(launcher))
                self.assertIn('(subpath "'+str(stdlib)+'")',cmd[7])
                self.assertNotIn('(subpath "'+str(base)+'")',cmd[7])
                timezone = Path("/usr/share/zoneinfo").resolve()
                if str(timezone).startswith("/private/var/db/timezone/"):
                    self.assertIn('(subpath "'+str(timezone)+'")', cmd[7])
                    self.assertNotIn('(subpath "/private/var/db")', cmd[7])
                self.assertIn('(literal "/private/etc/apache2/mime.types" "/private/etc/mime.types")', cmd[7])
                self.assertNotIn('(subpath "/private/etc")', cmd[7])
                self.assertNotIn("allow network",cmd[7])
                self.assertIn('(allow file-write-data (literal "/dev/null"))', cmd[7])

    def test_sandbox_startup_crash_and_suite_failure_have_distinct_outcomes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            argv = [sys.executable,"-I","-B","-m","unittest"]
            real_is_file=Path.is_file
            with patch.object(specialists.sys,"platform","darwin"), patch.object(Path,"is_file",lambda p:p==Path("/usr/bin/sandbox-exec") or real_is_file(p)):
                with patch.object(specialists,"_test_process",return_value=(-6,"SIGABRT")) as launch:
                    crash = specialists._contained_tests(root,"unittest",argv,threading.Event())
                    self.assertEqual(crash["status"],"runner_error")
                    self.assertIn("SIGABRT",crash["detail"])
                    self.assertEqual(launch.call_count,1)
                    self.assertIn("dyld-support.sb",launch.call_args.args[1][7])
                with patch.object(specialists,"_test_process",side_effect=[(0,""),(1,"AssertionError")]):
                    failure = specialists._contained_tests(root,"unittest",argv,threading.Event())
                    self.assertEqual(failure["status"],"fail")
                for trace, expected in [
                    ("INTERNALERROR> _pytest/logging.py\nINTERNALERROR> PermissionError: [Errno 1] Operation not permitted: '/dev/null'", "runner_error"),
                    ("INTERNALERROR> conftest.py RuntimeError: project plugin failed", "fail")]:
                    with patch.object(specialists, "_test_process", side_effect=[(0,""), (3,trace)]):
                        self.assertEqual(specialists._contained_tests(root,"pytest",argv,threading.Event())["status"], expected)
                for code,detail,status in [
                    (0,"Ran 11 tests\nOK (skipped=10)\nBREMEN_DEPENDENCY: requirements.txt 설치 필요 (fastapi)","runner_error"),
                    (0,"Ran 11 tests\nOK (skipped=2)","skipped"),
                    (1,"ModuleNotFoundError: No module named 'pytest'","runner_error"),
                    (1,"ModuleNotFoundError: No module named 'app.settings'","fail")]:
                    with patch.object(specialists,"_test_process",side_effect=[(0,""),(code,detail)]):
                        self.assertEqual(specialists._contained_tests(root,"unittest",argv,threading.Event())["status"],status)

    def test_subscription_runtime_blocks_before_inference_and_streams_tool_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);called=root/"methods";exe=root/"codex"
            fixture=r'''import json,os,sys
def send(**data): print(json.dumps(data),flush=True)
for line in sys.stdin:
 req=json.loads(line);method=req.get("method");i=req.get("id");p=req.get("params",{})
 if method:
  with open(os.environ["BREMEN_METHODS"],"a") as trace:trace.write(method+"\n")
 if method=="initialize":send(id=i,result={})
 elif method=="config/read":send(id=i,result={"config":{}})
 elif method=="account/read":send(id=i,result={"account":{"type":"chatgpt"}})
 elif method=="account/rateLimits/read":send(id=i,result={"rateLimits":{"planType":"pro","primary":{"windowDurationMins":300,"usedPercent":int(os.getenv("BREMEN_QUOTA","1"))},"credits":{"hasCredits":False,"unlimited":False}}})
 elif method=="thread/start":
  assert p["ephemeral"] and p["approvalPolicy"]=="never" and [v["name"] for v in p["dynamicTools"]]==["read_work_file","check_work_edits","request_system_environment"]
  send(id=i,result={"thread":{"id":"local"}})
 elif method=="turn/start":
  assert p["outputSchema"]["type"]=="object"
  send(id=i,result={"turn":{"id":"t"}})
  send(id=101,method="item/tool/call",params={"threadId":"local","tool":"read_work_file","arguments":{"path":"file.py"}})
 elif i==101 and not method:
  assert req["result"]["contentItems"][0]["text"]=="x=1"
  raw=json.dumps({"summary":"done","report":"updated","disposition":"pass","files":[]})
  send(method="item/agentMessage/delta",params={"threadId":"local","delta":raw})
  send(method="item/completed",params={"threadId":"local","item":{"type":"agentMessage","text":raw}})
  send(method="thread/tokenUsage/updated",params={"threadId":"local","tokenUsage":{"total":{"inputTokens":12,"outputTokens":3}}})
  send(method="turn/completed",params={"threadId":"local","turn":{"status":"completed"}})
 elif method=="thread/unsubscribe":send(id=i,result={})
'''
            exe.write_text("#!"+sys.executable+"\n"+fixture);exe.chmod(0o700)
            events=[];stop=threading.Event()
            def progress(*parts):events.append(parts)
            work=specialists.WorkingCopy({"file.py":"x=1"},[],stop,progress)
            profile={"kind":"codex","directory":tmp}
            with patch.object(accounts,"binary",return_value=str(exe)),patch.dict(os.environ,BREMEN_METHODS=str(called)):
                provider=ModelProvider()
                try:
                    args=(profile,"test","low","edit",{"files":work.files},wf.IMPLEMENT,stop,progress,work)
                    for _ in range(2):
                        from historical_office import code_call
                        answer,usage=code_call(profile,provider.specialist,*args)
                        self.assertEqual((answer["summary"],usage["input"]),("done",12))
                    methods=called.read_text().splitlines()
                    self.assertEqual(methods.count("initialize"),1)
                    self.assertEqual(methods.count("account/rateLimits/read"),2)
                    self.assertIn(("응답 작성 중","updated"),events)
                    with patch.dict(os.environ,BREMEN_QUOTA="100"):
                        another=Session(profile)
                        try:
                            with self.assertRaises(accounts.SubscriptionError):
                                code_call(profile,another.run,"test","low","edit",{"files":work.files},wf.IMPLEMENT,stop,progress,work)
                        finally:another.close()
                    self.assertEqual(called.read_text().splitlines().count("turn/start"),2)
                finally:provider.close()

    def test_old_metered_routes_cannot_start_a_worker_or_contact_a_provider(self):
        provider=ModelProvider()
        self.addCleanup(provider.close)
        for kind in ("api","claude-api","gemini-api"):
            profile={"id":"old","kind":kind,"allowMeteredApi":True,"keychainSlot":"archived"}
            args=(profile,"m","auto","규칙",{},wf.REVIEW,threading.Event())
            with patch.dict(os.environ,OPENAI_API_KEY="sample",GEMINI_API_KEY="sample",ANTHROPIC_API_KEY="sample"), \
                 patch("urllib.request.urlopen") as wire, patch.object(provider.workers,"lease") as lease:
                with self.assertRaises(accounts.SubscriptionError):provider.invoke(*args)
                with self.assertRaises(accounts.SubscriptionError):provider.call(*args,runtime=(print,None))
                with self.assertRaises(accounts.SubscriptionError):provider.specialist(*args,progress=lambda *_:None)
                with self.assertRaises(accounts.SubscriptionError):provider.research(profile,"m","auto","자료 확인","",args[-1])
                wire.assert_not_called()
                lease.assert_not_called()
