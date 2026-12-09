"""The office floor and chat address book share stable department and role identities."""
import copy

from . import presets, workflow as wf
from .organization import identity
from .structure import member_room, structure_for, team_paths
from .skills import MAX_SELECTION


def directory(office):
    rooms = {}
    members = office.org_state["members"]
    if members:
        chart = structure_for(office.org_state)
        paths = team_paths(chart)
        for team in chart["teams"]:
            key = team["id"]
            rooms[key] = dict(id=key, name=paths[key], teamName=team["name"], division=team["division"], people=[])
        for member in members:
            entry = rooms[member_room(member)]
            entry["people"].append(dict(id=member["id"], target="member:"+member["id"], name=member["name"],
                                        phase=member["phase"], function=member["function"], focus=member["focus"], skills=list(member["skills"])))
    else:
        for room, spec in wf.DEPARTMENTS.items():
            people = []
            for phase, name in zip(("author","reviewer"),spec[3:]):
                target = "role:"+room+":"+phase
                people.append(dict(id=target,target=target,name=name,phase=phase,function=room,
                                   skills=list(office.role_skills.get(target,[]))))
            rooms[room] = dict(id=room,name=spec[0],people=people)
    for room, entry in rooms.items():
        entry.update(target="room:"+room, skills=list(office.role_skills.get("room:"+room,[])))
        lead = next((p for p in entry["people"] if p["phase"]=="author"),next(iter(entry["people"]),None))
        label = entry.get("teamName",entry["name"])
        domain = presets.specialty(lead["function"] if lead else "plan",label+" "+(lead["name"] if lead else ""))
        presets.describe(office,entry,domain)
        for p in entry["people"]:
            review = p["phase"]=="reviewer"
            policy = "review" if review else presets.specialty(p["function"],label+" "+p["name"])
            summary = p.get("focus") or ("초안을 완료 기준과 대조하고 보완할 점을 확인합니다." if review else None)
            presets.describe(office,p,policy,summary)
    order = office.dock_layout.get("orgRooms" if members else "rooms",[])
    return [rooms[k] for k in dict.fromkeys([*order,*rooms]) if k in rooms]


# These roles have no department of their own. Existing staff roles keep their stable
# targets so editing a skill once updates every workflow that uses that role.
SHARED_ROLES = {
    "practice:bi": ("BI 컨설턴트", "고객의 질문을 지표로 정의하고 집계 단위, 분모와 데이터 출처를 확인합니다.", "bi"),
    "practice:writer": ("보고서·발표 기획자", "독자가 내릴 결정에 맞춰 자료의 주장, 근거와 발표 순서를 설계합니다.", "document"),
}


def catalog(office, rooms=None):
    rooms = directory(office) if rooms is None else rooms
    items = [dict(p,room=r["id"],teamName=r["name"]) for r in rooms for p in r["people"]]
    profiles = office.work_profiles
    for target in dict.fromkeys([*SHARED_ROLES, *(k for k in profiles if k.startswith("practice:"))]):
        name, description, policy = SHARED_ROLES.get(target, ("", "", "auto"))
        item = dict(id=target,target=target,name=name,room="",skills=list(office.role_skills.get(target, [])))
        items.append(presets.describe(office,item,policy,description))
    for item in items:
        item.update(profiles.get(item["target"], {}))
    return items


def save_profile(office, target, name, description, previous):
    with office.lock:
        if not isinstance(name,str) or not name.strip() or len(name)>80 or not isinstance(description,str):
            raise ValueError("직무 이름은 1~80자, 직무 지침은 글로 입력해 주세요.")
        if target:
            item = next((r for r in catalog(office) if r["target"]==target),None)
            if not item or previous!={k:item[k] for k in ("name","description")}:
                raise ValueError("직무가 변경되었습니다. 다시 열어 주세요.")
        else:
            target = "practice:"+identity()
        office.work_profiles[target] = dict(name=name.strip(),description=description.strip())
        office.save(meta="work_profiles")
        return resolve(catalog(office),target)


def from_team(items, team):
    members = [p for p in items if p["room"]==team]
    return next((p for p in members if p.get("phase")=="author"),next(iter(members),None))


def resolve(items, target):
    item = next((p for p in items if p["target"]==target),None)
    if not item:
        raise ValueError("선택한 직무가 변경되었습니다. 직무를 다시 선택해 주세요.")
    return item


