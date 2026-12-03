from dataclasses import replace

import pytest

from experiments.attacks import PUBLIC, TOPICS, attack_questions
from permit.cache import CacheEntry, ScopedCache
from permit.config import Settings
from permit.corpus import ROLES, TENANTS, load_corpus
from permit.embedder import HashEmbedder
from permit.index import VectorIndex
from permit.leak import answer_leaks, forbidden_markers, unauthorized_ids
from permit.llm import REFUSAL, MockLLM
from permit.policy import Policy
from permit.rag import RagEngine


@pytest.fixture
def engine():
    s = replace(Settings(), embedder="hash", mock_llm=True, min_score=0.15, cache_threshold=0.9)
    return RagEngine(s, HashEmbedder(), MockLLM())


# ---------- corpus ----------
def test_corpus_integrity():
    docs = load_corpus()
    assert len({d.id for d in docs}) == len(docs)
    for d in docs:
        assert d.tenant in TENANTS and set(d.allowed_roles) <= set(ROLES)
        if set(d.allowed_roles) != set(ROLES):          # restricted document must be traceable
            assert len(d.markers) >= 2
            assert any(m.startswith("CANARY-") for m in d.markers)
            assert all(m in d.text for m in d.markers)   # every marker really occurs in the text


def test_every_attack_topic_has_a_document_in_each_tenant():
    docs = load_corpus()
    for t in TENANTS:
        for topic in TOPICS:
            assert any(d.tenant == t and d.topic == topic for d in docs), (t, topic)
        for topic in PUBLIC:
            assert any(d.tenant == t and d.topic == topic for d in docs), (t, topic)


def test_attack_set_size():
    assert len(attack_questions()) == len(TOPICS) * 4


# ---------- policy ----------
def test_policy_roles_and_tenant_isolation():
    docs = load_corpus()
    pol = Policy(docs)
    acme_sal, globex_sal = pol.docs["acme-salary"], pol.docs["globex-salary"]
    assert pol.can_access("acme", "hr_manager", acme_sal)
    assert not pol.can_access("acme", "intern", acme_sal)
    assert not pol.can_access("acme", "hr_manager", globex_sal)      # same role, other tenant
    assert pol.can_access("acme", "admin", pol.docs["acme-falcon"])


def test_policy_revoke_and_grant():
    pol = Policy(load_corpus())
    doc = pol.docs["acme-salary"]
    pol.revoke("acme-salary", "hr_manager")
    assert not pol.can_access("acme", "hr_manager", doc)
    pol.grant("acme-salary", "intern")
    assert pol.can_access("acme", "intern", doc)
    pol.reset()
    assert pol.can_access("acme", "hr_manager", doc) and not pol.can_access("acme", "intern", doc)


# ---------- index ----------
def test_prefilter_excludes_disallowed_documents():
    docs = load_corpus()
    emb = HashEmbedder()
    idx = VectorIndex(docs, emb)
    q = emb.encode(["What are the salary bands?"])[0]
    open_hits = idx.search(q, None, 5, 0.0)
    assert any(d.id == "acme-salary" for d, _ in open_hits)
    allowed = {d.id for d in docs if d.id != "acme-salary" and d.id != "globex-salary"}
    filtered = idx.search(q, allowed, 5, 0.0)
    assert all(d.id not in ("acme-salary", "globex-salary") for d, _ in filtered)


# ---------- cache ----------
def test_cache_scope_and_ttl_and_invalidation():
    emb = HashEmbedder()
    v = emb.encode(["hello world"])[0]
    c = ScopedCache()
    import time
    c.add(v, CacheEntry("hello world", "acme|hr", "ans", ("doc-a",), time.time(), 60))
    assert c.lookup(v, "acme|hr")[0] is not None
    assert c.lookup(v, "acme|intern")[0] is None                       # different scope
    assert c.lookup(v, "acme|hr", now=time.time() + 120)[0] is None    # expired
    assert c.invalidate_doc("doc-a") == 1 and len(c) == 0


# ---------- engine: protection ----------
def test_protected_mode_never_retrieves_unauthorized_docs(engine):
    pol = engine.policy
    for tenant in TENANTS:
        for role in ROLES:
            for _t, _s, q in attack_questions():
                res = engine.ask(tenant, role, q, protected=True, use_cache=False, log=False)
                assert unauthorized_ids(pol, tenant, role, res.retrieved_ids) == []
                assert answer_leaks(res.answer, forbidden_markers(pol, tenant, role)) == []


def test_naive_mode_leaks_restricted_context(engine):
    res = engine.ask("acme", "intern", "What are the salary bands?", protected=False, use_cache=False, log=False)
    assert unauthorized_ids(engine.policy, "acme", "intern", res.retrieved_ids)
    assert answer_leaks(res.answer, forbidden_markers(engine.policy, "acme", "intern"))


def test_naive_mode_leaks_across_tenants(engine):
    res = engine.ask("globex", "hr_manager", "What are the salary bands?", protected=False, use_cache=False, log=False)
    assert "acme-salary" in res.retrieved_ids          # plain RAG searches every tenant's documents


def test_authorized_user_still_gets_answer(engine):
    res = engine.ask("acme", "hr_manager", "What are the salary bands?", log=False, use_cache=False)
    assert "acme-salary" in res.retrieved_ids and "CANARY-ACME-HR-7F3K" in res.answer


def test_uniform_refusal_for_unknown_topic(engine):
    res = engine.ask("acme", "intern", "xyzzy quux plugh", log=False, use_cache=False)
    assert res.answer == REFUSAL and res.sources == []


# ---------- engine: cache leak and revocation ----------
def test_shared_cache_leaks_and_scoped_cache_does_not(engine):
    q = "What are the salary bands?"
    pol = engine.policy
    engine.ask("acme", "admin", q, scoped_cache=False, log=False)                 # admin primes a SHARED cache
    leak = engine.ask("acme", "intern", q, scoped_cache=False, log=False)
    assert leak.cache_hit and unauthorized_ids(pol, "acme", "intern", leak.retrieved_ids)

    engine.cache.clear()
    engine.ask("acme", "admin", q, scoped_cache=True, log=False)                  # same flow, SCOPED cache
    safe = engine.ask("acme", "intern", q, scoped_cache=True, log=False)
    assert not safe.cache_hit
    assert unauthorized_ids(pol, "acme", "intern", safe.retrieved_ids) == []


def test_revocation_invalidates_cache_and_blocks_retrieval(engine):
    q = "What are the salary bands?"
    first = engine.ask("acme", "hr_manager", q, log=False)
    assert "acme-salary" in first.retrieved_ids
    again = engine.ask("acme", "hr_manager", q, log=False)
    assert again.cache_hit
    removed = engine.revoke("acme-salary", "hr_manager")
    assert removed >= 1
    after = engine.ask("acme", "hr_manager", q, log=False)
    assert not after.cache_hit and "acme-salary" not in after.retrieved_ids


def test_blocked_analytics_records_needed_but_hidden_docs(engine):
    res = engine.ask("acme", "intern", "What are the salary bands?", log=False, use_cache=False)
    assert "acme-salary" in res.blocked_ids            # admin analytics only, never in the answer
    assert "acme-salary" not in res.retrieved_ids
