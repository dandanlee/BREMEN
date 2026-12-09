"""Read-only query transports. Credentials never enter model input or saved query results."""
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

from .brand import USER_AGENT

def quote(value, marker='"'):
    if not isinstance(value,str) or not value or len(value)>512 or any(ord(c)<32 for c in value):
        raise ValueError("데이터 식별자를 확인해 주세요.")
    return marker + value.replace(marker,marker*2) + marker


def literal(value):
    return "'" + value.replace("'","''") + "'"


def api_host(host, suffixes):
    host=host.strip().removeprefix("https://").rstrip("/").lower()
    if not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+",host) or not any(host.endswith("."+s) for s in suffixes):
        raise ValueError("공급자의 HTTPS 호스트 이름을 입력해 주세요.")
    return "https://"+host


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def http(url, token="", method="GET", payload=None, headers=None, raw=False, download_redirect=False):
    # Graph download redirects are pre-authorized. The bearer stays at Graph.
    h={"Accept":"application/json","User-Agent":USER_AGENT,**(headers or {})}
    if token:
        h["Authorization"]="Bearer "+token
    if payload is not None:
        h["Content-Type"]="application/json"
    body=json.dumps(payload).encode() if payload is not None else None
    opener=urllib.request.build_opener(NoRedirect)
    for attempt in range(4):
        req=urllib.request.Request(url,body,headers=h,method=method)
        try:
            with opener.open(req,timeout=22) as res:
                data=res.read(25_000_001 if raw else 8_000_001)
                if len(data)>(25_000_000 if raw else 8_000_000):
                    raise ValueError("응답이 너무 큽니다. 범위를 줄여 주세요.")
                return data if raw else json.loads(data or b"{}")
        except urllib.error.HTTPError as exc:
            if download_redirect and exc.code in (301,302,303,307,308) and attempt<3:
                nxt=urllib.parse.urlsplit(urllib.parse.urljoin(url,exc.headers.get("Location","")))
                if nxt.scheme!="https" or not nxt.hostname or nxt.username or nxt.password:
                    raise ValueError("파일 다운로드 주소를 확인할 수 없습니다.") from None
                url=nxt.geturl();h={};body=None;method="GET"
                exc.close()
                continue
            detail={401:"토큰을 갱신해 주세요.",403:"계정의 읽기 권한을 확인해 주세요.",404:"대상 주소와 접근 권한을 확인해 주세요.",
                    429:"잠시 후 다시 시도해 주세요."}.get(exc.code,"주소, 권한 및 요청 조건을 확인해 주세요.")
            raise ValueError(f"서비스 응답 {exc.code}. {detail}") from None
        except (OSError,TimeoutError,urllib.error.URLError):
            raise ValueError("서비스에 연결할 수 없습니다. 네트워크와 서버 주소를 확인해 주세요.") from None


def safe_api_path(base, path, prefix):
    candidate=urllib.parse.urlsplit(urllib.parse.urljoin(base+"/",path))
    host=urllib.parse.urlsplit(base)
    if (candidate.scheme,candidate.netloc)!=(host.scheme,host.netloc) or not candidate.path.startswith(prefix):
        raise ValueError("서비스 응답의 다음 페이지 주소를 확인할 수 없습니다.")
    return candidate.geturl()


