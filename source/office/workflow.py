import re
from graphlib import CycleError, TopologicalSorter

from .files import paths_overlap


DEPARTMENTS = {
    "hq": ("헤드오피스", "본사", "요청을 해석해 담당 그룹, 모델, 인원을 배정합니다.", "업무 총괄", "배정 검토 책임자"),
    "plan": ("기획", "기획 그룹", "요구사항과 완료 기준을 정하고 아키텍처와 구현 순서를 설계합니다.", "서비스 기획자", "설계 검토자"),
    "feas": ("타당성 검토", "검토 그룹", "UX·UI, 비용, 구현 난이도와 효율을 검토합니다.", "타당성 분석가", "타당성 심사자"),
    "design": ("디자인", "제작 그룹", "사용자 흐름과 화면, 상호작용을 설계합니다.", "UX 디자이너", "디자인 검토자"),
    "code": ("코드 작성", "제작 그룹", "담당 파일을 구현하고 검토 의견을 반영합니다.", "개발 엔지니어", "구현 검토자"),
    "review": ("코드 리뷰·최적화", "검토 그룹", "정확성, 유지보수성, 성능을 점검합니다.", "코드 리뷰어", "최적화 검토자"),
    "qa": ("QA", "검토 그룹", "완료 기준과 실제 검사 결과를 대조합니다.", "QA 엔지니어", "품질 책임자"),
    "guard": ("보안·법무", "검토 그룹", "코드와 배포 자료를 점검하고 공식 근거에 따라 개선안을 검토합니다.", "보안·법무 분석가", "준법 검토자"),
}
# Old releases stored the display label directly in each event.
FORMER_STAFF = {"hq": ("하린", "준호"), "plan": ("서진", "이안"), "feas": ("도윤", "예림"),
                "design": ("유나", "지오"), "code": ("민재", "소율"), "review": ("태오", "가은"),
                "qa": ("시온", "채원"), "guard": ("해준", "다인")}


def staff_label(group, name):
    old = FORMER_STAFF.get(group, ())
    base, separator, suffix = name.partition("·")
    if base in old and (not separator or suffix.isdigit()):
        return DEPARTMENTS[group][3 + old.index(base)] + separator + suffix
    return name


TIERS = {"light": ("gpt-6-luna", "low"), "standard": ("gpt-6.2-sol", "medium"),
         "advanced": ("gpt-6.2-astra", "high")}
ORDER = list(TIERS)