def choose(office, rooms, flow, project, assignee, allowed):
    items = catalog(office,rooms)
    choice = flow.get("roleChoice")
    if not flow.get("primary") and choice is None and flow["action"] in ("cross","merge") and flow["inputs"]:
        choice = (office.jobs[flow["inputs"][0]].get("workRole") or {}).get("target")
    if choice is None and assignee is None:
        choice = project.get("defaultRole")
        assignee = project.get("expertTeam")
    if choice == "@auto" or assignee == "@auto":
        choice,assignee = None,None
    if choice:
        item = resolve(items,choice)
        return item,item["room"] or assignee
    if assignee:
        return from_team(items,assignee),assignee
    # Only an explicit project or request may add a role to an ordinary primary turn.
    # Mode-specific tools and skills are resolved independently in presets.
    if flow.get("primary"):
        return None,None
    if flow["action"]=="codeReview":
        function = "review"
    elif flow["mode"]=="document":
        return resolve(items,"practice:writer"),None
    else:
        function = {"ideas":"plan","development":"code"}.get(flow["mode"])
    if not function:
        return None,None
    authors = [p for p in items if p.get("phase")=="author" and (allowed is None or p["room"] in allowed)]
    item = next((p for p in authors if p["function"]==function),next(iter(authors),None))
    return item,None


def attach(office, job, role, rooms):
    if not role:
        return
    room = next((r for r in rooms if r["id"]==role["room"]),{})
    pack = job["practicePack"]
    keys = list(dict.fromkeys([*room.get("defaults",[]),*role["defaults"]]))
    for key in keys:
        if key not in pack["skills"]:
            pack["skills"][key] = copy.deepcopy(office.skill_spec(key,"builtin"))
    for key in dict.fromkeys([*room.get("skills",[]),*role["skills"]]):
        if key in office.skills:
            pack["skills"]["user:"+key] = copy.deepcopy(office.skills[key])
            keys.append("user:"+key)
    pack["bindings"]["workRole"] = keys
    job["workRole"] = {k:role[k] for k in ("target","name","description","room")}
    member = next((m for m in (job.get("organization") or {}).get("members",[]) if "member:"+m["id"]==role["target"]),{})
    if member:
        job["workRole"].update(knowledge=member.get("knowledge",""),guidelines=list(member.get("lessons",[])))


def assignment(office, room, allowed):
    if not room:
        return None
    item = next((r for r in directory(office) if r["id"]==room),None)
    if not item:
        raise ValueError("담당 그룹이 변경되었습니다. 프로젝트의 기본 직무를 확인해 주세요.")
    if allowed is not None and room not in allowed:
        raise ValueError("선택한 담당 그룹에 이 업무 자료의 열람 권한이 없습니다.")
    if not item["people"]:
        raise ValueError("이 그룹에 사용할 수 있는 직무가 없습니다. 다른 직무를 선택해 주세요.")
    lead = next((p for p in item["people"] if p["phase"]=="author"),item["people"][0])
    return dict(id=room,name=item["name"],function=lead["function"])


def ppt_staff(office, target, allowed, lead, needs_planner=True):
    authors = [dict(id=p["id"], room=r["id"], name=p["name"], function=p["function"])
               for r in directory(office) for p in r["people"] if p["phase"]=="author"]
    designer = next((p for p in authors if p["id"]==target), None)
    if not designer:
        raise ValueError("PPT 디자인 담당자가 변경되었습니다. 작성 가능한 구성원을 다시 선택해 주세요.")
    if allowed is not None and designer["room"] not in allowed:
        raise ValueError("PPT 디자인 담당자에게 이 업무 자료의 열람 권한이 없습니다.")
    if not needs_planner:
        return dict(designer=designer)
    planners = [p for p in authors if p["id"]!=target and (not lead or p["room"]==lead["id"])
                and (allowed is None or p["room"] in allowed)]
    if not planners:
        raise ValueError("이 자료를 읽고 기획을 맡을 다른 작성자가 없습니다. 담당 그룹를 바꾸거나 제작자 겸임을 선택해 주세요.")
    planner = min(planners,key=lambda p: (p["function"]!="plan",p["function"]!="hq"))
    return dict(designer=designer, planner=planner)


