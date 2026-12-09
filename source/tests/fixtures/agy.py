"""Offline agy stand-in. Run the actual status receiver, transport and Bremen tool loop."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time

root=Path(os.environ["BREMEN_FAKE_GOOGLE"])
assert not any(k.startswith(("AGY_","GOOGLE_","GEMINI_","CURSOR_","GROK_","CLOUDSDK_")) for k in os.environ)
args=sys.argv[1:]
config=json.loads((root/"config").read_text())
with (root/"checks").open("a") as f:print(args[0],file=f)
if args==["usage","--json"]:
    if config.get("logout"):sys.exit("Please sign in")
    print(json.dumps(dict(status="SUCCESS",command=dict(name="usage",data=dict(groups=[
        dict(name="Gemini Models",buckets=[dict(id="gemini-weekly",window="weekly",remaining_fraction=config.get("left",.8)),
                                         dict(id="gemini-5h",window="5h",remaining_fraction=.4)]),
        dict(name="Claude and GPT models",buckets=[dict(id="3p-weekly",remaining_fraction=0)])])))))
elif args==["--help"]:
    print("--input-format --disable-slash-commands", "" if config.get("old") else "--settings")
elif args==["models"]:
    print(config.get("models","gemini-4-neon-high   Gemini Neon\ngemini-3-flash  Flash\nclaude-other\norchestrator\ngemini-orchestrator"))
else:
    options=json.loads(args[args.index("--settings")+1])
    assert options["useG1Credits"] is False and options["modelProvider"]==""
    assert {"command(*)","write_file(*)","read_file(*)","mcp(*)"}<=set(options["permissions"]["deny"])
    if "statusLine" in options:
        assert not list(Path.cwd().iterdir())
        state=dict(product="antigravity",agent_state="idle",plan_tier=config.get("plan","Google AI Pro"),
                   email=config.get("email","person@example.org"),conversation_title="PRIVATE",cwd="PRIVATE")
        subprocess.run(shlex.split(options["statusLine"]["command"]),input=json.dumps(state),text=True,check=True)
        if state["email"] and state["plan_tier"]:time.sleep(3)
        sys.exit(0)
    assert "--disable-slash-commands" in args
    assert args[args.index("--input-format")+1]==args[args.index("--output-format")+1]=="stream-json"
    msg,=sys.stdin.readlines()
    prompt=json.loads(msg)["message"]["content"]
    with (root/"sent").open("a") as f:print(json.dumps(dict(args=args,prompt=prompt)),file=f)
    result=dict(status="SUCCESS",usage=dict(input_tokens=10,output_tokens=4,cache_read_tokens=2))
    if "--json-schema" not in args:result["response"]="독립적인 일반 답변"
    else:
        schema=json.loads(args[args.index("--json-schema")+1])
        data=json.loads(prompt.split("<업무자료_JSON>\n",1)[1].split("\n</업무자료_JSON>",1)[0])
        fields=schema["properties"]
        if "coverage" in fields:answer=dict(coverage="checked",summary="검토 완료",findings=[])
        elif "adopted" in fields:answer=dict(adopted="독립 선택",reason="검증",notAdopted="비용",openQuestions="")
        elif "keyPoint" in fields:answer=dict(text="비교",keyPoint="조건")
        elif "text" in fields:answer=dict(text="자체 제안")
        elif "response" in fields:
            if data["mcpHistory"]:
                assert not data["mcpHistory"][0]["result"]["isError"]
                value=dict(summary="저장",report="저장",disposition="pass",files=[],artifacts=[])
            else:
                value=dict(mcpTool="write_work_file",argumentsJson=json.dumps(dict(path="core.py",operation="write",content="value = 2\n")))
                if config.get("exhaust_after_tool"):(root/"config").write_text('{"left":0}')
            answer=dict(response=value)
        else:raise AssertionError(list(fields))
        result["structured_output"]=answer
    print(json.dumps(dict(event="result",result=result)))
