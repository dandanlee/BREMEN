"""User-directed chat rounds. Each answer is a normal, independently resumable Office job."""
import copy
import json
import re

from . import accounts, artifacts, comparison, development_guide, development_team, idea_review, milestones, product_development, workflow as wf
from .retrieval import passage_key

MODES = {"question": "대화", "ideas": "기획", "development": "개발", "document": "자료 제작"}
ROOMS = {"question": "대화실", "ideas": "기획실", "development": "개발실", "document": "자료 제작실"}
FAMILIES = ("codex", "claude")  # Archived two-author workflows store fixed family slots.
DIRECT = "draft"
CROSS = "cross"
MERGE = "merge"
CODE_REVIEW = "codeReview"


def desk_record(job, jobs):
    flow = job.get("flow")
    if not flow:
        # Older conversations and scheduled work still run on the same floor.
        mode = job.get("mode")
        room = {"artifact":"document","plan":"ideas","change":"development","build":"development",
                "audit":"development","monitor":"development"}.get(mode,"question")
        if job.get("requiredFormats") or job.get("artifacts"):
            room = "document"
        flow = dict(mode=room,action="legacy",batch=job["id"])
    family = job["provider"]
    source = jobs.get((flow.get("selection") or {}).get("job")) or {}
    peer = next((jobs[key]["provider"] for key in flow.get("inputs", ())
                 if key in jobs and jobs[key]["provider"] != family), None)
    author = next((entry for stage in reversed(job["stages"]) for entry in reversed(stage.get("history", ()))
                   if entry.get("phase") == "author"), {})
    return dict(room=flow["mode"], action=flow["action"], batch=flow["batch"], comparison=bool(flow.get("comparison")), family=family, jointReview=bool(flow.get("reviewAccounts")),
                peer=peer, sourceRoom=source.get("flow", {}).get("mode"), sourceNumber=source.get("number"),
                role="개발팀" if job.get("devAccounts") or job.get("milestoneFlow") or job.get("productDevelopment") else (job.get("workRole") or {}).get("name") or author.get("agent"),
                expert=(job.get("assignee") or {}).get("name"), model=author.get("model"),
                files=[a["name"] for a in job.get("artifacts", ())] if job["status"]=="done" else [])


def defaults(office):
    """Resolve automatic choices once for both the composer and the dispatcher."""
    primary=office.settings["provider"]
    if primary=="chatgpt":primary="codex"
    ready=[key for key,p in office.profiles.items()
           if p["kind"] in accounts.WORK_FAMILIES and accounts.eligible(p["kind"],office.health.get(key,{})) and office.health.get(key,{}).get("state")=="ready"
           and not office.health[key].get("billingNote")]
    ready.sort(key=lambda k:k!=primary)
    def pick(kind):
        if not ready:return primary if office.profiles.get(primary,{}).get("kind") in (*FAMILIES,"ollama") else kind
        return next((key for key in ready if office.profiles[key]["kind"]==kind),ready[0])
    return dict(connected=ready,automatic={task:pick(kind) for task,kind in
                (("ideas","codex"),("web","codex"),("debate","codex"),("development","claude"),("document","claude"))})


def family_account(office, kind, preferred=None):
    if preferred and office.profile(preferred)["kind"] == kind:
        return preferred
    candidates = [key for key, profile in office.profiles.items() if profile["kind"] == kind and office.available_account(key)]
    if not candidates:
        raise ValueError(f"{kind} 구독 계정을 연결해 주세요.")
    primary = office.settings["provider"]
    if primary in candidates:
        candidates.remove(primary)
        candidates.insert(0,primary)
    return next((key for key in candidates if office.health.get(key, {}).get("state") in ("ready", "login-found")
                 and not office.health[key].get("billingNote")), candidates[0])


def document_formats(command, selected, prior=()):
    detected = artifacts.request_formats(command, selected)
    if selected not in (None, "", "auto", "file"):
        return detected
    script = re.search(r"발표\s*(?:스크립트|대본)|발표자용?\s*원고", command)
    deck = re.search(r"발표\s*(?:자료|슬라이드)|프레젠테이션|피피티|파워포인트|\b(?:deck|pptx?)\b", command, re.I)
    source_deck = deck and re.match(r"\s*(?:파일|자료)?\s*[을를의]?\s*(?:참고|기반|바탕|읽|에서|에\s*맞)", command[deck.end():])
    if script and deck and not source_deck and not re.search(r"노트에|하나의?\s*파일|한\s*파일", command):
        if not detected or detected==["pptx"]:
            return ["pptx","docx"]
    if detected:
        return detected
    if deck and not source_deck:
        return ["pptx"]
    for match in artifacts.FORMAT_WORD.finditer(command):
        if re.match(r"\s*(?:형식|버전|보고서|발표자료|문서|파일로|$)",command[match.end():],re.I):
            return [match.lastgroup]
    return artifacts.suggested_formats(command, [], prior) or ["docx"]


