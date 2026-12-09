"""Bounded rework of a saved stage. Repaired drafts still follow the normal gates."""
import re

from . import workflow as wf
from .files import merge_edits

PLAN = wf.obj(cause=wf.STR, alternative=wf.STR, verification=wf.STR)
LEGACY_MISSING_SOURCE = "구현할 소스 파일 본문을 제출해 주세요."
EMPTY_IMPLEMENTATION = "새 작업 사본에 구현한 파일이 없습니다. 요청한 기능을 담은 소스 파일을 작성해 제출해 주세요."
FIRST_IMPLEMENTATION = wf.obj(**wf.REPORT["properties"], firstFile=wf.obj(path=wf.STR, content=wf.STR),
                              additionalFiles=wf.IMPLEMENT["properties"]["files"])
PATCH = wf.obj(summary=wf.STR, report=wf.STR, disposition=wf.choice("pass", "changes"),
               replacements=wf.arr(wf.obj(path=wf.STR, before=wf.STR, after=wf.STR)))


class UnchangedDraft(ValueError):
    """A valid implementation response left every requested target unchanged."""


def eligible(job, stage):
    if stage.get("id") == "development-guide":
        return False
    mode = stage.get("submittedMode") or job.get("mode") or (stage.get("draft") or {}).get("mode")
    return (not job.get("watch")
            and (mode in ("build", "change") or job.get("specialist") == "development"
                 or ("html" in job.get("requiredFormats", []) and re.search(r"게임|\bgame\b", job["command"], re.I))))


def schedule(stage, issue):
    if stage["group"] == "code" and issue in (LEGACY_MISSING_SOURCE, EMPTY_IMPLEMENTATION):
        stage["recovery"] = dict(status="ready", issue=EMPTY_IMPLEMENTATION,
            cause="구현 응답에 새 작업 사본에 적용할 소스 본문이 없습니다.",
            alternative="요청과 채택한 기획의 핵심 동작을 구현하고, 허용된 상대 경로와 전체 본문을 files의 write 항목으로 제출한다.",
            verification="제출한 파일을 작업 사본에 적용하고 검사 결과를 확인한다.")
        return
    old = stage.get("recovery") or {}
    stage["recovery"] = dict(status="pending", issue=issue[:3000], previousAlternative=old.get("alternative", ""))


def targets(files, ownership, issue):
    def mentioned(name):
        return re.search(r"(?<![A-Za-z0-9_./-])" + re.escape(name) + r"(?![A-Za-z0-9_/-]|\.[A-Za-z0-9_])", issue)
    return [name for name in files if (not ownership or name in ownership) and mentioned(name)]


def source_excerpt(text, issue):
    if len(text) <= 6000:
        return text
    chunks = [text[:1100]]
    for term in dict.fromkeys(re.findall(r"`([^`\n]{2,90})`", issue)):
        index = text.find(term.removesuffix("()"))
        if index >= 0:
            chunks.append(text[max(0,index-350):index+1000])
        if len(chunks) == 4:
            break
    return "\n…\n".join(chunks)


def patch_edits(result, files, allowed):
    if not result["replacements"] or len(result["replacements"]) > 32:
        raise wf.ResponseFormatError("수정할 위치를 1~32곳 지정해 주세요.")
    changed = {}
    for part in result["replacements"]:
        path, before, after = part["path"], part["before"], part["after"]
        if path not in allowed:
            raise wf.ResponseFormatError("검토에서 지정한 파일만 부분 수정할 수 있습니다.")
        text = changed.get(path, files[path])
        if not before or before == after or text.count(before) != 1:
            raise wf.ResponseFormatError(f"{path}에서 교체할 원문을 한 곳으로 특정할 수 없습니다.")
        changed[path] = text.replace(before, after, 1)
    edits = [dict(path=k, operation="write", content=v) for k,v in changed.items() if v != files[k]]
    if not edits:
        raise wf.ResponseFormatError("제출한 수정으로 파일이 달라지지 않았습니다.")
    return {k:result[k] for k in ("summary","report","disposition")} | {"files":edits}


def candidate_edits(base, candidate, edits, ownership):
    # A full response may repeat deletions from the saved draft. Validate
    # even the repeated entries before applying the incremental edits.
    repeated = {e["path"] for e in edits if e["operation"] == "delete" and e["path"] in base and e["path"] not in candidate}
    if repeated:
        merge_edits({**candidate, **dict.fromkeys(repeated, "")}, edits, ownership)
    return [e for e in edits if e["path"] not in repeated]


def changes_from_base(base, final):
    return [dict(path=name, operation="write" if name in final else "delete", content=final.get(name,""))
            for name in dict.fromkeys([*base,*final]) if base.get(name) != final.get(name)]
