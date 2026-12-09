"""Local skill defaults, shared by the address book, model picker and job runtime."""
import copy
import re
from pathlib import Path
from .skills import read_skill
from . import ppt_styles, interface_guides

# One entry describes a reusable procedure. The model receives only the procedures for its assignment.
PROCEDURES = {
    "scope": ("요청과 완료 기준", "누가 쓸 결과물인지, 납품 형식과 완료 조건을 정합니다.", "요청에서 대상 독자, 필요한 결과물, 수량·형식 제약을 추출한다. 짧은 요청은 합리적인 가정으로 직접 완성하고, 맡길 만한 독립 작업만 나눈다."),
    "handoff": ("분업과 인계", "담당 범위와 다음 사람이 받을 결과를 명확히 합니다.", "병렬로 진행 가능한 일과 선후 관계를 구분한다. 다음 담당자에게 결정 사항, 입력 파일, 남은 기준을 전달하고 최종 결과에 반영한다."),
    "evidence": ("근거 확인", "제품 버전, 수치와 주장을 확인 가능한 근거에 연결합니다.", "버전·권한·가격·정책 등 바뀌는 사실은 확보한 공식 자료에서 먼저 확인하고 링크와 적용 조건을 해당 주장에 붙인다. 확보한 근거와 가정·예시는 구분한다."),
    "decision": ("대안 비교", "목표와 조건에 따라 선택지의 장단점을 비교합니다.", "요구사항에서 비교 기준을 고른다. 선택지별 비용·제약·영향을 같은 기준으로 비교하고, 결론과 결론이 바뀌는 조건을 제시한다."),
    "implement": ("기능 구현", "기존 코드의 진입점과 호출 경로를 따라 구현합니다.", "실제 진입점과 입력·출력 계약을 조사한다. 기존 방식으로 최소 변경하고 실패·재시도와 이전 데이터까지 처리한다."),
    "verify": ("결과 검증", "사용자가 할 동작과 기대 결과를 대조합니다.", "완료 기준마다 실행 가능한 예를 하나 고른다. 정상·경계 조건을 확인하고 직접 실행한 검사와 아직 확인할 조건을 구분한다."),
    "operations": ("운영 진단", "시각·지표·로그를 연결해 영향과 원인 후보를 좁힙니다.", "관측된 시각·대상·증상을 시간순으로 정리한다. 원인 추정과 관측 근거를 구분하고 다음 점검과 복구 확인 기준을 제시한다."),
    "document": ("문서 편집", "독자와 용도에 맞춰 메시지, 사례, 다음 행동을 구성합니다.", "독자가 답을 얻어야 하는 질문을 먼저 정한다. 섹션별 결론과 구체적인 사례 또는 실행 기준을 짝짓고 반복 문장과 빈 서식을 없앤다."),
    "slides": ("발표 시각 설계", "한 장 한 메시지를 절차도·비교표·실습 화면으로 표현합니다.", "PPT를 제작할 때 각 장에 설명해야 할 질문과 답을 정한다. 순서는 process, 의사결정은 compare, 실제 수치는 bars나 table, 따라 하기는 exercise로 구성한다. 지표 출처·단위를 붙인다. 제품 화면을 확인하지 못했으면 설명용 도식으로 구분한다."),
    "teach": ("교육·실습 설계", "학습 목표부터 따라 할 예제와 정답 확인까지 설계합니다.", "교육 요청은 학습자가 끝에 혼자 할 수 있는 행동을 목표로 쓴다. 준비 조건, 하나의 일관된 실습 데이터, 구체적 입력·행동, 관찰할 결과, 스스로 확인할 문제와 해설을 연결한다."),
    "report": ("보고서 설계", "결론과 근거를 연결하고 비교할 수치와 절차를 표와 목록으로 정리합니다.", "독자가 내릴 결정과 대상 기간을 첫 부분에 밝힌다. 판단 근거에는 수치·단위·비교 기준을 붙이고, 병렬 비교는 머리글이 있는 표, 실행 과제는 담당·시점이 보이는 목록으로 작성한다. 제공한 근거에는 원문 링크 또는 문서 위치를 붙인다."),
    "workbook": ("스프레드시트 설계", "입력 데이터와 계산 결과를 구분하고 셀 형식과 합계를 검산합니다.", "읽는 사람이 입력하거나 바꿀 값과 계산 결과를 구분한다. 집계에 필요한 원본 행을 남기고 계산은 편집 가능한 셀 수식으로 연결한다. 비율의 분모, 통화 단위, 날짜 기준, 식별자의 앞자리 0을 보존한다. 여러 시트는 각각 용도가 있을 때 사용한다."),
    "web": ("웹페이지 구성", "화면의 시각적 위계와 핵심 동작을 작은 화면에서도 사용할 수 있게 구성합니다.", "페이지의 핵심 과업을 먼저 배치하고 데스크톱·좁은 화면의 배치를 설계한다. 지표에는 의미 있는 차트나 비교표를 사용한다. 입력 레이블, 키보드 이동, 빈 결과와 초기 상태를 챙긴다. 필요 자산을 인라인으로 포함하거나 사용자가 요청한 동반 파일로 제출한다."),
    "dataset": ("데이터 파일 설계", "행의 단위, 열 이름, 자료형과 결측 표현을 일관되게 맞춥니다.", "한 레코드가 무엇인지 정하고 이름과 자료형을 일관되게 쓴다. 문자열 ID, 날짜·시간대, 결측·0·빈 문자열을 구분한다. 명세나 입력 데이터가 있으면 필드 순서와 값까지 대조하고, 생성한 예시는 실측과 구별한다."),
    "textfile": ("텍스트 편집", "독자가 문서를 열고 바로 찾거나 복사할 수 있게 정리합니다.", "문서의 목적과 독자에 맞는 길이로 작성한다. Markdown은 제목 단계, 표, 링크, 코드 블록을 용도에 맞게 쓰고 TXT는 줄바꿈과 짧은 항목으로 구조를 드러낸다. 사용자가 정한 템플릿, 줄바꿈과 원문을 보존한다."),
    "sourcefile": ("코드·쿼리 작성", "실제 입력, 실행 환경과 기대 출력을 기준으로 소스 파일을 완성합니다.", "대상 언어·런타임·SQL 방언을 입력에서 확인하고 기존 인터페이스를 따른다. 실행에 필요한 import와 진입점, 입력과 결과 예를 실제 코드와 맞춘다. SQL은 테이블·키·집계 단위와 NULL 처리를 명시한다. 제공한 코드와 실제 수행한 검사를 구분한다."),
    "vector": ("벡터 도식 설계", "크기가 달라져도 읽히는 SVG 도형, 레이블과 연결 관계를 설계합니다.", "도식으로 전달할 관계를 먼저 정하고 여백과 레이블을 배치한다. 의미 있는 viewBox와 색 대비, 필요한 경우 title과 설명을 포함한다. 아이콘은 작은 크기에서도 읽히도록 구성하고 겹치거나 잘린 레이블과 참조 ID를 확인한다."),
    "edit": ("원본 보존 편집", "요청한 문구와 연결된 숫자·레이블만 수정합니다.", "원본에서 정확한 위치와 기존 문구를 찾아 변경한다. 지정된 서식과 순서를 보존하고, 수정한 내용과 참조가 맞는지 대조한다."),
    "data": ("지표·데이터 검산", "집계 단위, 분모와 필터 조건을 맞추고 검산합니다.", "행의 단위와 키, 날짜 기준, 필터, 결측 처리를 명시한다. 작은 입력으로 합계·비율을 독립 계산해 표나 차트와 대조한다."),
    "calendar": ("일정 조율", "시간대·소요 시간·충돌을 확인해 실행 가능한 일정을 정합니다.", "일시를 대상 시간대로 해석하고 고정 일정, 이동 및 준비 시간을 반영한다. 빈 시간과 선택지를 제시하고 실제 기록 여부를 확인한다."),
    "access": ("권한과 공개 범위", "자료의 접근 범위와 변경에 필요한 권한을 점검합니다.", "사용 대상·자료·권한을 대조하고 외부 공개나 권한 변경이 필요한 지점을 명시한다. 근거 문서와 사용자의 승인 범위를 확인한다."),
    "design": ("사용자 흐름 설계", "사용자의 목표, 화면 상태와 다음 동작을 연결합니다.", "핵심 과업을 시작·입력·결과로 나눈다. 필요한 상태, 오류·복귀 동작과 실제 사용 예를 설계한다."),
}
FORMAT_SKILLS = {"slides":("pptx",), "report":("docx","pdf"), "workbook":("xlsx",),
                 "web":("html","css"), "dataset":("csv","json"), "textfile":("md","txt"),
                 "sourcefile":("py","js","sql"), "vector":("svg",)}
