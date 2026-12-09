"""Single-writer milestones and read-only reviews of committed revisions."""
from . import development_guide, recovery, workflow as wf
from .files import merge_edits

LEAD = "주 개발자"
REVIEWER = "독립 리뷰어"
FINAL = "delivery-review"

PLAN = ("serviceArchitecture에는 사용자·메뉴·책임·업무 흐름과 성공/실패 시나리오를, "
        "systemArchitecture에는 실행 환경·구성요소·저장소·외부 연동·데이터 흐름·경계와 주요 계약을 설계한다. "
        "서비스 기능이 어느 구성요소에서 실행되는지 연결하고 실제 연동과 목업의 경계를 명시한다. "
        "변경·결함 수정은 관련된 구조만 작성하고 영향 없는 아키텍처 항목은 빈 문자열로 둔다. "
        "첫 마일스톤의 outcome과 acceptance는 firstQuestion과 firstEvidence를 만족해야 한다. milestones는 하나씩 시연하고 검증할 수 있는 기능 단위로 "
        "작업의 실제 의존 관계와 확인이 필요한 지점에 맞춰 8개 이내로 나눈다. 각 title, outcome, acceptance와 앞 단계 중 실제 의존하는 번호(1부터)를 dependsOn에 적는다.")
REVIEW = ("사용자 원문, 채택 결정, 지침서, 해당 저장본과 검사 결과를 대조한다. 코드 변경 권한은 주 개발자에게 있다. "
          "확인된 결함의 파일·함수, 영향, 재현 조건과 기대 결과를 report에 적는다. 진행 중인 후속 범위는 제외한다. "
          "중대한 계약 위반 등 후속 작업을 막으면 impact=blocking, 일반 수정은 fix, 통과 또는 선택적 제안은 none으로 표시한다. "
          "수정이 필요하면 disposition=changes, 통과하면 pass다.")
REVIEW_POLICY = ("지침서가 원문에 없는 의무를 만들거나 요청을 누락했으면 원문 근거와 정정할 내용을 guideCorrection에 쓴다. "
                 "정정이 없으면 빈 문자열이다. 정정 후 남은 실제 구현 결함만 fix 또는 blocking으로 돌린다. "
                 "검증되지 않은 환경과 화면, 실제 조작 범위는 report에 명시한다.")


def tag(stage, lane, skills):
    role = LEAD if lane == "lead" else REVIEWER
    stage.update(lane=lane, specialty=role, devRole=role, skills=list(skills))
    return stage


def install(job, peer):
    if not any(s["id"] == development_guide.STAGE for s in job["stages"]):
        development_guide.add_stage(job)
    guide = next(s for s in job["stages"] if s["id"] == development_guide.STAGE)
    tag(guide, "lead", guide["skills"])
    guide["brief"] += " " + PLAN
    job["stages"].remove(next(s for s in job["stages"] if s["id"] == "code"))
    job["milestoneFlow"] = dict(peer=peer, baseline=dict(job["files"]), commits=[])
    job["route"]["rationale"] = "개발 지침서에 서비스·시스템 구조를 설계하고 주 개발자가 구현합니다. 독립 리뷰어는 마일스톤별 저장본을 검토합니다."


def validate_plan(rows):
    if not 1 <= len(rows) <= 8:
        raise ValueError("검증 가능한 개발 마일스톤을 1~8개 작성해 주세요.")
    for i, row in enumerate(rows, 1):
        if not all(row[k].strip() for k in ("title", "outcome", "acceptance")):
            raise ValueError(f"M{i}의 이름, 구현 범위, 완료 기준을 채워 주세요.")
        deps = row["dependsOn"]
        if any(n < 1 or n >= i for n in deps) or len(set(deps)) != len(deps):
            raise ValueError(f"M{i}의 선행 번호는 중복 없이 앞선 마일스톤에서 선택해 주세요.")


def review(sid, writer, final=False):
    title = "최종 인수 리뷰" if final else writer["title"] + " · 독립 리뷰"
    brief = REVIEW
    if writer.get("commonPolicy"):
        brief += " " + REVIEW_POLICY
    if final:
        brief += " 최종 저장본 전체로 원래 요청, 두 아키텍처, 모든 마일스톤, 이전 지적, 실행 방법과 사용 흐름을 검토한다."
    stage = wf.stage(sid, "review", title, brief, writer["tier"], [writer["id"]])
    stage.update(reportOnly=True, subject=writer["id"], finalReview=final, milestone=writer["milestone"],
                 commonPolicy=bool(writer.get("commonPolicy")))
    return tag(stage, "review", writer["skills"])


