"""One exchange of critiques and replies, with a second exchange for material disagreements."""
from . import workflow as wf


NAMES = {"codex":"Codex", "claude":"Claude"}
BRIEFS = {
    1: ("상대 원안을 최초 요청과 대조해 채택할 점, 결함 및 구체적인 수정안을 제시한다. 두 선택지에 따라 "
        "목표·범위·구현·비용·위험·성공 기준이 달라지는 이견만 materialIssues에 결정 사항, 두 선택지와 실질적 영향으로 적는다. "
        "표현 차이나 단순 정보 부족뿐이면 빈 목록을 낸다."),
    2: ("상대의 1차 검토에 수용·수정·반박으로 답한다. reviewIssues의 모든 ID에 대해 positions에 내 현재 입장과 조건을 적는다. "
        "choice에는 optionA나 optionB, 그 밖에 1차 검토가 제시한 Codex 또는 Claude 수정안(codexRevision, claudeRevision), "
        "어느 쪽도 채택할 수 없으면 undecided를 쓴다. 동등한 방안이면 원래 선택지를 우선하고 두 수정안이 같으면 codexRevision을 쓴다. "
        "기존 ID로 다룰 수 없는 새로운 핵심 이견이 있을 때만 materialIssues에 두 선택지와 영향을 적는다."),
    3: ("reviewIssues의 각 쟁점에 대해 상대의 2차 답변에서 제시한 가장 강한 근거를 다시 검토한다. "
        "자기 입장을 고치거나 유지할 근거와 판단 조건을 쟁점 ID별로 적는다. 가능한 절충안도 제시한다."),
    4: ("상대의 3차 검토를 읽고 각 쟁점에 최종 답변한다. positions에 각 ID를 한 번씩 넣고 position에 입장과 조건을 쓴다. "
        "choice는 reviewIssues의 optionA 또는 optionB, 3차에 나온 Codex 또는 Claude의 수정안(codexRevision, claudeRevision), "
        "혹은 undecided다. 같은 방안이면 원래 선택지를 우선하고 두 수정안이 같으면 codexRevision을 쓴다. "
        "중요한 조건이 달라 제시된 어느 방안에도 동의하지 않으면 undecided를 쓴다."),
}


def stages(accounts, skills, rounds, deps):
    result = []
    for number in rounds:
        pair = []
        for family, label in NAMES.items():
            exchange = "기본 공방" if number <= 2 else "추가 공방"
            action = "검토" if number % 2 else "답변"
            stage = wf.stage(f"review-{number}-{family}", "plan", f"{exchange} · {label} {action}", BRIEFS[number], "standard", deps)
            stage.update(reportOnly=True, skills=list(skills), reviewAccount=accounts[family], reviewRound=number)
            pair.append(stage)
        result.extend(pair)
        deps = [s["id"] for s in pair]
    return result, deps


def issue_key(issue):
    options = sorted(issue[k].strip().casefold() for k in ("optionA", "optionB"))
    return (issue["decision"].strip().casefold(), *options)


def new_issues(pair, existing=()):
    seen = {issue_key(i) for i in existing}
    added = []
    for s in pair:
        for issue in s["draft"]["materialIssues"]:
            key = issue_key(issue)
            if key not in seen:
                seen.add(key)
                added.append(dict(issue, id=f"D{len(existing)+len(added)+1}"))
    return added


def decisions(pair, issues):
    votes = {s["id"].rsplit("-",1)[-1]:{p["issueId"]:p for p in s["draft"]["positions"]} for s in pair}
    results = []
    for issue in issues:
        key = issue["id"]
        codex, claude = votes["codex"][key], votes["claude"][key]
        agreed = codex["choice"] == claude["choice"] and codex["choice"] != "undecided"
        results.append(dict(issueId=key, decision=issue["decision"], agreed=agreed,
                            codex=codex["position"], claude=claude["position"]))
    return results


def advance(job, stage):
    """Commit the next exchange together with the last response of the pair."""
    number = stage["reviewRound"]
    pair = [s for s in job["stages"] if s.get("reviewRound") == number]
    if any(s["state"] != "done" for s in pair):
        return
    if number == 1:
        job["initialReviewIssues"] = new_issues(pair)
        return
    final = job["stages"][-1]
    issues = job["initialReviewIssues"] if number == 2 else job["reviewIssues"]
    results = decisions(pair, issues)
    open_ids = [d["issueId"] for d in results if not d["agreed"]]
    if number == 2:
        remaining = [i for i in issues if i["id"] in open_ids] + new_issues(pair, issues)
        if remaining and not job.get("reviewIssues"):
            extra, deps = stages(job["flow"]["reviewAccounts"], final["skills"], (3, 4), final["deps"])
            job["reviewIssues"] = remaining
            job["stages"][-1:-1] = extra
            final["deps"] = deps
            return "핵심 이견으로 추가 공방 시작 · " + " / ".join(i["decision"] for i in remaining)
    final.update(reviewDecisions=results, openIssueIds=open_ids)


def check(job, stage, result):
    if stage.get("reviewRound") in (1, 2):
        for issue in result["materialIssues"]:
            if not all(v.strip() for v in issue.values()) or issue["optionA"].strip().casefold() == issue["optionB"].strip().casefold():
                raise ValueError("핵심 이견에는 결정할 사항, 서로 다른 두 선택지와 그 영향을 작성해 주세요.")
    if stage.get("reviewRound") == 2:
        check_entries(result["positions"], [i["id"] for i in job["initialReviewIssues"]])
    elif stage.get("reviewRound") == 4:
        check_entries(result["positions"], [i["id"] for i in job["reviewIssues"]])
    elif stage.get("openIssueIds"):
        check_entries(result["recommendations"], stage["openIssueIds"])


def check_entries(entries, ids):
    if (sorted(row["issueId"] for row in entries) != sorted(ids)
            or any(not all(v.strip() for v in row.values()) for row in entries)):
        raise ValueError("각 쟁점 ID에 대해 모든 항목을 한 번씩 작성해 주세요. 대상 ID · " + ", ".join(ids))


def final_report(stage):
    draft = stage["draft"]
    report = draft["report"] or draft["summary"]
    if not stage.get("openIssueIds"):
        return report
    recommendations = {r["issueId"]:r for r in draft["recommendations"]}
    lines = [report, "## 남은 이견과 권고"]
    for d in stage["reviewDecisions"]:
        if not d["agreed"]:
            r = recommendations[d["issueId"]]
            lines.extend([f"### {d['decision']}", f"- Codex 의견 · {d['codex']}\n- Claude 의견 · {d['claude']}\n"
                          f"- 권고안 · {r['recommendation']}\n- 판단 전제 · {r['assumption']}"])
    return "\n\n".join(lines)
