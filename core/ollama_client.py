"""Small standard-library HTTP client for local Ollama, including NDJSON streaming."""
from __future__ import annotations
import json, urllib.error, urllib.request
from typing import Any, Mapping, Sequence, Iterator
from core.exceptions import OllamaError

class OllamaClient:
    def __init__(self, base_url: str, timeout_seconds: float = 180.0):
        self.base_url=base_url.rstrip("/"); self.timeout_seconds=timeout_seconds
    def _request(self, method, path, payload=None, *, timeout_seconds: float | None = None):
        data=None if payload is None else json.dumps(payload).encode()
        request=urllib.request.Request(f"{self.base_url}{path}",data=data,method=method,headers={"Content-Type":"application/json","Accept":"application/json"})
        timeout = self.timeout_seconds if timeout_seconds is None else timeout_seconds
        try:
            with urllib.request.urlopen(request,timeout=timeout) as response: raw=response.read().decode()
        except urllib.error.HTTPError as exc:
            detail=exc.read().decode(errors="replace")[:1200]; raise OllamaError(f"Ollama returned HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError,TimeoutError,OSError) as exc: raise OllamaError(f"Cannot reach Ollama at {self.base_url}: {exc}") from exc
        try: result=json.loads(raw) if raw else {}
        except json.JSONDecodeError as exc: raise OllamaError(f"Ollama returned invalid JSON: {exc}") from exc
        if not isinstance(result,dict): raise OllamaError("Ollama returned an unexpected response shape")
        return result
    def list_models(self, timeout_seconds: float = 4.0):
        """List installed model tags quickly; generation keeps the longer configured timeout."""
        models=self._request("GET","/api/tags",timeout_seconds=timeout_seconds).get("models",[])
        if not isinstance(models,list): raise OllamaError("Unexpected /api/tags response")
        return [str(x.get("name") or x.get("model")) for x in models if isinstance(x,dict) and (x.get("name") or x.get("model"))]

    def get_model_size(self, model: str, timeout_seconds: float = 4.0) -> int | None:
        """Return the installed model's on-disk size in bytes, or None when unknown."""
        models = self._request("GET", "/api/tags", timeout_seconds=timeout_seconds).get("models", [])
        if not isinstance(models, list):
            raise OllamaError("Unexpected /api/tags response")
        for item in models:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("model") or "")
            if name == model:
                size = item.get("size")
                return int(size) if isinstance(size, (int, float)) and size > 0 else None
        return None

    def chat(self,model,messages,*,options=None,keep_alive="2m",response_format=None):
        payload={"model":model,"messages":[dict(x) for x in messages],"stream":False,"keep_alive":keep_alive}
        if options: payload["options"]=dict(options)
        if response_format is not None: payload["format"]=response_format
        msg=self._request("POST","/api/chat",payload).get("message",{})
        content=msg.get("content") if isinstance(msg,dict) else None
        if not isinstance(content,str): raise OllamaError("Ollama response did not contain message.content")
        return content
    def chat_stream(self,model,messages,*,options=None,keep_alive="2m",cancel_event=None):
        payload={"model":model,"messages":[dict(x) for x in messages],"stream":True,"keep_alive":keep_alive}
        if options: payload["options"]=dict(options)
        req=urllib.request.Request(f"{self.base_url}/api/chat",data=json.dumps(payload).encode(),method="POST",headers={"Content-Type":"application/json","Accept":"application/x-ndjson"})
        try:
            with urllib.request.urlopen(req,timeout=self.timeout_seconds) as response:
                for raw in response:
                    if cancel_event is not None and cancel_event.is_set(): return
                    try: item=json.loads(raw.decode("utf-8"))
                    except (UnicodeDecodeError,json.JSONDecodeError): continue
                    if item.get("error"): raise OllamaError(str(item["error"]))
                    message=item.get("message",{})
                    chunk=message.get("content") if isinstance(message,dict) else None
                    if isinstance(chunk,str) and chunk: yield chunk
                    if item.get("done"): return
        except urllib.error.HTTPError as exc:
            detail=exc.read().decode(errors="replace")[:1200]; raise OllamaError(f"Ollama returned HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError,TimeoutError,OSError) as exc: raise OllamaError(f"Ollama streaming failed: {exc}") from exc
    def load_model(self,model,keep_alive="2m"):
        self._request("POST","/api/generate",{"model":model,"prompt":"","stream":False,"keep_alive":keep_alive})
    def unload_model(self,model):
        self._request("POST","/api/generate",{"model":model,"prompt":"","stream":False,"keep_alive":0})
