"""Project material permissions, including provenance of derived work."""
from . import workflow
from .structure import member_room, structure_for, team_paths


def departments(office):
    members = office.org_state["members"]
    if members:
        return team_paths(structure_for(office.org_state))
    return {k:v[0] for k,v in workflow.DEPARTMENTS.items()}


def validate(office, files, previous, changes):
    rules = {k:list(v) for k,v in previous.items()}
    if changes is None:
        return rules
    if not isinstance(changes,dict) or any(k not in files for k in changes):
        raise ValueError("열람 범위를 바꿀 프로젝트 자료를 확인해 주세요.")
    known = set(departments(office))
    for name, teams in changes.items():
        if teams is None:
            rules.pop(name,None)
        elif isinstance(teams,list) and teams and all(isinstance(t,str) and t in known.union(previous.get(name,())) for t in teams):
            rules[name] = sorted(set(teams))
        else:
            raise ValueError("제한 자료를 읽을 그룹을 한 곳 이상 선택해 주세요.")
    return rules


def select_sources(project, command, requested, attachments):
    files, rules = project["files"], project.get("fileAccess",{})
    if not isinstance(requested,(list,tuple)) or any(k not in files for k in requested):
        raise ValueError("이 업무에서 사용할 프로젝트 자료를 다시 선택해 주세요.")
    explicit = set(requested) | set(attachments)
    return {k:v for k,v in files.items() if k not in rules or k in explicit or k.casefold() in command.casefold()}


def readers(office, job, memo=None, by_number=None):
    """None means shared. An empty intersection means no department can receive the result."""
    if not job:
        return None
    if memo is None:
        memo = {}
    stack = [(job,False)]
    pending = {}
    while stack:
        current, finish = stack.pop()
        key = current["id"]
        if finish:
            scopes, parents = pending.pop(key)
            scopes.extend(memo[k] for k in parents if memo.get(k) is not None)
            memo[key] = set.intersection(*scopes) if scopes else None
        elif key not in memo:
            memo[key] = set()  # Cyclic imported provenance fails closed.
            context = current.get("projectContext") or {}
            project_id = context.get("id") or current.get("organizationProject") or office.thread_projects.get(current["thread"])
            rules = office.project_file_access(project_id)
            names = set(context.get("sources",{})) | set(current.get("initial",()))
            scopes = [set(v) for v in context.get("grants",{}).values()]
            scopes.extend(set(rules[n]) for n in names if n in rules)
            parents = [current.get("parent"), *current.get("memoryParents",())]
            flow = current.get("flow") or {}
            parents.extend(flow.get("history", ()))
            parents.extend(flow.get("inputs", ()))
            parents.extend(row["job"] for row in flow.get("pending", ()))
            parents.append((flow.get("selection") or {}).get("job"))
            related = context.get("relatedConversations",[])
            if related:
                if by_number is None:
                    by_number = {j["number"]:j["id"] for j in office.jobs.values()}
                parents.extend(by_number.get(r["task"]) for r in related)
            pending[key] = (scopes,parents)
            stack.append((current,True))
            stack.extend((office.jobs[k],False) for k in parents if k in office.jobs and k not in memo)
    return memo[job["id"]]


def can_inherit(new, prior):
    return prior is None or new is not None and new.issubset(prior)


def eligible_members(office, job, allowed):
    roster = (job.get("organization") or {}).get("members",[])
    if allowed is None:
        return roster
    current = {m["id"]:member_room(m) for m in office.org_state["members"]}
    return [m for m in roster if member_room(m) in allowed and current.get(m["id"]) == member_room(m)]
