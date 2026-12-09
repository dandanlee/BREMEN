"""The versioned Markdown brief handed from planning to implementation."""
import base64
from pathlib import Path

from . import artifacts, workflow as wf


STAGE = "development-guide"
COMMON_POLICY = Path(__file__).with_name("development_policy.md").read_text(encoding="utf-8").strip()
ENVIRONMENT_RULE = ("각 단계에서 필요한 런타임·라이브러리와 버전을 확인하고 프로젝트 의존성 파일에 선언한다. "
    "Python 패키지는 requirements.txt에 선언하고 check_work_edits로 검사한다. 브레멘이 누락된 패키지를 업무 전용 가상환경에 설치해 같은 소스를 재검사한다. "
    "필수 검사를 건너뛰거나 환경 오류만으로 코드를 다시 작성하지 않는다. "
    "전역 설치, 공유 런타임 변경, 관리자 권한, 시스템 설정·서비스 변경은 대상·필요 이유·영향을 밝히고 사용자 승인을 기다린다.")
BRIEF = ("개발 요청 원문과 첨부를 읽고, 채택된 기획과 사용자의 추가 결정이 있으면 함께 반영해 개발 지침서를 한국어 Markdown으로 작성한다. "
         "report에는 목표와 구현 범위, requirements에는 사용자 흐름·기능·관련 데이터 및 예외 처리, "
         "implementation에는 구현 순서·의존 관계, acceptance에는 요구사항과 짝지은 확인 절차 및 기대 결과, "
         "boundaries에는 보류 사항·미합의 쟁점·권고의 전제를 적는다. 사용자의 명시적 선택을 우선한다. "
         "프로젝트에서 확인한 기술·파일과 새로 제안하는 기술 선택을 구분한다. 인용한 자료는 문서명이나 URL로 식별한다. "
         "로컬 목업에서는 요청한 시연 흐름에 필요한 구현과 검증으로 범위를 잡고 운영 확장안은 보류 사항에 둔다. "
         "workType은 신규·변경·결함 수정에 따라 new, change, fix 중에서 선택한다. "
         "firstQuestion에는 첫 결과로 답할 질문을, firstEvidence에는 그 판단에 필요한 입력·관찰 방법·기대 결과를 적는다. "
         "기획 원문과 사용자 결정은 브레멘이 파일에 함께 수록한다.")


def add_stage(job):
    code = next(s for s in job["stages"] if s["id"] == "code")
    direct = job["flow"].get("planFromRequest")
    title = "요청 기획 및 개발 지침서 작성" if direct else "개발 지침서 작성"
    guide = wf.stage(STAGE, "plan", title, BRIEF, code["tier"], code["deps"])
    guide.update(reportOnly=True, commonPolicy=True, skills=list(code["skills"]))
    code["deps"] = [STAGE]
    job["stages"].insert(job["stages"].index(code), guide)
    basis = "입력한 요청을 기획하고" if direct else "채택한 안으로"
    job["route"]["rationale"] = basis + " 개발 지침서를 작성한 후 구현과 테스트를 진행합니다."


def published(job):
    return next((a for a in job.get("artifacts", ()) if a.get("purpose") == artifacts.GUIDE_PURPOSE), None)


def reference(job):
    item = published(job)
    if item:
        return dict(name=item["name"], content=base64.b64decode(item["data"], validate=True).decode("utf-8"))

def first_check(draft):
    if "firstQuestion" not in draft:
        return ""
    question, evidence = (draft[key].strip() for key in ("firstQuestion", "firstEvidence"))
    if not question or not evidence:
        raise ValueError("첫 마일스톤에서 판단할 질문과 검증 방법을 모두 작성해 주세요.")
    return f"판단할 질문 · {question}\n\n검증 방법과 기대 결과 · {evidence}"


def amend(job, stage):
    correction = stage["draft"].get("guideCorrection", "").strip()
    if not correction:
        return
    item = published(job)
    content = reference(job)["content"] + f"\n## 저장본 v{stage['reviewedRevision']} 리뷰에서 정정한 기준\n\n{correction}\n"
    revised, = artifacts.prepare([dict(name=item["name"], content=content)], ["md"])
    item.update(revised)


def prepare(job, source, draft, evidence):
    name = f"개발지침서-{job['number']:03d}.md"
    sections = [("목표와 범위","report"), ("기능 요구사항","requirements"), ("구현 순서","implementation"),
                ("완료 기준과 검증 방법","acceptance"), ("보류 사항과 판단 전제","boundaries")]
    if job.get("milestoneFlow"):
        sections[2:2] = [("서비스 아키텍처", "serviceArchitecture"), ("시스템 아키텍처", "systemArchitecture")]
    project = (job.get("projectContext") or {}).get("name")
    title = "# 개발 지침서" + (" · " + project if project else "")
    parts = [title, f"개발 업무 · #{job['number']:03d}"]
    if source:
        parts.extend([f"기준 기획 · 업무 #{source['number']:03d}", "## 최초 요청",
                      source.get("flow",{}).get("originalRequest") or source["command"]])
    parts.extend(["## 이번 개발 요청", job["command"]])
    decision = job["flow"]["selection"].get("note","")
    if decision:
        parts.extend(["## 사용자가 채택하거나 보류한 결정",decision])
    focus = first_check(draft)
    if focus:
        parts.extend(["## 첫 결과로 확인할 사항", focus])
    for title, key in sections:
        value = draft[key].strip()
        optional_architecture = draft.get("workType") in ("change", "fix") and key in ("serviceArchitecture", "systemArchitecture")
        if not value and key != "boundaries" and not optional_architecture:
            raise ValueError(f"개발 지침서의 ‘{title}’에 해당 기획을 구현할 구체적인 내용을 작성해 주세요.")
        if value:
            parts.extend(["## "+title, value])
    if job.get("milestoneFlow"):
        parts.append("## 개발 마일스톤")
        for i, row in enumerate(draft["milestones"], 1):
            deps = ", ".join(f"M{n}" for n in row["dependsOn"]) or "없음"
            parts.extend([f"### M{i} · {row['title']}", row["outcome"], "완료 기준 · "+row["acceptance"], "선행 마일스톤 · "+deps])
    parts.extend(["## 실행 환경과 설치 권한", ENVIRONMENT_RULE])
    if source:
        parts.extend(["## 기준 기획 원문", source["result"]])
    links = [f"- [{r['id']}] {r.get('title') or r['url']} · {r['url']}" for r in evidence.get("web", [])]
    for row in evidence.get("documents", []):
        location = f" · {row['first']}~{row['last']}행" if "first" in row and "last" in row else ""
        links.append(f"- [{row['id']}] {row.get('title') or '첨부 문서'}{location}")
    if links:
        parts.extend(["## 기준 기획의 참고 자료","\n".join(links)])
    item, = artifacts.prepare([dict(name=name,content="\n\n".join(parts)+"\n")], ["md"])
    item.update(purpose=artifacts.GUIDE_PURPOSE, sourceNumber=(source or job)["number"])
    return item