CATALOG = {"bremen."+k:dict(id="bremen."+k,name=v[0],description=v[1],instructions=v[2],references={}) for k,v in PROCEDURES.items()}
CATALOG["bremen.ux"] = dict(read_skill(Path(__file__).parent / "builtin_skills/bremen-ux-design"),
                            id="bremen.ux", name="UX/UI 패턴과 인터랙션 설계")

CATALOG.update(interface_guides.CATALOG)

DECK_PROCEDURES = {**ppt_styles.COMMON, **{"deck-"+k:v for k,v in ppt_styles.STYLES.items()}}
for key,(name,description,instructions,references) in DECK_PROCEDURES.items():
    FORMAT_SKILLS[key] = ("pptx",)
    CATALOG["bremen."+key] = dict(id="bremen."+key, name=name, description=description,
                                  instructions=instructions, references=references)
FORMAT_SKILLS["deck-design"] = ("pptx",)
CATALOG["bremen.deck-design"] = dict(read_skill(Path(__file__).parent / "builtin_skills/bremen-ppt-design"),
                                     id="bremen.deck-design", name="PPT 디자인")

# Display copy, recommendations, preferred connected CLI families and a model tier.
POLICIES = {
    "hq": ("요청을 해석해 담당을 정하고 결과를 종합합니다.", ("scope","handoff"), ("codex","claude","gemini"), "light"),
    "plan": ("업무 목표와 실행 순서, 완료 기준을 정합니다.", ("scope","decision"), ("claude","codex","gemini"), "standard"),
    "feas": ("근거를 조사하고 비용과 실현 가능성을 비교합니다.", ("evidence","decision"), ("gemini","claude","codex"), "standard"),
    "design": ("독자와 사용자에게 전달할 문서·화면을 설계합니다.", ("design","ux","document","report","web","vector"), ("claude","gemini","codex"), "standard"),
    "ux": ("사용자 흐름, 화면 구조와 상태·동작을 설계하고 실제 사용성을 확인합니다.", ("design","ux","web","vector","verify"), ("claude","codex","gemini"), "standard"),
    "code": ("요청한 기능을 구현하고 동작을 확인합니다.", ("implement","verify","sourcefile"), ("codex","claude","gemini"), "standard"),
    "review": ("변경 내용의 정확성과 유지보수성을 검토합니다.", ("verify","evidence"), ("claude","codex","gemini"), "standard"),
    "qa": ("입력과 기대 결과를 대조해 결함을 찾습니다.", ("verify",), ("codex","claude","gemini"), "standard"),
    "guard": ("자료 권한과 배포 조건을 확인합니다.", ("access","evidence"), ("claude","codex","gemini"), "standard"),
    "bi": ("지표 정의와 분석 결과를 원본 데이터에 대조합니다.", ("data","evidence","workbook","dataset"), ("codex","gemini","claude"), "standard"),
    # Existing frozen jobs may still carry this policy. New teams never select it.
    "schedule": ("개인 일정을 정리하고 시간 충돌을 조율합니다.", ("calendar",), ("gemini","codex","claude"), "light"),
    "education": ("학습자가 직접 따라 하고 결과를 확인할 교안을 만듭니다.", ("teach","slides"), ("claude","gemini","codex"), "standard"),
    "auto": ("요청을 읽고 필요한 담당과 제작 방식을 정합니다.", ("scope",), ("codex","claude","gemini"), "light"),
    "team": ("여러 전문 역할이 나눠서 작업하고 결과를 합칩니다.", ("handoff",), ("codex","claude","gemini"), "standard"),
    "operations": ("운영 자료에서 증상을 찾고 다음 점검을 정합니다.", ("operations","verify"), ("codex","gemini","claude"), "standard"),
    "development": ("작업 사본에 기능을 구현하고 테스트합니다.", ("implement","verify","sourcefile","ux"), ("codex","claude","gemini"), "standard"),
    "document": ("읽는 사람이 활용할 수 있는 문서와 발표 파일을 제작합니다.", ("document","teach","ux",*FORMAT_SKILLS), ("claude","gemini","codex"), "standard"),
    "original": ("원본 서식과 구조를 유지하며 지정한 문구를 고칩니다.", ("edit",), ("codex","claude","gemini"), "light"),
}
MODE_NAMES = {"auto":"자동 배정","development":"개발 · 구현과 테스트","operations":"운영 · 로그 분석","document":"문서 · 파일 제작","original":"원본 · 문구 수정","team":"팀 · 단계별 협업"}