def obj(**props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def arr(items):
    return {"type": "array", "items": items}


def choice(*options):
    return {"type": "string", "enum": list(options)}


STR = {"type": "string"}
TIER = choice(*TIERS)
WORK = obj(group=choice("plan", "feas", "design", "code", "review", "qa", "guard"),
           title=STR, specialty=STR, brief=STR, tier=TIER, paths=arr(STR), dependsOn=arr({"type": "integer"}))
ROUTE = obj(mode=choice("answer", "artifact", "plan", "change", "build", "audit"), tier=TIER,
            answerStyle=choice("direct", "explain"), rationale=STR, scopeDecision=STR, answer=STR, work=arr(WORK))
SKILL_ROUTE = obj(**ROUTE["properties"], skillAssignments=arr(obj(skill=STR, group=choice(*DEPARTMENTS))))
REVIEW = obj(verdict=choice("approve", "revise"), feedback=STR)
REPORT = obj(summary=STR, report=STR, disposition=choice("pass", "changes"))
LEGACY_GUIDE = obj(**REPORT["properties"], requirements=STR, implementation=STR, acceptance=STR, boundaries=STR)
LEGACY_MILESTONE_GUIDE = obj(**LEGACY_GUIDE["properties"], serviceArchitecture=STR, systemArchitecture=STR,
                      milestones=arr(obj(title=STR, outcome=STR, acceptance=STR, dependsOn=arr({"type":"integer"}))))
GUIDE_FOCUS = dict(workType=choice("new", "change", "fix"), firstQuestion=STR, firstEvidence=STR)
DEVELOPMENT_GUIDE = obj(**LEGACY_GUIDE["properties"], **GUIDE_FOCUS)
MILESTONE_GUIDE = obj(**LEGACY_MILESTONE_GUIDE["properties"], **GUIDE_FOCUS)
LEGACY_MILESTONE_REVIEW = obj(**REPORT["properties"], impact=choice("none", "fix", "blocking"))
MILESTONE_REVIEW = obj(**LEGACY_MILESTONE_REVIEW["properties"], guideCorrection=STR)
DEVELOPMENT_DESIGN = obj(**REPORT["properties"], contract=STR, uxPaths=arr(STR), frontendPaths=arr(STR), backendPaths=arr(STR))
IDEA_CRITIQUE = obj(**REPORT["properties"], materialIssues=arr(obj(decision=STR, optionA=STR, optionB=STR, impact=STR)))
IDEA_POSITIONS = arr(obj(issueId=STR, position=STR, choice=choice("optionA","optionB","codexRevision","claudeRevision","undecided")))
IDEA_REPLY = obj(**IDEA_CRITIQUE["properties"], positions=IDEA_POSITIONS)
IDEA_LAST_REPLY = obj(**REPORT["properties"], positions=IDEA_POSITIONS)
IDEA_RECOMMENDATION = obj(**REPORT["properties"], recommendations=arr(obj(issueId=STR, recommendation=STR, assumption=STR)))
GATE_REPORT = obj(**REPORT["properties"], affectedPaths=arr(STR))
ARTIFACT = obj(summary=STR, artifacts=arr(obj(name=STR, content=STR)))
PPT_RESTYLE = obj(summary=STR, designEdits=arr(obj(style=STR,pages=arr({"type":"integer"}),color=STR,sizePt={"type":"integer"},font=STR)))
ORIGINAL_EDIT = obj(summary=STR, edits=arr(obj(block=STR,before=STR,after=STR)))
IMPLEMENT = obj(summary=STR, report=STR, disposition=choice("pass", "changes"),
                files=arr(obj(path=STR, operation=choice("write", "delete"), content=STR)))

PRIMARY_OUTPUT = obj(**IMPLEMENT["properties"], artifacts=ARTIFACT["properties"]["artifacts"])


class ResponseFormatError(ValueError):
    """The provider returned a value outside the requested response schema."""


def validate(value, schema):
    t = schema["type"]
    if t == "object":
        if not isinstance(value, dict) or set(value) != set(schema["required"]):
            raise ResponseFormatError("응답 필드가 업무 양식과 일치하지 않습니다.")
        for k, sub in schema["properties"].items():
            validate(value[k], sub)
    elif t == "array":
        if not isinstance(value, list):
            raise ResponseFormatError("목록 형식이 필요합니다.")
        for item in value:
            validate(item, schema["items"])
    elif t == "integer":
        if type(value) is not int:
            raise ResponseFormatError("작업 번호는 정수여야 합니다.")
    elif not isinstance(value, str) or ("enum" in schema and value not in schema["enum"]):
        raise ResponseFormatError("응답에 허용되지 않은 값이 있습니다.")


def simple_request(text):
    if len(text) > 180 or re.search(r"아키텍처|마이그레이션|분산\s*시스템|동시성|고난도|architecture|migration", text, re.I):
        return False
    return bool(re.search(r"오탈자|오타|맞춤법|typo|한\s*줄(로|만)?\s*(요약|설명)|"
                          r"(버튼|제목|라벨|문구|글자|텍스트)(.{0,28})(바꿔|변경|교체|수정)|"
                          r"(간단히|간단하게|짧게).{0,10}(알려|설명|요약)|what is|뭐지[?？]?$", text, re.I))


BRIEF = re.compile(r"(?:한|두|세|[1-3])\s*(?:줄|문장)(?:로|으로|만|\s|$)|간단히|간략히|간단하게|짧게|"
                   r"(?:이름|명칭|답|결론|목록)만|\b(?:briefly|in (?:one|two|a single) sentences?|just the name)\b", re.I)
EXPLANATION = re.compile(r"(?:주요|핵심|어떤|무슨)\s*기능|기능.{0,12}(?:설명|알려|소개|정리|뭐|무엇)|"
                         r"(?:동작|작동)\s*(?:원리|방식)|차이(?:점|가|를|는|\s)|자세히|심층|활용\s*(?:예|방법|사례)|"
                         r"\b(?:features?|overview|walk me through|explain how|compare|in detail)\b", re.I)


def explain_answer(command, routed=None):
    return not BRIEF.search(command) and bool(routed == "explain" or EXPLANATION.search(command))


EXPLANATION_RULES = ("질문에 맞춰 원리나 실제 활용 방법을 설명한다. 요청한 분량과 형식을 우선한다. "
    "도움이 될 때는 입력과 결과를 보여 주는 예시나 비교를 사용한다. 가정과 확인된 사실을 구분한다. "
    "검토는 사용자가 요청한 내용의 누락과 사실 오류를 중심으로 한다.")


def stage(sid, group, title, brief, tier="standard", deps=(), paths=()):
    return dict(id=sid, group=group, title=title, brief=brief, tier=tier, deps=list(deps),
                paths=list(paths), state="waiting", phase="author", draft=None, feedback="",
                revisions=0, failures=0, history=[], active=None, check=None)


def model_timeout(data):
    return 900 if data.get("developmentRole") or data.get("editingWorkCopy") else 300


def head_stage():
    return stage("dispatch", "hq", "명령 분석·업무 배정", "실제 명령에 맞는 배정안과 담당 범위를 결정합니다.", "light")


def delegate_ppt(stages, staff):
    writer = next((s for s in stages if s["id"]=="artifact" and not s.get("originalEdit")),None)
    if not staff or not writer:
        return
    outline = stage("ppt-outline","plan","PPT 기획·원고",
                    "확보한 자료와 선행 결과를 사용해 청중, 핵심 메시지, 장별 제목·본문·수치·출처와 필요한 장면을 report에 작성합니다.",
                    writer["tier"],writer["deps"])
    outline.update(reportOnly=True,pptOwner=staff["planner"])
    stages.insert(stages.index(writer),outline)
    writer.update(title="PPT 디자인·파일 제작",deps=[outline["id"]],pptOwner=staff["designer"])


def work_dependencies(items, implementation_only=False):
    """The router references work by its 1-based position, including forward references."""
    graph = {}
    for index, item in enumerate(items, 1):
        deps = item.get("dependsOn", [])
        if any(type(n) is not int or not 1 <= n <= len(items) for n in deps):
            raise ValueError("선행 작업 번호는 work 목록에 있는 번호를 사용해 주세요.")
        if implementation_only:
            # The engine orders development phases; only implementation units
            # can declare additional dependencies on each other.
            deps = [n for n in deps if item["group"] == items[n-1]["group"] == "code"]
        graph[index] = list(dict.fromkeys(deps))
    try:
        tuple(TopologicalSorter(graph).static_order())
    except CycleError:
        raise ValueError("선행 작업이 서로를 기다립니다. 순환 의존성을 풀어 다시 배정해 주세요.") from None
    return graph


def report_tasks(items, graph, cap, prefix):
    tasks = []
    for n, item in enumerate(items, 1):
        title = item.get("title") or DEPARTMENTS[item["group"]][0] + " · 분담 " + str(n)
        deps = [prefix + str(i) for i in graph[n]] or ["dispatch"]
        task = stage(prefix + str(n), item["group"], title, item["brief"],
                     min(cap, item["tier"], key=ORDER.index), deps)
        task.update(reportOnly=True, specialty=item.get("specialty", ""))
        tasks.append(task)
    return tasks


def requests_file_review(command):
    """A request to have someone else check the deliverable, including Korean chat phrasing."""
    peer = (r"(?:(?:독립|교차|별도(?:의)?(?:\s*담당자)?|다른\s*(?:담당자|에이전트|사람))"
            r"(?:의|에게|가|한테)?\s*(?:검토|검증|검수|리뷰)|검토자(?:가|에게|한테)\s*(?:맡|검토|확인)"
            r"|(?:independent|peer|second)[ -]+(?:review|check))")
    for match in re.finditer(peer, command, re.I):
        before, after = command[:match.start()], command[match.end():]
        if re.search(r"\b(?:no|without|skip)\s+(?:an?\s+)?$", before, re.I):
            continue
        if not re.match(r"(?:자)?(?:[은는을를도]|까지)?\s*(?:없이|생략|제외|빼|말고|필요\s*없|하지\s*(?:말|마|않)|안\s*(?:해|하))", after):
            return True
    return False


def editorial_assignment(items, command):
    if len(items) != 1 or items[0]["group"] not in ("design", "plan", "code") or items[0].get("paths"):
        return False
    if re.search(r"검산|분석해|분석한\s*뒤|자료\s*조사|조사해|검색해|비교해|테스트해|research|analy[sz]e|validate|audit", command, re.I):
        return False
    label = " ".join(items[0].get(k, "") for k in ("title", "specialty", "brief"))
    if re.search(r"조사|검산|데이터\s*(?:집계|분석)|팩트\s*체크|fact.check|research",items[0].get("title",""),re.I):
        return False
    return bool(re.search(r"슬라이드|발표\s*(?:자료|원고)|프레젠테이션|피피티|파워포인트|pptx?|인터랙티브\s*페이지|웹\s*페이지|html|문서\s*(?:제작|작성)|파일\s*(?:변환|제작)", label, re.I))


def build_stages(route, command):
    mode = "audit" if route["mode"] == "monitor" else route["mode"]  # Previously saved routes.
    cap = "light" if simple_request(command) else route["tier"]
    items = route["work"]
    graph = work_dependencies(items, implementation_only=mode in ("build", "change"))
    if mode == "artifact":
        cap = max("standard", cap, key=ORDER.index)
        folded = editorial_assignment(items, command) and not route.get("skillAssignments")
        parts = [] if folded else report_tasks(items, graph, cap, "prep-")
        brief = "승인된 자료를 반영해 요청한 형식의 최종 파일을 작성합니다."
        if folded:
            brief += "\n원 배정의 자료와 완료 기준을 직접 반영해 완성 파일을 제출합니다.\n" + items[0]["brief"]
        author = stage("artifact", "design", "파일 제작", brief,
                       cap, [s["id"] for s in parts] or ["dispatch"])
        if folded:
            author["specialty"] = items[0].get("specialty", "")
        return mode, cap, [*parts, author]
    if mode == "answer":
        if BRIEF.search(command):
            cap = "light"
        elif explain_answer(command, route.get("answerStyle")):
            cap = max("standard", route["tier"], key=ORDER.index)
    groups = {item["group"] for item in items}
    stages = []

    def add(sid, group, deps, override=None):
        spec = override or next((x for x in items if x["group"] == group), {})
        tier = min([cap, spec.get("tier", cap)], key=ORDER.index)
        brief = spec.get("brief") or DEPARTMENTS[group][2]
        title = DEPARTMENTS[group][0] if group != "code" else ("구현" if sid == "code" else "구현 " + sid.split("-")[-1])
        stages.append(stage(sid, group, spec.get("title") or title, brief, tier, deps, spec.get("paths", []) if group == "code" else []))
        stages[-1]["specialty"] = spec.get("specialty", "")
        return sid

    if mode == "answer":
        if len(items)>1:
            stages = report_tasks(items, graph, cap, "subanswer-")
            final=stage("expert-answer","hq","답변 종합","모든 분담 과제의 승인 결과를 빠짐없이 하나의 답변으로 정리합니다.",
                        cap,[s["id"] for s in stages])
            final["reportOnly"]=True
            stages.append(final)
        elif cap != "light":
            specialist = items[0] if items else {}
            group = specialist.get("group", "review" if "code" in groups else "plan")
            brief = specialist.get("brief") or "질문의 핵심을 검토하고 근거와 함께 답변합니다."
            stages.append(stage("expert-answer", group, specialist.get("title") or "전문 답변", brief, cap, ["dispatch"]))
            stages[-1].update(reportOnly=True, specialty=specialist.get("specialty", ""))
        elif not route["answer"].strip() and not route.get("skillAssignments"):
            raise ValueError("질문에 대한 본사의 답변이 비어 있습니다.")
        return mode, cap, stages
    if mode == "audit" and items:
        return mode, cap, report_tasks(items, graph, cap, "audit-")
    if mode == "audit":
        add("guard", "guard", ["dispatch"])
        return mode, cap, stages
    if mode == "plan":
        if not items:
            add("plan", "plan", ["dispatch"])
            stages[0]["reportOnly"] = True
            return mode, cap, stages
        tasks = report_tasks(items, graph, cap, "planning-")
        if len(tasks) == 1 and tasks[0]["group"] == "plan":
            tasks[0]["id"] = "plan"
        return mode, cap, tasks
    deps = ["dispatch"]
    if mode == "build" or "plan" in groups or "feas" in groups or "design" in groups:
        deps = [add("plan", "plan", deps)]
        deps = [add("feas", "feas", deps)]
    if "design" in groups:
        deps = [add("design", "design", deps)]
    parts = [x for x in items if x["group"] == "code"]
    paths = [p for x in parts for p in x["paths"]]
    if 1 < len(parts) <= 4 and all(x["paths"] for x in parts) and not paths_overlap(paths):
        code_refs = {i: "code-" + str(n) for n, i in enumerate(
            (index for index, item in enumerate(items, 1) if item["group"] == "code"), 1)}
        code_ids = [add(sid, "code", [*deps, *(code_refs[i] for i in graph[index] if i in code_refs)], items[index-1])
                    for index, sid in code_refs.items()]
    elif len(parts) == 1:
        code_ids = [add("code", "code", deps, parts[0])]
    else:
        parts = [items[n-1] for n in TopologicalSorter(graph).static_order() if items[n-1]["group"] == "code"]
        combined = {"brief": "\n".join(x["brief"] for x in parts) or DEPARTMENTS["code"][2],
                    "paths": list(dict.fromkeys(paths)) if all(x["paths"] for x in parts) else [], "tier": max([x["tier"] for x in parts] or [cap], key=ORDER.index)}
        code_ids = [add("code", "code", deps, combined)]
    for g in ["review", "qa"] + (["guard"] if mode == "build" or "guard" in groups else []):
        add(g, g, code_ids)
        stages[-1]["integrationGate"] = True
    return mode, cap, stages


def assigned_stages(route, command, pack):
    mode, cap, stages = build_stages(route, command)
    if not pack:
        return mode, cap, stages
    by_group, assigned = {}, set()
    for item in route.get("skillAssignments", []):
        key, group = item["skill"], item["group"]
        if key not in pack or group not in DEPARTMENTS or pack[key]["group"] not in ("auto", group):
            raise ValueError("skillAssignments에는 제공된 스킬 ID와 허용된 담당 그룹을 사용해 주세요.")
        keys = by_group.setdefault(group, [])
        if key not in keys:
            keys.append(key)
        assigned.add(key)
    required = {k for k, skill in pack.items() if skill["explicit"]}
    if required - assigned:
        raise ValueError("직접 요청된 스킬을 담당 그룹에 배정해 주세요. " + ", ".join(sorted(required - assigned)))
    if not by_group:
        return mode, cap, stages

    def specialist(sid, group, keys, deps):
        work = next((w for w in route["work"] if w["group"] == group), {})
        brief = work.get("brief") or "사용자 요청에 답하는 데 필요한 담당 범위의 결과를 작성합니다."
        tier = min(cap, work.get("tier", cap), key=ORDER.index)
        s = stage(sid, group, DEPARTMENTS[group][0] + " 스킬 적용", brief, tier, deps)
        s.update(reportOnly=True, skills=keys, specialty=work.get("specialty", ""))
        return s

    if mode == "answer":
        if any(s["id"].startswith("subanswer-") for s in stages):
            parts,final=stages[:-1],stages[-1]
            for s in parts+[final]:
                s["skills"]=by_group.get(s["group"],[])
            used={s["group"] for s in parts+[final]}
            parts.extend(specialist("skill-"+g,g,keys,["dispatch"]) for g,keys in by_group.items() if g not in used)
            final["deps"]=[s["id"] for s in parts]
            return mode,cap,parts+[final]
        groups = list(by_group)
        # Keep the normal specialist if the router also requested a different expert.
        if stages and route["work"] and stages[0]["group"] not in groups:
            groups.append(stages[0]["group"])
        if len(groups) == 1:
            group = groups[0]
            final = specialist("expert-answer", group, by_group[group], ["dispatch"])
            final["tier"] = cap
            return mode, cap, [final]
        parts = [specialist("skill-" + g, g, by_group.get(g, []), ["dispatch"]) for g in groups]
        final = stage("expert-answer", "hq", "답변 종합", "그룹별 승인 결과를 사용자의 질문에 맞는 한 답변으로 합칩니다.",
                      cap, [s["id"] for s in parts])
        final["reportOnly"] = True
        return mode, cap, parts + [final]

    planned = {s["group"] for s in stages}
    extras = [specialist("skill-" + g, g, keys, ["dispatch"]) for g, keys in by_group.items() if g not in planned]
    for s in stages:
        if s["group"] in by_group:
            s["skills"] = by_group[s["group"]]
        if s["deps"] == ["dispatch"] and extras:
            s["deps"] = [e["id"] for e in extras]
    return mode, cap, extras + stages


ROUTING_INSTRUCTIONS = """당신은 본사의 배정 담당자다. mode는 단순 답변 answer, 기획 산출물만 plan,
기존 변경 change, 신규 구현 build, 자료 점검 audit이다.
문서·스프레드시트·슬라이드·PDF·CSV·코드 파일·인터랙티브 HTML 등 사용자가 열거나 내려받을 파일을 만들거나 변환하면 mode=artifact이다.
이전 파일의 내용·디자인·데이터를 고쳐 달라는 후속 요청도 artifact로 배정한다. artifact는 파일 제작 담당자에게 넘기고 answer는 비운다.
파일 형식 자체를 설명하는 질문은 answer로, 제공된 소프트웨어 프로젝트 자체를 구현·수정하면 build/change로 배정한다.
answerStyle은 단일 사실·명시적 짧은 답이면 direct, 제품 기능·개념·작동 원리·차이·활용법의 이해가 목적이면 explain이다.
scopeDecision은 기본적으로 빈 문자열이다. 사용자가 정한 목표, 대상 자료, 납품 범위를 바꾸어야 할 때만 제안할 변경과 이유를 한 문장으로 적는다. 이미 요청한 일, 담당자 선택, 통상적인 구현 방법이나 일반 파일 제작에는 승인을 요청하지 않는다.
다른 mode는 direct로 둔다. direct 경량 질문은 answer에 바로 답한다. explain은 standard 이상에서 전문 작성과 검토를 맡기고,
본사는 완성 답변을 미리 쓰지 않아도 된다. 하나의 개념이나 제품 소개는 전문 그룹 한 곳에서 종합한다. 복합 질문도 mode=answer로 두고,
standard/advanced인 경우 work에 적합한 전문 그룹과 답변할 쟁점을 적는다. 소스 구현 요청은 build/change로 배정한다.
게임·앱 개발, 데이터 분석, 연구조사, 문서 제작에 공통으로 쓰는 조직이다. work의 title에는 실제 프로젝트의 짧은 업무명,
specialty에는 이 업무의 역할(예: BI 분석가, 게임 기획자, 조사원), brief에는 전달할 산출물과 완료 기준을 적는다. answer 및 artifact에서 독립적인 일은 각각 배정하고
선행 결과가 필요한 일은 dependsOn에 해당 work의 번호(1부터 시작)를 적는다. 독립 항목의 dependsOn은 빈 목록이다.
파일 제작에서는 조사·데이터 분석·검산 등 별도로 수행할 선행 과제만 work로 제안한다. 엔진이 최종 제작자를 배정하고 실제 파일을 검사한다.
확보한 자료로 일정을 구성해 HTML로 쓰거나 기존 원고를 PPT로 옮기는 일은 제작자가 한 번에 수행한다. work는 비워 둔다.
파일이 만들어지기 전에 최종 파일을 검토하는 과제를 만들지 않는다. 별도의 최종 독립 검토 요청은 완성 파일에서 처리한다.
단순 답변·단순 파일 변환에 인위적으로 단계를 추가하지 않는다. build/change에서는 분할한 code 작업 간에만 추가 의존성을 지정한다.
build/change의 기획·타당성·디자인 및 통합검토 순서는 엔진이 관리한다. audit는 점검에 필요한 전문 역할과 선행 결과를 지정한다.
아이디어 발산·기획 논의는 사용자가 지금 원하는 결과를 기준으로 plan에 배정한다. 장래 구현하려는 제품 설명만으로 구현 업무를 추가하지 않는다.
plan의 work에는 실제로 필요한 전문 역할만 배정한다. 혼자 완결할 수 있으면 한 명, 서로 다른 관점이 필요하면 역할별로 분담한다.
선행 결과가 필요한 항목은 dependsOn으로 연결한다. 기획 결과의 타당성 검토는 실행기가 기본으로 포함한다. 별도 평가 기준이나 전문 역할이 필요하면 feas의 범위를 제시한다.
작은 수정/오타/단순 질문은 light, 일반 기능은 standard, 다분야 고난도 설계만 advanced.
그룹별 brief는 이 명령에 특화된 구체적인 업무 및 완료 기준이어야 한다. 전체 난도보다 쉽게 해결할 수 있는 단계는 더 낮은 tier로 지정한다.
UI가 필요하면 design을, 보안·개인정보 등 이슈가 있으면 guard를 포함한다. 신규 개발은 기획, 타당성, 구현, 리뷰, QA, 보안 검토를 거친다.
독립 인터페이스가 명확할 때만 구현을 여러 code 항목으로 나누고 각 paths에 겹치지 않는 정확한 파일 경로를 적는다.
분할 시 공유 인터페이스·함수명이나 데이터 계약을 brief에 명시한다. 그 밖에는 code 한 항목과 빈 paths를 쓴다."""

ROLE_RULES = {
    "plan": "완료 기준, 데이터 및 인터페이스 계약, 아키텍처와 구현 순서를 구체화한다. 반려 의견이 있으면 반영한다.",
    "feas": "기획안을 UX/UI, 비용, 효율, 실현 가능성으로 평가한다. 기획 수정이 필요하면 disposition=changes와 구체적 피드백을 사용한다.",
    "design": "통과된 기획에 맞춰 화면, 사용자 여정, 상태, 접근성 및 구현 명세를 작성한다.",
    "code": "적용할 파일 전체 본문을 files로 반환한다. write는 완전한 새 내용, delete는 빈 content. 변경 없는 파일은 제외한다. "
            "기준 파일과 승인된 설계를 유지하고 수정 피드백을 실제 코드에 반영한다. paths가 있으면 그 파일들만 담당한다.",
    "review": "현재 소스를 직접 읽고 정확성, 회귀, 성능을 평가한다. 고칠 문제가 있으면 disposition=changes와 해당 파일·수정 근거를 쓴다.",
    "qa": "요구사항의 완료 기준별로 소스와 제공된 실제 검사 결과를 대조한다. 수행한 검사와 실행하지 못한 동작 검증을 구분한다. "
          "구현 결함이 있으면 disposition=changes에 재현 조건, 예상값, 실제 근거를 남긴다.",
    "guard": "제공된 소스·설정·배포 자료를 방어적으로 검토하고 노출, 권한, 개인정보, 라이선스 문제와 수정 예를 제시한다. "
             "외부 공격·탐색은 수행하지 않는다. 법적 판단은 관할, 확인일, 제공된 공식 자료의 근거 문구와 URL을 연결한다. "
             "출처나 적용 사실이 부족하면 확인 필요라고 적고 법률을 단정하지 않는다.",
}


def schema_for(s, has_skills=False):
    if s["phase"] == "reviewer":
        return REVIEW
    if s["id"] == "dispatch":
        return SKILL_ROUTE if has_skills else ROUTE
    if s["id"] == "artifact":
        if s.get("originalDesign"):
            return PPT_RESTYLE
        if s.get("originalEdit"):
            return ORIGINAL_EDIT
        return ARTIFACT
    if s.get("reportOnly"):
        if s["id"] == "development-guide":
            if not s.get("commonPolicy"):
                return LEGACY_MILESTONE_GUIDE if s.get("lane") else LEGACY_GUIDE
            return MILESTONE_GUIDE if s.get("lane") else DEVELOPMENT_GUIDE
        if s.get("lane") == "review":
            return MILESTONE_REVIEW if s.get("commonPolicy") else LEGACY_MILESTONE_REVIEW
        if s["id"] == "dev-design":
            return DEVELOPMENT_DESIGN
        if s.get("reviewRound") == 1:
            return IDEA_CRITIQUE
        if s.get("reviewRound") == 2:
            return IDEA_REPLY
        if s.get("reviewRound") == 4:
            return IDEA_LAST_REPLY
        if s.get("openIssueIds"):
            return IDEA_RECOMMENDATION
        return REPORT
    if s.get("integrationGate"):
        return GATE_REPORT
    return IMPLEMENT if s["group"] == "code" else REPORT
