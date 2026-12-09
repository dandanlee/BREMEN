"""Optional delivery requirements and explicit, local observations about finished work."""
import unicodedata

from .files import safe_path


def requirements(value):
    if value is None:
        return {}
    if not isinstance(value, dict) or set(value) - {"criteria", "requiredFiles", "sample"}:
        raise ValueError("완료 조건을 다시 확인해 주세요.")
    result = {}
    for key in ("criteria", "requiredFiles"):
        rows = value.get(key, [])
        if not isinstance(rows, list):
            raise ValueError("조건과 파일은 목록으로 입력해 주세요.")
        seen=set()
        for row in rows:
            if not isinstance(row, str) or not row.strip() or "\n" in row or "\r" in row:
                raise ValueError("한 줄에 비어 있지 않은 항목 하나를 입력해 주세요.")
            text = row.strip()
            if key == "requiredFiles":
                text = unicodedata.normalize("NFC", safe_path(text))
            if text not in seen:
                seen.add(text)
                result.setdefault(key, []).append(text)
    if type(value.get("sample", False)) is not bool:
        raise ValueError("시험용 여부를 확인해 주세요.")
    if value.get("sample"):
        result["sample"] = True
    return result


def missing(job, result, prepared):
    required = job.get("flow", {}).get("delivery", {}).get("requiredFiles", [])
    if not required:
        return []
    # Count only bytes that will actually be delivered. A link in the answer is insufficient.
    names = {unicodedata.normalize("NFC", edit["path"]) for edit in result.get("files", [])
             if edit["operation"] == "write" and edit["content"].strip()}
    names.update(unicodedata.normalize("NFC", item["name"]) for item in prepared or [] if item.get("size", 0))
    return [path for path in required if path not in names]


def scope(job):
    if job.get("flow", {}).get("delivery", {}).get("sample"):
        return "sample"
    return job.get("inspection", {}).get("scope", "unknown")


def origin(job):
    return job.get("inspection", {}).get("original")


def eligible(job):
    return job.get("status") == "done" and job.get("flow", {}).get("primary")


def validate_inspection(job, value, jobs):
    keys = {"scope", "original", "checks", "use", "minutes", "note"}
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError("검수 기록 항목을 다시 확인해 주세요.")
    if value["scope"] not in ("unknown", "real", "sample") or value["use"] not in ("unknown", "opened", "edited", "failed", "na"):
        raise ValueError("업무 구분과 실제 사용 결과를 확인해 주세요.")
    delivery = job["flow"].get("delivery", {})
    if delivery.get("sample") and value["scope"] != "sample":
        raise ValueError("시험용으로 접수한 업무는 실제 검수 집계에서 제외합니다.")
    checks = value["checks"]
    if (not isinstance(checks, list) or len(checks) != len(delivery.get("criteria", []))
            or any(c not in ("unknown", "met", "missing") for c in checks)):
        raise ValueError("완료 조건별 확인 결과를 다시 선택해 주세요.")
    minutes = value["minutes"]
    if minutes is not None and (type(minutes) is not int or not 0 <= minutes <= 10_000_000):
        raise ValueError("직접 들인 시간은 분 단위 정수로 적거나 비워 주세요.")
    if not isinstance(value["note"], str):
        raise ValueError("누락 사항과 확인 근거를 글로 적어 주세요.")
    ref = value["original"]
    if ref is not None:
        parent = jobs.get(ref) if isinstance(ref, str) else None
        if (not parent or not eligible(parent) or parent["thread"] != job["thread"]
                or parent["number"] >= job["number"] or origin(parent)):
            raise ValueError("같은 대화의 앞선 최초 결과를 선택해 주세요.")
        if scope(parent) != value["scope"]:
            raise ValueError("수정본과 최초 결과의 업무 구분을 같게 설정해 주세요.")
    if ref or value["scope"] != scope(job):
        if any(origin(other) == job["id"] for other in jobs.values()):
            raise ValueError("연결된 수정본을 먼저 분리한 뒤 최초 결과의 구분을 바꿔 주세요.")
    return dict(value, checks=list(checks), note=value["note"].strip())


def summary(job):
    inspection = job.get("inspection", {})
    return dict(scope=scope(job), original=origin(job), minutes=inspection.get("minutes"),
                missing=inspection.get("checks", []).count("missing"), use=inspection.get("use", "unknown"),
                criteria=len(job.get("flow", {}).get("delivery", {}).get("criteria", [])),
                checked=sum(c != "unknown" for c in inspection.get("checks", [])))
