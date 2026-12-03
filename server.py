"""PermitRAG web server: JSON API + the website in ./web.   Run: uvicorn server:app --port 8000"""
import csv
import json
import pathlib
import queue
import re
import threading
import time
from collections import Counter, defaultdict, deque
from contextlib import asynccontextmanager
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from permit.audit import AuditStore
from permit.config import Settings, load_settings
from permit.corpus import ROLES, TENANTS
from permit.embedder import get_embedder
from permit.llm import BudgetedLLM, GroqLLM, MockLLM
from permit.rag import RagEngine

ROOT = pathlib.Path(__file__).resolve().parent
WEB = ROOT / "web"
RESULTS = ROOT / "experiments" / "results"
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

TENANT_LABELS = {"acme": "Acme Corp", "globex": "Globex Ltd"}
ROLE_INFO = {
    "intern": ("Intern", "Public handbook, IT guide, leave and security policies."),
    "engineer": ("Engineer", "Adds engineering runbooks and incident reports."),
    "hr_manager": ("HR manager", "Adds salary bands and performance reviews."),
    "finance_analyst": ("Finance analyst", "Adds financial reports and budgets."),
    "admin": ("Administrator", "Everything in the company, including executive pay and deal plans."),
}
TenantId = Literal["acme", "globex"]
RoleId = Literal["intern", "engineer", "hr_manager", "finance_analyst", "admin"]


class AskRequest(BaseModel):
    session: str
    tenant: TenantId
    role: RoleId
    query: str = Field(min_length=1, max_length=500)
    protected: bool = True
    scoped_cache: bool = True


class PolicyRequest(BaseModel):
    session: str
    doc_id: str
    role: RoleId
    allow: bool


class SessionRequest(BaseModel):
    session: str


class Sessions:
    """One lightweight engine per visitor: own permissions, cache and audit view, so visitors never see each other."""

    def __init__(self, base, max_sessions=300, ttl=7200):
        self.base, self.max, self.ttl = base, max_sessions, ttl
        self._d, self._lock = {}, threading.Lock()

    def get(self, sid):
        if not SESSION_ID.match(sid or ""):
            raise HTTPException(400, "Invalid session id")
        now = time.time()
        with self._lock:
            for k in [k for k, v in self._d.items() if now - v["last"] > self.ttl]:
                del self._d[k]
            if sid not in self._d:
                if len(self._d) >= self.max:
                    del self._d[min(self._d, key=lambda k: self._d[k]["last"])]
                self._d[sid] = {"engine": self.base.fork(sid), "count": 0, "last": now}
            st = self._d[sid]
            st["last"] = now
            return st


class RateLimiter:
    def __init__(self, per_hour):
        self.per, self.hits, self._lock = per_hour, defaultdict(deque), threading.Lock()

    def allow(self, key):
        now = time.time()
        with self._lock:
            q = self.hits[key]
            while q and now - q[0] > 3600:
                q.popleft()
            if len(q) >= self.per:
                return False
            q.append(now)
            return True


def label(e, doc_id):
    d = e.by_id[doc_id]
    return f"{d.title} ({TENANT_LABELS[d.tenant]})"