def plan(office, turns, mode, compare, action, target, account, command, source=None, primary=False):
    if mode not in MODES or action not in (DIRECT, CROSS, MERGE, CODE_REVIEW) or type(compare) is not bool:
        raise ValueError("작업 방식과 비교 대상을 다시 선택해 주세요.")
    thread = turns[0]["thread"] if turns else None
    selected = dict(office.thread_state.get(thread, {}).get("selection") or {})
    lookup = {job["id"]: job for job in turns}
    basis = lookup.get(target) if target else lookup.get(selected.get("job"))
    if target and (not basis or basis["status"] != "done"):
        raise ValueError("이 대화에서 완료된 결과를 선택해 주세요.")
    if action == DIRECT and basis and basis["id"] != selected.get("job"):
        selected = {"job": basis["id"], "note": ""}
    if source and not turns:
        selected = {"job": source["id"], "note": ""}
    inputs = []
    source_batch = ""
    pair = (mode == "ideas" or mode == "document" and compare) and not primary
    inherited_formats = []
    if action != DIRECT:
        if not target or not basis or not basis.get("flow"):
            raise ValueError("검토할 답변을 다시 선택해 주세요.")
        origin = basis["flow"]
        source_batch = origin["batch"]
        peers = [j for j in turns if j.get("flow", {}).get("batch") == source_batch]
        if action == CODE_REVIEW:
            if origin["mode"] != "development" or origin["action"] != DIRECT or mode != "development":
                raise ValueError("구현이 완료된 버전을 선택해 주세요.")
            inputs, pair = [target], True
        else:
            if (mode != origin["mode"] or mode not in ("ideas", "document") or
                    {j["provider"] for j in peers} != set(FAMILIES) or len(peers) != 2 or
                    any(j["status"] != "done" for j in peers) or
                    action == CROSS and origin["action"] != DIRECT):
                raise ValueError("두 모델의 결과가 모두 준비된 회차를 선택해 주세요.")
            inputs, pair = [j["id"] for j in peers], action == CROSS
            inherited_formats = basis["requiredFormats"]
        # Pin the same input snapshot for both readers, regardless of completion order.
        through = max(j["number"] for j in peers)
        turns = [j for j in turns if j["number"] <= through]
        if selected.get("job") not in {j["id"] for j in turns}:
            selected = dict(origin.get("selection") or {})
    elif compare and mode not in ("document", "ideas"):
        raise ValueError("두 모델 제작은 자료 제작에서 선택해 주세요.")
    local_only = bool(office.org_state["members"] and office.org_state["profile"]["privacy"] == "local")
    if local_only and (pair or account and office.profile(account)["kind"] != "ollama"):
        raise ValueError("이 작업은 이 기기에서만 처리하도록 설정되어 있습니다.")
    work = "codeReview" if action == CODE_REVIEW else "web" if mode == "question" else mode
    routes = office.settings.get("taskAccounts",{}).get(work,{})
    if pair:
        profiles = [family_account(office, k, account if account and office.profile(account)["kind"]==k else routes.get(k)) for k in FAMILIES]
        if action == CROSS:
            profiles = [lookup[k]["profileId"] for k in inputs]
    else:
        primary_account = routes.get("primary")
        if primary and not account and not local_only:
            choices=defaults(office)
            primary_account=primary_account or choices["automatic"].get(work)
            last=next((j for j in reversed(turns) if j["status"]=="done"),None)
            if last and comparison.choice(office,last)!="all" and last.get("flow",{}).get("mode")==mode and office.available_account(last["profileId"]):
                prior=last["profileId"]
                if not choices["connected"] or prior in choices["connected"] or office.profiles[prior]["kind"] in ("ollama","gemini"):
                    account=prior
        if mode == "development" and not local_only and not account and not primary:
            preferred = primary_account if primary_account and office.profile(primary_account)["kind"] == "claude" else None
            primary_account = family_account(office, "claude", preferred)
        profiles = [account or ("ollama" if local_only else primary_account or office.settings["provider"])]
    ancestors = []
    cursor = source
    while cursor and cursor["id"] not in ancestors:
        ancestors.append(cursor["id"])
        if cursor.get("flow"):
            ancestors.extend(reversed(cursor["flow"]["history"]))
            break
        cursor = office.jobs.get(cursor.get("parent"))
    history = list(dict.fromkeys([*reversed(ancestors), *(j["id"] for j in turns if j["status"] == "done")]))
    pending = [dict(job=j["id"], number=j["number"], provider=j["provider"], user=j["command"], status=j["status"])
               for j in turns if j["status"] != "done"]
    last = next((j for j in reversed(turns) if j["status"] == "done"), None)
    adopted_round = basis and basis.get("flow",{}).get("batch")
    use_basis = target or adopted_round and last and last.get("flow",{}).get("batch")==adopted_round
    parent = (basis if use_basis else last) or source
    if not target and not source and last and comparison.choice(office,last)=="all":
        # Both answers remain in history. No implicit winner, file tree or account.
        parent = None
    original = origin.get("originalRequest", basis["command"]) if action!=DIRECT else command if primary else command.strip()
    flow = dict(mode=mode, action=action, pair=pair, inputs=inputs, history=history, selection=selected,
                pending=pending, originalRequest=original, sourceBatch=source_batch, formats=inherited_formats)
    search_account = office.settings.get("taskAccounts",{}).get("web",{}).get("primary")
    if not local_only and not account and search_account and mode!="question":
        flow["searchAccount"] = search_account
    if primary:
        flow["primary"] = True
    elif mode == "development" and action == DIRECT:
        chosen = office.jobs.get(selected.get("job"))
        origin = (parent or {}).get("flow", {})
        if not chosen and origin.get("mode") == "ideas" and origin["action"] in (CROSS, MERGE) and not origin["pair"]:
            chosen = parent
            flow["selection"] = {"job":chosen["id"], "note":""}
        if chosen and (target or source or chosen is parent) and chosen.get("flow", {}).get("mode") != "development":
            flow["guideSource"] = chosen["id"]
        elif parent and development_guide.published(parent):
            flow["guideFrom"] = parent["id"]
        else:
            flow["planFromRequest"] = True
    elif action == CODE_REVIEW and development_guide.published(basis):
        flow["guideFrom"] = basis["id"]
    if mode == "ideas" and action == CROSS:
        participants = {lookup[key]["provider"]:lookup[key]["profileId"] for key in inputs}
        flow.update(pair=False, reviewAccounts=participants, conditionalReview=True)
        profiles = [participants["codex"]]
    return flow, profiles, parent


