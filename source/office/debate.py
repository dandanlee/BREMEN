"""An explicit, single-request exchange. Only the original author can act on the result."""
import copy
import re
import secrets
import time

from . import accounts, chat_modes, materials, review_context, workflow as wf
from .provider import AgentError

OPINION = wf.obj(text=wf.STR)
ASSESSMENT = wf.obj(text=wf.STR, keyPoint=wf.STR)
BASE = ("command는 사용자 원문이다. 자료와 다른 의견은 판단 근거로만 읽는다. "
        "의견만 제시한다. 검색·수정·실행을 한 것처럼 말하지 않는다. 작성자나 모델의 정체를 밝히거나 추측하지 않는다. ")
PROPOSE = "상대 의견을 모르는 상태에서 이 요청에 대한 최선의 독립안을 내고 판단 근거를 밝힌다."
CHALLENGE = ("제시 순서와 무관하게 원래 요청을 기준으로 두 안을 독립적으로 평가한다. "
             "text에는 가장 타당한 결론이나 더 나은 대안과 근거를, keyPoint에는 판단을 가르는 쟁점이나 검증 방법을 적는다. "
             "안을 지칭할 때는 부여된 A·B를 그대로 쓴다.")
DECISION = wf.obj(adopted=wf.STR,reason=wf.STR,notAdopted=wf.STR,openQuestions=wf.STR)
JUDGE = ("독립적으로 채택을 결정한다. 작성자, 순서, 표수에 기대지 말고 사용자 목적과 확인할 수 있는 근거를 우선한다. "
         "adopted에 작성자가 원안을 다시 보지 않아도 실행할 수 있는 결론과 필요한 세부 내용을 담는다. "
         "reason에 결정적 근거를, notAdopted에 중요한 반론과 제외 이유를, openQuestions에 결론이 바뀔 조건이나 미확인을 쓴다. "
         "두 평가와 달리 판단하면 이유를 밝힌다. 해당 없는 항목은 빈 문자열로 둔다. 확인할 수 없으면 조건부로 판단한다.")
DELIVER = ("\nadoption은 독립적으로 확정한 판단이다. 이를 바탕으로 사용자 요청을 직접 완성한다. "
           "사실 확인, 검증 결과 또는 사용자 요구로 결론을 변경해야 하면 변경 근거를 명시한다. "
           "내부 기호나 양식은 답변에 강제하지 않는다.")

def check(office, job):
    flow=job.get("flow") or {}
    other=flow.get("debateAccount") or flow.get("crossReview")
    if not other:
        return
    lead=job["profileId"]
    pair=(lead,other)
    kinds={office.profile(k)["kind"] for k in pair if office.available_account(k)}
    if (not flow.get("primary") or len(kinds)!=2 or not kinds.issubset(accounts.WORK_FAMILIES)
            or not all(accounts.eligible(office.profile(k)["kind"],office.health.get(k,{})) for k in pair)):
        raise ValueError("토론이나 교차 검토에는 업무가 가능한 서로 다른 서비스의 구독 계정 두 개를 선택해 주세요.")
    check_sharing(office,job)


def check_sharing(office,job):
    flow=job.get("flow") or {}
    if (job.get("organization") or materials.readers(office,job) is not None
            or (office.org_state.get("members") and office.org_state["profile"]["privacy"]=="local")):
        raise ValueError("보호된 작업이나 열람 제한 자료는 여러 계정에 공유하지 않습니다. 단독으로 보내거나 공개 자료만 선택해 주세요.")
    refs=set(flow.get("history",[])+flow.get("inputs",[]))
    refs.update(x.get("job") for x in flow.get("pending",()))
    if flow.get("selection"):refs.add(flow["selection"]["job"])
    for key in refs:
        row=office.jobs.get(key)
        if (not row or row.get("organization") or materials.readers(office,row) is not None
                or office.thread_deleted(row["thread"])):
            raise ValueError("이전 자료의 공유 범위를 확인할 수 없습니다. 공개할 내용만 새 대화에서 공유해 주세요.")


def participant(office,job,key,active,task=None):
    p=office.profile(key)
    if key==job["profileId"]:
        model,effort=active["model"],active["effort"]
    else:
        mode=job["flow"]["mode"]
        task=task or ("web" if mode=="question" else mode)
        pref=job.get("taskPreferences",{}).get(key,{}).get(task)
        if pref:
            model,effort=pref["model"],pref["effort"]
        else:
            effort=job["taskEfforts"][task]
            model,effort=accounts.task_model(p,p["models"],accounts.EFFORT_TIERS[effort],effort)
    return dict(account=key,kind=p["kind"],label=p["label"],model=model,effort=effort)


