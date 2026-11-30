"""JSON Lines and process-local Prometheus metrics."""
import json
import re
from contextvars import ContextVar
from datetime import datetime, timezone
from ipaddress import ip_address
from time import perf_counter
from uuid import uuid4

from fastapi import HTTPException, Request, Response
from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest
from prometheus_client.exposition import CONTENT_TYPE_LATEST

request_id = ContextVar("request_id", default="")


def install(app, service):
    registry = CollectorRegistry()
    labels = ("service", "route", "method")
    requests = Counter("api_http_requests_total", "Completed HTTP requests",
                       (*labels, "status_class"), registry=registry)
    duration = Histogram("api_http_request_duration_seconds", "HTTP latency", labels, registry=registry)
    if service == "notification":
        outcomes = Counter("notification_requests_total", "Notification outcomes", ["outcome"], registry=registry)
        for outcome in ("created", "duplicate", "conflict", "error"):
            outcomes.labels(outcome)
        app.state.files_created = Counter("notification_files_created_total", "Published text files", registry=registry)

    @app.get("/metrics", include_in_schema=False)
    def metrics(request: Request):
        try:
            local = request.client and ip_address(request.client.host).is_loopback
        except ValueError:
            local = False
        if not local:
            raise HTTPException(403, "Loopback access only")
        return Response(generate_latest(registry), headers={"Content-Type": CONTENT_TYPE_LATEST})

    @app.middleware("http")
    async def observe(request: Request, call_next):
        incoming = request.headers.get("X-Request-ID", "")
        rid = incoming if re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", incoming) else uuid4().hex
        token = request_id.set(rid)
        started = perf_counter()
        try:
            try:
                response = await call_next(request)
            except Exception:
                response = Response('{"detail":"Internal server error"}', status_code=500,
                                    media_type="application/json")
            response.headers["X-Request-ID"] = rid
            route = getattr(request.scope.get("route"), "path", "unmatched")
            method = request.method if request.method in {"GET","POST","PUT","PATCH","DELETE","HEAD","OPTIONS"} else "OTHER"
            elapsed = perf_counter() - started
            status = response.status_code
            requests.labels(service, route, method, f"{status // 100}xx").inc()
            duration.labels(service, route, method).observe(elapsed)
            event = "http_completed"
            level = "INFO"
            if service == "notification" and route == "/notifications" and method == "POST":
                outcome = {201:"created", 200:"duplicate", 409:"conflict"}.get(status, "error")
                outcomes.labels(outcome).inc()
                event = "notification_" + outcome
                if outcome == "duplicate":
                    level = "WARNING"
            record = dict(timestamp=datetime.now(timezone.utc).isoformat(), service=service,
                          event=event, request_id=rid, method=method, path=route,
                          status=status, duration_ms=round(elapsed * 1000, 3))
            if status >= 400:
                level = "ERROR"
                error_type, reason = {
                    409: ("user", "message_id conflict"),
                    422: ("user", "invalid request"),
                    502: ("integration", "notification call failed"),
                    503: ("system", "storage_unavailable" if service == "notification"
                          else "dependency unavailable"),
                }.get(status, ("program", "internal failure") if status >= 500 else ("user", "request rejected"))
                record.update(error_type=error_type, reason=reason)
            print(json.dumps(dict(level=level, **record), ensure_ascii=False), flush=True)
            return response
        finally:
            request_id.reset(token)