def jobs(office, template, flow, profiles, new_id):
    siblings = []
    for i, key in enumerate(profiles):
        j = copy.deepcopy(template) if len(profiles) > 1 else template
        profile = office.profile(key)
        if i:
            j.update(id=new_id(), number=template["number"] + i, messageId=None)
        j.update(profileId=key, provider=profile["kind"], profileLabel=profile["label"],
                 models=dict(profile["models"]), efforts=dict(profile["efforts"]), accountExplicit=True)
        j["flow"] = {**copy.deepcopy(flow), "batch":template["id"]}
        siblings.append(j)
    return siblings


def assign(job, flow):
    mode, action = flow["mode"], flow["action"]
    if mode == "document":
        return "document"
    if mode == "development" and action != CODE_REVIEW:
        return "development"
    group, title, brief = {
        "ideas": ("plan", "아이디어 제안", "요청과 제약을 반영해 구체적인 아이디어를 제안합니다."),
        "question": ("hq", "질문에 답변", "사용자의 질문에 직접 답합니다."),
        "development": ("review", "코드 리뷰", "지정한 버전의 변경과 테스트 결과를 독립적으로 검토합니다."),
    }[mode]
    if action == CROSS:
        title = "상호 검토와 개선안"
    elif action == MERGE:
        title = "두 안 합치기"
    stage = wf.stage("expert-answer", group, title, brief, "light" if mode == "question" else "standard")
    stage.update(reportOnly=True, skills=list(job["skillPack"]))
    stages = [stage]
    if flow.get("reviewAccounts"):
        stages, previous = idea_review.stages(flow["reviewAccounts"], job["skillPack"], (1, 2), [])
        title = "상호 검토 · 최종 기획안"
        stage.update(title=title, deps=previous, reviewAccount=flow["reviewAccounts"]["codex"],
                     brief="원안과 두 모델의 최종 입장으로 개발이나 제작에 넘길 단일 기획안을 쓴다. 합의한 사항과 판단의 근거를 본문에 반영한다. "
                           "미합의 쟁점이 있으면 채택할 방안을 본문에 적용하고, openIssueIds 각각의 권고와 성립 전제를 recommendations에 적는다. "
                           "브레멘이 미합의 목록을 본문 뒤에 표시한다.")
        stages.append(stage)
    job.update(mode="answer", specialist="department" if mode == "question" else mode+"-response",
               tier=stage["tier"], stages=stages, route=dict(rationale=title, answer="", answerStyle="direct"))
    return None