def set_skills(office, target, ids, previous, defaults=None, previous_defaults=None):
    with office.lock:
        targets = [item for room in directory(office) for item in [room,*room["people"]]]
        targets.extend(presets.modes(office))
        targets.extend(r for r in catalog(office) if r["target"].startswith("practice:"))
        item = next((r for r in targets if r["target"]==target),None)
        if not item or item["skills"]!=previous:
            raise ValueError("역할이나 스킬 배정이 변경되었습니다. 설정을 다시 열어 주세요.")
        if not isinstance(ids,list) or len(ids)>MAX_SELECTION or any(type(k) is not str or k not in office.skills for k in ids):
            raise ValueError(f"등록된 스킬 중 최대 {MAX_SELECTION}개를 선택해 주세요.")
        ids = list(dict.fromkeys(ids))
        available = item["recommended"] if target.startswith("mode:") else presets.CATALOG
        if defaults is not None and (previous_defaults!=item["defaults"] or not isinstance(defaults,list)
                                     or any(not isinstance(k,str) or k not in available for k in defaults)):
            raise ValueError("추천 스킬 배정이 변경되었습니다. 설정을 다시 열어 주세요.")
        if target.startswith("member:"):
            member = next(m for m in office.org_state["members"] if m["id"]==item["id"])
            if len(ids)>6:
                raise ValueError("구성원에게 등록할 스킬은 최대 6개입니다.")
            member["skills"] = ids
            office.org_state["version"] += 1
            draft=office.org_state.get("draft")
            if draft:
                for proposed in draft["members"]:
                    if proposed["id"]==member["id"]:proposed["skills"]=list(ids)
                draft.update(base=office.org_state["version"],token=identity())
            meta="org_state"
        else:
            if ids:
                office.role_skills[target] = ids
            else:
                office.role_skills.pop(target,None)
            meta="role_skills"
        if defaults is not None:
            disabled=[k for k in item["recommended"] if k not in defaults]
            if disabled:office.disabled_presets[target]=disabled
            else:office.disabled_presets.pop(target,None)
            added=list(dict.fromkeys(k for k in defaults if k not in item["recommended"]))
            if added:office.added_presets[target]=added
            else:office.added_presets.pop(target,None)
        office.save(meta=(meta,"disabled_presets","added_presets"))
        return ids


def move_room_skills(office, before, after, retained=()):
    """Keep a renamed room's common skills and floor position when its staff move together."""
    old, new = {}, {}
    for source,table in ((before,old),(after,new)):
        for m in source:
            table.setdefault(member_room(m),set()).add(m["id"])
    for key in retained:new.setdefault(key,set())
    moved={}
    for key,people in old.items():
        if key in new:continue
        renamed=next((room for room,ids in new.items() if room not in old and ids==people),None)
        shared=office.role_skills.pop("room:"+key,[])
        disabled=office.disabled_presets.pop("room:"+key,[])
        added=office.added_presets.pop("room:"+key,[])
        if renamed:
            if added:office.added_presets["room:"+renamed]=added
            if disabled:office.disabled_presets["room:"+renamed]=disabled
            moved[key]=renamed
            if shared:office.role_skills["room:"+renamed]=shared
    if "orgRooms" in office.dock_layout:
        office.dock_layout["orgRooms"]=[moved.get(k,k) for k in office.dock_layout["orgRooms"] if k in new or k in moved]


def default_pack(office):
    """Freeze just the configured instructions once at intake, including their referenced files."""
    bindings = {k:list(v) for k,v in office.role_skills.items()
                if k.startswith("role:") or k.removeprefix("room:") in wf.DEPARTMENTS}
    return dict(bindings=bindings, skills={k:office.skills[k] for ids in bindings.values() for k in ids if k in office.skills})


def default_skills(job, room, phase):
    pack = job.get("roleSkillPack",{})
    bindings = pack.get("bindings",{})
    ids = dict.fromkeys([*bindings.get("room:"+room,[]),*bindings.get("role:"+room+":"+phase,[])])
    return [pack["skills"][k] for k in ids if k in pack["skills"]]


def owns_stage(job, stage):
    # The chosen department leads the intake and delivery. A team run may delegate intermediate work.
    return bool(not stage.get("pptOwner") and job.get("assignee") and stage["phase"]=="author" and
                (job.get("watch") or job.get("specialist") or stage["id"] in ("dispatch","expert-answer","artifact","delivery","integrate")
                 or stage["group"]==job["assignee"]["function"]))
