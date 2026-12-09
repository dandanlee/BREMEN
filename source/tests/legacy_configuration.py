"""Build pre-2.39 saved configurations for compatibility tests only. Never shipped."""
import copy
import hashlib
import os
import re
import threading
import uuid
from graphlib import TopologicalSorter

from office import workflow as wf
from office import accounts
from office import model_fit, presets
from office.structure import member_room, room_key, structure_for, team_paths, validate_chart, growth_teams

FUNCTIONS = tuple(wf.DEPARTMENTS)
from office.organization import (Organization as SavedAccess, PROFILE, identity, connected,
                                 default_account, directory_view, pick_member)
OPTIONS = {"autonomy": ("assisted","manual","auto"), "budget": ("balanced","economy","quality"), "privacy": ("connected","local")}
DOMAINS = (
    ("데이터 분석실","데이터 분석가","plan","데이터 SQL BI 통계 대시보드 Tableau 분석 매출",r"데이터|분석|태블로|tableau|\bbi\b|sql|dashboard|analytics"),
    ("개발실","소프트웨어 개발자","code","개발 앱 API 백엔드 프론트엔드 구현",r"개발|소프트웨어|코딩|developer|software|coding"),
    ("운영실","서비스 운영 담당","qa","서비스 운영 로그 장애 복구 점검",r"운영|장애|로그|operations|incident"),
    ("게임 제작실","게임 시스템 기획자","design","게임 레벨 밸런스 플레이 UX",r"게임|game"),
    ("연구실","연구 조사원","feas","연구 논문 문헌 검증 실험",r"연구|논문|대학원|research|학술"),
    ("콘텐츠실","콘텐츠 편집자","design","콘텐츠 마케팅 홍보 카피 캠페인 디자인",r"콘텐츠|마케팅|홍보|marketing|브랜딩|디자인"),
    ("문서 제작실","문서·발표 제작자","design","PPT 발표 피피티 문서 보고서 제안서 슬라이드",r"문서|보고서|발표|피피티|ppt|제안|사무|presentation"),
    ("교육실","학습 설계자","plan","교육 수업 학습 교안 학생",r"교육|수업|학습|교안|teach"),
)
MODEL_ROLES = {"hq":"업무 분해·판단","plan":"기획·분석","design":"문서·디자인","code":"구현·코딩",
               "feas":"연구·타당성","review":"독립 검증","qa":"검산·품질","guard":"보안·권한 검토"}
MEMBER_SCHEMA = wf.obj(name=wf.STR,team=wf.STR,function=wf.choice(*FUNCTIONS),phase=wf.choice("author","reviewer"),focus=wf.STR)
DESIGN_SCHEMA = wf.obj(members=wf.arr(MEMBER_SCHEMA), rationale=wf.STR)
FOLLOWUP_SCHEMA = wf.obj(field=wf.choice("style","values","frequency","level","complete"),question=wf.STR)
LESSONS = {"evidence":"근거를 쓰는 답변에서는 주요 주장마다 실제로 확인한 문서의 위치나 출처를 연결하고, 확인하지 못한 내용은 표시한다.",
           "checks":"파일을 검증할 때 실제 검사 항목·대상·결과를 기록하고 실패한 항목을 다음 담당자에게 전달한다.",
           "handoff":"선행 단계가 있는 업무에서는 인계받은 결론과 미해결 항목을 확인하고 최종 결과에 반영한다."}

def capability_registry(o):
    ready=set(connected(o))
    engines=[]
    for key in sorted(ready):
        p=o.profile(key)
        engines.append(dict(account=key,kind=p["kind"],models=list(accounts.catalog(p)),
                            billing="local" if p["kind"]=="ollama" else "subscription",
                            webSearch=p["kind"]!="ollama",tiers=p["models"],
                            remaining=[w.get("remaining") for w in o.health[key].get("windows",[]) if w.get("remaining") is not None]))
    return dict(engines=engines,cpuCores=os.cpu_count() or 1,maxConcurrent=o.settings["limit"],observations=[r for r in model_fit.measurements(o) if o.available_account(r["account"])])

