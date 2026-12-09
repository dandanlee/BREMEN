"""GPT uses one subscription transport. Only editing a work copy needs development intent."""
import re
from . import accounts

WORK = "ChatGPT Work"
OBJECT = r"(?:소스|코드|프로그램|스크립트|함수|클래스|모듈|버그|에러|오류|예외|충돌|앱|어플|웹사이트|웹페이지|웹\s*서비스|서버|프론트엔드|백엔드|기능|컴포넌트|파이썬|자바스크립트|API|SQL|HTML|CSS|Python|JavaScript|TypeScript|Swift|[\w.-]+\.(?:py|js|ts|tsx|jsx|swift|go|rs|java|cpp))"
VERB = r"(?:작성|수정|고쳐|고치|고쳐줘|해결|패치|개발|만들|만드|제작|구현|추가|변경|개선|리팩토링|리팩터링|디버깅|최적화|짜\s*줘)"
IMPLEMENT = re.compile(OBJECT+r".{0,32}"+VERB+
    r"|(?:디버깅|리팩토링|리팩터링|구현)(?:해|하|을\s*해|\s*부탁|\s*진행|\s*줘|\s*$)"
    r"|\b(?:implement|debug|refactor|patch)\b"
    r"|\b(?:write|fix|build|create|change|update|modify|add|edit|repair|generate)\b.{0,48}\b(?:code|app|application|website|script|bug|crash|error|function|class|endpoint|component|feature|module|python|javascript|typescript|swift|sql|css|html|api|[\w.-]+\.(?:py|js|ts|tsx|jsx|swift|go|rs|java|cpp))\b", re.I)

# Intent affects work-copy tools only. A question mark, language, or choice of
# account must never prevent a reply. An explicit no-edit instruction wins.
READ_ONLY = re.compile(
    r"(?:수정|변경|편집|고치|고쳐|개발|구현|코딩|작성|저장|손대|건드리|바꾸|삭제|만들|추가|파일|코드|소스).{0,10}?(?:하지\s*마|하지\s*말|하지\s*않|없이|말고|금지|지\s*마|지\s*말|지\s*않)"
    r"|(?:설명|검토|분석|리뷰|답변|기획|설계|계획|조사|읽기|요약|비교|확인|방법)\s*만"
    r"|\b(?:read[ -]?only|(?:do not|don't|without|never|no)\b.{0,32}\b(?:edit\w*|chang\w*|modif\w*|writ\w*|code|files?|fix\w*|implement\w*)|(?:explain|review|analysis) only)\b",re.I)
QUESTION = re.compile(
    r"(?:어떻게|무엇|뭐야|왜 |알려\s*줘|설명해|검토해|리뷰해|원리|방법|할\s*수\s*있(?:나|어|을까)|가능(?:한가|해|할까)|어려(?:워|운가))"
    r"|\b(?:how (?:to|do|can|would)|explain|why|what is|review the|plan for)\b", re.I)
FOLLOW_UP = re.compile(VERB+r"|바꿔|반영|진행|마저|이어서|계속|테스트|돌려|붙여|적용|완성|빼줘|삭제|넣어|\b(?:continue|fix|change|update|edit|add|remove|test|run|build|write|create|apply)\b",re.I)
DOCUMENT = re.compile(r"(?:문서|보고서|초안|회의록|메모|목록|명세|자료|파일|저장|내보내|정리해|\.(?:txt|md|csv|tsv)\b|\b(?:save|export|file|report|document|notes?|markdown|csv|tsv)\b)",re.I)


# Mentioning a future project is common in brainstorming. A concrete instruction
# to act in the same request still takes precedence over exploratory language.
EXPLORE = re.compile(
    r"(?:만들|개발하|구현하|제작하|고치|바꾸|수정하)(?:어|아)?\s*(?:보고\s*)?싶"
    r"|(?:만들|개발|구현|제작|수정|개선).{0,30}(?:생각인데|고민|어떨까|좋을까|있을까|추천|방향|후보|아이디어|할\s*만|볼까|려는데|려고|한다면)"
    r"|(?:어떤|무슨|뭘|뭐를|무엇을|할\s*만).{0,35}(?:좋|있|만들|개발|추천)"
    r"|(?:아이디어|후보|방향|가능성|타당성)\s*(?:가|를|을|이나|좀|만)?\s*(?:추천|제안|비교|알려|내\s*줘|있|검토)"
    r"|\b(?:ideas? (?:for|to|on)|brainstorm|what (?:app |program |project )?(?:could|should|can) (?:i|we)|"
    r"(?:i|we)(?:'d like| want| am thinking| are thinking) (?:to|of) (?:build|creat|develop|mak))",re.I)
ACT = re.compile(
    r"(?:구현|개발|작성|수정|개선|변경|추가|적용|반영|제작|저장|실행|테스트|패치|리팩토링|디버깅)"
    r"(?:을|를|도|까지|부터)?\s*(?:해(?!\s*(?:볼|보고|보려|보면|야|도\s*될))|하자|합니다|하기\s*시작|하고\s*(?:실행|검사|테스트)|시작|진행|부탁)"
    r"|(?:만들어|고쳐|바꿔|짜)\s*(?:줘|주|봐|보자|달라|서\s*(?:저장|실행|테스트)|[.!]|$)"
    r"|"+OBJECT+r"(?:를|을|까지|도)?\s*(?:구현|작성|수정|제작|개발|추가|변경|해결|패치)\s*(?:[.!]|$)"
    r"|(?:프로토타입|시제품|MVP)(?:를|을|까지|도)?\s*(?:구현|작성|수정|제작)\s*(?:[.!]|$)"
    r"|(?:^|[.!?,;]\s*|\b(?:then|please|also|and|now)\s+)(?:implement|fix|build|create|write|edit|apply|patch|refactor)\b",re.I)


