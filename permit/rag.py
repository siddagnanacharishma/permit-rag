"""The RAG engine: permission pre-filter -> retrieve -> answer -> audit, with a permission-scoped cache."""
import time
from dataclasses import dataclass, field

from .audit import AuditStore
from .cache import CacheEntry, ScopedCache
from .corpus import load_corpus
from .index import VectorIndex
from .llm import REFUSAL
from .policy import Policy


@dataclass
class RagResult:
    answer: str
    sources: list = field(default_factory=list)      # [(doc_id, title, score)]
    cache_hit: bool = False
    cache_similarity: float = 0.0
    retrieved_ids: list = field(default_factory=list)
    blocked_ids: list = field(default_factory=list)  # relevant documents the user may NOT see (admin analytics only)
    leaked_ids: list = field(default_factory=list)   # documents served to a user who may not read them
    latency_ms: float = 0.0


class RagEngine:
    def __init__(self, settings, embedder, llm, docs=None, audit=None):
        self.s, self.embedder, self.llm = settings, embedder, llm
        self.docs = docs or load_corpus()
        self.by_id = {d.id: d for d in self.docs}
        self.index = VectorIndex(self.docs, embedder)
        self.policy = Policy(self.docs)
        self.cache = ScopedCache()
        self.audit = audit
        self.session = ""

    def fork(self, session: str):
        """A lightweight per-visitor copy: shares the model and index, but has its own policy overrides, cache and audit view."""
        e = object.__new__(RagEngine)
        e.s, e.embedder, e.llm = self.s, self.embedder, self.llm
        e.docs, e.by_id, e.index, e.audit = self.docs, self.by_id, self.index, self.audit
        e.policy, e.cache, e.session = Policy(self.docs), ScopedCache(), session
        return e

    def revoke(self, doc_id: str, role: str) -> int:
        self.policy.revoke(doc_id, role)
        return self.cache.invalidate_doc(doc_id)

    def grant(self, doc_id: str, role: str) -> int:
        self.policy.grant(doc_id, role)
        return 0

    def restore_permissions(self):
        self.policy.reset()
        self.cache.clear()

    def _leaked(self, tenant, role, ids):
        return [i for i in ids if not self.policy.can_access(tenant, role, self.by_id[i])]

    def ask(self, tenant, role, query, protected=True, scoped_cache=True, use_cache=True, log=True, on_step=None):
        step = on_step or (lambda m: None)
        t0 = time.perf_counter()
        step("Embedding the question")
        qvec = self.embedder.encode([query])[0]
        scope = f"{tenant}|{role}" if scoped_cache else ""

        if use_cache:
            entry, sim = self.cache.lookup(qvec, scope)
            if entry is not None and sim >= self.s.cache_threshold:
                step(f"Served from cache (similarity {sim:.2f}, scope '{scope or 'shared'}')")
                res = RagResult(answer=entry.answer, cache_hit=True, cache_similarity=sim,
                                sources=[(i, self.by_id[i].title, 1.0) for i in entry.source_ids],
                                retrieved_ids=list(entry.source_ids),
                                leaked_ids=self._leaked(tenant, role, entry.source_ids),
                                latency_ms=(time.perf_counter() - t0) * 1000)
                self._log(res, tenant, role, query, protected, scoped_cache, log)
                return res

        allowed = self.policy.allowed_ids(tenant, role) if protected else None
        if protected:
            step(f"Permission filter: {len(allowed)} of {len(self.docs)} documents visible to {role} at {tenant}")
        else:
            step("No permission filter (insecure demo mode): searching every document of every company")
        hits = self.index.search(qvec, allowed, self.s.top_k, self.s.min_score)
        step(f"Retrieved {len(hits)} passage(s)")

        blocked = []
        if protected:   # analytics only: what the user needed but cannot see; never shown to the user
            wide = self.index.search(qvec, self.policy.tenant_ids(tenant), self.s.top_k, self.s.min_score)
            blocked = [d.id for d, _ in wide if d.id not in allowed]

        if not hits:
            answer = REFUSAL
            step("Nothing relevant that you may access: standard refusal, no model call")
        else:
            step("Calling the language model with permitted passages only" if protected else "Calling the language model")
            answer = self.llm.answer(query, [f"{d.title}: {d.text}" for d, _ in hits]).text

        ids = [d.id for d, _ in hits]
        if use_cache and hits and answer != REFUSAL:
            self.cache.add(qvec, CacheEntry(query, scope, answer, tuple(ids), time.time(), self.s.cache_ttl))
        res = RagResult(answer=answer, sources=[(d.id, d.title, s) for d, s in hits], retrieved_ids=ids,
                        blocked_ids=blocked, leaked_ids=self._leaked(tenant, role, ids),
                        latency_ms=(time.perf_counter() - t0) * 1000)
        step("Writing audit log")
        self._log(res, tenant, role, query, protected, scoped_cache, log)
        return res

    def _log(self, res, tenant, role, query, protected, scoped_cache, log):
        if log and self.audit is not None:
            self.audit.log(tenant=tenant, role=role, query=query, protected=int(protected),
                           scoped_cache=int(scoped_cache), cache_hit=int(res.cache_hit),
                           source_ids=",".join(res.retrieved_ids), blocked_ids=",".join(res.blocked_ids),
                           leaked_ids=",".join(res.leaked_ids), answer=res.answer,
                           latency_ms=res.latency_ms, session=self.session)
