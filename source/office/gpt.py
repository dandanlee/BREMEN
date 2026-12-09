"""GPT account aliases and request-scoped public search for supported subscriptions."""
import re

from . import retrieval as rt

# The old personal app registration is retained for history and revocation.
# Its tokens are never copied into the active GPT subscription transport.
def settings_view(settings):
    import copy
    view=copy.deepcopy(settings)
    view.pop("workPreferences",None)  # Saved pre-2.40 defaults are inactive.
    if view.get("provider")=="chatgpt":
        view["provider"]="codex"
    for row in view.get("taskAccounts",{}).values():
        if row.get("primary")=="chatgpt":
            row["primary"]="codex"
    return view


def public_turn(job, jobs):
    """Keep private material on the existing, separate public-query path."""
    flow=job.get("flow") or {}
    if not flow.get("primary") or job.get("watch") or job.get("organization"):
        return False
    status=job["evidence"].get("status")
    # A revision of this same answer may already have completed an inline search.
    revising=job.get("nativeSearch") and status in ("ready","unavailable")
    if not revising and status not in ("auto","pending","searching","failed"):
        return False
    if flow.get("publicQuery") or rt.source_range(job["command"])!=(0,None):
        return False
    return public_context(job,jobs)


def public_context(job,jobs):
    flow=job.get("flow") or {}
    refs=set(flow.get("history",[])+flow.get("inputs",[]))
    refs.update(row.get("job") for row in flow.get("pending",()))
    if flow.get("selection"):refs.add(flow["selection"]["job"])
    if not refs.issubset(jobs):return False
    for row in [job,*(jobs[k] for k in refs)]:
        if any(row.get(key) for key in ("organization","projectContext","attached","files","sourceDocs","dataSources","mcpGrants","originalDocument","flowAttachments","skillPack","roleSkillPack","artifacts","workRole")):
            return False
        if any(k.startswith("user:") for k in (row.get("practicePack") or {}).get("skills",{})):
            return False
        if row.get("evidence",{}).get("documents"):
            return False
    return True


def search_rules(job):
    ev=job["evidence"]
    explicit=ev.get("explicitSearch",ev.get("status")!="auto")
    requested=re.search(r"(?:웹|인터넷|온라인)(?:에서|으로|을|에)?\s*(?:검색|찾아|조사|확인)|검색해\s*줘|\b(?:search|browse) the web\b",job["command"],re.I)
    required=explicit or bool(requested)
    return required, ("\n요청에 따라 공개 자료를 검색한다." if required else "")


def record_search(job, provider, answer):
    count=provider.get("searchCount",0)
    looked_up=bool(count or provider.get("fetchCount"))
    # Count real destinations using the very same parser as the conversation.
    # Never ask the model to estimate how many entities its prose contains.
    destinations=list(dict.fromkeys(rt.answer_links(answer).values()))
    links=destinations if looked_up else []
    required=bool(provider.get("searchRequired"))
    job["nativeSearch"]=dict(count=count,answerLinks=links,required=required)
    if "fetchCount" in provider:
        job["nativeSearch"]["fetchCount"]=provider["fetchCount"]
    if destinations and not looked_up:
        job["searchNotice"]="본문 링크는 이번 요청에서 웹으로 확인하지 않았습니다."
    elif (required and not looked_up) or (looked_up and not links):
        job["searchNotice"]="요청한 공개 자료를 충분히 확인하지 못했습니다. 아래 내용은 추가 확인이 필요합니다."
    else:
        job.pop("searchNotice",None)
    job["evidence"].update(status="unavailable" if job.get("searchNotice") else "ready" if looked_up else "off")
    if looked_up:job["evidence"]["topic"]=job["command"][:500]
