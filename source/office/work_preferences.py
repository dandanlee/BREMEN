"""Preferences never initiate collaboration. Old access scopes still govern protected work."""
from . import accounts, comparison

ARCHIVE_THREAD = "office-dot"
ARCHIVE_TITLE = "이전 브리핑 기록"
TASKS = ("web", "ideas", "development", "document")


def archived(job):
    return bool(job and (job.get("thread")==ARCHIVE_THREAD or job.get("specialist")=="secretariat" or job.get("watch")))


def archived_labels(detail):
    """Translate former UI labels on the detached view only. Never edit requests, answers or stored events."""
    def label(text):
        if not isinstance(text,str):
            return text
        return (text.replace("비서실 전담 비서에게 배정했습니다.","브리핑 작성을 시작했습니다.")
                    .replace("비서실 제안을 작성했습니다.","브리핑을 작성했습니다.")
                    .replace("비서실 브리핑","브리핑")
                    .replace("비서실","브리핑")
                    .replace("배포 모니터","점검 기록")
                    .replace("정기 점검","점검"))

    for event in detail["events"]:
        event.update(agent=label(event.get("agent")),text=label(event["text"]))
    for stage in detail["stages"]:
        stage["title"]=label(stage["title"])
        if "lastActor" in stage:
            stage["lastActor"]=label(stage["lastActor"])
        for entry in stage["history"]:
            entry["agent"]=label(entry["agent"])
            if entry.get("text")=="비서실 제안을 작성했습니다.":
                entry["text"]=label(entry["text"])


def retire(office):
    # Quiesce old schedules even on restore. Keep every definition, last report and due time.
    changed = []
    for item in office.watches.values():
        if item.get("enabled"):
            item.update(enabled=False, previouslyEnabled=True)
            if "watches" not in changed:
                changed.append("watches")
    # Old projects were never eligible for sharing across services. Keep that boundary,
    # including when a project is in the trash at upgrade time.
    if office.org_state.get("members"):
        for key in ("projects","deleted_projects"):
            for project in getattr(office,key).values():
                if "protectedContext" not in project:
                    project["protectedContext"]=True
                    if key not in changed:
                        changed.append(key)
    if changed:
        office.save(meta=changed)


def project_accounts(project):
    """Only the project lead remains configurable. Older peer IDs stay in storage."""
    return {task:{"author":row["author"]} for task,row in project.get("workPreferences",{}).items()
            if task in TASKS and row.get("author")}


def save_accounts(office, value, previous):
    if value is None:
        return previous
    if not isinstance(value,dict) or value.keys()-set(TASKS):
        raise ValueError("프로젝트 실행 계정을 확인해 주세요.")
    result={task:{"partner":row["partner"]} for task,row in previous.items() if row.get("partner")}
    for task,row in value.items():
        if not isinstance(row,dict) or row.keys()-{"author"}:
            raise ValueError("프로젝트에는 업무별 실행 계정만 저장할 수 있습니다.")
        ident=row.get("author","")
        if ident=="":
            continue
        if not isinstance(ident,str):
            raise ValueError("프로젝트 실행 계정을 다시 선택해 주세요.")
        if previous.get(task,{}).get("author")!=ident:
            profile=office.profiles.get(ident,{})
            if not office.available_account(ident) or profile.get("kind") not in (*accounts.WORK_FAMILIES,"ollama"):
                raise ValueError("사용 가능한 계정을 선택해 주세요.")
        result.setdefault(task,{})["author"]=ident
    return result


def requires_saved_access(office, project, parent, flow, assignee, context):
    """Never opt saved material, private roles or prior restricted turns into multi-account use."""
    if not office.org_state.get("members"):
        return False
    p=office.projects.get(project,{})
    if (office.org_state["profile"]["privacy"]=="local" or p.get("protectedContext") or
            p.get("expertTeam") or assignee or (context or {}).get("grants") or
            (flow.get("roleChoice") or p.get("defaultRole") or "").startswith("member:")):
        return True
    refs=[parent,*flow.get("history",()),*flow.get("inputs",()),(flow.get("selection") or {}).get("job")]
    refs.extend(row.get("job") for row in flow.get("pending",()))
    if any(office.jobs.get(k,{}).get("organization") for k in refs):
        return True
    related={row["task"] for row in (context or {}).get("relatedConversations",())}
    return bool(related and any(j["number"] in related and j.get("organization") for j in office.jobs.values()))

def decision(office,job):
    if not comparison.batch(job) or job["status"]!="done":
        return None
    picked=comparison.choice(office,job)
    if picked=="all":return "모두 참고"
    if picked:return "채택" if picked==job["id"] else "다른 답변 채택"
    return "채택 대기"

def review_issue(job):
    if job.get("reviewState") in ("hold","repair","blocked","changed","unverified"):
        return "검토 확인 필요"
    if any(c.get("status") in ("fail","runner_error") for stage in job.get("stages",[]) for c in stage.get("check") or []):
        return "검증 실패"
    return None