def sources(job):
    out = []
    for stage in job["stages"]:
        if (stage["id"] == "artifact" or stage.get("primaryOutput")) and stage["state"] == "done":
            out.extend((stage.get("draft") or {}).get("artifacts", []))
    if not out:
        out.extend(dict(name=p["name"], content=p["editedText"]) for p in job.get("artifacts", ()) if "editedText" in p)
    guide = development_guide.reference(job)
    if guide:
        out.append(guide)
    return out


def inherit_evidence(office, inputs, evidence):
    for key,prefix in (("web","W"),("documents","D")):
        rows = evidence[key]
        def identity(row):
            return row.get("url") if key=="web" else (row.get("title"), row.get("first"), row.get("text"))
        known = {identity(row) for row in rows}
        for ident in inputs:
            origin = office.jobs[ident]
            for row in office.answer_evidence(origin).get(key, ()):
                value = identity(row)
                if value not in known:
                    known.add(value)
                    rows.append(dict(row,id=prefix+str(len(rows)+1),sourceJob=row.get("sourceJob",origin["number"])))
    if evidence["web"]:
        evidence["status"] = "ready"


def record(job):
    flow = job.get("flow", {})
    info = dict(job=job["id"], number=job["number"], user=job["command"], assistant=job["result"],
                provider=job["provider"], mode=flow.get("mode", job["mode"]), action=flow.get("action", ""),
                notes=job.get("notes", []))
    if (job.get("debate") or {}).get("decision"):
        info["decision"]=copy.deepcopy(job["debate"]["decision"])
    if flow.get("selection"):
        info["selection"] = flow["selection"]
    published = sources(job)
    if published:
        info["artifacts"] = published
    if job.get("attached"):
        info["attachments"] = job.get("flowAttachments", {k:job["files"][k] for k in job["attached"] if k in job["files"]})
    project = job.get("projectContext") or {}
    if project.get("sources"):
        info["projectSources"] = project["sources"]
    return info


