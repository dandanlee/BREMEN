"""Credential-free service inventory for a Bremen conversation."""
import re

SERVICES = {
    "tableau":"Tableau Cloud", "aws":"AWS Athena", "snowflake":"Snowflake",
    "databricks":"Databricks SQL", "oracle":"Oracle", "postgresql":"PostgreSQL",
    "onedrive":"OneDrive", "gdrive":"Google Drive",
}
ACCOUNTS = {"ready":"연결 확인됨", "signed-out":"로그인 필요", "missing":"CLI 미설치",
            "unavailable":"확인 실패", "login-found":"로그인 파일 감지", "check-login":"로그인 확인 필요",
            "offline":"오프라인", "no-model":"모델 설치 필요"}


def requested(text, connections):
    """Only include internal inventory when the user asks about their connections."""
    if not re.search(r"연결|연동|로그인|계정|사용 중|활성|접속|connected|signed in|accounts?",text,re.I):
        return False
    return bool(re.search(r"브레멘|이 대화|이 세션|내 계정|연결된 서비스|연결 상태|bremen|my accounts?",text,re.I)
                or any(x.casefold() in text.casefold() for x in SERVICES.values())
                or any(r["name"].casefold() in text.casefold() for r in connections.values()))


def data_status(office, row):
    status = office.data_health.get(row["id"])
    if status:
        return status.copy()
    needs_secret = row["kind"] not in ("aws", "postgresql") and row["config"].get("mode") != "folder"
    label = "인증 재입력 필요" if needs_secret and not row.get("key") else "확인 대기"
    return {"status": label}


def inventory(office, thread):
    with office.lock:
        office.require_visible_thread(thread)
        data = [{"name":r["name"], "service":SERVICES.get(r["kind"], r["kind"]), **data_status(office, r)}
                for r in office.connections.values()]
        kinds = {r["kind"] for r in office.connections.values()}
        used = []
        models, servers = set(), set()
        if thread:
            for job in office.chat_turns(thread):
                for source in job.get("dataSources", []):
                    if source not in used:
                        used.append(source)
                for stage in job["stages"]:
                    for attempt in stage.get("history", []):
                        if attempt.get("profileId") in office.profiles:
                            models.add(office.profiles[attempt["profileId"]]["label"])
                servers.update(job.get("usedMcpServices", []))
        accounts = [{"name":p["label"], "status":ACCOUNTS.get(office.health.get(k, {}).get("state"), "확인 대기")}
                    for k,p in office.profiles.items() if office.available_account(k)]
        mcp = [{"name":r["name"], "status":"활성" if r["enabled"] else "꺼짐"} for r in office.mcp.public()]
        return {"data":data, "available":[v for k,v in SERVICES.items() if k not in kinds],
                "accounts":accounts, "mcp":mcp, "sessionData":used, "sessionAccounts":sorted(models),
                "sessionMcp":sorted(servers)}
