"""The two-stage development route. Only the published plan crosses into the writer's prompt."""
from . import artifacts, development_guide, workflow as wf

ASTRA = "gpt-6.2-astra"
OPUS = "claude-opus-5-5"
FINAL = "product-plan"
FAMILIES = ("claude", "codex")
LABELS = {"claude": "Opus", "codex": "Astra"}


def install(job, accounts):
    stages = []
    for phase, title in (("draft", "독립 기획"), ("review", "상호 검토")):
        deps = [] if phase == "draft" else ["draft-" + family for family in FAMILIES]
        for family in FAMILIES:
            stage = wf.stage(phase+"-"+family, "plan", LABELS[family]+" · "+title, "", deps=deps)
            stages.append((stage, family))
    final = wf.stage(FINAL, "plan", "Astra · 최종 기획안 통합", "", deps=["review-"+f for f in FAMILIES])
    writer = next(stage for stage in job["stages"] if stage["id"] == "code")
    writer.update(title="Opus · 단독 구현과 검증", deps=[FINAL])
    stages.extend(((final, "codex"), (writer, "claude")))
    for stage, family in stages:
        stage.update(productAccount=accounts[family], productModel=OPUS if family=="claude" else ASTRA,
                     productEffort="medium" if stage is writer else "high", devRole=stage["title"],
                     reportOnly=stage is not writer, skills=[])
    job["productDevelopment"] = True
    job["stages"] = [stage for stage, _ in stages]
    job["route"]["rationale"] = "Opus와 Astra가 독립 기획과 상호 검토를 진행합니다. Astra가 통합한 최종 기획안을 새 Opus 세션에 전달해 구현하고 검증합니다."
    job.pop("artifacts", None)  # A predecessor's guide is an input to planning only.


def context(office, job, stage):
    sid = stage["id"]
    stages = {s["id"]: s for s in job["stages"]}
    data = dict(taskId=sid, taskTitle=stage["title"])
    if sid == "code":
        plan = stages[FINAL]["draft"]["report"]
        data.update(command="아래 최종 기획안에 따라 프로젝트를 구현하고 검증해 주세요.\n\n"+plan,
                    files=dict(job["files"]), ownedPaths=list(stage["paths"]), developmentRole="단독 개발자")
        updates = job.get("notes", [])[stages[FINAL].get("planNotes", 0):]
        if updates:
            data["updates"] = list(updates)
        if stage.get("draft"):
            data["previousDraft"] = stage["draft"]
        if stage.get("check"):
            data["localChecks"] = stage["check"]
        if stage.get("recovery"):
            data["recovery"] = dict(stage["recovery"])
        rules = ("최종 기획안과 현재 프로젝트로 구현하고 직접 검증한다. 화면이 있으면 주 사용 흐름과 주요 상태를 확인한다. "
                 "실행 방법과 실제 확인한 결과, 미검증 범위를 report에 남긴다. " + development_guide.ENVIRONMENT_RULE)
    else:
        data["command"] = job["command"]
        flow = job.get("flow") or {}
        selected = flow.get("selection") or {}
        source = office.jobs.get(selected.get("job") or job.get("parent"))
        if source:
            data["priorRequest"] = source.get("flow", {}).get("originalRequest") or source["command"]
            data["priorResult"] = source["result"]
            prior_plan = next((s for s in source["stages"] if s["id"] == FINAL and s["state"] == "done"), None)
            if prior_plan:
                data["priorProductPlan"] = prior_plan["draft"]["report"]
            elif development_guide.published(source):
                data["priorDevelopmentGuide"] = development_guide.reference(source)["content"]
            if selected.get("note"):
                data["userDecision"] = selected["note"]
        if job.get("notes"):
            data["updates"] = list(job["notes"])
        project = job.get("projectContext") or {}
        for key in ("instructions", "sources"):
            if project.get(key):
                data[key] = project[key]
        if job.get("workRole"):
            data["workRole"] = {k:v for k,v in job["workRole"].items() if k not in ("target", "room")}
        if job.get("skillPack"):
            data["skills"] = [dict(name=s["name"], instructions=s["instructions"], references=s["references"])
                              for s in job["skillPack"].values()]
        if job["files"]:
            data["files"] = job["files"]
        evidence = office.answer_evidence(job)
        if evidence.get("documents") or evidence.get("web"):
            data["evidence"] = evidence
        if sid.startswith("draft-"):
            rules = "사용자 요청과 제공 자료를 근거로 짧고 구체적인 독립 제품 기획안을 한국어로 작성한다. 구현은 개발자가 담당한다."
        elif sid.startswith("review-"):
            own = sid.split("-", 1)[1]
            peer = next(f for f in FAMILIES if f != own)
            data.update(ownDraft=stages["draft-"+own]["draft"]["report"], peerDraft=stages["draft-"+peer]["draft"]["report"])
            rules = "동료의 기획안을 한 번 검토한다. 채택할 점, 다르게 해석한 점, 보완할 점과 근거를 간단히 작성한다."
        else:
            stage["planNotes"] = len(job.get("notes", []))
            data["drafts"] = {f: stages["draft-"+f]["draft"]["report"] for f in FAMILIES}
            data["reviews"] = {f: stages["review-"+f]["draft"]["report"] for f in FAMILIES}
            rules = ("두 초안과 상호 검토를 결합해 짧고 독립적으로 읽히는 최종 제품 기획안을 작성한다. "
                     "새 개발자가 이 기획안만 받는다. 사용자 요구, 채택 결정, 제약과 필요한 검증 기준을 본문에 담는다.")
        rules += " report에 본문을 제출한다."
    if stage.get("feedback"):
        data["feedback"] = stage["feedback"]
    return data, rules


def publish(job, text):
    item, = artifacts.prepare([dict(name=f"최종기획안-{job['number']:03d}.md", content=text)], ["md"])
    item.update(purpose=artifacts.PLAN_PURPOSE, sourceNumber=job["number"])
    return item
