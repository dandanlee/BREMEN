import io
import json
import sqlite3
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

from office import connector_api as api
from office.connectors import DataConnections, check_config
from office.desktop import Bridge
from office.engine import Office
from office import accounts
import time


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.office=Office(Path(self.temp.name)/"office",start=False);self.addCleanup(self.office.close)
        self.bridge=Bridge(self.office)

    def test_drive_folder_to_chat_attachment_and_saved_connection(self):
        root=Path(self.temp.name)/"Drive";sub=root/"매출";sub.mkdir(parents=True)
        (sub/"실적.csv").write_text("월,매출\n1,120\n2,180")
        (sub/"outside").symlink_to(Path(self.temp.name))
        for kind in ("onedrive","gdrive"):
            ident=self.bridge.request("dataSave",dict(name=kind,kind=kind,config=dict(mode="folder",root=str(root))))
            directory=self.bridge.request("dataBrowse",{"id":ident})["items"][0]
            listing=self.bridge.request("dataBrowse",{"id":ident,"folder":directory["key"],"search":"실적"})
            p=self.bridge.request("dataPreview",{"id":ident,"key":listing["items"][0]["key"]})
            self.assertIn("120",p["text"])
            attached=self.bridge.request("dataAttach",{"token":p["token"]})
            turn=self.bridge.request("primarySend",{"command":"월별 매출을 정리해 주세요","attachment":attached["key"],"searchMode":"off","messageId":"test-drive-"+kind})
            self.assertEqual(self.office.jobs[turn["job"]]["files"]["실적.csv"],"월,매출\n1,120\n2,180")
            with patch.object(self.office.provider,"specialist",side_effect=accounts.SubscriptionError("fixture")) as sent:
                self.office.dispatch()
                end=time.monotonic()+5
                while self.office.live and time.monotonic()<end:time.sleep(.01)
                sent.assert_called_once()
                payload=json.dumps(sent.call_args.args[3:6],ensure_ascii=False)
                self.assertIn("실적.csv",payload)
                self.assertNotIn(str(root),payload)
        self.assertEqual(len(self.office.meta("connections",{})),2)

    def test_database_grouping_uses_full_table_and_samples_label_limits(self):
        ident=self.bridge.request("dataSave",dict(kind="postgresql",name="테스트",config=dict(host="localhost",user="reader",database="demo"),secret="fixture-only"))
        db=sqlite3.connect(":memory:");self.addCleanup(db.close)
        db.execute("attach ':memory:' as public");db.execute('create table public."매출" ("지역" text, "수량" int)')
        db.executemany("insert into public.매출 values(?,?)",[("서울",10),("서울",20),("부산",15)])
        queried=[]
        def query(c,secret,sql):
            self.assertEqual(secret,"fixture-only");queried.append(sql)
            if "information_schema.tables" in sql: return ["table_name"],[["매출"]]
            if "information_schema.columns" in sql: return ["column_name"],[["지역"],["수량"]]
            cur=db.execute(sql);return [v[0] for v in cur.description],cur.fetchall()
        with patch.dict(api.SQL,postgresql=query):
            row=self.bridge.request("dataBrowse",{"id":ident})["items"][0];p={"id":ident,"key":row["key"]}
            snap=self.bridge.request("dataPreview",{**p,"operation":"SUM","group":"지역","metric":"수량","limit":1})
            self.assertEqual(snap["rows"],[["서울","30"]]);self.assertIn("전체 테이블",snap["note"]);self.assertIn("일부만",snap["note"])
            sample=self.bridge.request("dataPreview",{**p,"limit":2})
            self.assertEqual(len(sample["rows"]),2);self.assertIn("표본",sample["note"])
            with self.assertRaises(ValueError):self.bridge.request("dataPreview",{**p,"operation":"DELETE"})
            with self.assertRaises(ValueError):self.bridge.request("dataPreview",{**p,"operation":"SUM","metric":"다른 열"})
            self.assertTrue(all(x.startswith("SELECT ") for x in queried))
        self.assertNotIn("fixture-only",json.dumps(self.office.meta("connections",{})))
        self.assertNotIn("fixture-only",json.dumps(self.bridge.request("dataList",{})))
        self.bridge.request("dataRemove",{"id":ident})
        with self.assertRaises(ValueError):self.bridge.request("dataPreview",p)

    def test_cloud_drive_listing_pagination_and_google_native_export(self):
        for kind in ("onedrive","gdrive"):
            row=self.bridge.request("dataSave",dict(name=kind,kind=kind,config={"mode":"cloud"},secret="temporary-token"))
            with patch.object(api,"http") as req:
                req.return_value=({"files":[{"id":"123","name":"표","mimeType":"application/vnd.google-apps.spreadsheet"}],"nextPageToken":"page2"} if kind=="gdrive"
                                  else {"value":[{"name":"표.csv","id":"123","file":{}}],"@odata.nextLink":"https://graph.microsoft.com/v1.0/me/drive/root/children?page=2"})
                listed=self.bridge.request("dataBrowse",{"id":row});self.assertTrue(listed["next"])
                if kind=="gdrive":
                    from office.artifacts import spreadsheet
                    req.return_value=spreadsheet('{"sheets":[{"name":"자료","rows":[["월","합계"],[1,120]]}]}')
                else:req.return_value=b"month,total\n1,120\n"
                result=self.bridge.request("dataPreview",{"id":row,"key":listed["items"][0]["key"]})
                self.assertIn("120",result["text"])
                self.assertIn("/export?" if kind=="gdrive" else "/content",req.call_args.args[0])
                self.assertTrue(req.call_args.kwargs["raw"])
        with self.assertRaises(ValueError):api.safe_api_path("https://graph.microsoft.com","https://example.com/v1.0/path","/v1.0/")

    def test_snowflake_partitions_and_databricks_async_chunks(self):
        c=dict(host="a.snowflakecomputing.com",database="D",schema="S",warehouse="W")
        with patch.object(api,"http",side_effect=[{"code":"333334","statementStatusUrl":"/api/v2/statements/h"},
            {"resultSetMetaData":{"rowType":[{"name":"TOTAL"}],"partitionInfo":[{},{}]},"data":[["12"]],"statementHandle":"h"},{"data":[["17"]]}]), patch.object(api.time,"sleep"):
            self.assertEqual(api.snowflake(c,"token","SELECT 12"),(["TOTAL"],[["12"],["17"]]))
        c["host"]="org.cloud.databricks.com"
        with patch.object(api,"http",side_effect=[{"statement_id":"q","status":{"state":"PENDING"}},
            {"status":{"state":"SUCCEEDED"},"manifest":{"schema":{"columns":[{"name":"total"}]}},"result":{"data_array":[["12"]],"next_chunk_internal_link":"/api/2.0/sql/statements/q/result/chunks/1"}},
            {"data_array":[["17"]]}]),patch.object(api.time,"sleep"):
            self.assertEqual(api.databricks(c,"token","SELECT 12"),(["total"],[["12"],["17"]]))

    def test_athena_catalog_partition_columns_and_paginated_rows(self):
        ident=self.bridge.request("dataSave",dict(kind="aws",name="Athena",config={"database":"sales"}))
        with patch.object(api,"aws",side_effect=[{"TableMetadataList":[dict(Name="orders",Columns=[{"Name":"amount"}],PartitionKeys=[{"Name":"ym"}])]},
              {"QueryExecutionId":"q"},{"QueryExecution":{"Status":{"State":"SUCCEEDED"}}},
              {"ResultSet":{"ResultSetMetadata":{"ColumnInfo":[{"Name":"amount"}]},"Rows":[{"Data":[{"VarCharValue":"amount"}]},{"Data":[{"VarCharValue":"2"}]}]},"NextToken":"2"},
              {"ResultSet":{"ResultSetMetadata":{"ColumnInfo":[{"Name":"amount"}]},"Rows":[{"Data":[{"VarCharValue":"3"}]}]}}]):
            key=self.bridge.request("dataBrowse",{"id":ident})["items"][0]["key"]
            self.assertEqual(self.bridge.request("dataColumns",{"id":ident,"key":key}),["amount","ym"])
            self.assertEqual(api.athena({"database":"sales","catalog":"AwsDataCatalog"},"","SELECT amount"),(["amount"],[["2"],["3"]]))

    def test_oracle_readonly_transaction_and_connection_fields(self):
        ident=self.bridge.request("dataSave",dict(kind="oracle",name="분석",config={"host":"db","database":"ORCLPDB1","user":"analyst"},secret="fixture-only"))
        from unittest.mock import MagicMock
        cur=MagicMock();cur.description=[("OBJECT_NAME",)];cur.__iter__.return_value=iter([("TB_SALES",)])
        driver=MagicMock();conn=driver.connect.return_value.__enter__.return_value
        conn.cursor.return_value.__enter__.return_value=cur
        with patch.dict("sys.modules",oracledb=driver):
            items=self.bridge.request("dataBrowse",{"id":ident})["items"]
            self.assertEqual(items[0]["name"],"TB_SALES")
        self.assertEqual(cur.execute.call_args_list[0].args,("SET TRANSACTION READ ONLY",))
        self.assertIn("FETCH FIRST 61 ROWS ONLY",cur.execute.call_args.args[0])
        self.assertEqual(driver.connect.call_args.kwargs["service_name"],"ORCLPDB1")

    def test_keychain_reference_only_and_endpoint_change_requires_new_token(self):
        secrets={}
        def vault(op,key,value=""):
            if op=="set":secrets[key]=value
            if op=="delete":secrets.pop(key,None)
            return secrets.get(key,"")
        cfg=dict(kind="snowflake",name="test",config={"host":"acc.snowflakecomputing.com","database":"D","warehouse":"W"})
        with patch("office.connectors.keychain",side_effect=vault):
            ident=self.bridge.request("dataSave",{**cfg,"secret":"access-example","remember":True})
            self.assertNotIn("access-example",json.dumps(self.office.meta("connections",{})))
            self.assertEqual(DataConnections(self.office).open(ident)[1],"access-example")
            with self.assertRaises(ValueError):
                self.bridge.request("dataSave",{**cfg,"id":ident,"config":{**cfg["config"],"host":"other.snowflakecomputing.com"}})
            self.bridge.request("dataRemove",{"id":ident});self.assertFalse(secrets)
        with self.assertRaises(ValueError):check_config("snowflake",{**cfg["config"],"host":"unrelated.example"})

    def test_graph_redirect_has_no_bearer_at_download_host(self):
        import email.message
        hdr=email.message.Message();hdr["Location"]="https://store.example/content"
        opener=Mock();response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False);response.read.return_value=b"data"
        opener.open.side_effect=[urllib.error.HTTPError("https://graph.microsoft.com/file",302,"redirect",hdr,io.BytesIO()),response]
        with patch("office.connector_api.urllib.request.build_opener",return_value=opener):
            self.assertEqual(api.http("https://graph.microsoft.com/file","secret",raw=True,download_redirect=True),b"data")
        requests=[item.args[0] for item in opener.open.call_args_list]
        self.assertEqual(requests[0].get_header("Authorization"),"Bearer secret");self.assertIsNone(requests[1].get_header("Authorization"))