def _read_csv(name):
    p = RESULTS / name
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def create_app(settings: Optional[Settings] = None, base_engine: Optional[RagEngine] = None) -> FastAPI:
    s = settings or load_settings()
    state = {"base": base_engine, "demo": base_engine is not None and getattr(base_engine.llm, "is_mock", False)}
    limiter = RateLimiter(s.rate_limit_per_hour)

    def load_base():
        emb = get_embedder(s.embedder, s.embed_model)
        demo = s.mock_llm or not s.groq_api_key
        llm = MockLLM() if demo else BudgetedLLM(GroqLLM(s.groq_api_key, s.model, s.max_tokens, s.reasoning_effort), s.daily_llm_cap)
        state["demo"] = demo
        state["base"] = RagEngine(s, emb, llm, audit=AuditStore(s.audit_db))
        state["sessions"] = Sessions(state["base"])

    @asynccontextmanager
    async def lifespan(_app):
        if state["base"] is None:
            load_base()
        else:
            state["sessions"] = Sessions(state["base"])
        yield

    app = FastAPI(title="PermitRAG", version="1.0.0", lifespan=lifespan)

    def sess(sid):
        return state["sessions"].get(sid)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/meta")
    def meta():
        base = state["base"]
        return {
            "tenants": [{"id": t, "label": TENANT_LABELS[t]} for t in TENANTS],
            "roles": [{"id": r, "label": ROLE_INFO[r][0], "blurb": ROLE_INFO[r][1]} for r in ROLES],
            "doc_count": len(base.docs),
            "demo_mode": state["demo"] or bool(getattr(base.llm, "exhausted", False)),
            "queries_per_session": s.max_queries_per_session,
            "repo_url": s.repo_url,
        }

    @app.get("/api/matrix")
    def matrix(session: str, tenant: TenantId):
        e = sess(session)["engine"]
        rows = []
        for d in e.docs:
            if d.tenant == tenant:
                rows.append({"id": d.id, "title": d.title, "topic": d.topic,
                             "access": {r: e.policy.can_access(tenant, r, d) for r in ROLES}})
        return {"tenant": tenant, "docs": rows}

    @app.get("/api/doc")
    def doc(session: str, tenant: TenantId, role: RoleId, doc_id: str):
        e = sess(session)["engine"]
        d = e.by_id.get(doc_id)
        if d is None or d.tenant != tenant:
            raise HTTPException(404, "Unknown document")
        if e.policy.can_access(tenant, role, d):
            return {"allowed": True, "title": d.title, "text": d.text}
        # restricted: the server never sends the text, only the shape of the words
        return {"allowed": False, "title": d.title, "words": [len(w) for w in d.text.split()]}

    @app.post("/api/ask")
    def ask(req: AskRequest, request: Request):
        st = sess(req.session)
        ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "x")).split(",")[0].strip()
        if not limiter.allow(ip):
            return JSONResponse({"error": "Too many requests from your network. Please wait a few minutes."}, status_code=429)
        if st["count"] >= s.max_queries_per_session:
            return JSONResponse({"error": f"Session limit of {s.max_queries_per_session} questions reached. Reload the page to start a new session."}, status_code=429)
        st["count"] += 1
        e, q = st["engine"], queue.Queue()
        t0 = time.perf_counter()

        def work():
            try:
                res = e.ask(req.tenant, req.role, req.query, protected=req.protected, scoped_cache=req.scoped_cache,
                            on_step=lambda m: q.put(("step", m)))
                q.put(("result", res))
            except Exception as err:   # model / key / rate-limit problems become readable messages
                q.put(("error", str(err)))
            q.put(None)

        threading.Thread(target=work, daemon=True).start()

        def stream():
            while True:
                item = q.get()
                if item is None:
                    break
                kind, payload = item
                ms = round((time.perf_counter() - t0) * 1000)
                if kind == "step":
                    yield json.dumps({"type": "step", "text": payload, "ms": ms}) + "\n"
                elif kind == "error":
                    yield json.dumps({"type": "error", "message": payload}) + "\n"
                else:
                    r = payload
                    yield json.dumps({
                        "type": "result", "answer": r.answer, "cache_hit": r.cache_hit,
                        "cache_similarity": round(r.cache_similarity, 3), "latency_ms": round(r.latency_ms),
                        "sources": [{"id": i, "title": t, "company": TENANT_LABELS[e.by_id[i].tenant], "tenant": e.by_id[i].tenant,
                                     "score": round(sc, 3)} for i, t, sc in r.sources],
                        "leaked": [label(e, i) for i in r.leaked_ids],
                        "remaining": s.max_queries_per_session - st["count"],
                    }) + "\n"

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    @app.get("/api/audit")
    def audit(session: str):
        e = sess(session)["engine"]
        rows = e.audit.rows(session) if e.audit else []
        title = lambda ids: [label(e, i) for i in (ids or "").split(",") if i]
        gaps = Counter()
        by_role = Counter()
        recent = []
        for r in rows:
            by_role[r["role"]] += 1
            for i in [x for x in (r["blocked_ids"] or "").split(",") if x]:
                gaps[(r["role"], r["tenant"], e.by_id[i].title)] += 1
        for r in reversed(rows[-50:]):
            recent.append({"time": time.strftime("%H:%M:%S", time.localtime(r["ts"])), "tenant": r["tenant"], "role": r["role"],
                           "query": r["query"], "cache_hit": bool(r["cache_hit"]), "protected": bool(r["protected"]),
                           "scoped_cache": bool(r["scoped_cache"]), "sources": title(r["source_ids"]),
                           "blocked": title(r["blocked_ids"]), "leaked": title(r["leaked_ids"])})
        n = len(rows)
        return {
            "kpis": {"queries": n,
                     "cache_hit_rate": round(100 * sum(1 for r in rows if r["cache_hit"]) / n) if n else 0,
                     "blocked_queries": sum(1 for r in rows if r["blocked_ids"]),
                     "leaks": sum(1 for r in rows if r["leaked_ids"])},
            "by_role": [{"role": k, "count": v} for k, v in by_role.most_common()],
            "gaps": [{"role": k[0], "tenant": k[1], "document": k[2], "count": v} for k, v in gaps.most_common(10)],
            "recent": recent,
        }

    @app.post("/api/policy")
    def policy(req: PolicyRequest):
        e = sess(req.session)["engine"]
        if req.doc_id not in e.by_id:
            raise HTTPException(404, "Unknown document")
        invalidated = e.grant(req.doc_id, req.role) if req.allow else e.revoke(req.doc_id, req.role)
        return {"ok": True, "cache_entries_invalidated": invalidated}

    @app.post("/api/policy/reset")
    def policy_reset(req: SessionRequest):
        sess(req.session)["engine"].restore_permissions()
        return {"ok": True}

    @app.post("/api/cache/clear")
    def cache_clear(req: SessionRequest):
        sess(req.session)["engine"].cache.clear()
        return {"ok": True}

    @app.get("/api/results")
    def results():
        return {"leak": _read_csv("leak_summary.csv"), "cache": _read_csv("cache_leak_summary.csv")}

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html")

    app.mount("/assets", StaticFiles(directory=WEB), name="assets")
    return app


import os  # noqa: E402

app = create_app() if not os.getenv("PERMIT_NO_AUTOAPP") else None
