"""Independent primary answers. Only the user's choice can become the next working copy."""
from . import accounts, debate, project_folders


def validate(office, participants):
    kinds = set()
    for key in participants:
        profile = office.profiles.get(key, {})
        kind = profile.get("kind")
        health = office.health.get(key, {})
        if (kind not in accounts.WORK_FAMILIES or kind in kinds or not office.available_account(key)
                or not accounts.eligible(kind, health) or health.get("state") != "ready" or health.get("billingNote")):
            raise ValueError("답변 비교에는 사용 가능한 서로 다른 서비스의 구독 계정을 선택해 주세요.")
        kinds.add(kind)


def batch(job):
    flow = job.get("flow") or {}
    return flow.get("batch") if flow.get("comparison") else None


def choice(office, job):
    return office.thread_state.get(job["thread"], {}).get("comparisonChoices", {}).get(batch(job))


def relevant(office, job):
    # A project summary must never pick a runner-up just because it finished last.
    return not batch(job) or choice(office, job) == job["id"]


def context(office, turns, target):
    """Resolve each past comparison independently, before planning or collecting files."""
    selected = {}
    if target and any(t["id"] == target and batch(t) for t in turns):
        selected[batch(office.jobs[target])] = target
    result = []
    for job in turns:
        group = batch(job)
        if not group:
            result.append(job)
            continue
        picked = selected.get(group) or choice(office, job)
        if picked == job["id"] or picked == "all" and job["status"]=="done":
            result.append(job)
        elif not picked and job["status"] == "done":
            raise ValueError("비교한 답변 중 이어갈 답변을 채택하거나 모두 참고를 선택해 주세요.")
    return result


def use_all(office, thread, group):
    office.require_visible_thread(thread)
    rows = office.chat_turns(thread)
    if not rows or not group or batch(rows[-1]) != group:
        raise ValueError("마지막 비교 결과를 확인해 주세요.")
    if any(batch(j)==group and j["status"] not in ("done","failed","cancelled") for j in rows):
        raise ValueError("비교 중인 작업을 마친 뒤 모두 참고를 선택해 주세요.")
    if sum(batch(j)==group and j["status"]=="done" for j in rows)<2:
        raise ValueError("완료된 답변이 두 개 이상 필요합니다.")
    state=office.thread_state.setdefault(thread,{})
    state.setdefault("comparisonChoices",{})[group]="all"
    state.pop("selection",None)
    office.save(meta="thread_state")
    return True


def defer_folder(job):
    link = job["folderWork"]
    changed = job.get("editCode") and project_folders.hashes(job["files"]) != link["baseline"]
    link["report"] = dict(state="candidate" if changed else "unchanged", written=[],
        message="변경은 이 답변의 사본에만 있습니다. 채택 후 폴더에 반영할 수 있습니다." if changed else "연결 폴더를 변경하지 않았습니다.")


def publish(office, thread, ident):
    # Called under the office lock. Selecting an answer alone never writes to the user's folder.
    office.require_visible_thread(thread)
    job = office.jobs.get(ident)
    if (not job or job["thread"] != thread or job["status"] != "done" or not batch(job)
            or choice(office, job) != ident):
        raise ValueError("이 대화에서 채택한 답변의 사본만 반영할 수 있습니다.")
    link = job.get("folderWork") or {}
    report = link.get("report") or {}
    if report.get("state") != "candidate":
        if report.get("state") == "saved":
            return report
        raise ValueError("반영할 변경이 없습니다. 최신 작업 상태를 확인해 주세요.")
    del link["report"]
    project_folders.publish(office, job)
    office.save(job)
    return link["report"]