def reference_context(office, job, data):
    f = job["flow"]
    ids = list(dict.fromkeys([*f["history"], *f["inputs"], *([f["selection"]["job"]] if f.get("selection") else [])]))
    urls = {row["url"]:row["id"] for row in job["evidence"]["web"]}
    documents = {passage_key(row):row["id"] for row in job["evidence"]["documents"]}
    records = []
    for key in ids:
        source = office.jobs[key]
        row = record(source)
        evidence = office.answer_evidence(source)
        citations = {r["id"]:urls.get(r["url"],"P"+str(source["number"])+r["id"]) for r in evidence.get("web",[])
                     if r["url"] in urls or not r.get("observedAt")}
        same_project = (source.get("projectContext") or {}).get("id") == (job.get("projectContext") or {}).get("id")
        for passage in evidence.get("documents", []):
            if passage.get("scope") == "프로젝트" and not same_project:
                continue
            current = documents.get(passage_key(passage))
            if current:
                citations[passage["id"]] = current
        if citations:
            row["citationIdsForThisTask"] = citations
        records.append(row)
    data["conversation"] = sorted([*records,*f.get("pending",())],key=lambda row:row["number"])
    data["previousTask"] = ""
    data["workflow"] = dict(mode=f["mode"], action=f["action"], author=job["provider"],
                            compareInputs=f["inputs"], adopted=f["selection"])
    if f.get("primary"):
        data["workflow"]["primary"] = True
        requirements = {k:v for k,v in f.get("delivery",{}).items() if k in ("criteria","requiredFiles")}
        if requirements:
            data["deliveryRequirements"] = requirements
        rules = []
        if requirements:
            rules.append("deliveryRequirements의 완료 조건과 필수 파일을 대조한다.")
        if not job.get("naturalAnswer") and (job.get("artifactHints") or job.get("requiredFormats") or f.get("mode")=="document" or data.get("previousArtifacts")):
            rules.append("요청된 문서는 artifacts에 제출한다. 수정본은 전체 내용을 담고 변경하지 않을 값과 계산을 원자료와 대조한다.")
        if any(row.get("citationIdsForThisTask") for row in records):
            rules.append("이전 출처는 citationIdsForThisTask에서 이번 번호를 확인한다.")
        if job.get("editCode"):
            rules.append("실제 사용 경로와 회귀를 검사하고 재실행할 수 있게 한다. 외부 변경은 대상과 승인 범위를 확인하고 처리 여부가 불명확하면 반복하지 않는다.")
        return "\n".join(rules)
    if f["mode"] == "development" and f["action"] == DIRECT:
        selection = f.get("selection") or {}
        if selection:
            source = office.jobs[selection["job"]]
            data["implementationBasis"] = dict(job=source["id"], number=source["number"],
                request=source.get("flow", {}).get("originalRequest",source["command"]),
                decision=selection.get("note",""), proposalExcerpt=source["result"][:8000])
        if data["taskId"] == development_guide.STAGE:
            if f.get("guideFrom") and job.get("milestoneFlow"):
                data["developmentGuide"] = development_guide.reference(office.jobs[f["guideFrom"]])
                return "기존 지침서의 결정과 저장된 코드를 기준으로 이번 변경의 서비스·시스템 구조, 구현 범위와 마일스톤을 갱신한다."
            if f.get("planFromRequest"):
                return ("이번 개발 요청의 전체 원문은 command다. 사용 목적·이용자·실행 환경·사용 흐름·기능·데이터와 연동·"
                        "납품 및 실행 방법을 추출하고, 기존 파일과 제약을 반영해 구현 및 검증 계획을 작성한다. "
                        "목업이면 로컬에서 재현할 동작과 실제 연동에 필요한 설정을 구분한다. 필요한 가정은 boundaries에 기록한다. "
                        "작업에 필요한 항목을 작성하면 이 지침서가 구현 단계로 전달된다.")
            return ("이번 산출물은 구현 전의 개발 지침서다. implementationBasis.job에 해당하는 conversation 원문 전체와 채택 결정, "
                    "이번 개발 요청 및 첨부를 assigned에 따라 구현 명세로 옮긴다. summary에는 인계 내용 한 줄을 적는다.")
        guide = development_guide.reference(job)
        sid = data["taskId"]
        if job.get("milestoneFlow"):
            stage = next(s for s in job["stages"] if s["id"] == sid)
            data["developmentRole"] = stage["devRole"]
            data["workflow"]["author"] = office.profile((stage.get("active") or {}).get("profileId") or milestones.account(job,stage))["kind"]
            data["developmentGuide"] = guide
            if stage["lane"] == "review":
                writer = milestones.subject(job, stage)
                data["files"], data["reviewVersion"] = milestones.version(job, writer["revision"], stage["finalReview"])
                plan = next(s["draft"] for s in job["stages"] if s["id"] == development_guide.STAGE)
                data["milestone"] = plan["milestones"][stage["milestone"]-1]
                if stage["milestone"] == 1 and stage.get("commonPolicy"):
                    data["firstCheck"] = development_guide.first_check(plan)
                relevant = {*stage["deps"], stage.get("reviewRoot")}
                data["handoffs"] = [row for row in data["handoffs"] if row["taskId"] in relevant]
                return stage["brief"]
            data["handoffs"] = [row for row in data["handoffs"] if row["taskId"] in stage["deps"] and row["taskId"] != development_guide.STAGE]
            return ("같은 주 개발자가 화면과 코드를 일관되게 완성한다. 개발지침서 전체를 읽되 이번 assigned 범위를 구현하고 "
                    "현재 소스에 이어서 변경 파일과 실제 검증 결과를 제출한다. 이번 마일스톤 완료 기준을 충족하면 pass다.")
        if sid in job.get("devAccounts",{}):
            stage = next(s for s in job["stages"] if s["id"]==sid)
            actor = stage.get("active") or {}
            data["workflow"]["author"] = office.profile(actor.get("profileId") or job["devAccounts"][sid])["kind"]
            data["developmentRole"] = development_team.NAMES[sid]
            if guide:
                data["developmentGuide"] = guide
            if sid == development_team.DESIGN:
                return "개발지침서와 이번 요청에 맞춰 UX/UI와 구현 계약을 확정하고 담당 파일을 배정한다. assigned의 설계 양식을 따른다."
            design = next(s["draft"] for s in job["stages"] if s["id"]==development_team.DESIGN)
            data["teamDesign"] = {k:design[k] for k in ("report","contract","uxPaths","frontendPaths","backendPaths") if k in design}
            if sid==development_team.UX and stage.get("reportOnly"):
                return "화면 변경은 프론트엔드가 소유한다. 공통 설계에 따른 키보드·포커스·오류 복구 시나리오와 예상 결과를 report로 작성해 통합 검증에 인계한다."
            if data.get("draft") is not None:
                if sid=="code":
                    return "저장된 통합 코드, 확정 지침서, 실제 테스트 기록으로 남은 문제를 판정한다. 합의한 요구사항의 실제 결함이면 해당 파일·재현 조건·기대 결과만 feedback에 적어 revise한다. 미실행한 검사는 명시하고 요청 밖 확장만 남으면 그 근거와 함께 approve한다."
                return "개발 관제 담당자다. 이 역할이 맡은 파일과 공유 계약을 대조한다. 역할 내부의 실제 결함이면 파일과 재현 조건을 들어 revise, 다른 역할과 통합할 때 확인할 사항만 남으면 approve하고 후속 검증 항목을 feedback에 적는다."
            return ("개발지침서와 teamDesign의 화면 설계·API 계약을 따른다. developmentRole이 실제 담당 직무다. "
                    "assigned와 ownedPaths 범위에서 실행 가능한 파일 전체를 제출한다. 다른 역할의 변경은 통합 시 합쳐진다. "
                    "담당 범위의 구현이 완성되면 disposition은 pass다. 다른 역할과의 연동이나 외부 서비스 검증은 통합 시 확인할 사항으로 보고한다. 담당 파일에 실제 결함이 남았을 때만 changes와 구체적 근거를 적는다.")
        if guide:
            data["developmentGuide"] = guide
            return ("developmentGuide는 사용자가 열거나 저장하는 확정 Markdown 원본이다. 지침서의 범위와 채택 결정에 따라 "
                    "실제 소스 파일을 구현하고 완료 기준별로 검사한다. 이번 요청·채택한 코드 리뷰 및 이후 사용자의 명시적 변경을 반영하고 결과에 차이를 기록한다. "
                    "기존 코드가 없는 경우 새 작업 사본에 구현한다.")
        if data.get("draft") is not None:
            return "implementationBasis의 채택 기획 및 결정과 draft의 실제 구현을 비교해 검토한다."
        return ("현재 요청은 코드 구현이다. implementationBasis가 있으면 그 기획과 사용자의 채택·보류 결정을 기준으로 삼고, "
                "전체 내용과 첨부는 conversation의 해당 업무 원문을 참조한다. 여러 후보가 있으면 채택한 우선안을 구현한다. "
                "명시되지 않은 기술 선택은 요구에 맞춰 정하고 결과에 가정을 기록한다. 완성한 파일을 files로 제출한다. "
                "이전 인용을 쓸 때는 해당 원문의 citationIdsForThisTask를 따른다.")
    if f["action"] != DIRECT:
        data["originalRequest"] = f.get("originalRequest",job["command"])
        data["reviewFocus"] = job["command"]
        if f["mode"] == "document":
            data["command"] = data["originalRequest"]
    if f.get("reviewAccounts"):
        stage = next(s for s in job["stages"] if s["id"] == data["taskId"])
        data["workflow"]["author"] = office.profile(stage["reviewAccount"])["kind"]
        if stage.get("reviewRound") == 2:
            data["reviewIssues"] = job["initialReviewIssues"]
        elif job.get("reviewIssues"):
            data["reviewIssues"] = job["reviewIssues"]
            data["initialReviewIssues"] = job["initialReviewIssues"]
        by_id = {s["id"]:s for s in job["stages"]}
        for item in data.get("handoffs", []):
            draft = by_id[item["taskId"]]["draft"]
            if draft.get("positions"):
                item["positions"] = draft["positions"]
        if "reviewDecisions" in stage:
            data["reviewDecisions"] = stage["reviewDecisions"]
            data["openIssueIds"] = stage["openIssueIds"]
        return ("compareInputs의 두 원본과 originalRequest를 기준으로 reviewFocus를 반영한다. "
                "handoffs는 앞 회차 각 모델이 실제로 작성한 검토 의견이다. assigned에 따라 이번 단계의 결과를 report에 제출한다. "
                "이전 인용은 해당 원문의 citationIdsForThisTask를 따른다.")
    if f["action"] == CODE_REVIEW:
        source = office.jobs[f["inputs"][0]]
        guide = development_guide.reference(source)
        if guide:
            data["developmentGuide"] = guide
        if source.get("productDevelopment"):
            data["productPlan"] = next(s["draft"]["report"] for s in source["stages"] if s["id"] == product_development.FINAL)
        if source.get("milestoneFlow"):
            data["files"], data["reviewVersion"] = milestones.version(source, len(source["milestoneFlow"]["commits"]), whole=True)
            return "확정 지침서와 고정된 최종 저장본 전체를 대조해 결함과 검증 근거를 검토한다."
        stage = next(s for s in source["stages"] if s["id"] == "code")
        data["reviewVersion"] = dict(job=source["id"], before=stage.get("beforeFiles",{}),
                                     changes=stage["draft"]["files"], checks=stage.get("check") or [])
    return "과거 원문에 인용이 있으면 해당 원문의 citationIdsForThisTask에서 이번 작업에 맞는 식별자를 사용한다. " + {
        DIRECT: "이번 요청을 직접 수행한다. adopted는 사용자가 선택한 버전과 결정이다. 다른 후보와 보류한 내용은 참고용이다. 독립적인 초안을 제출한다.",
        CROSS: "compareInputs의 두 원본과 최초 요청을 읽는다. reviewFocus에 따라 상대 안의 채택할 점, 남는 이견과 이유를 밝히고 자신의 완결된 개선안을 제출한다. 문서이면 summary에 검토 의견, artifacts에는 개선한 실제 전체 파일을 넣는다.",
        MERGE: "compareInputs의 두 안을 originalRequest와 reviewFocus에 따라 통합한다. 충돌한 선택과 채택 근거를 밝히고 완성된 결과를 제출한다.",
        CODE_REVIEW: "reviewVersion과 files는 두 검토자에게 동일한 고정 버전이다. developmentGuide가 있으면 그 범위와 완료 기준을 구현과 대조한다. 변경 파일·행 또는 함수, 영향, 재현/테스트 근거와 수정 제안을 구분한다. 코드 변경을 수행하지 않는다.",
    }[f["action"]]


