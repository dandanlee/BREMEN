"""Persist primary job transitions. Reading a clock never changes the job."""

from collections import Counter
import json
import time


STOPPED = {"done", "cancelled", "paused", "blocked", "failed"}
WORK = {"running", "checking"}
WAIT = {"queue", "retry", "approval", "paused", "blocked", "failed"}


def ready_since(job):
    """A primary job rejoining the queue waits behind work already eligible."""
    timeline = job.get("timeline")
    if timeline:
        last = timeline[-1]
        if last["kind"] in ("queue", "retry"):
            return max(last["at"], last.get("until", 0))
    return job.get("submittedAt", job["created"])


def call_context(command, payload):
    """Classify the outbound request without copying its text into the UI."""
    prompt = payload.get("prompt", "")
    for message in payload.get("messages", []):
        if message.get("role") == "user":
            prompt = message.get("content", "")
            break
    if not isinstance(prompt, str):
        return "other", None
    if payload.get("inputFormat")=="verbatim":
        return "task",prompt==command
    marker = "\n<업무자료_JSON>\n"
    if marker in prompt:
        prompt = prompt.split(marker, 1)[1].rsplit("\n</업무자료_JSON>", 1)[0]
    try:
        data = json.loads(prompt)
    except (ValueError, RecursionError):
        return "other", None
    if not isinstance(data, dict):
        return "other", None
    if "command" in data:
        purpose = {"독립안":"debateProposal","반론":"debateChallenge","독립 평가":"debateChallenge","참조 확인":"reviewContext","독립 채택":"debateDecision"}.get(data.get("debatePhase"),"recovery" if data.get("purpose")=="recovery" else "task")
        return purpose, data["command"] == command
    if "question" in data and "previousSearchTopic" in data:
        return "search", None
    return "other", None


def state(job, at):
    status = job["status"]
    if status in STOPPED:
        return status, None
    if status == "awaiting" or job.get("toolApprovalPending"):
        return "approval", None
    active = [s["active"] for s in job["stages"] if s.get("active")]
    if active:
        checking = all(a.get("localTests") or a.get("checking") for a in active)
        return ("checking" if checking else "running"), None
    waiting = [s.get("notBefore", 0) for s in job["stages"] if s["state"] == "waiting"]
    if waiting and min(waiting) > at:
        return "retry", min(waiting)
    return "queue", None


def transition(job, at, kind, until=None):
    timeline = job["timeline"]
    last = timeline[-1]
    if last["kind"] == kind and last.get("until") == until:
        return
    entry = dict(at=max(at, last["at"]), kind=kind)
    if until is not None:
        entry["until"] = until
    timeline.append(entry)


def mark_clock_gap(job, before, after):
    """The wall clock outran the process clock. The cause and work in between are unknown."""
    timeline = job.get("timeline")
    if not timeline or timeline[-1]["kind"] not in WORK:
        return False
    previous = timeline[-1]
    start = max(before, previous["at"])
    if start >= after:
        return False
    transition(job, start, "unknown")
    timeline[-1]["clockGap"] = True
    transition(job, after, previous["kind"])
    job["timingInterrupted"] = True
    return True


def observed_intervals(job, intervals):
    """Keep original wall timestamps, excluding clock gaps from overlap estimates."""
    timeline = job.get("timeline", [])
    for i, entry in enumerate(timeline[:-1]):
        if not entry.get("clockGap"):
            continue
        start, end = entry["at"], timeline[i+1]["at"]
        intervals = [(a,b) for left,right in intervals
                     for a,b in ((left,min(start,right)),(max(end,left),right)) if b>a]
    return intervals


def record(job):
    if not job.get("flow", {}).get("primary"):
        return
    at = time.time()
    if "timeline" in job:
        kind, until = state(job, at)
        transition(job, at, kind, until)
        # Editing metadata after completion must not increase the elapsed time.
        job["measuredAt"] = job["timeline"][-1]["at"] if kind in STOPPED else at
    elif job["status"] not in STOPPED or job.get("measurementStatus") != job["status"]:
        # Phase 1 has totals only. Preserve its original end on later edits.
        job["measuredAt"] = at
        job["measurementStatus"] = job["status"]


def end_time(job, current):
    if job["status"] not in STOPPED:
        return current
    return job.get("measuredAt", job["updated"])