def expand(job, guide):
    rows = guide["draft"]["milestones"]
    ids = [f"milestone-{i}" for i in range(1, len(rows))] + ["code"]
    reviews = []
    for i, row in enumerate(rows):
        title = f"M{i+1} · {row['title']}"
        brief = row["outcome"] + "\n완료 기준 · " + row["acceptance"]
        if i == 0 and guide.get("commonPolicy"):
            brief += "\n" + development_guide.first_check(guide["draft"])
        deps = [guide["id"], *(ids[n-1] for n in row["dependsOn"])]
        writer = wf.stage(ids[i], "code", title, brief, guide["tier"], deps)
        writer["commonPolicy"] = bool(guide.get("commonPolicy"))
        writer.update(milestone=i+1, ancestors=sorted({n for n in row["dependsOn"]} |
                      {a for s in job["stages"] if s["id"] in deps for a in s.get("ancestors", [])}))
        job["stages"].append(tag(writer, "lead", guide["skills"]))
        final = i == len(rows)-1
        check = review(FINAL if final else ids[i]+"-review", writer, final)
        if final:
            check["deps"].extend(reviews)
        job["stages"].append(check)
        reviews.append(check["id"])


def eligible(job, stage):
    lane = stage.get("lane")
    if not lane:
        return True
    # An uncommitted code draft (including failed checks or owner approval) owns
    # the writer lane until it commits. Later writes must never invalidate it.
    return not any(s is not stage and s.get("lane") == lane and
                   (s["state"] == "running" or lane == "lead" and s["state"] != "done" and
                    "writeBase" in s)
                   for s in job["stages"])


def record(job, stage):
    flow = job["milestoneFlow"]
    flow["commits"].append(stage["id"])
    stage["revision"] = len(flow["commits"])


def version(job, revision, whole=False):
    flow = job["milestoneFlow"]
    if not 1 <= revision <= len(flow["commits"]):
        raise ValueError("리뷰할 저장 버전을 찾을 수 없습니다.")
    stages = {s["id"]:s for s in job["stages"]}
    files = dict(flow["baseline"])
    for sid in flow["commits"][:revision]:
        previous = files
        writer = stages[sid]
        files = merge_edits(files, writer["draft"]["files"], [])
    start = flow["baseline"] if whole else previous
    edits = recovery.changes_from_base(start, files)
    return files, dict(job=job["id"], revision=revision, changes=edits,
                       before={e["path"]:start[e["path"]] for e in edits if e["path"] in start},
                       checks=writer.get("check") or [])


def subject(job, stage):
    writers = job["milestoneFlow"]["commits"]
    if stage.get("reviewedRevision"):
        sid = writers[stage["reviewedRevision"]-1]
    else:
        sid = writers[-1] if stage["finalReview"] and writers else stage["subject"]
    return next(s for s in job["stages"] if s["id"] == sid)


def account(job, stage):
    if stage.get("lane") != "review":
        return job["profileId"]
    flow = job["milestoneFlow"]
    # A blocked Claude writer can hand off to GPT. A new GPT revision goes to
    # the original independent Claude session; previously saved reviews keep their author pairing.
    if flow["commits"]:
        writer = subject(job, stage)
        author = writer.get("draftAccount") or next((r.get("profileId") for r in reversed(writer["history"]) if r.get("profileId")), None)
        if author == flow["peer"] or (author and author in {h["to"] for h in job.get("quotaHandoffs",{}).values()}):
            return job["profileId"]
    return flow["peer"]


def feedback(job, stage):
    development_guide.amend(job, stage)
    if stage["draft"]["impact"] == "none":
        return
    stages = job["stages"]
    attempt = stage.get("attempt", 0)+1
    root = stage.get("reviewRoot", stage["id"])
    sid = f"{root}-fix-{attempt}"
    fix = wf.stage(sid, "code", stage["title"].split(" · 보완")[0]+f" · 보완 {attempt}",
                   "현재 최신 소스에서 다음 리뷰 지적을 확인하고 수정한다. 후속 구현은 보존한다.\n"+stage["draft"]["report"],
                   stage["tier"], [stage["id"]])
    fix.update(milestone=stage["milestone"], repair=True, commonPolicy=bool(stage.get("commonPolicy")))
    tag(fix, "lead", stage["skills"])
    again = review(sid+"-review", fix, stage["finalReview"])
    again.update(reviewRoot=root, attempt=attempt)
    if attempt % 3 == 0:
        fix["roleError"] = "두 차례 보완 뒤에도 지적이 남았습니다. 검토 근거를 확인하고 보완을 재개해 주세요."
    if not stage["finalReview"]:
        final = next(s for s in stages if s["id"] == FINAL)
        final["deps"].append(again["id"])
        if stage["draft"]["impact"] == "blocking":
            for step in stages:
                if step["state"] == "waiting" and stage["milestone"] in step.get("ancestors",[]) and "writeBase" not in step:
                    step["deps"].append(again["id"])
    # Repairs get the next free writer slot. A review of another milestone
    # and the currently running writer retain their immutable working bases.
    position = next((i for i,s in enumerate(stages) if s.get("lane") == "lead" and s["state"] == "waiting"
                     and not s.get("draft") and not s.get("repair")), len(stages))
    stages[position:position] = [fix, again]