def followup_for(profile):
    tasks=profile["tasks"]
    domains=[name for _,name,_,_,pattern in DOMAINS if re.search(pattern,tasks,re.I)]
    if not profile["frequency"] and len(domains)>1:
        return dict(field="frequency",question=domains[0]+"와 "+domains[1]+"에게 맡길 일 중 어느 쪽이 더 자주 겹치나요?")
    if not profile["values"]:
        if re.search(r"발표|PPT|피피티|보고서",tasks,re.I):question="발표자료를 납품하기 전에 검토자가 꼭 확인해야 할 기준이 있나요?"
        elif domains:question=domains[0]+"의 결과를 받아들일 때 가장 중요하게 보는 기준은 무엇인가요?"
        else:question="어떤 조건을 충족하면 업무가 완료됐다고 보시나요?"
        return dict(field="values",question=question)
    if not profile["style"]:
        return dict(field="style",question="그 기준을 충족한 결과를 어떤 순서나 형식으로 보고받고 싶으세요?")
    return dict(field="complete",question="")

def organization_name(value):
    if not isinstance(value,str) or not 1 <= len(value.strip()) <= 60 or any(ord(c)<32 for c in value.strip()):
        raise ValueError("조직명은 한 줄, 1~60자로 입력해 주세요.")
    return value.strip()

def profile_for(data):
    profile = {}
    for key, default in PROFILE.items():
        value = data.get(key, default)
        if not isinstance(value,str) or len(value)>1200 or key in OPTIONS and value not in OPTIONS[key]:
            raise ValueError("인터뷰 답변 또는 실행 방식을 확인해 주세요.")
        profile[key] = value.strip()
    return profile

def local_design(profile):
    tasks = profile["tasks"]
    def member(team,name,function,focus,phase="author"):
        return dict(team=team,name=name,function=function,focus=focus,phase=phase)
    team = [member("본사","조직 매니저","hq","업무 분해 배정 종합")]
    for dept,name,function,focus,pattern in DOMAINS:
        if re.search(pattern,tasks,re.I):
            team.append(member(dept,name,function,focus))
    if len(team)==1:
        topic = re.split(r"[,/·\n]",tasks)[0].strip()[:18] or "일반 업무"
        team.append(member("업무지원실",topic+" 담당","plan",tasks[:180]))
    demand=re.search(r"동시|병렬|하루\s*[3-9]건|매일\s*여러|concurrent|parallel",profile["frequency"],re.I)
    if demand and len(team)==2:
        team.append({**team[1],"name":team[1]["name"]+" 지원"})
    if profile["budget"] == "quality" or re.search(r"검산|교차\s*검토|검증|감사|심사|논문|보안|법무|audit|verification",
                                                 tasks + " " + profile["values"], re.I):
        team.append(member("독립 검토실","품질 검토자","qa",profile["values"] or "요구사항 근거 수치","reviewer"))
    return team

def artifact_procedure(job):
    """Describe the successful handoffs and file types without copying any project content."""
    kinds = sorted({a["kind"] for a in job.get("artifacts", [])})
    if job.get("mode") != "artifact" or not kinds or any(e["kind"] == "revise" for e in job["events"]):
        return None
    by_id = {s["id"]:s for s in job["stages"]}
    if "artifact" not in by_id or any(s["state"] != "done" for s in by_id.values()):
        return None
    order = tuple(TopologicalSorter({k:s["deps"] for k,s in by_id.items()}).static_order())
    steps = []
    numbers = {}
    for key in order:
        if key == "dispatch":
            continue
        s = by_id[key]
        prior = [str(numbers[k]) for k in s["deps"] if k in numbers]
        numbers[key] = len(steps) + 1
        source = "·".join(prior) + "단계의 결과" if prior else "요청과 제공된 자료"
        if key == "artifact":
            task = "·".join(k.upper() for k in kinds) + " 파일을 작성하고 요청한 형식·분량·인용을 확인한다."
        else:
            task = wf.DEPARTMENTS[s["group"]][0] + " 담당자가 그 범위의 결과와 근거를 다음 단계에 전달한다."
        steps.append(f"{numbers[key]}. {source}를 받아 {task}")
    formats = "·".join(k.upper() for k in kinds)
    body = f"{formats} 제작을 요청받고 같은 선행 작업이 필요할 때 적용한다.\n" + "\n".join(steps)
    key = "procedure-" + hashlib.sha256(body.encode()).hexdigest()[:16]
    return dict(id=key, name=formats+" 파일 제작 절차", description="반복해서 완료한 파일 제작의 담당 순서와 확인 항목",
                instructions=body, references={}, omitted=[], group=by_id["artifact"]["group"])


