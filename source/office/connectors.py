"""Connections, browsing and explicitly selected data snapshots for chat."""
import csv
import hashlib
import io
import json
import os
import re
import site
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import quote as urlquote, urlencode

from . import connector_api as api
from . import documents, tableau_cloud, service_status
from .files import EXTENSIONS, MAX_FILE, check_tree, import_sources


DRIVES=("onedrive","gdrive")
FIELDS={"tableau":"host site tokenName","aws":"region profile catalog database workgroup output","snowflake":"host warehouse database schema role tokenType",
        "databricks":"host warehouse database schema","oracle":"host port database schema user",
        "postgresql":"host port database schema user ssl","onedrive":"mode root drive folder","gdrive":"mode root folder"}
DEFAULTS={"aws":{"region":"ap-northeast-2","catalog":"AwsDataCatalog","workgroup":"primary"},
          "snowflake":{"schema":"PUBLIC","tokenType":"PROGRAMMATIC_ACCESS_TOKEN"},
          "databricks":{"database":"main","schema":"default"},"oracle":{"port":"1521"},
          "postgresql":{"port":"5432","schema":"public","ssl":"require"}}
ALLOWED_FILES=EXTENSIONS | documents.FORMATS
PAGE=60
GOOGLE="https://www.googleapis.com"
GRAPH="https://graph.microsoft.com"
GOOGLE_TYPES={"application/vnd.google-apps.spreadsheet":("xlsx","application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
              "application/vnd.google-apps.document":("docx","application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
              "application/vnd.google-apps.presentation":("pptx","application/vnd.openxmlformats-officedocument.presentationml.presentation")}


def check_config(kind, fields):
    if kind not in FIELDS or not isinstance(fields,dict):
        raise ValueError("연결할 데이터 서비스를 선택해 주세요.")
    c={k:str(fields.get(k) or v).strip() for k,v in DEFAULTS.get(kind,{}).items()}
    c.update({k:str(fields[k]).strip() for k in FIELDS[kind].split() if fields.get(k)})
    if any(len(v)>2048 or any(ord(ch)<32 for ch in v) for v in c.values()):
        raise ValueError("연결 설정의 길이와 문자를 확인해 주세요.")
    if kind=="tableau":
        return tableau_cloud.configure(c)
    if kind in DRIVES:
        c.setdefault("mode","cloud")
        if c["mode"] not in ("cloud","folder"):raise ValueError("Drive 연결 방식을 확인해 주세요.")
        if c["mode"]=="folder" and (not c.get("root") or not Path(c["root"]).expanduser().is_dir()):
            raise ValueError("동기화한 폴더를 선택해 주세요.")
        return c
    required={"postgresql":("host","database","schema","user"),"oracle":("host","database","user"),
              "snowflake":("host","warehouse","database","schema"),"databricks":("host","warehouse","database","schema"),"aws":("region","database")}[kind]
    if any(not c.get(k) for k in required): raise ValueError("필수 연결 항목을 입력해 주세요.")
    if kind in ("oracle","postgresql"):
        if not c["port"].isdigit() or not 1<=int(c["port"])<=65535: raise ValueError("포트를 확인해 주세요.")
        if kind=="oracle": c.setdefault("schema",c["user"].upper())
        if kind=="postgresql" and c["ssl"] not in ("require","verify-full","prefer","disable"):raise ValueError("SSL 모드를 확인해 주세요.")
        if kind=="postgresql" and ("=" in c["database"] or "://" in c["database"]):
            raise ValueError("Database 항목에 데이터베이스 이름을 입력해 주세요.")
    if kind=="snowflake":
        api.api_host(c["host"],("snowflakecomputing.com","snowflakecomputing.cn"))
        if c["tokenType"] not in ("OAUTH","PROGRAMMATIC_ACCESS_TOKEN"):raise ValueError("토큰 종류를 확인해 주세요.")
    if kind=="databricks":
        api.api_host(c["host"],("cloud.databricks.com","azuredatabricks.net","gcp.databricks.com","databricks.us","databricks.azure.us"))
    if kind=="aws" and c.get("output") and not c["output"].startswith("s3://"):
        raise ValueError("Athena 결과 위치는 s3:// 경로로 입력해 주세요.")
    return c


def safe_name(name):
    name=re.sub(r'[/\\:\x00-\x1f]',"_",name).strip(". ")
    if not name:raise ValueError("파일 이름이 비어 있습니다.")
    if len(name.encode())>210:
        p=Path(name);name=p.stem.encode()[:160].decode("utf-8","ignore")+"-"+hashlib.sha256(name.encode()).hexdigest()[:10]+p.suffix[:10]
    return name


def keychain(action,key,value=""):
    proc=subprocess.run([str(documents.native_helper()),"--connection-key",action,key],input=value.encode(),
                        capture_output=True,timeout=25)
    if proc.returncode:raise ValueError("macOS 키체인에 접근할 수 없습니다. 세션 저장으로 연결하거나 키체인 접근을 허용해 주세요.")
    return proc.stdout.decode()


def bounded_sql(kind, sql, limit):
    return sql+(f" FETCH FIRST {limit} ROWS ONLY" if kind=="oracle" else f" LIMIT {limit}")


def sql_value(s):
    if "\\" in s or any(ord(c)<32 for c in s):raise ValueError("메타데이터 검색에는 줄바꿈과 역슬래시를 사용할 수 없습니다.")
    return api.literal(s)


def text_value(value):
    if value is None:return ""
    if isinstance(value,(dict,list)):return json.dumps(value,ensure_ascii=False,default=str)
    return str(value)


class DataConnections:
    def __init__(self,office):
        self.office=office
        self.lock=threading.RLock()
        self.memory={};self.items={}
        self.driver_root=office.directory/"drivers"/f"python-{sys.version_info.major}.{sys.version_info.minor}"
        self.driver_site=self.driver_root/"lib"/f"python{sys.version_info.major}.{sys.version_info.minor}"/"site-packages"
        if self.driver_site.is_dir():site.addsitedir(str(self.driver_site))

    def install_oracle(self):
        with self.lock:
            if not (self.driver_root/"bin/python").exists():
                subprocess.run([sys.executable,"-m","venv",str(self.driver_root)],capture_output=True,timeout=120,check=True)
            p=subprocess.run([str(self.driver_root/"bin/python"),"-m","pip","install","--disable-pip-version-check",
                              "--index-url","https://pypi.org/simple","oracledb"],capture_output=True,timeout=180)
            if p.returncode:raise ValueError("Oracle 드라이버를 설치하지 못했습니다. Python 버전과 PyPI 연결을 확인해 주세요.")
            site.addsitedir(str(self.driver_site))
        return True

    def list(self):
        with self.office.lock:
            return [{**{k:v for k,v in r.items() if k!="key"}, **service_status.data_status(self.office,r)} for r in self.office.connections.values()]

    def save(self,p):
        kind=p["kind"];c=check_config(kind,p.get("config",{}))
        name=str(p.get("name","")).strip()
        if not name or len(name)>80:raise ValueError("연결 이름은 1~80자로 입력해 주세요.")
        new_secret=p.get("secret","")
        if not isinstance(new_secret,str) or len(new_secret)>32000 or any(ord(ch)<32 for ch in new_secret):
            raise ValueError("비밀번호 또는 토큰을 확인해 주세요.")
        requires=kind not in ("aws","postgresql") and c.get("mode")!="folder"
        remember=bool(p.get("remember"))
        # Never reuse a credential for a different endpoint, account or connection kind.
        with self.lock:
            existing=self.office.connections.get(p.get("id"))
            if p.get("id") and not existing:raise ValueError("연결이 존재하지 않습니다.")
            ident=existing["id"] if existing else uuid.uuid4().hex
            same=bool(existing and kind==existing["kind"] and all(c.get(k)==existing["config"].get(k) for k in ("host","port","user","mode","drive","site","tokenName")))
            value=new_secret or (self.secret(existing) if same else "")
            if requires and not value:raise ValueError("비밀번호 또는 읽기 권한이 있는 액세스 토큰을 입력해 주세요.")
            stored_key=uuid.uuid4().hex if remember and value else ""
            if stored_key:keychain("set",stored_key,value)
            rec=dict(id=ident,kind=kind,name=name,config=c,remember=bool(stored_key),key=stored_key)
            try:
                with self.office.lock:
                    self.office.connections[ident]=rec
                    self.office.save(meta="connections")
            except Exception:
                if existing:self.office.connections[ident]=existing
                else:self.office.connections.pop(ident,None)
                if stored_key:keychain("delete",stored_key)
                raise
            with self.office.lock:
                self.office.data_health[ident]={"status":"확인 대기"}
            self.memory[ident]="" if stored_key else value
            self.items={k:v for k,v in self.items.items() if v[0]!=ident}
            if existing and existing.get("key"):keychain("delete",existing["key"])
        return ident

    def remove(self,ident):
        with self.lock,self.office.lock:
            row=self.office.connections[ident]
            if row.get("key"):keychain("delete",row["key"])
            self.office.data_health.pop(ident,None)
            self.office.connections.pop(ident);self.memory.pop(ident,None)
            self.items={k:v for k,v in self.items.items() if v[0]!=ident}
            self.office.save(meta="connections")
        return True

    def secret(self,row):
        if row.get("key"):return keychain("get",row["key"])
        return self.memory.get(row["id"],"")

    def open(self,ident):
        with self.lock:
            row=self.office.connections.get(ident)
            if not row:raise ValueError("연결을 다시 선택해 주세요.")
            secret=self.secret(row)
            if not secret and row["kind"] not in ("aws","postgresql") and row["config"].get("mode")!="folder":
                raise ValueError("연결 편집에서 이 세션의 비밀번호 또는 토큰을 입력해 주세요.")
            return row,secret

    def handle(self,row,item):
        with self.lock:
            ident=row["id"]
            if self.office.connections.get(ident) is not row:
                raise ValueError("연결 설정이 바뀌었습니다. 목록을 다시 열어 주세요.")
            if len(self.items)>=5000:self.items.pop(next(iter(self.items)))
            token=uuid.uuid4().hex;self.items[token]=(ident,item)
        return {"key":token,"name":item["name"],"type":item["type"]}

    def resolve(self,ident,key,folder=False):
        with self.lock:
            owner,item=self.items.get(key,(None,None))
            if owner!=ident or (item["type"]=="folder")!=folder:
                raise ValueError("데이터 목록을 다시 열고 항목을 선택해 주세요.")
            return item

    def browse(self,ident,folder=None,search="",after=""):
        if folder or search or after:
            return self._browse(ident,folder,search,after)
        with self.office.lock:
            row=self.office.connections.get(ident)
            if row is None:raise ValueError("연결을 다시 선택해 주세요.")
            checking={"status":"확인 중"}
            self.office.data_health[ident]=checking
        label="확인 실패"
        try:
            result=self._browse(ident)
            label="연결 확인됨"
            return result
        finally:
            with self.office.lock:
                if self.office.connections.get(ident) is row and self.office.data_health.get(ident) is checking:
                    self.office.data_health[ident]={"status":label,"checkedAt":int(time.time())}

    def _browse(self,ident,folder=None,search="",after=""):
        row,secret=self.open(ident);kind=row["kind"];c=row["config"]
        search=str(search).strip()[:100]
        parent=self.resolve(ident,folder,True) if folder else None
        if kind in DRIVES:
            items,nxt=self.drive_list(kind,c,secret,parent,search,after)
        elif kind=="tableau":
            items,nxt=tableau_cloud.browse(c,secret,parent,search,after)
        elif kind=="aws":
            args=["list-table-metadata","--catalog-name",c["catalog"],"--database-name",c["database"],"--max-items",str(PAGE)]
            if search:args+=["--expression",".*"+re.escape(search)+".*"]
            if after:args+=["--starting-token",after]
            data=api.aws(c,*args)
            items=[dict(type="table",name=t["Name"],columns=[v["Name"] for v in t.get("Columns",[])+t.get("PartitionKeys",[])]) for t in data["TableMetadataList"]]
            nxt=data.get("NextToken","")
        else:
            if kind=="oracle":
                col="object_name";sql="SELECT DISTINCT object_name FROM all_objects WHERE object_type IN ('TABLE','VIEW','MATERIALIZED VIEW') AND owner="+sql_value(c["schema"])
            else:
                col="table_name";sql="SELECT table_name FROM information_schema.tables WHERE table_schema="+sql_value(c["schema"])
            if search:sql+=" AND LOWER("+col+") LIKE "+sql_value("%"+search.lower()+"%")
            if after:sql+=" AND "+col+" > "+sql_value(after)
            _,rows=api.SQL[kind](c,secret,bounded_sql(kind,sql+" ORDER BY "+col,PAGE+1))
            items=[dict(type="table",name=str(r[0])) for r in rows[:PAGE]]
            nxt=items[-1]["name"] if len(rows)>PAGE else ""
        return dict(items=[self.handle(row,i) for i in items],next=nxt)

    def columns(self,ident,key):
        row,secret=self.open(ident);item=self.resolve(ident,key)
        if item["type"]=="datasource":
            if "columns" not in item:item["columns"]=tableau_cloud.columns(row["config"],secret,item)
            return item["columns"]
        if item["type"]!="table":return []
        if "columns" in item:return item["columns"]
        c=row["config"];kind=row["kind"]
        if kind=="oracle":
            sql="SELECT column_name FROM all_tab_columns WHERE owner="+sql_value(c["schema"])+" AND table_name="+sql_value(item["name"])+" ORDER BY column_id"
        else:
            sql="SELECT column_name FROM information_schema.columns WHERE table_schema="+sql_value(c["schema"])+" AND table_name="+sql_value(item["name"])+" ORDER BY ordinal_position"
        _,rows=api.SQL[kind](c,secret,sql)
        item["columns"]=[str(r[0]) for r in rows]
        return item["columns"]

    def drive_list(self,kind,c,secret,parent,search,after):
        if c["mode"]=="folder":
            root=Path(c["root"]).expanduser().resolve(strict=True)
            loc=(root/(parent["path"] if parent else "")).resolve(strict=True);loc.relative_to(root)
            entries=sorted((p for p in loc.iterdir() if not p.name.startswith(".") and not p.is_symlink() and search.casefold() in p.name.casefold()
                            and (p.is_dir() or p.suffix.lower() in ALLOWED_FILES)),key=lambda p:(not p.is_dir(),p.name.casefold(),p.name))
            start=int(after or 0)
            return [dict(name=p.name,path=str(p.relative_to(root)),type="folder" if p.is_dir() else "file") for p in entries[start:start+PAGE]],str(start+PAGE) if start+PAGE<len(entries) else ""
        parent_id=parent["id"] if parent else c.get("folder") or "root"
        if kind=="gdrive":
            expr=lambda s:s.replace("\\","\\\\").replace("'","\\'")
            q=f"'{expr(parent_id)}' in parents and trashed = false"
            if search:q+=" and name contains '"+expr(search)+"'"
            args={"q":q,"pageSize":PAGE,"fields":"nextPageToken,files(id,name,mimeType,size)","supportsAllDrives":"true","includeItemsFromAllDrives":"true"}
            if after:args["pageToken"]=after
            data=api.http(GOOGLE+"/drive/v3/files?"+urlencode(args),secret)
            items=[]
            for f in data.get("files",[]):
                mime=f.get("mimeType","");folder=mime=="application/vnd.google-apps.folder"
                if folder or mime in GOOGLE_TYPES or Path(f["name"]).suffix.lower() in ALLOWED_FILES:
                    items.append(dict(name=f["name"],id=f["id"],mime=mime,type="folder" if folder else "file"))
            return items,data.get("nextPageToken","")
        drive="/drives/"+urlquote(c["drive"],safe="") if c.get("drive") else "/me/drive"
        path="/root" if parent_id=="root" else "/items/"+urlquote(parent_id,safe="")
        url=GRAPH+"/v1.0"+drive+path+"/children?"+urlencode({"$select":"id,name,folder,file,size","$top":PAGE})
        if after:url=api.safe_api_path(GRAPH,after,"/v1.0/")
        data=api.http(url,secret)
        items=[dict(name=f["name"],id=f["id"],type="folder" if "folder" in f else "file") for f in data.get("value",[])
               if search.casefold() in f["name"].casefold() and ("folder" in f or Path(f["name"]).suffix.lower() in ALLOWED_FILES)]
        return items,data.get("@odata.nextLink","")

    def drive_file(self,kind,c,secret,item):
        name=safe_name(item["name"])
        if c["mode"]=="folder":
            root=Path(c["root"]).expanduser().resolve(strict=True)
            path=(root/item["path"]).resolve(strict=True);path.relative_to(root)
            if not path.is_file():raise ValueError("이 파일이 이동되었습니다. 목록을 다시 열어 주세요.")
            files,_=import_sources([path]);return files
        ident=urlquote(item["id"],safe="")
        if kind=="gdrive":
            url=GOOGLE+"/drive/v3/files/"+ident
            export=GOOGLE_TYPES.get(item.get("mime"))
            if export:
                ext,mime=export
                if not name.lower().endswith("."+ext):name=safe_name(name+"."+ext)
                url+="/export?"+urlencode({"mimeType":mime})
            else:url+="?alt=media&supportsAllDrives=true"
            content=api.http(url,secret,raw=True)
        else:
            drive="/drives/"+urlquote(c["drive"],safe="") if c.get("drive") else "/me/drive"
            content=api.http(GRAPH+"/v1.0"+drive+"/items/"+ident+"/content",secret,raw=True,download_redirect=True)
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/name;path.write_bytes(content);files,_=import_sources([path])
        return files

    def preview(self,p):
        ident,key=p["id"],p["key"];row,secret=self.open(ident);item=self.resolve(ident,key)
        c=row["config"];kind=row["kind"]
        if kind in DRIVES:
            files=self.drive_file(kind,c,secret,item)
            if not files:raise ValueError("이 파일에서 지원하는 본문을 읽을 수 없습니다.")
            return files,dict(note=row["name"]+" · "+item["name"],text=next(iter(files.values()))[:2400])
        if kind=="tableau":
            limit=int(p.get("limit",100))
            if not 1<=limit<=1000:raise ValueError("조회 행 수는 1~1,000 사이로 입력해 주세요.")
            names,rows=tableau_cloud.query(c,secret,item,p.get("fields"),limit)
            if not names:raise ValueError("조회 결과에 열이 없습니다.")
            label="뷰 요약 데이터" if item["type"]=="view" else "게시된 원본 · 선택 필드"
            return self.snapshot(row,item,names,rows,limit,label,item["name"],"Tableau Cloud","조회")
        cols=self.columns(ident,key)
        if not cols:raise ValueError("이 테이블의 열을 읽을 수 없습니다.")
        limit=int(p.get("limit",100))
        if not 1<=limit<=1000:raise ValueError("조회 행 수는 1~1,000 사이로 입력해 주세요.")
        quote=lambda s:api.quote(s,"`" if kind=="databricks" else '"')
        parts=[c["schema"],item["name"]] if kind!="aws" else [c["database"],item["name"]]
        table=".".join(quote(v) for v in parts)
        op=p.get("operation","rows")
        if op=="rows":
            expr="*";suffix="";label=f"표본 최대 {limit}행"
        elif op in ("COUNT","SUM","AVG","MIN","MAX"):
            group=p.get("group","");metric=p.get("metric","")
            if (group and group not in cols) or (op!="COUNT" and metric not in cols):raise ValueError("목록에 있는 열을 선택해 주세요.")
            agg=op+"("+("*" if op=="COUNT" else quote(metric))+")"
            alias="집계값" if group!="집계값" else "결과값"
            expr=(quote(group)+", " if group else "")+agg+" AS "+quote(alias)
            suffix=" GROUP BY "+quote(group)+" ORDER BY "+agg+" DESC, "+quote(group) if group else ""
            label="전체 테이블 "+op+("("+metric+")" if op!="COUNT" else "(*)")+(" · 그룹 "+group if group else "")
        else:raise ValueError("지원하는 읽기 전용 조회를 선택해 주세요.")
        sql=bounded_sql(kind,"SELECT "+expr+" FROM "+table+suffix,limit+1)
        names,rows=api.SQL[kind](c,secret,sql)
        if not names:names=cols if op=="rows" else ([group] if group else [])+[alias]
        return self.snapshot(row,item,names,rows,limit,label,table,sql,"표본" if op=="rows" else op)

    def snapshot(self,row,item,names,rows,limit,label,table,query,tag):
        out=io.StringIO(newline="");writer=csv.writer(out);writer.writerow(names)
        size=len(out.getvalue().encode());shown=[]
        for r in rows[:limit]:
            line=io.StringIO(newline="");csv.writer(line).writerow([text_value(v) for v in r])
            fragment=line.getvalue();n=len(fragment.encode())
            if size+n>MAX_FILE:break
            out.write(fragment);size+=n;shown.append(r)
        if rows and not shown:raise ValueError("한 행이 첨부 가능 크기를 넘습니다. 집계로 조회해 주세요.")
        truncated=len(shown)<len(rows)
        note=f"{row['name']} · {table} · {label} · 반환 {len(shown)}행"+(" · 일부만 포함" if truncated else "")
        filename=safe_name(item["name"]+"_"+tag+".csv")
        files={filename:out.getvalue(),safe_name(Path(filename).stem+"_조회범위.txt"):note+"\n"+query}
        check_tree(files)
        return files,dict(note=note,columns=names[:24],rows=[[text_value(x)[:220] for x in r[:24]] for r in shown[:12]])
