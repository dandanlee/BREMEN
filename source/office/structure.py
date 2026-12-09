"""Team identity is independent of its display name and parent division."""
import copy
import hashlib
import re


def room_key(team):
    return "room-" + hashlib.sha256(team.encode()).hexdigest()[:12]


def member_room(member):
    return member.get("teamId") or room_key(member["team"])


def structure_for(state, members=None):
    chart = copy.deepcopy(state.get("structure", {"divisions": [], "teams": []}))
    known = {team["id"] for team in chart["teams"]}
    for member in state["members"] if members is None else members:
        key = member_room(member)
        if key not in known:
            chart["teams"].append(dict(id=key, name=member["team"], division=""))
            known.add(key)
    return chart


def team_paths(chart):
    parents = {d["id"]: d["name"] for d in chart["divisions"]}
    return {t["id"]: (parents[t["division"]] + " / " if t["division"] else "") + t["name"]
            for t in chart["teams"]}


def growth_teams(selected, members):
    # Old policies stored flat team names. Only their original identity inherits consent.
    return {member_room(m) for m in members if member_room(m) in selected
            or (m["team"] in selected and member_room(m) == room_key(m["team"]))}


def validate_chart(raw):
    if not isinstance(raw, dict):
        raise ValueError("본부와 팀 구성을 확인해 주세요.")
    result = {}
    for kind in ("divisions", "teams"):
        entries = raw.get(kind)
        if not isinstance(entries, list):
            raise ValueError("본부와 팀 목록을 확인해 주세요.")
        ids, names, rows = set(), set(), []
        parents = {d["id"] for d in result.get("divisions", [])}
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("본부와 팀 정보를 확인해 주세요.")
            key, name = entry.get("id"), entry.get("name")
            pattern = r"div-[a-f0-9]{16}" if kind == "divisions" else r"room-(?:[a-f0-9]{12}|[a-f0-9]{16})"
            if not isinstance(key, str) or not re.fullmatch(pattern, key) or key in ids:
                raise ValueError("저장된 접근 그룹이 변경되었습니다. 권한을 확인해 주세요.")
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
                raise ValueError("본부와 팀 이름은 1~60자로 입력해 주세요.")
            name = name.strip()
            parent = entry.get("division", "") if kind == "teams" else ""
            if not isinstance(parent, str) or parent and parent not in parents:
                raise ValueError("팀이 소속될 본부를 확인해 주세요.")
            if (parent, name.casefold()) in names:
                raise ValueError("같은 소속에 동일한 이름이 있습니다.")
            ids.add(key)
            names.add((parent, name.casefold()))
            rows.append(dict(id=key, name=name, **({"division": parent} if kind == "teams" else {})))
        result[kind] = rows
    return result