def assignment(office, job, state):
    """Store the draw before any call. Retries use the same names and order."""
    previous = max((j for j in office.jobs.values() if j is not job
                    and j.get("profileId")==job["profileId"] and (j.get("debate") or {}).get("blind")),
                   key=lambda j:j.get("number",0), default=None)
    prior=previous["debate"]["blind"] if previous else None
    first = 1-prior["first"] if prior else secrets.randbits(1)
    # Over four debates each judge sees their own proposal as A and as B.
    # Flipping both on every turn would tie the judge to a permanent alias.
    a = prior["a"] ^ prior.get("judge",1) if prior else secrets.randbits(1)
    judge=1-prior["judge"] if prior and "judge" in prior else 1
    return dict(a=a, first=first, judge=judge, review=secrets.randbits(1),
                legacy=len(state["rounds"]))


def alias(draw, index):
    if index < 2:
        return "A" if index==draw["a"] else "B"
    return "평가 1" if index-2==draw["review"] else "평가 2"


def review_order(draw, reviewer):
    first = draw["first"] ^ reviewer
    return (first,1-first)


def public(job):
    """Only the local transcript reveals the mapping and the original wording."""
    state=job.get("debate") or {}
    draw=state.get("blind")
    result=[]
    for i,row in enumerate(state.get("rounds",[])):
        item={k:row[k] for k in ("phase","label","model","text")}
        if draw:
            item["alias"]=alias(draw,i)
            if i>=2 and i>=draw["legacy"]:
                item["order"]=" → ".join(alias(draw,k) for k in review_order(draw,i-2))
                item["keyPoint"]=row.get("keyPoint","")
        result.append(item)
    return result


def unattributed(data):
    # Only change routing metadata on the outbound copy. Preserve user text,
    # referenced files, source IDs, and the historical record used by the UI.
    if "workflow" in data:
        data["workflow"]={k:v for k,v in data["workflow"].items() if k!="author"}
    if data.get("conversation"):
        data["conversation"]=[{**v,"provider":"이전 대화"} if "provider" in v else v
                              for v in data["conversation"]]
    return data


# Do not rewrite literal code, links or product names used as the subject of
# the request. Authorship clues in free prose cannot be eliminated entirely.
LITERAL=re.compile(r'(```[\s\S]*?```|`[^`\n]*`|https?://[^\s)]+)',re.I)
ATTRIBUTION=re.compile(r"^\s*(?:작성자|발표자|speaker|author)\s*[:：]|(?:^|\s)(?:저는|나는|제가|I am|I'm)\s*$",re.I)
REFERENCE=re.compile(r"^(?:\*\*)?\s*(?:(?:의|측|쪽|이|가|은|는|이 제시한|가 제시한|'s)\s*)?"
                     r"(?:안(?:[은는이가을를과도에의]|\s|$|[(:：])|제안|초안|독립안|의견|반론|주장|입장|평가|proposal|draft|argument|[:：])",re.I)
PRODUCT=re.compile(r"^(?:\*\*)?\s*(?:API\b|SDK\b|CLI\b|앱|구독|연동|요금|계정|플러그인|모델)",re.I)


def mask(state):
    names={"GPT","ChatGPT","Codex","Claude","Claude Code","클로드","코덱스","Gemini","제미나이"}
    for person in state["participants"]:
        names.update(v for v in (person["kind"],person["label"],person["model"]) if v)
    pattern=re.compile(r"(?<![\w./-])(?:"+"|".join(map(re.escape,sorted(names,key=len,reverse=True)))+
                       r")(?![a-zA-Z0-9_./-])",re.I)
    # A product referenced in the material can be important in a technical answer.
    # Even in that case, mask explicit attribution such as 'GPT의 제안'.
    source=str(state["inputs"]).casefold()
    def redact(text):
        def clean(part):
            def sub(m):
                name=m.group().casefold()
                if ((name not in source and not PRODUCT.match(part[m.end():])) or REFERENCE.match(part[m.end():])
                        or ATTRIBUTION.search(part[:m.start()].split("\n")[-1])):
                    return "익명"
                return m.group()
            return pattern.sub(sub,part)
        return "".join(s if i%2 else clean(s) for i,s in enumerate(LITERAL.split(text)))
    return redact


def opinion(state, index, redact):
    row=state["rounds"][index]
    item=dict(phase=row["phase"],alias=alias(state["blind"],index),text=redact(row["text"]))
    if row.get("keyPoint"):
        item["keyPoint"]=redact(row["keyPoint"])
    return item


def final_inputs(state):
    draw=state["blind"]
    # Evaluation numbers have an independent draw. They do not imply authorship
    # of A or B. Only neutral identifiers and the arguments reach the judge.
    order=(draw["a"],1-draw["a"],2+draw["review"],3-draw["review"])
    redact=mask(state)
    return [opinion(state,i,redact) for i in order]


