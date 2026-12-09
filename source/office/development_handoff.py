"""A durable Markdown handoff derived from the same saved stages as the source edits."""
import base64

from . import development_guide, screen_review

NAME = "HANDOFF.md"
RULE = ("담당이 바뀌어도 작업을 이어갈 수 있게 한다. 개발 단계에서는 report 또는 해당 단계의 summary·feedback에 "
        "실제 완료한 일과 결정 이유, 변경한 파일, 실행한 검사와 결과, 미검증 사항 및 다음 행동을 구분해 남긴다. "
        "브레멘은 이 기록으로 HANDOFF.md를 갱신한다. 인계받으면 developmentHandoff와 실제 저장된 코드부터 읽고 이어간다.")


def applies(job):
    return (job.get("specialist")=="development" or job.get("mode") in ("build","change")) and job.get("flow",{}).get("action")!="codeReview"


def needs_document(job):
    # The primary pipeline reuses the development runner even for plain chat.
    # Keep its recovery logic independent of the user-facing handoff file.
    flow=job.get("flow",{})
    if not applies(job):
        return False
    return bool(not flow.get("primary") or job.get("developmentHandoff") or job.get("editCode")
                or flow.get("mode")=="development" or flow.get("screenPlan")=="on"
                or flow.get("milestoneReview") in ("on","final"))


def document(job):
    states={"waiting":"대기","running":"진행 중","approval":"승인 대기","done":"완료"}
    parts=[f"# 개발 인계 · 업무 #{job['number']:03d}", "## 요청", job["command"]]
    guide=development_guide.published(job)
    if guide:
        parts.append("구현 기준 문서 · "+guide["name"])
    if job.get("notes"):
        parts.extend(["## 사용자 추가 지시","\n".join("- "+n for n in job["notes"])])
    if job.get("quotaHandoffs"):
        parts.append("## 계정 인계")
        for record in job["quotaHandoffs"].values():
            parts.append(f"- {record['fromLabel']} → {record['toLabel']} · {record['stage']} · {record['reason']}")
    parts.append("## 단계별 작업 기록")
    for s in job["stages"]:
        draft=s.get("draft") or {}
        batch=s.get("fileCheckpoint") or {}
        state="중단" if s.get("roleError") else states.get(s["state"],s["state"])
        active=s.get("active") or {}
        lines=[f"### {s['title']} · {state}"]
        if active.get("profileLabel"):
            lines.append("실행 담당 · "+active["profileLabel"])
        report=draft.get("report") or draft.get("summary") or draft.get("feedback") or draft.get("rationale")
        if report:
            lines.append(str(report)[:1200])
        if draft.get("contract"):
            lines.append("공유 구현 계약 · "+draft["contract"][:1600])
        for note in batch.get("reports",[]):
            if note:lines.append("저장된 묶음 · "+note[:500])
        edits=s.get("pendingEdits",batch.get("edits",[])+draft.get("files",[]))
        saved={e["path"] for e in edits}
        if edits:
            lines.append("저장된 변경 · "+", ".join(e["path"]+(" (삭제)" if e.get("operation")=="delete" else "") for e in edits))
        paths=s.get("paths") or []
        remaining=[p for p in paths if p not in saved]
        if remaining and s["state"]!="done":
            lines.append("남은 담당 파일 · "+", ".join(remaining))
        checks=s.get("check") or batch.get("checks") or []
        if checks:
            lines.append("검사 기록\n"+"\n".join(f"- {c.get('path','')} · {c.get('check','검사')} · {c.get('status','')} {str(c.get('detail',''))[:220]}" for c in checks))
        elif saved:
            lines.append("검사 기록 없음")
        issue=s.get("roleError") or s.get("feedback")
        if issue:lines.append("확인할 사항 · "+issue[:850])
        parts.append("\n".join(lines))
    pending=[s for s in job["stages"] if s["state"]!="done"]
    done={s["id"] for s in job["stages"] if s["state"]=="done"}
    ready=[s["title"] for s in pending if all(k in done for k in s["deps"])]
    parts.extend(screen_review.handoff(job))
    parts.extend(["## 다음 행동"," · ".join(ready) if ready else ("선행 단계 완료 후 계속" if pending else "개발 단계 완료")])
    if job.get("error"):parts.append(job["error"][:1000])
    return {"name":NAME,"content":"\n\n".join(parts)+"\n"}


def file(job):
    doc=job.get("developmentHandoff")
    if doc:
        raw=doc["content"].encode()
        return dict(name=doc["name"],kind="md",size=len(raw),purpose="developmentHandoff",data=base64.b64encode(raw).decode("ascii"))