def exploring(command, ideas=False):
    text=request_text(command)
    # Requests for a recommendation or plan often use '작성해' or '만들어 줘'
    # about the ideas themselves. They do not request changes to source files.
    actions=re.sub(r"(?:아이디어|목록|후보|제안|기획|계획|설명|비교|방안|방향|추천)(?:서|안|표)?(?:를|을|만)?\s*(?:작성해|만들어|추가해|제작해)", "",text)
    return bool((ideas or EXPLORE.search(text)) and not ACT.search(actions))


def request_text(command):
    return " ".join(re.sub(r'```[\s\S]*?```|(?m:^>.*)', ' ', command).split())


def intent(command, parent=None, development=False, permission="auto", *, ideas=False):
    if permission=="read":
        return False
    text=request_text(command)
    # "Don't just explain, implement" is a positive instruction. Keep actual
    # no-write clauses in the rest of the request authoritative.
    text=re.sub(r"(?:설명|분석|기획|검토|계획|조사|리뷰)만\s*(?:하지\s*말고|말고)", " ",text)
    # Preserving a function's input or API is a common implementation requirement.
    text=re.sub(r"(?:입력(?:값| 데이터)?|인자|매개변수|기존 (?:동작|호출|기능|규칙)|반환값|함수명)(?:은|는|을|를)?\s*(?:바꾸|변경하|수정하|건드리)지\s*(?:말고|말아|마|않)", " ", text)
    text=re.sub(r"\b(?:do not|don't|without) (?:mutat\w*|chang\w*|modify\w*) (?:the )?(?:inputs?|arguments?|existing behavio[u]?r)\b"," ",text,flags=re.I)
    if not text or READ_ONLY.search(text):
        return False
    if re.search(r"(?:고치|바꾸|수정하|구현하|적용하|작성하)지\s*(?:말|마)|(?:수정|구현|개발|변경)\s*(?:보류|금지)",text):
        return False
    if permission=="write":
        return True
    if re.search(r"(?:설명|검토|분석|계획|리뷰)(?:을|를)?\s*(?:이어서|계속)\s*(?:해|진행)?[.!? ]*$",text):
        return False
    # In a fresh ideas discussion require a request to act. Preserve short
    # follow-ups on actual edits, explicit permission and no-edit instructions.
    continuing=bool(parent and (parent.get("editCode") or parent.get("codeScope")))
    if exploring(text,ideas and not continuing) or (QUESTION.search(text) and not ACT.search(text)):
        return False
    if re.search(r"(?:할인|쿠폰|인증|초대|상품|QR|색상)\s*코드",text):
        return False
    context=development or bool(parent and (parent.get("codeScope") or parent.get("editCode") or parent.get("files")))
    if IMPLEMENT.search(text):
        return True
    if not context:
        return False
    if (parent or {}).get("flow",{}).get("editPermission")=="read" and not (parent or {}).get("editCode"):
        # A request to keep discussing the previous read-only material cannot
        # turn into a write just because a development preset is still selected.
        development=False
    # An attachment alone does not convert "continue" into permission to edit code.
    if not development and not (parent or {}).get("editCode") and not (parent or {}).get("codeScope"):
        return bool(re.search(r"(?:구현|수정|반영|적용|고쳐|바꿔|리팩터링|리팩토링|디버깅|테스트.*(?:실행|돌려)|\b(?:implement|fix|apply|refactor|patch)\b)",text,re.I))
    return bool(FOLLOW_UP.search(text))


def document_edits(command, edits, existing):
    """Keep requested new text deliverables. Never execute, remove or replace a source."""
    text=request_text(command)
    if not DOCUMENT.search(text) or re.search(r"(?:파일|저장|작성|변경|수정).{0,10}(?:말|마|금지|없이)|\b(?:no files?|do not save)\b",text,re.I):
        return []
    seen={k.casefold() for k in existing}
    kept=[]
    for edit in edits:
        path=edit["path"].casefold()
        if (edit["operation"]=="write" and path.endswith((".md",".txt",".csv",".tsv"))
                and path not in seen and not any(part.startswith(".") for part in path.split("/"))):
            kept.append(edit)
            seen.add(path)
    return kept


def current(office, key):
    """Resolve only the retired built-in route. Never guess another isolated login."""
    if key == "chatgpt":
        return "codex"
    if office.profiles.get(key, {}).get("kind") == "chatgpt":
        raise ValueError("이전 개별 GPT 연결입니다. 이번 요청을 실행할 GPT 계정을 선택해 주세요.")
    return key

def choose(office, job, profiles, scope, primary, special):
    if scope not in ("general", "code"):
        raise ValueError("실행 계정을 다시 선택해 주세요.")
    for key in profiles:
        accounts.require_enabled(office.profile(key)["kind"],office.health.get(key))
    if not primary:
        return
    flow=job.get("flow") or {}
    parent=office.jobs.get(job.get("parent"))
    text=job["command"]
    # A question can always be answered. Only the job-local editing and test tools
    # depend on the requested task. Never grant shell or host filesystem access.
    developer=flow.get("mode")=="development" or job.get("workerChoice")=="development"
    job["editCode"]=intent(text,parent,developer,flow.get("editPermission","auto"),ideas=flow.get("mode")=="ideas")
    job["requestScope"]=scope
    if job["provider"]=="codex":
        flow.pop("searchAccount",None)