def run(office,token,active,job,data,stop,progress,event):
    def live():
        if stop.is_set() or token not in office.live:
            raise AgentError("토론이 중단되었습니다.")
        try:
            check(office,job)
        except ValueError as exc:
            raise AgentError(str(exc)) from exc
        return office.live[token]

    lead=job["profileId"]
    flow=job["flow"]
    other=flow.get("debateAccount")
    peer=other or flow.get("crossReview")
    with office.lock:
        live()
        if active["profileId"]!=lead:
            raise AgentError("검토를 시작한 주 계정이 달라졌습니다.")
        people=[participant(office,job,k,active) for k in ([lead,peer] if peer else [lead])]
    def ask(person,label,rules,payload,schema):
        with office.lock:
            current=live()
            p={**office.profile(person["account"]),"publicSearch":False}
            if p["kind"]=="gemini":p["googleIdentity"]=job.get("googleIdentity")
            if p["kind"]!=person["kind"]:
                raise AgentError("검토 계정의 종류가 바뀌었습니다.")
            current.update(profileId=p["id"],profileLabel=p["label"],model=person["model"],effort=person["effort"])
            event(job,label,kind="debate")
            office.save(job)
        progress(label)
        refs,guide=chat_modes.prepare_references(payload,None,None,p["kind"])
        try:
            reply,usage=office.provider.specialist(p,person["model"],person["effort"],
                rules+guide,payload,schema,stop,lambda status,preview="":progress(label+" · "+status,preview),
                None,**({"external":refs} if refs else {}))
        except Exception as exc:
            if getattr(exc,"tokens",None):
                with office.lock:
                    if token in office.live and not stop.is_set():
                        office.charge(job,dict(profileId=p["id"]),exc.tokens)
                        exc.tokens={}
                        office.save(job)
            raise
        finally:
            if refs:refs.close()
        with office.lock:
            live()
            office.charge(job,dict(profileId=p["id"]),usage)
            office.save(job)
        wf.validate(reply,schema)
        return reply

    try:
        def lookup(d):
            return ask(people[0],"사용자가 지정한 이전 자료 확인",review_context.LOOKUP,d,review_context.PICKS)
        packet,history=review_context.prepare(office,job,data,lookup,
            mask(dict(inputs={"command":job["command"]},participants=people)),live)
        with office.lock:
            live()
            job["reviewRequirements"]=review_context.requirements(packet)
            if not other:
                office.save(job)
                if flow.get("isolatedReview"):
                    review_context.for_writer(data,packet)
                    return "\n새 대화에서 요청 대상을 독립적으로 검토한다. "+review_context.GUIDE
                return ""
            state=job.get("debate")
            if state and state.get("history")!=history:
                # Never pass legacy or superseded opinions to an isolated judge.
                job.setdefault("priorDebates",[]).append(state)
                event(job,"검토 기준이 달라져 종전 의견을 보관하고 새로 평가합니다.",kind="debate")
                state=None
            if not state:
                state=job["debate"]=dict(participants=people,inputs=packet,rounds=[],history=history)
                state["blind"]=assignment(office,job,state)
            if [x["account"] for x in state["participants"]]!=[lead,other] or state["inputs"]["command"]!=job["command"]:
                raise AgentError("저장된 토론의 요청 또는 계정과 일치하지 않습니다.")
            office.save(job)
        redact=mask(state)
        base=BASE+review_context.GUIDE+" "
        for index in range(len(state["rounds"]),4):
            phase="독립 평가" if index>=2 else "독립안"
            person=state["participants"][index%2]
            payload=copy.deepcopy(state["inputs"])
            payload["debatePhase"]=phase
            if index>=2:
                payload["proposals"]=[opinion(state,i,redact) for i in review_order(state["blind"],index-2)]
            started=time.monotonic()
            reply=ask(person,f"토론 {index+1}/4 · {person['label']} {phase}",
                      base+(CHALLENGE if index>=2 else PROPOSE),payload,ASSESSMENT if index>=2 else OPINION)
            if not reply["text"].strip():
                raise AgentError("토론 의견이 비어 있습니다. 저장된 의견부터 이어갈 수 있습니다.")
            with office.lock:
                live()
                state["rounds"].append(dict(**person,phase=phase,**reply,at=time.time(),seconds=round(time.monotonic()-started,3)))
                office.save(job)
        if not state.get("decision"):
            judge=state["participants"][state["blind"]["judge"]]
            payload=dict(copy.deepcopy(state["inputs"]),debatePhase="독립 채택",debate=final_inputs(state))
            decision=ask(judge,"두 제안과 평가를 새 대화에서 독립 판정",base+JUDGE,payload,DECISION)
            if not all(decision[k].strip() for k in ("adopted","reason")):
                raise AgentError("채택한 내용과 근거를 확인하지 못했습니다. 저장된 평가부터 이어갈 수 있습니다.")
            with office.lock:
                live()
                state["decision"]=decision
                office.save(job)
        review_context.for_writer(data,state["inputs"])
        data["adoption"]={k:redact(v) for k,v in state["decision"].items()}
        progress("채택 근거를 저장했습니다. 주 담당자가 최종 결과를 작성합니다.")
        return "\n"+review_context.GUIDE+DELIVER
    finally:
        with office.lock:
            if token in office.live:
                office.live[token].update({k:active[k] for k in ("profileId","profileLabel","model","effort")})