def run_tool(cmd, env, timeout=35):
    exe=shutil.which(cmd[0])
    if not exe:
        raise ValueError(cmd[0]+" 실행 파일을 찾을 수 없습니다. 연결 설정의 설치 안내를 확인해 주세요.")
    try:
        p=subprocess.run([exe,*cmd[1:]],stdin=subprocess.DEVNULL,capture_output=True,env=env,timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ValueError("데이터 서비스 응답 시간이 초과되었습니다.") from None
    if p.returncode:
        # Do not echo connection strings, presigned URLs or provider credentials.
        msg=p.stderr.decode("utf-8","replace")
        if re.search("password|authentication|credential|SSO|ExpiredToken|login",msg,re.I):
            raise ValueError(cmd[0]+" 인증에 실패했습니다. 계정 로그인 또는 자격 증명을 확인해 주세요.")
        if re.search("permission denied|not authorized|AccessDenied",msg,re.I):
            raise ValueError("이 데이터에 대한 읽기 권한이 없습니다.")
        raise ValueError(cmd[0]+" 조회에 실패했습니다. 서버·데이터베이스 이름과 접근 권한을 확인해 주세요.")
    return p.stdout.decode("utf-8")


def postgres(c, secret, sql):
    env={**os.environ,"PGHOST":c["host"],"PGPORT":c.get("port") or "5432","PGDATABASE":c["database"],
         "PGUSER":c["user"],"PGSSLMODE":c.get("ssl") or "require","PGCONNECT_TIMEOUT":"8","PGCLIENTENCODING":"UTF8",
         "PGOPTIONS":"-c default_transaction_read_only=on -c statement_timeout=30000 -c standard_conforming_strings=on"}
    env.pop("PGPASSWORD",None)
    if secret: env["PGPASSWORD"]=secret
    # row_to_json emits one complete escaped JSON object per physical output line.
    text=run_tool(["psql","--no-psqlrc","--no-password","--quiet","--tuples-only","--no-align","--set=ON_ERROR_STOP=1",
                   "--command","SELECT row_to_json(q) FROM ("+sql+") q"],env)
    rows=[json.loads(line) for line in text.splitlines() if line.strip()]
    cols=list(rows[0]) if rows else []
    return cols,[[r[k] for k in cols] for r in rows]


def oracle(c, secret, sql):
    try:
        import oracledb
    except ImportError:
        raise ValueError("연결 편집에서 Oracle 드라이버를 먼저 설치해 주세요.") from None
    try:
        with oracledb.connect(user=c["user"],password=secret,host=c["host"],port=int(c.get("port") or 1521),
                              service_name=c["database"],tcp_connect_timeout=8) as conn:
            conn.call_timeout=30000
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute(sql)
                return [d[0] for d in cur.description],[[oracle_value(x) for x in row] for row in cur]
    except oracledb.Error as exc:
        code=getattr(exc.args[0],"full_code","Oracle")
        raise ValueError(str(code)+" 조회에 실패했습니다. 서비스명·사용자·권한을 확인해 주세요.") from None


def oracle_value(value):
    if hasattr(value,"read"):
        value=value.read(1,8192)
    if isinstance(value,bytes):
        return "[바이너리 "+str(len(value))+"바이트]"
    return value


def snowflake(c, secret, sql):
    base=api_host(c["host"],("snowflakecomputing.com","snowflakecomputing.cn"))
    url=base+"/api/v2/statements"
    headers={"X-Snowflake-Authorization-Token-Type":c.get("tokenType") or "PROGRAMMATIC_ACCESS_TOKEN"}
    args={"statement":sql,"timeout":45,"warehouse":c["warehouse"],"database":c["database"],"schema":c["schema"]}
    if c.get("role"): args["role"]=c["role"]
    data=http(url,secret,"POST",args,headers)
    end=time.monotonic()+55
    while "resultSetMetaData" not in data:
        status=data.get("statementStatusUrl")
        if not status or data.get("code") not in ("333334",333334):
            raise ValueError("Snowflake SQL 실행에 실패했습니다. 웨어하우스와 역할 권한을 확인해 주세요.")
        link=safe_api_path(base,status,"/api/v2/statements/")
        if time.monotonic()>end:
            raise ValueError("Snowflake 쿼리 시간이 초과되었습니다.")
        time.sleep(.4)
        data=http(link,secret,headers=headers)
    meta=data["resultSetMetaData"]
    rows=list(data.get("data",[]))
    for i in range(1,len(meta.get("partitionInfo",[]))):
        handle=urllib.parse.quote(data["statementHandle"],safe="")
        rows.extend(http(url+"/"+handle+"?partition="+str(i),secret,headers=headers)["data"])
    return [col["name"] for col in meta["rowType"]],rows


def databricks(c, secret, sql):
    base=api_host(c["host"],("cloud.databricks.com","azuredatabricks.net","gcp.databricks.com","databricks.us","databricks.azure.us"))
    url=base+"/api/2.0/sql/statements"
    data=http(url,secret,"POST",{"statement":sql,"warehouse_id":c["warehouse"],"catalog":c["database"],
                                 "schema":c["schema"],"wait_timeout":"10s","on_wait_timeout":"CONTINUE","disposition":"INLINE","format":"JSON_ARRAY"})
    ident=urllib.parse.quote(data["statement_id"],safe="")
    end=time.monotonic()+45
    while data["status"]["state"] in ("PENDING","RUNNING"):
        if time.monotonic()>end:
            http(url+"/"+ident+"/cancel",secret,"POST",{})
            raise ValueError("Databricks 시간이 초과되어 이번 쿼리를 취소했습니다.")
        time.sleep(.4)
        data=http(url+"/"+ident,secret)
    if data["status"]["state"]!="SUCCEEDED":
        raise ValueError("Databricks SQL 실행에 실패했습니다. 웨어하우스와 테이블 접근 권한을 확인해 주세요.")
    result=data.get("result") or {}
    rows=list(result.get("data_array") or [])
    while result.get("next_chunk_internal_link"):
        result=http(safe_api_path(base,result["next_chunk_internal_link"],"/api/2.0/sql/statements/"),secret)
        rows.extend(result.get("data_array") or [])
    return [a["name"] for a in data["manifest"]["schema"]["columns"]],rows


def aws(c,*args):
    cmd=["aws","athena",*args,"--region",c["region"],"--output","json","--no-cli-pager"]
    if c.get("profile"): cmd.extend(["--profile",c["profile"]])
    return json.loads(run_tool(cmd,{**os.environ,"AWS_PAGER":"","AWS_CLI_AUTO_PROMPT":"off"}) or "{}")


def athena(c, _secret, sql):
    args=["start-query-execution","--query-string",sql,"--query-execution-context",
          json.dumps({"Catalog":c.get("catalog") or "AwsDataCatalog","Database":c["database"]}),
          "--work-group",c.get("workgroup") or "primary"]
    if c.get("output"):
        args.extend(["--result-configuration",json.dumps({"OutputLocation":c["output"]})])
    ident=aws(c,*args)["QueryExecutionId"]
    end=time.monotonic()+55
    while True:
        state=aws(c,"get-query-execution","--query-execution-id",ident)["QueryExecution"]["Status"]["State"]
        if state=="SUCCEEDED":break
        if state in ("CANCELLED","FAILED"):raise ValueError("Athena 조회가 완료되지 않았습니다. 워크그룹, S3 결과 경로와 데이터 권한을 확인해 주세요.")
        if time.monotonic()>end:
            aws(c,"stop-query-execution","--query-execution-id",ident)
            raise ValueError("시간이 초과되어 이번 Athena 쿼리를 취소했습니다.")
        time.sleep(.5)
    token=None;rows=[];cols=[]
    while True:
        args=["get-query-results","--query-execution-id",ident,"--no-paginate"]
        if token:args.extend(["--next-token",token])
        resp=aws(c,*args);result=resp["ResultSet"]
        cols=[x["Name"] for x in result["ResultSetMetadata"]["ColumnInfo"]]
        for row in (result["Rows"] if token else result["Rows"][1:]):
            rows.append([v.get("VarCharValue") for v in row["Data"]])
        token=resp.get("NextToken")
        if not token: return cols,rows


SQL={"postgresql":postgres,"oracle":oracle,"snowflake":snowflake,"databricks":databricks,"aws":athena}