class ReferenceTools:
    """Read complete, versioned chat inputs on demand when the transcript exceeds the prompt budget."""
    name = "read_chat_record"

    def __init__(self, records, external=None, work=None):
        self.records = records
        self.external = external
        self.work = work
        self.specs = list(external.specs) if external else []
        self.entries = dict(external.entries) if external else {}
        if records:
            schema = {**wf.obj(job=wf.STR, offset={"type":"integer","minimum":0},find=wf.STR),"required":["job","offset"]}
            self.add(self.name, "Read up to 12000 characters of a referenced original at a character offset. Optional find locates text at or after that offset and returns the match position.", schema)
        if work:
            for tool in work.tools:
                writable = tool["name"] == "request_system_environment" or work.checkpoint and tool["name"] in ("write_work_file", "replace_work_text", "check_work_edits")
                self.add(tool["name"], tool["description"], tool["inputSchema"], read_only=not writable)

    def add(self, name, description, schema, read_only=True):
        self.entries[name] = (None, {"readOnly": read_only})
        self.specs.append(dict(type="function", name=name, description=description, inputSchema=schema))

    def call(self, name, args):
        if self.work and name in {tool["name"] for tool in self.work.tools}:
            try:
                return dict(text=self.work.tool(name, args), isError=False)
            except (ValueError, KeyError, TypeError) as exc:
                return dict(text=f"{name} · {str(exc)[:400]}", isError=True)
        if name != self.name:
            return self.external.call(name, args)
        value = self.records.get(args.get("job"))
        offset = args.get("offset")
        if value is None or type(offset) is not int or not 0 <= offset <= len(value):
            raise ValueError("대화 원문 번호와 읽을 위치를 확인해 주세요.")
        needle=args.get("find","")
        if not isinstance(needle,str):
            raise ValueError("검색할 문자열을 확인해 주세요.")
        if needle:
            start=value.find(needle,offset)
            if start<0:return dict(text="일치하는 원문이 없습니다.",isError=False)
            offset=max(offset,start-1000)
            return dict(text=f"match={start}, offset={offset}\n"+value[offset:offset+12000],isError=False)
        return dict(text=value[offset:offset+12000], isError=False)

    def close(self):
        if self.external:
            self.external.close()

    def fork(self, cancel):
        return ReferenceTools(self.records, self.external.fork(cancel) if self.external else None, self.work)


