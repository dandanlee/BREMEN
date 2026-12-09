import argparse
import base64
import json
import os
import shlex
import sqlite3
import sys
import tempfile
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .engine import Office, uid
from . import work_transfer, chatgpt_plan, project_folders
from .files import export_zip, import_sources, check_tree, safe_path, MAX_FILE, EXTENSIONS, SPECIAL
from . import screen_review, documents, originals, specialists, test_packages
from .connectors import DataConnections
from .provider import AgentError, clean_error, connection
from .retrieval import public_url, answer_links
from . import accounts, artifacts, backup, development_handoff, development_team, maintenance, service_status
from .files import merge_edits
if os.name=="nt":
    from .windows import TerminalHub
else:
    from .terminals import TerminalHub
from .skills import discover, read_skill


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


TERMINAL_METHODS = {"terminalCreate", "terminalInput", "terminalPoll", "terminalResize", "terminalClose"}
DATA_IO = {"dataBrowse","dataColumns","dataPreview","dataInstallOracle","dataSave","dataRemove","mcpProbe","mcpSave","mcpManage","profileLogout","installTestPackages","checkSavedDraft"}


class Bridge:
    def __init__(self, office, terminal_ready=None, *, poll_accounts=True):
        self.office = office
        self.folder_choices = {}
        self.imports = {}
        self.originals = {}
        self.connections = DataConnections(office)
        self.data_previews = {}
        self.import_sources_by_key = {}
        self.skill_previews, self.discovered = {}, {}
        self.poll_accounts = poll_accounts
        self.auth = connection() if poll_accounts else {}
        self.terminals = TerminalHub(office, terminal_ready)
        self.polling, self.last_poll = set(), {}
        self.auth_changed = {}
        self.installing_test_packages = set()
        self.checking_saved_drafts = set()

    def import_paths(self, paths, previous=None):
        incoming, skipped=import_sources(paths)
        selected=[Path(path) for path in paths]
        editable=[p for p in selected if p.suffix.lower() in originals.SUPPORTED and p.name+".txt" in incoming]
        original=None
        if len(editable)==1 and not editable[0].is_symlink() and editable[0].is_file():
            original=(editable[0].name,originals.read_selected(editable[0]))
        with self.office.lock:
            if previous and previous not in self.imports:
                raise ValueError("기존 첨부가 변경되었습니다. 파일을 다시 놓아 주세요.")
            merged=dict(self.imports.get(previous,{}))
            current=self.originals.get(previous)
            if original and current and original[0]==current[0] and original[1]!=current[1]:
                raise ValueError("다른 내용의 같은 이름 파일이 이미 첨부되어 있습니다. "+original[0])
            for name,body in incoming.items():
                if name in merged and merged[name]!=body:
                    raise ValueError("다른 내용의 같은 이름 파일이 이미 첨부되어 있습니다. "+name)
                merged[name]=body
            check_tree(merged)
            key=previous or uid()
            self.imports[key]=merged
            candidate=original or current
            if candidate and sum(n.lower().endswith((".pptx.txt",".docx.txt")) for n in merged)==1:
                self.originals[key]=candidate
            else:
                self.originals.pop(key,None)
            return {"key":key,"files":sorted(merged),"skipped":skipped,"dataSources":self.import_sources_by_key.get(key,[])}

    def import_dropped_file(self, params):
        name=safe_path(params["name"])
        if Path(name).name!=name:
            raise ValueError("놓은 파일의 이름을 확인해 주세요.")
        ext=Path(name).suffix.lower()
        if ext not in EXTENSIONS | documents.FORMATS and name not in SPECIAL:
            raise ValueError(f"{name} · 지원하지 않는 파일 형식입니다.")
        limit=documents.MAX_INPUT if ext in documents.FORMATS else MAX_FILE
        content=params["content"]
        if not isinstance(content,str) or len(content)>4*((limit+2)//3):
            raise ValueError(f"{name} 파일이 첨부 용량 한도를 넘습니다.")
        raw=base64.b64decode(content,validate=True)
        if len(raw)>limit:
            raise ValueError(f"{name} 파일이 첨부 용량 한도를 넘습니다.")
        with tempfile.TemporaryDirectory(prefix="bremen-drop-") as directory:
            file=Path(directory)/name
            file.write_bytes(raw)
            return self.import_paths([file],params.get("attachment"))

    def refresh(self, ident=None, force=False):
        o = self.office
        def inspect(key, p, generation):
            try:
                view = accounts.inspect_profile(p)
                with o.lock:
                    if not o.halt.is_set() and self.auth_changed.get(key)==generation:
                        o.health[key] = view
                        if p["kind"]=="ollama" and view.get("models"):
                            stored=o.profiles[key]
                            fitted={tier:model if model in view["models"] else view["models"][0] for tier,model in stored["models"].items()}
                            if fitted!=stored["models"]:
                                stored.update(models=fitted,efforts=dict.fromkeys(fitted,"auto"))
                                o.save(meta="profiles")
                                if o.settings["provider"]==key:
                                    o.settings["models"]=dict(fitted)
                                    o.save(meta="settings")
                        o.rev += 1
            finally:
                with o.lock:
                    self.polling.discard(key)
        with o.lock:
            for key in ([ident] if ident else [k for k in o.profiles if o.available_account(k)]+list(o.login_profiles())):
                profile = o.connection_profile(key)
                if profile["kind"]=="chatgpt":
                    # Only offer a way to disconnect the archived login. Never refresh it remotely.
                    if key not in o.health or force:
                        o.health[key]={"retained":chatgpt_plan.inspect(profile)["state"]=="ready"}
                        o.rev+=1
                    continue
                changed = self.auth_changed.get(key)
                interval = 5 if changed and time.monotonic()-changed < 300 else 180
                if key in self.polling or (not force and time.monotonic()-self.last_poll.get(key,-1000)<interval):
                    continue
                self.polling.add(key)
                self.last_poll[key] = time.monotonic()
                threading.Thread(target=inspect,args=(key,profile,changed),daemon=True).start()

    def request(self, name, p):
        o = self.office
        if name in ("screenInfo","screenPrototype","screenStore","screenVerdict"):
            return screen_review.request(o,name,p)
        if name in ("officeBackup","officeRestore"):
            with o.lock:
                if name=="officeBackup":
                    backup.export(o.db,Path(p["path"]),o.directory)
                else:
                    backup.stage(Path(p["path"]),o.directory)
            return True
        if name in TERMINAL_METHODS:
            return self.terminals.request(name,p)
        if name == "serviceStatus":
            return service_status.inventory(o,p.get("thread"))
        if name == "dataList":
            return self.connections.list()
        if name == "dataSave":
            return self.connections.save(p)
        if name == "dataRemove":
            return self.connections.remove(p["id"])
        if name == "dataBrowse":
            return self.connections.browse(p["id"],p.get("folder"),p.get("search",""),p.get("after",""))
        if name == "dataColumns":
            return self.connections.columns(p["id"],p["key"])
        if name == "dataInstallOracle":
            return self.connections.install_oracle()
        if name == "dataPreview":
            with o.lock:
                record=o.connections.get(p["id"])
                if not record:raise ValueError("연결을 다시 선택해 주세요.")
                source={"service":service_status.SERVICES[record["kind"]],"name":record["name"]}
            files,preview=self.connections.preview(p)
            key=uid()
            with o.lock:
                if len(self.data_previews)>=16:self.data_previews.pop(next(iter(self.data_previews)))
                if o.connections.get(p["id"]) is not record:raise ValueError("연결이 변경되었습니다. 다시 조회해 주세요.")
                self.data_previews[key]=(files,source)
            return {**preview,"token":key}
        if name in ("dataAttach","dataDiscard"):
            with o.lock:
                if name=="dataDiscard":
                    self.data_previews.pop(p["token"],None)
                    return True
                selected=self.data_previews.get(p["token"])
                if selected is None:raise ValueError("미리보기를 다시 조회해 주세요.")
                files,source=selected
                old=p.get("attachment")
                if old and old not in self.imports:raise ValueError("기존 첨부를 다시 선택해 주세요.")
                merged=dict(self.imports.get(old,{}))
                for filename,body in files.items():
                    path=Path(filename);candidate=filename;i=2
                    while candidate in merged and merged[candidate]!=body:
                        candidate=str(path.with_name(path.stem+"_"+str(i)+path.suffix));i+=1
                    merged[candidate]=body
                check_tree(merged)
                key=uid();self.imports[key]=merged
                self.data_previews.pop(p["token"]);self.imports.pop(old,None)
                sources=self.import_sources_by_key.pop(old,[])
                if source not in sources:sources.append(source)
                self.import_sources_by_key[key]=sources
                if old in self.originals:
                    self.originals[key]=self.originals.pop(old)
                return {"key":key,"files":sorted(merged),"skipped":0,"dataSources":sources}
        if name=="workReceive":
            with o.lock:
                job=o.jobs.get(p.get("id"))
                if not job or not job.get("workTransfer"):
                    raise ValueError("Work 요청을 찾지 못했습니다.")
                return work_transfer.receive(o,job,p.get("text"),"paste")
        if name == "snapshot":
            if self.poll_accounts:
                self.refresh()
            with o.lock:
                if p.get("since") == o.rev:
                    if p.get("withCapacity"):
                        limit,reason = o.capacity()
                        return dict(unchanged=True,capacity=limit,reason=reason)
                    return {"unchanged": True}
                return {**o.snapshot(), "auth": self.auth}
        if name == "connection":
            self.auth = connection()
            self.refresh(force=True)
            with o.lock:
                o.rev += 1
            return self.auth
        if name == "personalInstructions":
            o.set_personal_instructions(p)
        elif name == "configure":
            o.configure(p)
        elif name == "dockOrder":
            return o.set_dock_order(p["kind"], p["order"])
        elif name == "dockCollapsed":
            return o.set_dock_collapsed(p["card"], p["collapsed"])
        elif name == "profileSave":
            key = o.save_profile(p.get("id"),p["kind"],p["label"],p.get("models"),p.get("efforts"),
                                 p.get("service"),p.get("taskPreferences"))
            self.refresh(key,True)
            return key
        elif name == "profileRefresh":
            self.refresh(p.get("account"),True)
        elif name == "openConsole":
            thread = p.get("thread")
            if thread:
                o.conversation(thread)
            directory = o.directory/"launchers"
            directory.mkdir(exist_ok=True,mode=0o700)
            path = directory/((thread or "new")+"-console.command")
            args = [sys.executable,"-B","-m","office.console","--data",str(o.directory)]
            if thread:
                args.extend(["--session",thread])
            path.write_text("#!/bin/sh\ncd "+shlex.quote(str(Path(__file__).resolve().parents[1]))+" || exit 1\nexec "+shlex.join(args)+"\n")
            path.chmod(0o700)
            return str(path)
        elif name in ("planUsage","planConfirm"):
            raise ValueError("GPT 구독 상태는 요청 전에 자동 확인합니다. 계정 연결에서 상태를 새로고침해 주세요.")
        elif name in ("profileLogin","profileLogout"):
            with o.lock:
                profile = o.connection_profile(p["account"])
            kind = profile["kind"]
            if kind not in accounts.SINGLE_LOGIN:accounts.require_enabled(kind)
            if kind=="chatgpt":
                if name=="profileLogin":
                    raise ValueError("계정 연결에서 GPT를 선택해 주세요.")
                try:
                    chatgpt_plan.logout(profile)
                finally:
                    with o.lock:
                        key=profile["id"]
                        self.auth_changed[key]=time.monotonic()
                        self.last_poll.pop(key,None)
                        o.health[key]={"retained":chatgpt_plan.inspect(profile)["state"]=="ready"}
                        o.rev+=1
                return True
            if kind=="gemini" and profile.get("isolated"):
                raise ValueError("Google 개인 로그인은 기본 Gemini 연결에서 진행해 주세요.")
            exe = accounts.login_binary(kind)
            if not exe:
                raise ValueError("이 공급자의 공식 CLI를 먼저 설치해 주세요.")
            logout = name == "profileLogout"
            key = profile["id"]
            with o.lock:
                self.auth_changed[key] = time.monotonic()
                self.last_poll.pop(key,None)
            env = accounts.environment(profile)
            if logout and kind in ("codex","claude","cursor"):
                flags = {"codex":["logout"], "claude":["auth","logout"], "cursor":["logout"]}[kind]
                env.pop("CURSOR_API_KEY",None)
                with tempfile.TemporaryDirectory(prefix="office-logout-") as work:
                    result = subprocess.run([exe,*flags],cwd=work,env=env,stdin=subprocess.DEVNULL,
                                            capture_output=True,timeout=20)
                if result.returncode:
                    raise ValueError("공식 CLI에서 로그아웃을 완료하지 못했습니다. 연결 상태를 다시 확인해 주세요.")
                with o.lock:
                    self.auth_changed[key] = time.monotonic()
                    o.health[key] = dict(state="signed-out",checked=int(time.time()),windows=[])
                    o.rev += 1
                return True
            # Login exits without starting an interactive model session.
            google_args=["--settings",'{"useG1Credits":false}'] if logout else ["acp","--login"]
            if os.name=="nt":
                if kind not in ("codex","claude","gemini","cursor"):
                    raise ValueError("이 연결은 Windows에서 지원되지 않습니다.")
                flags={"codex":[*accounts.CODEX_SUBSCRIPTION_ARGS,"login"],"claude":["auth","login","--claudeai"],"gemini":google_args,"cursor":["login"]}[kind]
                subprocess.Popen([exe,*flags],cwd=o.directory,env=env,creationflags=subprocess.CREATE_NEW_CONSOLE)
                return True
            directory = o.directory/"launchers"
            directory.mkdir(exist_ok=True,mode=0o700)
            path = directory/(key+("-logout.command" if logout else "-login.command"))
            args = ["/usr/bin/env"]
            for key in accounts.SUBSCRIPTION_ENV_KEYS:
                args.extend(["-u",key])
            for key in (accounts.HOME_KEYS.get(kind),"CLAUDE_CODE_DISABLE_FAST_MODE","DISABLE_EXTRA_USAGE_COMMAND"):
                if key in env:
                    args.append(key+"="+env[key])
            args.extend([exe]+{"codex":[*accounts.CODEX_SUBSCRIPTION_ARGS,"login"],
                               "claude":["auth","login","--claudeai"],"gemini":google_args,"cursor":["login"],"antigravity":[]}[kind])
            note = "printf '%s\\n' '공식 CLI가 열리면 /logout 을 입력해 로그아웃하세요.'\n" if logout else ""
            if kind=="gemini" and not logout:
                note="printf '%s\\n' '개인 Google 계정으로 로그인한 뒤 브레멘으로 돌아오세요. Cloud 결제는 선택하지 마세요.'\n"
            path.write_text("#!/bin/sh\ncd "+shlex.quote(str(directory))+" || exit 1\n"+note+"exec "+shlex.join(args)+"\n")
            path.chmod(0o700)
            return str(path)
        elif name == "detail":
            return o.detail(p["id"])
        elif name == "recordReview":
            if "inspection" in p:
                o.record_inspection(p["id"], p["inspection"], p.get("previousVersion"))
            else:
                o.record_review(p["id"], p["verdict"], p.get("previous"))
            return True
        elif name == "conversation":
            return o.conversation(p["id"])
        elif name == "useAllAnswers":
            return o.use_all_answers(p["thread"],p["batch"])
        elif name == "publishComparison":
            return o.publish_comparison(p["thread"],p["job"])
        elif name == "selectAnswer":
            return o.select_answer(p["thread"], p["job"], p.get("note", ""))
        elif name == "workRoleSave":
            from .roles import save_profile
            return save_profile(o,p.get("target"),p.get("name"),p.get("description"),p.get("previous"))
        elif name == "roleSkills":
            from .roles import set_skills
            return set_skills(o,p["target"],p["skills"],p["previous"],p.get("defaults"),p.get("previousDefaults"))
        elif name == "writeSkill":
            from .skills import written_skill
            spec=written_skill(p.get("name"),p.get("description"),p.get("instructions"))
            with o.lock:
                if spec["id"] in o.skills:raise ValueError("같은 이름의 스킬이 있습니다. 다른 이름을 입력해 주세요.")
                return o.register_skill(spec,"auto")
        elif name == "mcpList":
            return o.mcp.public(full=True)
        elif name == "mcpProbe":
            return o.mcp.probe(p)
        elif name == "mcpSave":
            return o.mcp.save(p)
        elif name == "mcpManage":
            return o.mcp.manage(p)
        elif name == "mcpDecision":
            return o.mcp.decide(p["id"],p.get("allow"))
        elif name == "nativeProjectFolder":
            # Only native pickers can send this message. The web view gets an opaque ticket.
            choice=project_folders.pick(o.directory,p["path"])
            key=uid()
            self.folder_choices={key:choice}
            return dict(key=key,path=choice["path"])
        elif name == "projectManage":
            return o.manage_project(p["id"], p["action"])
        elif name == "projectGet":
            return o.project_settings(p["id"])
        elif name == "projectSave":
            key = p.get("attachment")
            if key and key not in self.imports:
                raise ValueError("프로젝트 자료를 다시 선택해 주세요.")
            ticket=p.get("folderChoice")
            folder=None if ticket is None else False if ticket is False else self.folder_choices.get(ticket)
            if ticket is not None and folder is None:raise ValueError("프로젝트 폴더를 다시 선택해 주세요.")
            result = o.save_project(p.get("id"), p["name"], p.get("instructions", ""), p.get("skills", []),
                                    self.imports.get(key), p.get("removedFiles", []), p.get("autonomy"), p.get("fileReview"),p.get("fileAccess"),p.get("expertTeam"),p.get("defaultRole"),folder,p.get("workPreferences"))
            if ticket:self.folder_choices.pop(ticket,None)
            self.imports.pop(key, None)
            self.originals.pop(key, None)
            self.import_sources_by_key.pop(key,None)
            return result
        elif name == "moveThread":
            o.move_thread(p["thread"], p.get("project"))
        elif name == "threadManage":
            return o.manage_thread(p["thread"], p["action"], p.get("title"))
        elif name == "defaultSkillGet":
            with o.lock:
                return o.skill_spec(p["id"], "builtin")
        elif name in ("skillEditGet", "skillUpdate"):
            return o.edit_skill(p, save=name == "skillUpdate")
        elif name == "discoverSkills":
            self.discovered = discover()
            return sorted([info for _, info in self.discovered.values()], key=lambda info: (info["name"].casefold(), info["origin"]))
        elif name in ("previewSkillFile", "previewInstalledSkill"):
            path = p["path"] if name == "previewSkillFile" else self.discovered[p["token"]][0].parent
            spec = read_skill(path)
            key = uid()
            self.skill_previews[key] = spec
            registered = o.skills.get(spec["id"], {})
            return dict(key=key, name=spec["name"], description=spec["description"], references=sorted(spec["references"]),
                        omitted=spec["omitted"], group=registered.get("group", "auto"), existing=bool(registered))
        elif name == "cancelSkillPreview":
            self.skill_previews.pop(p.get("key"), None)
        elif name == "registerSkill":
            key = p["key"]
            result = o.register_skill(self.skill_previews[key], p.get("group", "auto"))
            self.skill_previews.pop(key)
            return result
        elif name == "skillGroup":
            with o.lock:
                return o.register_skill(o.skills[p["id"]], p["group"])
        elif name == "import":
            return self.import_paths(p["paths"],p.get("attachment"))
        elif name == "importDroppedFile":
            return self.import_dropped_file(p)
        elif name == "discardImport":
            self.imports.pop(p.get("key"), None)
            self.originals.pop(p.get("key"), None)
            self.import_sources_by_key.pop(p.get("key"),None)
        elif name in ("submit", "chatSend", "primarySend"):
            key = p.get("attachment")
            with o.lock:
                if key and key not in self.imports:
                    duplicate = name in ("chatSend", "primarySend") and any(j.get("messageId") == p.get("messageId") and
                                                          j.get("messageId") for j in o.jobs.values())
                    if not duplicate:
                        raise ValueError("첨부 파일을 다시 선택해 주세요.")
                if name in ("chatSend", "primarySend"):
                    result = o.send_chat(p["command"], self.imports.get(key), p.get("thread"), p.get("messageId"),
                                         p.get("sourceJob"), project=p.get("project"), skills=p.get("skills", []),
                                         search_mode=p.get("searchMode", "auto"),account=p.get("account"),channel=p.get("channel","chat"),
                                         artifact_format=p.get("artifactFormat","auto"),project_files=p.get("projectFiles",()),
                                         worker=p.get("worker","auto"), original=self.originals.get(key),assignee=p.get("assignee"),mcp_servers=p.get("mcpServers"),data_sources=self.import_sources_by_key.get(key,()),ppt_style=p.get("pptStyle","auto"),ppt_designer=p.get("pptDesigner"),
                                         mode=p.get("mode"), compare=p.get("compare"), action=p.get("flowAction","draft"), target=p.get("target"),work_role=p.get("workRole"),codex_only=p.get("codexOnly",False),primary=name == "primarySend",scope=p.get("scope","general"),support_mode=p.get("support","off"),milestone_review=p.get("milestoneReview","off"),screen_plan=p.get("screenPlan","off"),design_guides=p.get("designGuides","auto"),delivery=p.get("delivery"),
                                         compare_accounts=p.get("compareAccounts"),debate_account=p.get("debateAccount"),review_account=p.get("reviewAccount"),isolated_review=p.get("isolatedReview",False),public_query=p.get("publicQuery",""),edit_permission=p.get("editPermission","auto"),use_folder=p.get("useFolder"))
                else:
                    result = o.submit(p["command"], self.imports.get(key), parent=p.get("parent"), artifact_format=p.get("artifactFormat","auto"),worker=p.get("worker","auto"),original=self.originals.get(key),assignee=p.get("assignee"),mcp_servers=p.get("mcpServers"),data_sources=self.import_sources_by_key.get(key,()),ppt_style=p.get("pptStyle","auto"),ppt_designer=p.get("pptDesigner"))
                self.imports.pop(key, None)
                self.originals.pop(key,None)
                self.import_sources_by_key.pop(key,None)
                return result
        elif name == "checkSavedDraft":
            ident = p["id"]
            with o.lock:
                job = o.jobs[ident]
                o.require_visible_thread(job["thread"])
                draft = development_team.stopped_integration(job)
                if not draft:
                    raise ValueError("독립 검사할 저장본이 없습니다. 업무 상태를 확인해 주세요.")
                if ident in self.checking_saved_drafts:
                    raise ValueError("같은 저장본을 검사하고 있습니다.")
                files = merge_edits(job["files"], draft["files"], [])
                self.checking_saved_drafts.add(ident)
            try:
                # An explicit independent check may retry a formerly unavailable package.
                attempts = {"group": "code"}
                work = specialists.WorkingCopy(files, [], o.halt, lambda *_: None,
                    test_env=o.directory/"test-envs"/ident,
                    prepare_packages=lambda tree, rows: o.prepare_work_packages(job, attempts, tree, rows, o.halt))
                return dict(fileCount=len(files), checks=work.check_with_packages([]))
            finally:
                with o.lock:
                    self.checking_saved_drafts.discard(ident)
        elif name in ("testPackageList","installTestPackages"):
            ident = p["id"]
            with o.lock:
                job = o.jobs[ident]
                o.require_visible_thread(job["thread"])
                stage = test_packages.pending(job)
                if not stage:
                    raise ValueError("테스트 패키지 설치를 기다리는 초안이 없습니다.")
                specs = test_packages.requirements(job,stage)
                if name == "testPackageList":
                    return specs
                if p.get("packages") != specs or ident in self.installing_test_packages:
                    raise ValueError("설치 목록이 변경됐거나 설치가 진행 중입니다.")
                self.installing_test_packages.add(ident)
                install_lock = o.package_locks.setdefault(ident, threading.Lock())
            try:
                with install_lock:
                    test_packages.install(o.directory/"test-envs"/ident, specs)
                with o.lock:
                    if test_packages.pending(job) is stage and test_packages.requirements(job,stage)==specs:
                        if specs not in stage.setdefault("packageAttempts", []):
                            stage["packageAttempts"].append(specs)
                        o.control(ident,"resume")
                        return True
                    return False
            finally:
                with o.lock:
                    self.installing_test_packages.discard(ident)
        elif name == "control":
            o.control(p["id"], p["action"], p.get("note", ""), p.get("stage"), p.get("approval"))
        elif name == "htmlPreview":
            with o.lock:
                job = o.jobs[p["id"]]
                o.require_visible_thread(job["thread"])
                path = p["path"]
                if not path.lower().endswith((".html", ".htm")):
                    raise ValueError("HTML 파일을 선택해 주세요.")
                if p.get("stage"):
                    stage = next((s for s in job["stages"] if s["id"] == p["stage"] and s["state"] != "done"), {})
                    body = next((e["content"] for e in (stage.get("draft") or {}).get("files", [])
                                 if e["path"] == path and e["operation"] == "write"), None)
                else:
                    body = job["files"].get(path)
                if body is None:
                    raise ValueError("초안 상태가 변경되었습니다. 업무를 다시 열어 주세요.")
                return dict(name=Path(path).name, kind="html", data=base64.b64encode(body.encode()).decode())
        elif name in ("approvalFile", "approvalArtifact"):
            with o.lock:
                job = o.jobs[p["id"]]
                stage = next((s for s in job["stages"] if s["id"] == p["stage"] and s["state"] == "approval"), None)
                if not stage or stage["approval"]["id"] != p["approval"]:
                    raise ValueError("변경된 승인 요청입니다. 업무 상세를 다시 열어 주세요.")
                if name == "approvalArtifact":
                    for artifact in stage.get("preparedArtifacts", []):
                        if artifact["name"] == p["name"]:
                            return artifacts.for_preview(artifact,stage["preparedArtifacts"]) if p.get("preview") else artifact
                    raise ValueError("승인할 아티팩트를 찾을 수 없습니다.")
                for f in stage["draft"].get("files", []):
                    if f["path"] == p["path"]:
                        return job["files"].get(f["path"], "") if f["operation"] == "delete" else f["content"]
                raise ValueError("승인할 파일을 찾을 수 없습니다.")
        elif name == "openSource":
            with o.lock:
                job=o.jobs[p["id"]]
                o.require_visible_thread(job["thread"])
                if "link" in p:
                    target=p["link"]
                    url=answer_links(job.get("result","")).get(target) if isinstance(target,str) else None
                    if not url:
                        raise ValueError("이 답변에 저장된 공개 링크를 찾을 수 없습니다.")
                    return url
                for row in o.answer_evidence(job).get("web", []):
                    if row["id"] == p.get("source") and public_url(row["url"]):
                        return row["url"]
                raise ValueError("이 업무에 저장된 웹 출처를 찾을 수 없습니다.")
        elif name == "file":
            with o.lock:
                job = o.jobs[p["id"]]
                o.require_visible_thread(job["thread"])
                return job["files"][p["path"]]
        elif name in ("artifactData", "writeArtifact"):
            with o.lock:
                job = o.jobs[p["id"]]
                o.require_visible_thread(job["thread"])
                item = development_handoff.file(job) if p["name"]==development_handoff.NAME and job.get("developmentHandoff") else artifacts.approved(job, p["name"])
                if name=="artifactData" and p.get("preview"):
                    return artifacts.for_preview(item,job.get("artifacts", ()))
            if name == "artifactData":
                return item
            artifacts.write_file(item, p["path"])
            return True
        elif name == "export" and p.get("desktopApp"):
            from . import desktop_package
            with o.lock:
                j=o.jobs[p["id"]]
                o.require_visible_thread(j["thread"])
                if j["status"]!="done":raise ValueError("완료된 업무만 앱으로 저장할 수 있습니다.")
                files=dict(j["files"])
            desktop_package.archive(p["path"],files)
            return True
        elif name == "export":
            with o.lock:
                j = o.jobs[p["id"]]
                o.require_visible_thread(j["thread"])
                draft=development_team.stopped_integration(j)
                if j["status"] != "done" and not draft:
                    raise ValueError("완료된 업무만 내보낼 수 있습니다.")
                report = "# " + j["command"] + "\n\n" + j["result"]
                files=j["files"]
                if draft:
                    files=merge_edits(files,draft["files"],[])
                    report="# 검증 중인 개발 초안\n\n"+j["command"]+"\n\n"+j["error"]+"\n\n"+draft["report"]
                evidence = o.answer_evidence(j)
                links = ["[" + x["id"] + "] " + x["title"] + "  " + x["url"] for x in evidence.get("web", [])]
                links += [f"[{x['id']}] {x['scope']} · {x['title']} · {x['first']}~{x['last']}행\n{x['text']}"
                          for x in evidence.get("documents", [])]
                if links:
                    report += "\n\n## 참고한 자료\n\n" + "\n\n".join(links)
                items=list(j.get("artifacts", ()))
                handoff=development_handoff.file(j)
                if handoff:items.append(handoff)
                export_zip(p["path"], files, report, items)
            return True
        else:
            raise ValueError("지원하지 않는 동작입니다.")
        return True


def main():
    parser = argparse.ArgumentParser(description="BREMEN 데스크톱 브리지")
    parser.add_argument("--data", type=Path, default=Path(os.environ.get("ORCHESTRATOR_DATA_DIR") or Path.home() / "Library/Application Support/OrchestratorOffice"))
    parser.add_argument("--connection", action="store_true")
    parser.add_argument("--no-account-poll", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--maintenance-reply", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.connection:
        print(encode(connection()))
        return
    os.umask(0o077)
    args.data.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (args.data / "office.lock").open("a+") as lock:
        try:
            if os.name=="nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError,PermissionError):
            sys.exit("같은 업무 저장소를 사용 중인 사무실이 이미 열려 있습니다.")
        try:
            maintenance.apply_pending(args.data)
        except (ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
            message = "데이터 정리가 완료되지 않았습니다. 원인을 해결한 뒤 브레멘을 다시 열어 주세요. " + str(exc)
            if args.maintenance_reply:
                print(encode({"id":args.maintenance_reply, "error":message}), flush=True)
            sys.exit(message)
        backup.apply_pending(args.data)
        office = Office(args.data)
        output_lock = threading.Lock()

        def send(message):
            line = encode(message)
            with output_lock:
                print(line, flush=True)

        bridge = Bridge(office, lambda: send({"event": "terminalReady"}), poll_accounts=not args.no_account_poll)
        if args.maintenance_reply:
            send({"id":args.maintenance_reply, "value":True})
        restart = None

        def reply(req):
            try:
                value = bridge.request(req["method"], req.get("params", {}))
                send({"id": req["id"], "value": value})
            except subprocess.SubprocessError:
                send({"id":req.get("id"),"error":"로컬 데이터 도구의 실행에 실패했습니다. 설치 상태와 응답 시간을 확인해 주세요."})
            except AgentError as exc:
                send({"id":req.get("id"),"error":clean_error(exc)})
            except (ValueError, KeyError, TypeError, OSError, NotImplementedError, accounts.SubscriptionError) as exc:
                send({"id": req.get("id"), "error": str(exc) or "요청을 처리할 수 없습니다."})
        if os.name=="nt":
            from .windows import NoConsole as OfficeServer
        else:
            from .console import OfficeServer
        server = OfficeServer(args.data, bridge)
        try:
            server.start()
        except OSError as exc:
            print("로컬 터미널 소켓을 열 수 없습니다. "+str(exc),file=sys.stderr,flush=True)
        try:
            # Expensive snapshots and file imports cannot hold up an interactive PTY.
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="office-requests") as requests, ThreadPoolExecutor(max_workers=3,thread_name_prefix="office-data") as data_io:
                for line in sys.stdin:
                    try:
                        req = json.loads(line)
                    except ValueError:
                        continue
                    if req.get("method") == "close":
                        break
                    if req.get("method") == "officeMaintenance":
                        try:
                            maintenance.stage(args.data, req.get("params", {}))
                        except (ValueError, TypeError, OSError) as exc:
                            send({"id":req.get("id"), "error":str(exc)})
                            continue
                        restart = str(req["id"])
                        break
                    if req.get("method") in TERMINAL_METHODS:
                        reply(req)
                    elif req.get("method") in DATA_IO:
                        data_io.submit(reply,req)
                    else:
                        requests.submit(reply, req)
        finally:
            bridge.terminals.close()
            server.close()
            office.close()
        if restart is not None:
            os.execv(sys.executable, [sys.executable,"-B","-u","-m","office.desktop","--data",str(args.data),
                                      "--maintenance-reply",restart])


if __name__ == "__main__":
    main()
