"""Small, reproducible selections from the licensed offline design libraries."""
import copy
import csv
import io
from functools import lru_cache
from pathlib import Path
import re
from zipfile import ZipFile

LIBRARY = Path(__file__).with_name("builtin_skills") / "interface"
UNSLOP, PRO = "bremen.unslop", "bremen.ui-ux-pro-max"
IDS = (UNSLOP, PRO)


def spec(key, name, description, instructions):
    return dict(id=key, name=name, description=description, instructions=instructions, references={})


CATALOG = {
    UNSLOP: spec(UNSLOP, "Unslop", "제품의 목적과 기존 인상을 살리고 한글 가독성, 정보 순서, 조작 흐름을 다듬습니다.",
        "Unslop · Damir Sokolovsky · CC BY 4.0 · github.com/heydamir/unslop · 브레멘용 요약과 원문 발췌. "
        "사용자가 자주 하는 일을 먼저 찾고 기존 화면의 고유한 단서를 보존한다. 핵심 행동을 한눈에 보이게 하고 반복 설명, 같은 무게의 카드, "
        "불필요한 장식은 줄인다. 간격, 제목 위계, 한국어 줄바꿈과 버튼 이름을 일관되게 다듬는다. "
        "구현 작업이라면 가능한 범위에서 실제 화면을 열어 원안과 나란히 살펴보고 겹침과 잘림을 고친다. 보지 못한 화면은 미검증으로 남긴다."),
    PRO: spec(PRO, "UI UX Pro Max", "내장 자료에서 업무에 맞는 화면 구성, 색 대비, 키보드와 접근성 기준을 찾습니다.",
        "UI UX Pro Max · Next Level Builder · MIT · github.com/nextlevelbuilder/ui-ux-pro-max-skill. "
        "첨부된 검색 결과 중 사용자 업무와 기존 디자인에 맞는 항목을 고른다. 색, 글자 크기, 간격, 상호작용 상태를 공통 기준으로 정한다. "
        "일반 글자 대비 4.5:1, 키보드 이동과 초점 표시, 동작 줄이기, 좁은 창, 빈 화면과 로딩, 실패 후 복구를 확인한다. "
        "기존 디자인 시스템과 명시한 조건을 우선한다. 참고 자료만으로 실제 검증을 통과했다고 판단하지 않는다.")
}

# ASCII boundaries also match Korean particles immediately following 'UI'.
INTERFACE = re.compile(
    r"(?<![a-z0-9])(?:ui|ux|gui|css|frontend|front[- ]end|website|web ?app|dashboard|landing page|"
    r"wireframe|layout|sidebar|responsive|unslop|ui-ux-pro-max|user interface)(?![a-z0-9])|"
    r"화면(?!\s*(?:공유|캡처|캡쳐|녹화|해상도))|"
    r"인터페이스|대시보드|(?:웹|랜딩)\s*(?:페이지|사이트|앱)|홈페이지|프론트엔드|사이드바|반응형|"
    r"사용자\s*경험|웹\s*디자인|와이어프레임|레이아웃|버튼|내비게이션|디자인\s*시스템|(?:앱|어플리케이션)\s*디자인|"
    r"(?:앱|어플리케이션)(?:을|를)?\s*(?:만들|만드|제작|개발|구현|개편|설계)", re.I)
CONTINUE = re.compile(r"이어서|계속|방금.{0,12}(?:다듬|고쳐|수정)|같은 방향|다듬|색상|여백|글꼴|글자|간격|정렬|배치|가독성|contrast|spacing|continue|refine", re.I)
EXCLUDE = re.compile(r"(?:UI|UX|화면|디자인)\s*(?:은|는|을|를)?\s*(?:그대로\s*(?:두|둬|유지)|건드리지|바꾸지|수정하지|제외)|백엔드만|backend only", re.I)
TOPICS = (("대시보드|차트|통계","dashboard analytics chart data"),("모바일|휴대폰","mobile touch responsive"),
          ("입력|폼|로그인","input forms validation"),("표|목록","table list"),("메뉴|탭|탐색","navigation tabs"),
          ("다크|어두","dark mode contrast"),("색|대비","color contrast"),("글자|글꼴","typography readability"),
          ("쇼핑|결제","ecommerce checkout"),("업무|데스크톱|대화","productivity desktop app"),
          ("접근성|키보드","accessibility keyboard focus"),("애니메이션","animation reduced motion"))