def breakdown(job, end):
    totals = Counter()
    timeline = job["timeline"]
    for index, entry in enumerate(timeline):
        start = entry["at"]
        stop = timeline[index+1]["at"] if index+1 < len(timeline) else end
        stop = max(start, stop)
        # Backoff expires even if all workers stay busy and nothing is saved.
        until = max(start, min(entry.get("until", stop), stop))
        totals[entry["kind"]] += until-start
        if until < stop:
            totals["queue"] += stop-until
    kind, until = state(job, end)
    return dict(executionSeconds=round(sum(totals[k] for k in WORK), 3),
                waitingSeconds=round(sum(totals[k] for k in WAIT), 3),
                unknownSeconds=round(totals["unknown"], 3),
                secondsByState={k:round(v, 3) for k,v in totals.items() if v or k == kind},
                currentState=kind, retryAt=until, sampledAt=end)


def project_activity(jobs, current):
    """Measure wall time shared by distinct submission projects in visible primary jobs."""
    events = []
    projects, active = set(), set()
    partial = False
    for job in jobs:
        if not job.get("flow", {}).get("primary"):
            continue
        context = job.get("projectContext") or {}
        project = context.get("id") or job.get("organizationProject")
        if not project:
            partial |= bool(context)
            continue
        timeline = job.get("timeline")
        if not timeline:
            partial = True
            continue
        projects.add(project)
        end = end_time(job, current)
        for i, entry in enumerate(timeline):
            if entry["kind"] == "unknown":
                partial = True
            if entry["kind"] not in WORK:
                continue
            start = entry["at"]
            stop = min(end, timeline[i+1]["at"]) if i+1 < len(timeline) else end
            if stop > start:
                events.extend(((start, 1, project), (stop, -1, project)))
        if job["status"] not in STOPPED and timeline[-1]["kind"] in WORK:
            active.add(project)
    # Half-open intervals. Drop endings before adding starts at the same instant.
    counts = Counter()
    previous = overlap = 0
    peak = len(active)
    for at, change, project in sorted(events):
        if len(counts) > 1:
            overlap += at - previous
        counts[project] += change
        if not counts[project]:
            del counts[project]
        peak = max(peak, len(counts))
        previous = at
    return dict(projects=len(projects), active=len(active), peak=peak,
                overlapSeconds=round(overlap, 3), since=current if len(active) > 1 else None, partial=partial)


def stage_seconds(stage):
    if "runSeconds" in stage:
        return stage["runSeconds"]
    return sum(h.get("seconds", 0) for h in stage.get("history", ()))


def active_seconds(active, end=None):
    start = active["startedAt"]
    elapsed = max(0, (time.time() if end is None else end)-start)
    # An explicit end is a historical observation, possibly from another process.
    if end is None and "startedMonotonic" in active:
        running = max(0, time.monotonic()-active["startedMonotonic"])
        if elapsed-running > 5:
            return running
    return elapsed


def finish_interval(job, stage, end=None):
    active = stage.get("active") or {}
    if "workIntervals" in job and "startedAt" in active:
        start = active["startedAt"]
        seconds = active_seconds(active, end)
        if end is not None and job.get("timingInterrupted"):
            seconds = sum(b-a for a,b in observed_intervals(job, [(start,end)]))
        end = max(start, time.time() if end is None else end)
        stage["runSeconds"] = stage_seconds(stage) + seconds
        job["workIntervals"].append([start, end])


def interrupt(job):
    """Only the time through the last durable observation is known after a crash."""
    at = time.time()
    observed = min(at, job.get("measuredAt", job["updated"]))
    from . import support, independent_review
    independent_review.interrupt(job,observed)
    for task in job.get("supportTasks", []):
        support.finish(job, task, "interrupted", "마지막 저장 시점까지만 확인했습니다.", observed)
    if "timeline" in job:
        transition(job, observed, "unknown")
        transition(job, at, "paused")
        job["timingInterrupted"] = True
    for stage in job["stages"]:
        if stage["state"] == "running":
            finish_interval(job, stage, observed)
            stage.update(state="waiting", active=None)
            job["timingInterrupted"] = True
    job.pop("toolApprovalPending", None)
    job.update(status="paused", updated=int(at))
    if job.get("flow", {}).get("primary"):
        job["measuredAt"] = at


def saved_changes(job):
    return sum(len(s.get("pendingEdits", (s.get("draft") or {}).get("files", [])))
               for s in job["stages"] if s["state"] != "done")


def record_checks(job, checks):
    if "timeline" in job and checks:
        counts = dict(Counter(c["status"] for c in checks))
        job.setdefault("firstChecks", counts)
        job["checkRuns"] = job.get("checkRuns", 0) + 1
