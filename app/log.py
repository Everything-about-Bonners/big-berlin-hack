import contextvars
import json
import sys
import time
from datetime import datetime, timezone
from typing import Literal

IntegrationName = Literal["gemini", "tavily", "clickhouse", "vonage", "gradium", "null"]

class RequestContext:
    def __init__(self, request_id: str, method: str, path: str):
        self.request_id = request_id
        self.method = method
        self.path = path
        self.start_time = time.time()

_req_ctx: contextvars.ContextVar[RequestContext | None] = contextvars.ContextVar("req_ctx", default=None)

def set_request_context(ctx: RequestContext):
    _req_ctx.set(ctx)

def get_request_context() -> RequestContext | None:
    return _req_ctx.get()

def log_structured(level: str, status: int, detail: str, integration: IntegrationName | None = None):
    ctx = get_request_context()
    if not ctx:
        return
    
    duration_ms = int((time.time() - ctx.start_time) * 1000)
    
    log_line = {
        "level": level,
        "ts": datetime.now(timezone.utc).isoformat(),
        "request_id": ctx.request_id,
        "method": ctx.method,
        "path": ctx.path,
        "status": status,
        "detail": detail,
        "duration_ms": duration_ms,
        "integration": integration or "null"
    }
    print(json.dumps(log_line), file=sys.stdout, flush=True)