def visible_defaults(office):
    # Preserve edited or explicitly assigned text instructions from older offices.
    legacy = "bremen.calendar"
    keep = legacy in office.preset_edits or any(legacy in ids for ids in office.added_presets.values())
    return (key for key in CATALOG if key != legacy or keep)


def specialty(function, label):
    if re.search(r"\bUX\b|\bUI\b|인터랙션|사용자 경험",label,re.I):
        return "ux"
    for key, pattern in (("education",r"교육|교안|학습|teach"),("operations",r"운영|로그|operations"),("bi",r"분석실|데이터 분석|tableau|대시보드"),("document",r"문서|발표|피피티")):
        if re.search(pattern,label,re.I):
            return key
    return function

def describe(office, item, policy, description=None):
    summary, ids, order, tier = POLICIES[policy]
    keys = ["bremen."+k for k in ids]
    disabled = office.disabled_presets.get(item["target"],[])
    enabled = [k for k in keys if k not in disabled]
    enabled.extend(k for k in office.added_presets.get(item["target"],[]) if k in CATALOG and k not in keys)
    item.update(description=description or summary, policy=policy, recommended=keys,
                defaults=enabled, modelOrder=order, modelTier=tier)
    return item

def modes(office):
    return [describe(office,dict(id=k,target="mode:"+k,name=v,skills=list(office.role_skills.get("mode:"+k,[]))),k)
            for k,v in MODE_NAMES.items()]

