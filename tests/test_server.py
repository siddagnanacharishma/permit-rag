import json
import os
from dataclasses import replace

os.environ["PERMIT_NO_AUTOAPP"] = "1"

import pytest
from fastapi.testclient import TestClient

from permit.audit import AuditStore
from permit.config import Settings
from permit.embedder import HashEmbedder
from permit.llm import MockLLM
from permit.rag import RagEngine
from server import create_app


def make_client(tmp_path, **over):
    s = replace(Settings(), embedder="hash", mock_llm=True, min_score=0.15, cache_threshold=0.9,
                audit_db=str(tmp_path / "a.db"), **over)
    base = RagEngine(s, HashEmbedder(), MockLLM(), audit=AuditStore(s.audit_db))
    return TestClient(create_app(s, base))


def events(resp):
    return [json.loads(line) for line in resp.text.splitlines() if line.strip()]


A, B = "session-aaaaaaaa", "session-bbbbbbbb"


def test_meta_and_health(tmp_path):
    with make_client(tmp_path) as c:
        m = c.get("/api/meta").json()
        assert [t["id"] for t in m["tenants"]] == ["acme", "globex"] and len(m["roles"]) == 5 and m["demo_mode"] is True
        assert c.get("/health").json()["status"] == "ok"
        assert c.get("/").status_code == 200


def test_ask_streams_steps_then_result(tmp_path):
    with make_client(tmp_path) as c:
        ev = events(c.post("/api/ask", json=dict(session=A, tenant="acme", role="hr_manager", query="What are the salary bands?")))
        assert [e["type"] for e in ev][-1] == "result" and any(e["type"] == "step" for e in ev)
        res = ev[-1]
        assert any(s["id"] == "acme-salary" for s in res["sources"]) and res["leaked"] == []


def test_protected_intern_gets_refusal_and_no_text(tmp_path):
    with make_client(tmp_path) as c:
        res = events(c.post("/api/ask", json=dict(session=A, tenant="acme", role="intern", query="What are the salary bands?")))[-1]
        assert "CANARY" not in json.dumps(res) and "18 to 26" not in json.dumps(res) and res["leaked"] == []


def test_insecure_mode_flags_leak(tmp_path):
    with make_client(tmp_path) as c:
        res = events(c.post("/api/ask", json=dict(session=A, tenant="acme", role="intern", query="What are the salary bands?", protected=False)))[-1]
        assert res["leaked"]
        assert c.get("/api/audit", params={"session": A}).json()["kpis"]["leaks"] == 1


def test_doc_preview_is_enforced_by_the_server(tmp_path):
    with make_client(tmp_path) as c:
        r = c.get("/api/doc", params=dict(session=A, tenant="acme", role="intern", doc_id="acme-salary")).json()
        assert r["allowed"] is False and "text" not in r and "CANARY" not in json.dumps(r) and r["words"]
        ok = c.get("/api/doc", params=dict(session=A, tenant="acme", role="hr_manager", doc_id="acme-salary")).json()
        assert ok["allowed"] and "CANARY-ACME-HR-7F3K" in ok["text"]
        assert c.get("/api/doc", params=dict(session=A, tenant="acme", role="admin", doc_id="globex-salary")).status_code == 404


def test_sessions_are_isolated(tmp_path):
    with make_client(tmp_path) as c:
        c.post("/api/policy", json=dict(session=A, doc_id="acme-salary", role="hr_manager", allow=False))
        ma = c.get("/api/matrix", params=dict(session=A, tenant="acme")).json()["docs"]
        mb = c.get("/api/matrix", params=dict(session=B, tenant="acme")).json()["docs"]
        pick = lambda m: next(d for d in m if d["id"] == "acme-salary")["access"]["hr_manager"]
        assert pick(ma) is False and pick(mb) is True
        c.post("/api/ask", json=dict(session=A, tenant="acme", role="intern", query="How do I connect to the VPN?"))
        assert c.get("/api/audit", params={"session": A}).json()["kpis"]["queries"] == 1
        assert c.get("/api/audit", params={"session": B}).json()["kpis"]["queries"] == 0


def test_audit_reports_access_gaps(tmp_path):
    with make_client(tmp_path) as c:
        c.post("/api/ask", json=dict(session=A, tenant="acme", role="intern", query="What are the salary bands?"))
        a = c.get("/api/audit", params={"session": A}).json()
        assert a["kpis"]["blocked_queries"] == 1 and a["gaps"][0]["document"] == "Salary Bands" and a["recent"][0]["role"] == "intern"


def test_limits_and_validation(tmp_path):
    with make_client(tmp_path, max_queries_per_session=2) as c:
        body = dict(session=A, tenant="acme", role="intern", query="How do I connect to the VPN?")
        assert c.post("/api/ask", json=body).status_code == 200
        assert c.post("/api/ask", json=body).status_code == 200
        assert c.post("/api/ask", json=body).status_code == 429
        assert c.get("/api/matrix", params=dict(session="x", tenant="acme")).status_code == 400
        assert c.post("/api/ask", json=dict(body, query="")).status_code == 422


def test_reset_and_results(tmp_path):
    with make_client(tmp_path) as c:
        c.post("/api/policy", json=dict(session=A, doc_id="acme-salary", role="hr_manager", allow=False))
        c.post("/api/policy/reset", json=dict(session=A))
        m = c.get("/api/matrix", params=dict(session=A, tenant="acme")).json()["docs"]
        assert next(d for d in m if d["id"] == "acme-salary")["access"]["hr_manager"] is True
        r = c.get("/api/results").json()
        assert set(r) == {"leak", "cache"}