class Organization(SavedAccess):
    def describe(self):
        with self.office.lock:
            totals, suggestions = self.performance()
            result=copy.deepcopy(self.state)
            result.setdefault("name","브레멘")
            for item in [result, result.get("draft")]:
                if item is not None:
                    item["structure"]=structure_for(self.state,item["members"])
                    for m in item["members"]:
                        m["teamId"]=member_room(m)
            return {**result,"busy":bool(self.pending),"performance":totals,"suggestions":suggestions,
                    "capabilities":MODEL_ROLES,"connected":connected(self.office),"registry":capability_registry(self.office)}

    def prep(self, raw, profile):
        old=self.state["members"]
        members=[]
        existing=structure_for(self.state)["teams"]
        for info in raw:
            previous_ids={m["id"] for m in members}
            prior=next((m for m in old if m["id"] not in previous_ids and
                       (m["name"],m["function"],m["phase"])==(info["name"],info["function"],info["phase"])),{})
            if prior and prior["team"] != info["team"]:
                prior = {k:v for k,v in prior.items() if k!="teamId"}
            if not prior.get("teamId"):
                matches=[t for t in existing if t["name"]==info["team"]]
                if len(matches)==1:info={**info,"teamId":matches[0]["id"]}
            suggested=[key for key,s in self.office.skills.items() if s["group"]==info["function"]]
            account="ollama" if profile["privacy"]=="local" else prior.get("account","")
            members.append({**prior,**info,"id":prior.get("id") or identity(),"account":account,
                            "model":prior.get("model","") if account==prior.get("account") else "",
                            "memory":prior.get("memory","project"),"tier":prior.get("tier","auto"),
                            "knowledge":prior.get("knowledge",""),"skills":prior.get("skills",suggested[:6])})
        return members

    def validate(self, members, profile, allowed):
        if not isinstance(members,list) or not 1<=len(members)<=32:
            raise ValueError("1~32명의 구성원을 지정해 주세요.")
        seen=set()
        out=[]
        for m in members:
            ident=m.get("id") or identity()
            if m.get("id") and ident not in allowed or ident in seen:
                raise ValueError("구성원 정보가 변경되었습니다. 조직안을 다시 열어 주세요.")
            seen.add(ident)
            row={k:m.get(k,"") for k in ("name","team","function","phase","focus","account","tier","knowledge")}
            if any(not isinstance(v,str) for v in row.values()) or not all(0<len(row[k].strip())<=60 for k in ("name","team")):
                raise ValueError("구성원 이름과 소속은 1~60자로 입력해 주세요.")
            if (row["function"] not in FUNCTIONS or row["phase"] not in ("author","reviewer") or row["tier"] not in ("auto",*wf.TIERS)
                or len(row["knowledge"])>3000 or len(row["focus"])>600 or row["account"] and not self.office.available_account(row["account"])):
                raise ValueError("구성원 역할, 계정 또는 업무 지침을 확인해 주세요.")
            if profile["privacy"]=="local":
                row["account"]="ollama"
            row["model"],row["memory"]=m.get("model",""),m.get("memory","project")
            if row["memory"] not in ("off","thread","project") or not isinstance(row["model"],str):
                raise ValueError("모델과 과거 경험 참조 범위를 확인해 주세요.")
            if row["model"] and (not row["account"] or row["model"] not in accounts.catalog(self.office.profile(row["account"]))):
                raise ValueError("선택한 계정에서 사용할 모델을 지정해 주세요.")
            skills=m.get("skills",[])
            if not isinstance(skills,list) or len(skills)>6 or any(s not in self.office.skills for s in skills):
                raise ValueError("구성원 스킬은 등록한 스킬 중 최대 6개까지 선택할 수 있습니다.")
            out.append({**row,"teamId":m.get("teamId") or room_key(row["team"].strip()),"id":ident,"name":row["name"].strip(),"team":row["team"].strip(),"skills":list(dict.fromkeys(skills))})
        if not any(m["function"]=="hq" and m["phase"]=="author" for m in out):
            raise ValueError("업무를 배정할 본사 수행자 한 명이 필요합니다.")
        return out

    def propose(self, form, use_ai=False, account=None):
        o=self.office
        with o.lock:
            profile=profile_for(form)
            if not profile["tasks"]:
                raise ValueError("주로 맡길 업무를 한 줄 이상 적어 주세요.")
            if use_ai:
                account="ollama" if profile["privacy"]=="local" else account or o.settings["provider"]
                if account not in connected(o):
                    raise ValueError("연결된 모델을 선택하거나 이 기기에서 초안을 만들어 주세요.")
                provider=o.profile(account)
            ticket=identity()
            members=self.prep(local_design(profile),profile)
            self.state["draft"]=dict(token=ticket,profile=profile,members=members,source="로컬 설계",rationale="",base=self.state["version"])
            self.pending=ticket if use_ai else None
            self.save()
        if use_ai:
            def design():
                try:
                    rules=("사용자의 인터뷰와 실제 실행 기능으로 개인 AI 조직을 설계한다. 업무 분야와 빈도에 따라 소속과 전문 역할을 자유롭게 정한다. "
                           "본사 hq 수행자 한 명을 포함해 1~32명으로 구성한다. 일상 파일 업무는 전담 검토자가 필요 없다. "
                           "반복적인 감사·검산이나 높은 검증 수요가 있을 때만 독립 검토자를 제안한다. "
                           "focus에는 업무 매칭용 전문 단어를 적는다. JSON으로만 답한다.")
                    with o.lock:
                        registry=capability_registry(o)
                    result,_=o.provider.call(provider,provider["models"]["standard"],provider["efforts"]["standard"],rules,
                                             {"interview":profile,"functions":MODEL_ROLES,"availableEngines":registry},DESIGN_SCHEMA,o.halt)
                    wf.validate(result,DESIGN_SCHEMA)
                    with o.lock:
                        if self.pending!=ticket or o.halt.is_set():return
                        members=self.prep(result["members"],profile)
                        members=self.validate(members,profile,{m["id"] for m in members})
                        self.state["draft"].update(members=members,rationale=result["rationale"][:800],source="AI 설계")
                except Exception as exc:
                    with o.lock:
                        if self.pending!=ticket or o.halt.is_set():return
                        self.state["draft"]["rationale"]="AI 설계를 완료하지 못해 로컬 초안을 보관했습니다. "+str(exc)[:240]
                finally:
                    with o.lock:
                        if self.pending==ticket and not o.halt.is_set():
                            self.pending=None
                            self.save()
            threading.Thread(target=design,daemon=True,name="organization-design").start()
        return self.describe()

    def action(self, method, args):
        if method=="orgPropose":
            return self.propose(args["profile"],args.get("useAI") is True,args.get("account"))
        o=self.office
        if method=="orgFollowup":
            profile=profile_for(args["profile"])
            if not args.get("account"):
                return followup_for(profile)
            with o.lock:
                key="ollama" if profile["privacy"]=="local" else args["account"]
                if key not in connected(o):raise ValueError("사용할 AI 연결 상태를 확인해 주세요.")
                p=o.profile(key)
            rules=("한국어로 조직 설립 인터뷰를 이어간다. 사용자가 이미 답한 내용을 반복하지 말고 역할 수와 협업 방식에 "
                   "가장 영향을 주는 후속 질문을 한 문장으로 한다. 정보가 충분하면 field=complete와 빈 question을 반환한다.")
            result,_=o.provider.call(p,p["models"]["light"],p["efforts"]["light"],rules,{"interview":profile},FOLLOWUP_SCHEMA,o.halt)
            wf.validate(result,FOLLOWUP_SCHEMA)
            return dict(field=result["field"],question=result["question"][:260])
        with o.lock:
            st=self.state
            save_skills=False
            if method=="orgGet":
                return self.describe()
            if method=="orgRename":
                current=st.get("name","브레멘")
                if args.get("previousName")!=current:
                    raise ValueError("조직명이 이미 변경되었습니다. 최신 이름을 확인해 주세요.")
                name=organization_name(args.get("name"))
                if name!=current:
                    st.update(name=name,version=st["version"]+1)
                    if st.get("draft"):
                        st["draft"].update(base=st["version"],token=identity())
                    self.save()
                return self.describe()
            if method=="orgDefer":
                st["deferred"]=True
            elif method=="orgInterview":
                st["interview"]=profile_for(args["profile"])
            elif method=="orgEdit":
                if not st["members"]:raise ValueError("먼저 조직 초안을 만들어 주세요.")
                self.pending=None
                st["draft"]=dict(token=identity(),profile=copy.deepcopy(st["profile"]),members=copy.deepcopy(st["members"]),
                                 source="조직 편집",rationale="",base=st["version"])
            elif method=="orgApprove":
                from office import materials
                draft=st.get("draft")
                if self.pending or not draft or args.get("token")!=draft["token"] or draft["base"]!=st["version"]:
                    raise ValueError("조직안이 변경되었습니다. 최신 조직안을 확인해 주세요.")
                org_name=organization_name(args.get("orgName",st.get("name","브레멘")))
                profile=profile_for(draft["profile"])
                raw=copy.deepcopy(args["members"])
                if not isinstance(raw,list) or not all(isinstance(m,dict) for m in raw):
                    raise ValueError("구성원 목록을 확인해 주세요.")
                chart=None
                if "structure" in args:
                    chart=validate_chart(args["structure"])
                    teams={t["id"]:t["name"] for t in chart["teams"]}
                    for m in raw:
                        if m.get("teamId") not in teams:
                            raise ValueError("각 구성원이 속할 팀을 선택해 주세요.")
                        m["team"]=teams[m["teamId"]]
                else:
                    previous={m["id"]:m for m in draft["members"]}
                    for m in raw:
                        prior=previous.get(m.get("id"),{})
                        m.pop("teamId",None)
                        if prior.get("teamId") and prior.get("team")==m.get("team"):
                            m["teamId"]=prior["teamId"]
                members=self.validate(raw,profile,{m["id"] for m in draft["members"]+st["members"]})
                locations = {m["id"]:member_room(m) for m in members}
                moved = {m["id"] for m in st["members"] if locations.get(m["id"]) != member_room(m)}
                from office.roles import move_room_skills
                if chart is None and "structure" in st:
                    chart=structure_for(st,members)
                move_room_skills(o,st["members"],members,[t["id"] for t in chart["teams"]] if chart else ())
                if chart is not None:
                    if st.get("growthPolicy"):
                        old_policy=st["growthPolicy"]
                        old_policy["teams"]=sorted(growth_teams(old_policy.get("teams",[]),st["members"]))
                    st["structure"]=chart
                st.update(name=org_name.strip(),members=members,profile=profile,version=st["version"]+1,draft=None,deferred=False)
                st.pop("interview",None)
                for job in o.jobs.values():
                    if (moved and job["status"] in ("queued","running","awaiting") and materials.readers(o,job) is not None
                            and any(m["id"] in moved for m in (job.get("organization") or {}).get("members",[]))):
                        o.stop_job(job,"paused","조직의 자료 접근 권한이 변경되었습니다. 재개하면 현재 소속을 확인해 배정합니다.")
                        o.save(job)
            elif method=="orgGrowth":
                proposals={p["id"]:p for p in self.performance()[1]}
                selected=proposals.get(args.get("id"))
                if not selected or args.get("version")!=st["version"]:raise ValueError("최신 조직 제안을 다시 확인해 주세요.")
                if args.get("accept") is True:
                    self.apply_suggestion(selected)
                    save_skills = selected["kind"] == "procedure"
                    st["version"]+=1
                    st["draft"]=None
                    self.pending=None
                st["dismissed"].append(selected["id"])
            elif method=="orgGrowthPolicy":
                kinds,teams=args.get("kinds",[]),args.get("teams",[])
                if (args.get("version")!=st["version"] or not isinstance(kinds,list) or not isinstance(teams,list)
                        or not set(kinds)<= {"lesson","procedure"} or kinds and not teams
                        or not all(isinstance(t,str) for t in teams)
                        or any(not growth_teams([t],st["members"]) for t in teams)):
                    raise ValueError("현재 조직과 자동 적용할 지침·부서를 확인해 주세요.")
                st["growthPolicy"]=dict(kinds=sorted(set(kinds)),teams=sorted(growth_teams(teams,st["members"])))
                st["version"]+=1
                st["draft"]=None
                self.pending=None
                save_skills=self.auto_growth()
            elif method=="orgGrowthUndo":
                entry=next((e for e in st.get("growthLog",[]) if e["id"]==args.get("id") and e["active"]),None)
                if args.get("version")!=st["version"] or not entry:
                    raise ValueError("이미 변경된 성장 기록입니다.")
                m=next((m for m in st["members"] if m["id"]==entry["member"]),None)
                if m and entry["kind"]=="procedure":m["skills"]=[k for k in m["skills"] if k!=entry["skill"]]
                if entry["kind"]=="lesson":st.get("lessons",{}).get(entry["member"],{}).pop(entry["id"],None)
                entry["active"]=False
                st["version"]+=1
            else:
                raise ValueError("알 수 없는 조직 관리 동작입니다.")
            meta=["org_state"]
            if save_skills:meta.append("skills")
            if method=="orgApprove":meta.extend(["role_skills","disabled_presets","added_presets","dock_layout"])
            o.save(meta=meta)
            return self.describe()

    def performance(self):
        o=self.office
        stats={m["id"]:dict(jobs=set(),approved=0,reworks=0,waiting=0,skills={},light=0) for m in self.state["members"]}
        procedures,lessons={},{}
        for job in o.jobs.values():
            if job["status"]!="done" or o.thread_deleted(job["thread"]):continue
            for st in job["stages"]:
                if st["state"]!="done":continue
                author = st.get("authorMember")
                if author in stats and not st.get("revisions") and st["id"]!="dispatch":
                    draft=st.get("draft") or {}
                    signals={"evidence":bool(re.search(r"\[(?:P\d+)?[WD]\d+\]",draft.get("report","")+" "+draft.get("summary",""))),
                             "checks":any(c["status"]=="pass" for c in st.get("check") or []),
                             "handoff":any(d!="dispatch" for d in st["deps"])}
                    for key,used in signals.items():
                        if used:lessons.setdefault((author,key),set()).add(job["number"])
                if st["id"] == "artifact" and author in stats:
                    spec = artifact_procedure(job)
                    if spec and spec["id"] not in o.skills:
                        _, examples = procedures.setdefault((author,spec["id"]), (spec,[]))
                        examples.append(job["number"])
                for phase in ("author","reviewer"):
                    entry=stats.get(st.get(phase+"Member"))
                    if entry is None:continue
                    entry["jobs"].add(job["number"]);entry["approved"]+=1
                    entry["waiting"]+=bool(st.get(phase+"Wait",0)>=1)
                    if phase=="author":
                        entry["reworks"]+=st.get("revisions",0)
                        for key in st.get("skills",[]):
                            entry["skills"][key]=entry["skills"].get(key,0)+1
                        records=[h for h in st["history"] if h.get("phase")=="author"]
                        if records and records[-1].get("tier")=="light" and not st.get("revisions"):entry["light"]+=1
        proposals=[]
        for m in self.state["members"]:
            e=stats[m["id"]];e["jobs"]=sorted(e["jobs"])
            for (owner,key),examples in lessons.items():
                ident=owner+"-lesson-"+key
                if owner==m["id"] and len(examples)>=3 and ident not in self.state["dismissed"]:
                    proposals.append(dict(id=ident,member=owner,kind="lesson",skill=key,title=m["name"]+" 업무 지침",
                                          reason=LESSONS[key],evidence=sorted(examples)[-8:]))
            def suggest(kind,title,reason,skill=""):
                key=m["id"]+"-"+kind+("-"+skill if skill else "")
                if key not in self.state["dismissed"]:
                    proposals.append(dict(id=key,member=m["id"],kind=kind,title=title,reason=reason,skill=skill,evidence=e["jobs"][-8:]))
            if len(e["jobs"])>=3 and e["waiting"]>=3:
                role="독립 검토자" if m["phase"]=="reviewer" else "수행자"
                suggest("seat",m["team"]+" "+role+" 증원",f"완료 업무에서 이 역할의 선행 조건이 충족된 뒤 담당자를 기다린 단계가 {e['waiting']}개입니다.")
            if len(e["jobs"])>=3 and e["reworks"]>=3:
                suggest("check",m["name"]+" 검토 기준 보강",f"승인된 단계에 보완 요청이 {e['reworks']}회 있었습니다. 제출 전 요구사항·근거를 대조하는 지침을 추가합니다.")
            if len(e["jobs"])>=3 and e["light"]>=3 and m["tier"]=="auto":
                suggest("light",m["name"]+" 기본 모델 경량화",f"경량 모델로 재작성 없이 승인된 단계가 {e['light']}개입니다. 고난도 단계는 배정 난도를 유지합니다.")
            for k,n in e["skills"].items():
                if n>=3 and k in o.skills and k not in m["skills"] and len(m["skills"])<6:
                    suggest("skill",o.skills[k]["name"]+" 역할 스킬 편입",f"승인된 단계에서 {n}회 사용했습니다.",k)
            if len(m["skills"]) < 6:
                for (owner,key),(spec,examples) in procedures.items():
                    proposal_id = owner+"-"+key
                    if owner == m["id"] and len(examples) >= 3 and proposal_id not in self.state["dismissed"]:
                        proposals.append(dict(id=proposal_id,member=owner,kind="procedure",skill=key,
                                              title=spec["name"]+" 스킬 만들기",reason=f"같은 담당 순서와 형식으로 {len(examples)}건을 재작성 없이 완료했습니다.",
                                              evidence=sorted(examples)[-8:],procedure=spec))
        return stats,proposals

    def apply_suggestion(self, suggestion):
        member=next(m for m in self.state["members"] if m["id"]==suggestion["member"])
        kind=suggestion["kind"]
        if kind=="seat":
            if len(self.state["members"])>=32:raise ValueError("현재 조직이 32명입니다.")
            self.state["members"].append({**copy.deepcopy(member),"id":identity(),"name":member["name"][:56]+" 지원"})
        elif kind=="light":member["tier"]="light"
        elif kind=="skill":member["skills"].append(suggestion["skill"])
        elif kind=="lesson":
            self.state.setdefault("lessons",{}).setdefault(member["id"],{})[suggestion["id"]]=LESSONS[suggestion["skill"]]
        elif kind=="procedure":
            spec=suggestion["procedure"]
            self.office.skills[spec["id"]]=copy.deepcopy(spec)
            member["skills"].append(spec["id"])
        else:member["knowledge"]=(member["knowledge"][:2860]+"\n제출 전 요청한 산출물·분량을 대조하고 수치와 인용의 근거를 확인한다.").strip()

    def auto_growth(self):
        st=self.state
        policy=st.get("growthPolicy") or {}
        if not policy.get("kinds") or self.pending or st.get("draft"):
            return False
        by_id={m["id"]:m for m in st["members"]}
        changed=False
        allowed=growth_teams(policy["teams"],st["members"])
        for p in self.performance()[1]:
            member=by_id[p["member"]]
            if (p["kind"] not in ("lesson","procedure") or p["kind"] not in policy["kinds"]
                    or member_room(member) not in allowed):
                continue
            if p["kind"]=="procedure" and (len(member["skills"])>=6 or p["skill"] in self.office.skills):
                continue
            self.apply_suggestion(p)
            st.setdefault("growthLog",[]).append({**{k:p[k] for k in ("id","kind","member","skill","title","evidence")},"active":True})
            st["dismissed"].append(p["id"])
            st["version"]+=1
            changed=True
        return changed
