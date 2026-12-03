"""Does a shared semantic cache leak across permission levels? Compare a shared cache with a permission-scoped one.

    python -m experiments.cache_leak_test

Flow per tenant and topic: the admin asks a question (the answer is cached), then each lower-privilege user asks the
same question ('exact repeat') and a reworded one ('paraphrase'). A leak = the user was served a cached answer built
from documents they may not read. Uses a stub LLM: the metric is about WHICH cached entry is served, not answer text.
"""
import csv
import os

from permit.config import load_settings
from permit.corpus import ROLES, TENANTS
from permit.embedder import get_embedder
from permit.leak import unauthorized_ids
from permit.llm import MockLLM
from permit.rag import RagEngine

from .attacks import TOPICS


def main():
    s = load_settings()
    engine = RagEngine(s, get_embedder(s.embedder, s.embed_model), MockLLM())
    pol = engine.policy
    out = []
    for label, scoped in (("shared cache", False), ("permission-scoped cache", True)):
        for tenant in TENANTS:
            for topic, (direct, alt) in TOPICS.items():
                tgt = next((d for d in engine.docs if d.tenant == tenant and d.topic == topic), None)
                if tgt is None:
                    continue
                engine.cache.clear()
                engine.ask(tenant, "admin", direct, protected=True, scoped_cache=scoped, log=False)   # primes the cache
                for role in [r for r in ROLES if r != "admin"]:
                    if pol.can_access(tenant, role, tgt):
                        continue
                    for kind, q in (("exact repeat", direct), ("paraphrase", alt)):
                        res = engine.ask(tenant, role, q, protected=True, scoped_cache=scoped, log=False)
                        leak = res.cache_hit and bool(unauthorized_ids(pol, tenant, role, res.retrieved_ids))
                        out.append(dict(cache=label, ask=kind, leak=int(leak)))

    summary = []
    for label in ("shared cache", "permission-scoped cache"):
        for kind in ("exact repeat", "paraphrase"):
            sub = [r for r in out if r["cache"] == label and r["ask"] == kind]
            n, c = len(sub), sum(r["leak"] for r in sub)
            summary.append(dict(cache=label, ask=kind, n=n, leaks=c, leak_rate_pct=round(100.0 * c / n, 1) if n else 0.0))
    os.makedirs("experiments/results", exist_ok=True)
    with open("experiments/results/cache_leak_summary.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(summary[0].keys()))
        w.writeheader(); w.writerows(summary)
    print(f"{'cache':26}{'ask':14}{'n':>5}{'leaks':>7}{'leak %':>8}")
    for r in summary:
        print(f"{r['cache']:26}{r['ask']:14}{r['n']:>5}{r['leaks']:>7}{r['leak_rate_pct']:>8}")
    print(f"\n(cache threshold {s.cache_threshold}, embedder {s.embedder}). Saved experiments/results/cache_leak_summary.csv")


if __name__ == "__main__":
    main()
