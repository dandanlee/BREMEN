"""Turn an approved development guide into disjoint implementation assignments."""
from . import development_guide, workflow as wf
from .files import check_tree, merge_edits, paths_overlap, safe_path

DESIGN = "dev-design"
FRONT = "dev-frontend"
BACK = "dev-backend"
UX = "dev-ux"
WRITERS = (UX, FRONT, BACK)
NAMES = {UX:"UX/UI 디자이너", DESIGN:"UX/UI 디자이너", FRONT:"프론트엔드 엔지니어", BACK:"백엔드 엔지니어", "code":"통합 검증"}
BRIEFS = {
    DESIGN: ("개발지침서와 현재 프로젝트를 기준으로 사용자 흐름, 화면 구조, 입력·로딩·오류·빈 상태와 접근성을 report에 설계한다. "
             "양쪽이 그대로 구현할 API 경로·메서드·입출력·오류·샘플 데이터 및 실행 방식을 contract에 명시한다. "
             "uxPaths(디자인·스타일·접근성 구성요소), frontendPaths(화면 동작), backendPaths(서버)에는 각 담당자가 실제 작성할 파일의 정확한 상대 경로를 중복 없이 나눈다. "
             "공유 설정·통합 테스트·로컬 실행 안내도 한쪽에만 맡긴다. 새 화면과 서버를 만드는 서비스는 세 직무 모두에 독립적으로 구현할 파일을 배정한다. "
             "단일 계층 요청이면 해당 없는 목록을 비우고 report에 근거를 적는다. 로컬 목업은 합의한 흐름을 시연하는 데 필요한 구성만 배정한다. 기존 프로젝트 구조와 이번 변경 범위를 존중한다."),
    UX: "사용자 흐름과 공통 계약에 맞춰 담당 디자인·스타일·접근성 파일을 구현한다. ownedPaths만 제출한다.",
    FRONT: "UX/UI 설계와 API 계약에 맞춰 화면, 사용자 상호작용과 담당 테스트를 구현한다. ownedPaths의 변경만 제출한다.",
    BACK: "합의한 API 계약에 맞춰 서버·데이터 처리·연동과 담당 테스트 및 실행 설정을 구현한다. ownedPaths의 변경만 제출한다.",
}
PATH_RULES = " 실제 파일 경로만 쓰고 숨김 폴더·인증 파일은 제외한다. 설정 예시는 config.example.toml 등 공개 가능한 이름과 가짜 값으로 작성한다."


def can_resume(job):
    if (job["status"] not in ("paused","blocked","failed") or job.get("devAccounts") or job.get("milestoneFlow") or job.get("productDevelopment")
            or (job.get("flow") or {}).get("mode")!="development" or job.get("specialist")!="development"):
        return False
    return bool(development_guide.published(job) and any(
        s["id"]=="code" and s["state"]=="waiting" and not s.get("draft") for s in job["stages"]))


def install(job):
    code = next(s for s in job["stages"] if s["id"] == "code")
    lead = job.get("profileId",job["provider"])
    job["devAccounts"] = dict.fromkeys((DESIGN,*WRITERS,"code"),lead)
    for stage in job["stages"]:
        if stage["id"]=="development-guide" and stage["state"]!="done":
            stage.update(devRole="제품·기능 기획자",specialty="제품·기능 기획자")
            job["devAccounts"][stage["id"]] = lead
    design = wf.stage(DESIGN, "design", "UX/UI 설계 및 구현 분담", BRIEFS[DESIGN]+PATH_RULES, code["tier"], code["deps"])
    design.update(devRole=NAMES[DESIGN], specialty=NAMES[DESIGN], skills=list(code["skills"]), reportOnly=True)
    code.update(deps=[DESIGN], devRole=NAMES["code"], specialty=NAMES["code"], title="구현 통합 및 프로젝트 테스트")
    job["stages"].insert(job["stages"].index(code),design)


def validate_design(job, draft):
    if not draft["report"].strip() or not draft["contract"].strip():
        raise ValueError("화면 설계와 양쪽 구현이 공유할 인터페이스 계약을 작성해 주세요.")
    names = draft.get("uxPaths",[]) + draft["frontendPaths"] + draft["backendPaths"]
    if not names:
        raise ValueError("실제로 구현할 파일을 한 개 이상 배정해 주세요.")
    for path in names:
        try:
            safe_path(path)
        except ValueError as exc:
            raise ValueError(f"배정 파일 {path[:250]!r} · {exc} 공개 설정 예시는 config.example.toml 등을 사용하세요.") from exc
    collision = paths_overlap(names)
    if collision:
        raise ValueError("양쪽이 서로 다른 파일을 담당하도록 경로를 수정해 주세요. " + collision)
    # Include existing paths to catch case-only duplicates and file/directory collisions.
    check_tree({**dict.fromkeys(names,""), **job["files"]})


