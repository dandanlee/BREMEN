"""Route comparable work using observed outcomes, elapsed time and model charges."""
import math
from statistics import median


def usd(value):
    return type(value) in (int,float) and math.isfinite(value) and 0 <= value <= 1_000_000


def cost(usage, kind, rates):
    from .accounts import LEGACY_SUBSCRIPTIONS
    if kind not in LEGACY_SUBSCRIPTIONS:
        return 0.0, "included" if kind != "ollama" else "local"
    if usd(usage.get("billedUSD")):
        return usage["billedUSD"], "reported"
    if not rates:
        return None, "unknown"
    cached = min(usage.get("cached",0),usage.get("input",0))
    total = ((usage.get("input",0)-cached)*rates["input"] + cached*rates["cached"] + usage.get("output",0)*rates["output"])
    return total/1_000_000, "rate"


def measurements(office):
    buckets={}
    for j in office.jobs.values():
        for s in j["stages"]:
            for r in s["history"]:
                if type(r.get("accepted")) is not bool or not isinstance(r.get("seconds"),(int,float)):
                    continue
                key=(r["profileId"],r["model"],s["group"],r["phase"],r["tier"])
                buckets.setdefault(key,[]).append(r)
    rows=[]
    for (acct,model,group,phase,tier),records in sorted(buckets.items()):
        records=records[-60:]
        costs=[r["usd"] for r in records if usd(r.get("usd"))]
        rows.append(dict(account=acct,model=model,group=group,phase=phase,tier=tier,samples=len(records),
                         success=sum(r["accepted"] for r in records)/len(records),
                         seconds=median(r["seconds"] for r in records),usd=sum(costs)/len(costs) if len(costs)==len(records) else None,
                         costSources=sorted({r.get("costSource","unknown") for r in records})))
    return rows


def choose(rows, candidates, group, phase, tier, budget, fallback):
    comparable = [r for r in rows if (r["group"],r["phase"],r["tier"])==(group,phase,tier)
                  and (r["account"],r["model"]) in candidates and r["samples"]>=3]
    if len(comparable)<2:
        return fallback, None
    weights={"economy":(.45,.10,.45),"quality":(.85,.10,.05),"balanced":(.65,.24,.11)}[budget]
    fastest=max(.001,min(r["seconds"] for r in comparable))
    known=[r["usd"] for r in comparable if r["usd"] is not None]
    highest=max(known,default=0)
    def score(r):
        price=0 if r["usd"] is None else 1-r["usd"]/highest if highest else 1
        return weights[0]*r["success"]+weights[1]*fastest/max(.001,r["seconds"])+weights[2]*price
    best=max(comparable,key=lambda r:(score(r),(r["account"],r["model"])==fallback,r["samples"]))
    return (best["account"],best["model"]), {k:best[k] for k in ("samples","success","seconds","usd")}
