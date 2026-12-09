"""Structured inference against models already installed on this Mac."""
import json
import urllib.error
import urllib.request

from .brand import USER_AGENT


class _LoopbackOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(path, body=None, timeout=3):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _LoopbackOnly())
    req = urllib.request.Request("http://127.0.0.1:11434/api/" + path,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type":"application/json","User-Agent":USER_AGENT})
    with opener.open(req, timeout=timeout) as resp:
        return json.load(resp)


def models():
    rows = request("tags").get("models", [])
    return sorted({row["name"] for row in rows if row.get("name") and not row.get("remote_model")
                   and not row.get("remote_host") and "cloud" not in row["name"].casefold()})


def generate(model, instructions, data, schema, started=None):
    if model not in models():
        raise ValueError("이 기기의 Ollama에 설치된 모델을 선택해 주세요.")
    details=request("show",{"model":model})
    if details.get("remote_model") or details.get("remote_host") or not details.get("model_info"):
        raise ValueError("이 기기에 가중치가 있는 모델을 선택해 주세요.")
    messages = [{"role":"system","content":instructions}, {"role":"user","content":json.dumps(data,ensure_ascii=False)}]
    if started:
        started(dict(provider="ollama", model=model, effort="auto", messages=messages, schema=schema))
    reply = request("chat", dict(model=model, stream=False, format=schema, messages=messages), timeout=180)
    if not reply.get("done"):
        raise ValueError("로컬 모델이 응답을 완료하지 못했습니다.")
    return json.loads(reply["message"]["content"]), {"input_tokens":reply.get("prompt_eval_count",0),
                                                      "output_tokens":reply.get("eval_count",0)}
