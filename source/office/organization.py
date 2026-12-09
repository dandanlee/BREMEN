"""Read saved access groups and resume existing jobs with their original permissions."""
import copy
import re
import uuid
from . import accounts, presets, workflow as wf
from .structure import member_room, room_key, structure_for, team_paths

PROFILE = dict(tasks="", frequency="", level="", style="", values="", autonomy="assisted", budget="balanced", privacy="connected")

def identity():
    return uuid.uuid4().hex[:16]

def connected(o):
    return [key for key,h in o.health.items() if key in o.profiles and accounts.eligible(o.profiles[key]["kind"],h) and h.get("state") in ("ready","login-found")
            and not h.get("billingNote") and not any(w.get("remaining")==0 for w in h.get("windows",[]))
            and o.available_account(key)]

def default_account(o, profile, role, phase, mode="auto"):
    if profile["privacy"]=="local":
        return "ollama"
    ready = connected(o)
    if o.settings["provider"] in ready:ready=[o.settings["provider"]]+[k for k in ready if k!=o.settings["provider"]]
    if not ready:
        return ""
    key = "review" if phase=="reviewer" else mode if mode in ("development","operations","document","original") else role
    preferred = presets.POLICIES.get(key,presets.POLICIES["auto"])[2]
    if profile["budget"]=="economy":
        preferred=("ollama",)+preferred
    for kind in preferred:
        for k in ready:
            if o.profiles[k]["kind"]==kind:
                return k
    return o.settings["provider"] if o.settings["provider"] in ready else ready[0]

def directory_view(departments, live):
    rooms={r["id"]:dict(id=r["id"],name=r["name"],teamName=r.get("teamName",r["name"]),division=r.get("division",""),registered=True,people=[{k:p[k] for k in ("id","name","phase")} for p in r["people"]])
           for r in departments}
    for a in live:
        key=a.get("room") or "previous-"+a["group"]
        room=rooms.setdefault(key,dict(id=key,name=a.get("team") or wf.DEPARTMENTS[a["group"]][0],registered=False,people=[]))
        who=a.get("memberId") or a["agent"]
        if not any(p["id"]==who for p in room["people"]):
            room["people"].append(dict(id=who,name=a["agent"],phase=a["phase"]))
    return list(rooms.values())

def pick_member(job, stage, busy_ids, members=None):
    from .roles import owns_stage
    phase,group = stage["phase"],stage["group"]
    if members is None:
        members = job["organization"]["members"]
    if phase=="author" and stage.get("pptOwner"):
        return next((m for m in members if m["id"]==stage["pptOwner"]["id"] and m["id"] not in busy_ids),None)
    pinned=owns_stage(job,stage)
    if pinned:
        members=[m for m in members if member_room(m)==job["assignee"]["id"]]
    if phase=="reviewer":
        members=[m for m in members if m["id"]!=stage.get("authorMember")]
    pool=[m for m in members if m["phase"]==phase]
    if pinned and not pool:
        pool=members
    if phase == "reviewer" and not pool:
        pool = [m for m in members if m["id"] != stage.get("authorMember")]
    if not pool:
        return None
    assigned=stage.get(phase+"Member")
    if assigned and any(m["id"]==assigned for m in pool):
        return next((m for m in pool if m["id"]==assigned and assigned not in busy_ids),None)
    query=" ".join((job["command"],stage["title"],stage["brief"],stage.get("specialty",""))).casefold()
    def score(m):
        match=sum(min(5,len(s)) for s in set(re.findall(r"[\w가-힣]+",m["focus"].casefold())) if len(s)>=2 and s in query)
        if phase=="author" and group=="hq":
            return 1000 if m["function"]=="hq" else 0
        if phase=="author" and m["function"]=="hq":
            return -50 if len(pool)>1 else 0
        return (12 if m["function"]==group else 0) + min(25,match)
    best=max(map(score,pool))
    available=[m for m in pool if m["id"] not in busy_ids and (phase=="reviewer" or score(m)==best)]
    return max(available,key=score) if available else None


class Organization:
    def __init__(self, office):
        self.office=office
        office.org_state=office.meta("org_state",{"version":0,"profile":dict(PROFILE),"members":[],"draft":None,"deferred":False,"dismissed":[]})
        self.pending=None

    @property
    def state(self):
        return self.office.org_state

    def save(self):
        self.office.save(meta="org_state")

    def snapshot_for_job(self):
        st=self.state
        if not st["members"]:return None
        members=copy.deepcopy(st["members"])
        paths=team_paths(structure_for(st))
        for m in members:
            m["teamPath"]=paths[member_room(m)]
            m["lessons"]=list(st.get("lessons",{}).get(m["id"],{}).values())
            shared=self.office.role_skills.get("room:"+member_room(m),[])
            m["skills"]=list(dict.fromkeys([*shared,*m["skills"]]))
        return dict(version=st["version"],profile=copy.deepcopy(st["profile"]),members=members,
                    skills={key:copy.deepcopy(self.office.skills[key]) for m in members for key in m["skills"] if key in self.office.skills},
                    accounts={key:{k:copy.deepcopy(v) for k,v in p.items() if k in ("label","models","efforts","kind")}
                              for key,p in self.office.profiles.items() if self.office.available_account(key)})

    def experience(self, job, member_id, scope="project"):
        from . import materials, work_preferences
        result=[]
        if scope=="off":return result
        scope_now=materials.readers(self.office,job)
        project=job.get("organizationProject") if scope=="project" else None
        for old in reversed(list(self.office.jobs.values())):
            if work_preferences.archived(old):continue
            if old is job or old["status"]!="done" or old["number"]>=job["number"] or self.office.thread_deleted(old["thread"]):continue
            if old["thread"]!=job["thread"] and (not project or old.get("organizationProject")!=project):continue
            if not materials.can_inherit(scope_now,materials.readers(self.office,old)):continue
            for s in reversed(old["stages"]):
                if s["state"]!="done" or member_id not in (s.get("authorMember"),s.get("reviewerMember")):continue
                draft=s.get("draft") or {}
                if old["id"] not in job.setdefault("memoryParents",[]):
                    job["memoryParents"].append(old["id"])
                result.append(dict(job=old["number"],task=s["title"],approvedWork=(draft.get("summary") or draft.get("rationale") or "")[:360]))
                if len(result)==3:return result
        return result