def freeze(office, rooms, selected):
    entries = [item for r in rooms for item in [r,*r["people"]]]
    bindings={i["target"]:i["defaults"] for i in entries}
    work_modes=modes(office)
    for work in work_modes:
        if work["id"]==selected or (selected in ("auto","team") and work["id"]=="document"):
            bindings[work["target"]] = work["defaults"]+["user:"+k for k in work["skills"]]
    bindings["ppt:production"]=[k for k in next(w["defaults"] for w in work_modes if w["id"]=="document") if k.startswith("bremen.deck-")]
    ids = {key for keys in bindings.values() for key in keys}
    return dict(mode=selected, bindings=bindings, added={k:list(v) for k,v in office.added_presets.items() if k in bindings}, policies={r["id"]:r["policy"] for r in rooms},
                skills={k:copy.deepcopy(office.skills[k[5:]] if k.startswith("user:") else office.skill_spec(k,"builtin")) for k in ids})

def uses_work_role(job, stage):
    return bool(job.get("workRole") and stage["phase"]=="author" and not stage.get("pptOwner"))


def applied(job, stage, room, who):
    pack = job.get("practicePack",{})
    bindings = pack.get("bindings",{})
    role = "member:"+who if who else "role:"+room+":"+stage["phase"]
    if stage.get("primaryOutput") and not who and not job.get("assignee"):
        room = {"question":"hq", "ideas":"plan", "document":"design"}.get(job["flow"]["mode"], room)
        role = "role:"+room+":"+stage["phase"]
    targets = ["workRole"] if uses_work_role(job,stage) else ["room:"+room,role]
    if stage.get("devRole") and uses_work_role(job,stage):
        targets.extend(["room:"+room,role])
    targets.append("mode:"+pack.get("mode",""))
    if stage["id"]=="artifact" and pack.get("mode") in ("auto","team") and not stage.get("originalEdit"):
        targets.append("mode:document")
    if stage["id"] in ("ppt-outline","artifact"):targets.append("ppt:production")
    keys = dict.fromkeys(k for t in targets for k in bindings.get(t,[]))
    if (job.get("flow") or {}).get("primary"):
        # On an ordinary personal turn the chosen subscription sets the style.
        # Keep deliberate additions, assigned roles, document and development tooling.
        if (stage.get("primaryOutput") and not job.get("editCode") and not who
                and not job.get("assignee") and not job.get("workRole")
                and (job.get("naturalAnswer") or not job.get("artifactHints"))
                and job["flow"]["mode"] in ("question","ideas")):
            added={k for t in targets for k in pack.get("added",{}).get(t,[])}
            keys={k:None for k in keys if k in added}
        # A single author does not need the old routine for splitting work.
        # Keep explicit choices, including a custom work role or a team assignment.
        if (stage.get("primaryOutput") and not who and not job.get("assignee") and not job.get("workRole")
                and job["flow"].get("support")!="auto"
                and not any("bremen.handoff" in pack.get("added",{}).get(t,[]) for t in targets)):
            keys.pop("bremen.handoff",None)
        # Do not let a room default override an explicit opt-out or leak into a reviewer.
        for key in interface_guides.IDS:
            keys.pop(key, None)
        if stage["id"] == job["stages"][0]["id"] and stage["phase"]=="author":
            keys.update(dict.fromkeys(pack.get("interface", ())))
    formats = set(job.get("requiredFormats",[]))
    if not formats and not job.get("naturalAnswer") and (stage["id"] in ("ppt-outline","artifact") or stage.get("primaryOutput")):
        formats.update(job.get("artifactHints",[]))
    if not formats and stage["id"]=="artifact":
        formats.update(item.get("name","").rsplit(".",1)[-1].lower() for item in (stage.get("draft") or {}).get("artifacts",[]))
    style = job.get("pptStyle") or ppt_styles.choose(job["command"])
    for k in keys:
        if stage.get("originalDesign") and (k in ("bremen.slides","bremen.teach","bremen.document") or k.startswith("bremen.deck-") and k!="bremen.deck-design"):
            continue
        if stage["id"]=="ppt-outline" and k.startswith("bremen.deck-") and k!="bremen.deck-storyboard":
            continue
        if k.removeprefix("bremen.deck-") in ppt_styles.STYLES and k != "bremen.deck-"+style:
            continue
        if k=="bremen.ux" and not (formats.intersection(("html","css","svg")) or re.search(r"\bUX\b|\bUI\b|화면|인터페이스|인터랙션|사이드바|드롭다운|대시보드|웹페이지|웹사이트|프론트엔드|frontend|website|dashboard",job["command"],re.I)):
            continue
        kinds = FORMAT_SKILLS.get(k.partition(".")[2]) if k.startswith("bremen.") else None
        if kinds and (stage.get("originalEdit") or not formats.intersection(kinds)):
            continue
        if k=="bremen.design" and formats and not formats.intersection(("html","css","svg")) and not re.search(r"UX|UI|화면\s*설계|사용자\s*흐름",job["command"],re.I):continue
        if k=="bremen.teach" and not re.search(r"교육|교안|학습|튜토리얼|강의|실습|training|tutorial|lesson",job["command"],re.I):continue
        yield pack["skills"][k]