def prepare_references(data, external, work, provider):
    # Each entry retains the full transcript and file sources in the job store.
    records = {}
    rows = data.get("conversation", [])
    serialized = [json.dumps(row, ensure_ascii=False, separators=(",", ":")) for row in rows]
    rules = ""
    # These are already permission-filtered snapshots. The initial retrieval
    # ranking is a hint. Let the model inspect any authorized original.
    project=data.get("project") or {}
    sources=project.get("sources") or {}
    if provider in accounts.WORK_FAMILIES and sum(map(len,sources.values()))>18000:
        records.update({"project/"+name:body for name,body in sources.items()})
        data["project"]={**project,"sources":{},"sourceIndex":{
            name:dict(record="project/"+name,characters=len(body)) for name,body in sources.items()}}
        rules+="\nproject.sourceIndex는 열람 가능한 전체 원문 목록이다. 필요한 부분은 read_chat_record의 record 번호(job)와 offset으로 읽는다."
    handoff = data.get("developmentHandoff")
    if handoff and provider in accounts.WORK_FAMILIES and len(handoff["content"])>24000:
        key="handoff/"+handoff["name"]
        records[key]=handoff["content"]
        data["developmentHandoff"]=dict(name=handoff["name"],record=key,characters=len(handoff["content"]))
        rules+="\nread_chat_record로 developmentHandoff.record의 작업 기록과 다음 행동을 읽고 이어간다."
    guide = data.get("developmentGuide")
    if guide and provider in accounts.WORK_FAMILIES and len(guide["content"]) > 55000:
        key = "guide/" + guide["name"]
        records[key] = guide["content"]
        data["developmentGuide"] = dict(name=guide["name"], record=key, characters=len(guide["content"]))
        rules += "\ndevelopmentGuide.record는 확정 개발 지침서의 원문이다. read_chat_record로 끝까지 읽고 구현·검토한다."
    if sum(map(len, serialized)) > 55000 and provider in accounts.WORK_FAMILIES:
        catalog = []
        for row, value in zip(rows, serialized):
            records[row["job"]] = value
            catalog.append(dict(job=row["job"], number=row["number"], provider=row["provider"],
                                request=row["user"][:180], characters=len(value)))
        data["conversation"] = catalog
        data.pop("previousArtifacts", None)
        rules += "\nconversation은 전체 원문 목록이다. compareInputs 및 adopted의 원문은 read_chat_record로 끝까지 읽고, 이전 논의와 첨부는 필요한 원문을 조회한다."
    version = data.get("reviewVersion")
    files = data.get("files",{})
    if (not version and data.get("taskId")=="code" and data.get("developmentRole") and "draft" in data
            and provider in accounts.WORK_FAMILIES and sum(map(len,files.values()))>16000):
        for field in ("files","priorFileContents"):
            catalog={}
            for path,content in data.get(field,{}).items():
                key="integration/"+field+"/"+path
                records[key]=content
                catalog[path]=dict(job=key,characters=len(content))
            data[field]=catalog
        rules+="\n통합 검토의 files·priorFileContents는 파일 목록이다. 필요한 파일은 read_chat_record로 해당 위치의 본문을 확인한다."
    if version and provider in accounts.WORK_FAMILIES and sum(map(len,files.values())) + sum(map(len,version["before"].values())) > 55000:
        def pointers(tree, side):
            items = {}
            for path, content in tree.items():
                key = version["job"]+"/"+side+"/"+path
                records[key] = content
                items[path] = dict(job=key, characters=len(content))
            return items
        data["files"] = pointers(files,"after")
        data["reviewVersion"] = {**version, "before":pointers(version["before"],"before"),
                                 "changes":[{k:v for k,v in edit.items() if k!="content"} for edit in version["changes"]]}
        rules += "\nfiles와 reviewVersion.before에는 파일별 원문 위치가 있다. read_chat_record로 변경 전후 본문을 확인하고 리뷰한다."
    bridged_work = work if provider in ("claude","gemini") else None
    if not records and not bridged_work:
        return external, ""
    if bridged_work:
        data["fileNames"] = sorted(data["files"])
        rules += "\nread_work_file로 작업 사본을 읽고 check_work_edits로 변경을 검증할 수 있다."
    return ReferenceTools(records, external, bridged_work), rules