def read(name, filename):
    with ZipFile(LIBRARY / (name+".zip")) as archive:
        return archive.read("skills/"+name+"/"+filename).decode("utf-8-sig")


@lru_cache(maxsize=5)
def rows(table):
    return tuple(csv.DictReader(io.StringIO(read("ui-ux-pro-max", "data/"+table+".csv"))))


def tokens(text):
    return set(re.findall(r"[a-z][a-z0-9-]+", text.lower()))


def suggestions(command):
    words = tokens(command+" "+" ".join(terms for pattern, terms in TOPICS if re.search(pattern, command)))
    words.update(("keyboard","focus","accessibility"))
    results = []
    for table, fields, count in (
        ("app-interface", ("Category","Issue","Do","Don't"), 2),
        ("ux-guidelines", ("Category","Issue","Do","Don't"), 2),
        ("styles", ("Style Category","Best For","Do Not Use For","Accessibility"), 1),
        ("colors", ("Product Type","Primary","On Primary","Background","Foreground"), 1)):
        def score(row):
            terms = tokens(" ".join(row.get(k,"") for k in (*fields[:2],"Keywords","Best For")))
            return len((words-{"keyboard","focus","accessibility"}) & terms)*3 + len(words & terms)
        ranked = sorted(rows(table),key=score,reverse=True)
        for row in ranked[:count]:
            if score(row) or table in ("app-interface","ux-guidelines"):
                results.append(table+".csv #"+row["No"]+"  "+" · ".join(k+"="+row[k][:165] for k in fields))
    return "\n".join(results)


@lru_cache(maxsize=2)
def excerpts(korean):
    result = []
    for doc in ("signs","tokens")+(("cjk",) if korean else ()):
        text = read("unslop","references/"+doc+".md")
        parts = re.split(r"(?m)^## ",text)[1:]
        for part in parts[:5]:
            lines = [line.strip() for line in part.splitlines() if line.strip()]
            if len(lines)>1:
                result.append(doc+".md / "+lines[0]+" — "+lines[1][:175])
    return "\n".join(result)


def attach(office, job, parent):
    """Freeze only the primary request's matching excerpts. No extra model call."""
    flow = job.get("flow") or {}
    if not flow.get("primary"):
        return
    mode = flow.get("designGuides","auto")
    # Merely mentioning a screen in ordinary chat is not a design assignment.
    if mode=="auto" and job.get("naturalAnswer") and flow.get("screenPlan")!="on":
        from . import code_scope
        if flow.get("mode")=="question" or code_scope.exploring(job["command"]):
            return
    command = job["command"]
    previous = office.jobs.get(parent,{})
    follow = bool(previous.get("practicePack",{}).get("interface") and CONTINUE.search(command))
    requested = flow.get("screenPlan")=="on" or INTERFACE.search(command) or follow
    if mode=="off" or mode=="auto" and (not requested or EXCLUDE.search(command)):
        return
    pack = job["practicePack"]
    pack["interface"] = list(IDS)
    query = command+(" "+previous["command"][:500] if follow else "")
    for key, reference in ((UNSLOP,excerpts(bool(re.search("[가-힣]",query)))), (PRO,suggestions(query))):
        item = copy.deepcopy(office.skill_spec(key,"builtin"))
        item["references"]["references/이번-요청.md"] = reference
        pack["skills"][key] = item
