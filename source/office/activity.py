"""Spatial events emitted at actual scheduler transitions."""
import time

SPACES = {"meeting":"회의실","peer-room":"검토실","owner-room":"대표실","lounge":"휴게실"}


def move(job, stage, origin, dest, who, action):
    log=job.setdefault("movements",[])
    log.append(dict(id=job["id"]+"-"+str(len(log)),at=time.time(),job=job["id"],number=job["number"],
                    stage=stage["id"],title=stage["title"],origin=origin,dest=dest,who=who,action=action))
    stage["location"]=dest


def start(job,stage,worker):
    home=worker.get("room") or worker["group"]
    who=worker["agent"]
    stage["lastActor"]=who
    stage["homeRoom"]=home
    if stage.get("lane")=="review" or worker["phase"]=="reviewer" or job.get("flow",{}).get("action") in ("cross","codeReview"):
        move(job,stage,home,"peer-room",who,"상호 검토" if job.get("flow",{}).get("action")=="cross" else "독립 검토")
        return
    prior=[s for s in job["stages"] if s["id"] in stage["deps"] and s["state"]=="done"]
    if len(prior)>1:
        for s in prior:
            move(job,stage,s.get("location",s["group"]),"meeting",s.get("lastActor",s["title"]),"승인된 결과 전달")
        move(job,stage,home,"meeting",who,"선행 결과 종합")
    else:
        origin=stage.get("location") or (prior[0].get("location",prior[0]["group"]) if prior else "lounge")
        move(job,stage,origin,home,who,"보완 착수" if stage.get("feedback") else "업무 인수")


def snapshot(jobs):
    recent=sorted((m for j in jobs for m in j.get("movements",[])[-16:]),key=lambda m:m["at"],reverse=True)[:24]
    occupants={room:[] for room in SPACES}
    for j in jobs:
        if j["status"] not in ("running","queued","awaiting"):
            continue
        for s in j["stages"]:
            room=s.get("location")
            if room in occupants and s["state"] in ("running","approval"):
                entry=dict(job=j["id"],number=j["number"],stage=s["id"],who=s.get("lastActor",""),title=s["title"],
                           memberId=s.get(s["phase"]+"Member"),home=s.get("homeRoom",s["group"]))
                if room=="meeting":
                    entry["inputs"]=[dict(who=p.get("lastActor") or p["title"],title=p["title"])
                                     for p in j["stages"] if p["id"] in s["deps"] and p["state"]=="done"]
                occupants[room].append(entry)
    return dict(rooms=SPACES,order=list(SPACES),occupants=occupants,recent=recent)