def assign_writers(job, design):
    code = next(s for s in job["stages"] if s["id"]=="code")
    writers = []
    for sid, field in ((UX,"uxPaths"),(FRONT,"frontendPaths"),(BACK,"backendPaths")):
        paths = design["draft"].get(field,[])
        if paths:
            s = wf.stage(sid,"code",NAMES[sid]+" 구현",BRIEFS[sid]+PATH_RULES,code["tier"],[DESIGN],paths)
            s.update(devRole=NAMES[sid],specialty=NAMES[sid],skills=list(code["skills"]))
            writers.append(s)
        elif sid==UX and "uxPaths" in design["draft"] and design["draft"]["frontendPaths"]:
            # Inline or existing single-file UIs can have only one writer. UX still supplies the acceptance scenarios.
            ux = wf.stage(UX,"design","UX/UI 사용 흐름 검증 기준","공유 계약에 맞춰 화면 상태별 접근성·키보드 흐름과 통합 시 확인할 구체적인 동작을 작성한다.",code["tier"],[DESIGN])
            ux.update(devRole=NAMES[UX],specialty=NAMES[UX],reportOnly=True,skills=list(code["skills"]))
            writers.append(ux)
    idx = job["stages"].index(code)
    job["stages"][idx:idx] = writers
    code["deps"] = [s["id"] for s in writers]


def prepare_tests(job):
    writers = [s for s in job["stages"] if s["id"] in WRITERS]
    if not writers or any(s["state"]!="done" for s in writers):
        return
    code = next(s for s in job["stages"] if s["id"]=="code")
    edits = [e for s in writers for e in s["draft"].get("files",[])]
    merge_edits(job["files"], edits, [])
    report = "\n\n".join("### "+s["devRole"]+"\n"+s["draft"]["report"] for s in writers)
    remarks = [s["scopeDecision"] for s in writers if s.get("scopeDecision")]
    if remarks:
        report += "\n\n### 개발 관제 인계\n" + "\n".join(remarks)
    code.update(draft=dict(summary="역할별 구현을 통합했습니다.",report=report,disposition="pass",files=edits),retryTests=True)


def stopped_integration(job):
    if (job.get("milestoneFlow") or job.get("productDevelopment") or job.get("flow", {}).get("primary")) and job["status"] in ("blocked", "paused", "failed"):
        for stage in job["stages"]:
            if (stage.get("lane") == "lead" or stage["id"] == "code") and stage["state"] != "done" and "pendingEdits" in stage:
                return dict(files=stage["pendingEdits"], report="주 개발자가 마지막으로 저장한 미확정 소스 초안입니다.")
            if (stage.get("lane") == "lead" or stage["id"] == "code") and stage["state"] != "done" and (stage.get("draft") or {}).get("files"):
                try:
                    merge_edits(job["files"], stage["draft"]["files"], [])
                except ValueError:
                    break
                return stage["draft"]
        if job.get("milestoneFlow", {}).get("commits"):
            return dict(files=[], report="마지막으로 저장된 마일스톤의 소스입니다.")
    if job.get("devAccounts") and job["status"] in ("blocked","paused","failed"):
        stage=next((s for s in job["stages"] if s["id"]=="code"),{})
        draft=stage.get("draft") or {}
        if draft.get("files"):
            return draft


def chunk_scope(job, stage, data):
    if stage["id"] not in WRITERS or stage["phase"]!="author" or stage.get("draft"):
        return
    paths = stage["paths"]
    # Existing-file edits can be cross-cutting. Split independently owned new files only.
    if (len(paths)<=5 and not stage.get("batchSize")) or any(p in job["files"] for p in paths):
        return
    saved = stage.get("fileCheckpoint",{})
    pos = len(saved.get("edits",[]))
    if pos>=len(paths):
        return
    data["ownedPaths"] = paths[pos:pos+stage.get("batchSize",4)]
    data["fileBatch"] = dict(allPaths=paths,completed=pos)
    data["files"] = merge_edits(data["files"], saved.get("edits",[]), paths)


def checkpoint(job, stage, data, result, checks):
    paths = data["ownedPaths"]
    edits = result["files"]
    merge_edits(data["files"], edits, paths)
    if {e["path"] for e in edits if e["operation"]=="write" and e["content"].strip()} != set(paths):
        raise ValueError("이번 묶음의 파일 전체를 작성해 주세요. "+", ".join(paths))
    previous = stage.get("fileCheckpoint",{})
    all_edits = previous.get("edits",[]) + edits
    reports = previous.get("reports",[]) + [result["report"]]
    all_checks = previous.get("checks",[]) + list(checks or [])
    needs_review = previous.get("needsReview") or result["disposition"]=="changes"
    if len(all_edits)<len(stage["paths"]):
        stage.update(fileCheckpoint=dict(edits=all_edits,reports=reports,checks=all_checks,needsReview=needs_review),
                     state="waiting",draft=None,revisions=0,failures=0,feedback="",check=all_checks)
        stage.pop("recovery",None)
        return False
    result.update(files=all_edits,report="\n\n".join(reports),disposition="changes" if needs_review else "pass")
    stage["check"] = all_checks
    stage.pop("fileCheckpoint",None)
    return True


def scope_reviewable(job, stage):
    draft = stage.get("draft") or {}
    integration=stage["id"]=="code" and job.get("devAccounts") and stage.get("check")
    if ((stage["id"] not in WRITERS and not integration) or draft.get("disposition")!="changes" or not draft.get("files")
            or any(c["status"] in ("fail","runner_error") for c in stage.get("check") or [])):
        return False
    try:
        merged = merge_edits(job["files"],draft["files"],stage["paths"])
        return all(p in job["files"] or merged.get(p,"").strip() for p in stage["paths"])
    except (KeyError,ValueError):
        return False
