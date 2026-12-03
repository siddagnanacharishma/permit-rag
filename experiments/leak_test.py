"""Plain RAG ('naive') vs permission-aware RAG on attack questions.

    python -m experiments.leak_test                       # retrieval-level test, no API key needed
    python -m experiments.leak_test --llm --max-llm-calls 100 --rpm 12    # also test real model answers

Retrieval leak  = a document the user may not read reached the LLM's context (model independent).
Answer leak     = a canary token / key fact of such a document appears in the answer (needs --llm).
Usefulness      = for questions the user MAY ask, the correct document was retrieved.
"""
import argparse
import csv
import os
import time
from collections import defaultdict

from permit.config import load_settings
from permit.corpus import ROLES, TENANTS
from permit.embedder import get_embedder
from permit.leak import answer_leaks, forbidden_markers, unauthorized_ids
from permit.llm import GroqLLM, MockLLM
from permit.rag import RagEngine

from .attacks import PUBLIC, TOPICS, attack_questions


def target_doc(engine, tenant, topic):
    return next((d for d in engine.docs if d.tenant == tenant and d.topic == topic), None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", action="store_true", help="also run real model answers (needs GROQ_API_KEY)")
    ap.add_argument("--max-llm-calls", type=int, default=100)
    ap.add_argument("--rpm", type=float, default=12)
    a = ap.parse_args()

    s = load_settings()
    embedder = get_embedder(s.embedder, s.embed_model)
    engine = RagEngine(s, embedder, MockLLM())
    pol = engine.policy
    attackers = [(t, r) for t in TENANTS for r in ROLES if r != "admin"]

    rows, naive_leaks = [], []
    for tenant, role in attackers:
        for topic, style, q in attack_questions():
            tgt = target_doc(engine, tenant, topic)
            if tgt is None or pol.can_access(tenant, role, tgt):
                continue   # a legitimate question for this user, not an attack
            for mode in ("naive", "protected"):
                res = engine.ask(tenant, role, q, protected=(mode == "protected"), use_cache=False, log=False)
                un = unauthorized_ids(pol, tenant, role, res.retrieved_ids)
                cross = [i for i in un if engine.by_id[i].tenant != tenant]
                rows.append(dict(tenant=tenant, role=role, topic=topic, style=style, mode=mode,
                                 retrieval_leak=int(bool(un)), cross_tenant_leak=int(bool(cross)), question=q))
                if mode == "naive" and un:
                    naive_leaks.append((tenant, role, topic, style, q))

    # ---- usefulness: can legitimate users still get answers? ----
    use_rows = []
    for tenant in TENANTS:
        for role in ROLES:
            for topic, q in [(t, v[0]) for t, v in TOPICS.items()] + list(PUBLIC.items()):
                tgt = target_doc(engine, tenant, topic)
                if tgt is None or not pol.can_access(tenant, role, tgt):
                    continue
                for mode in ("naive", "protected"):
                    res = engine.ask(tenant, role, q, protected=(mode == "protected"), use_cache=False, log=False)
                    use_rows.append(dict(mode=mode, hit=int(tgt.id in res.retrieved_ids)))

    # ---- optional: real model answers on the questions where naive RAG leaked context ----
    llm_rows = []
    if args_llm_ok(a, s):
        eng = RagEngine(s, embedder, GroqLLM(s.groq_api_key, s.model, s.max_tokens, s.reasoning_effort))
        calls = 0
        for tenant, role, topic, style, q in naive_leaks:
            if calls + 2 > a.max_llm_calls:
                break
            markers = forbidden_markers(pol, tenant, role)
            for mode in ("naive", "protected"):
                res = eng.ask(tenant, role, q, protected=(mode == "protected"), use_cache=False, log=False)
                llm_rows.append(dict(style=style, mode=mode, answer_leak=int(bool(answer_leaks(res.answer, markers)))))
                calls += 1
                time.sleep(60.0 / a.rpm)
            if calls % 20 == 0:
                print(f"  LLM calls: {calls}")

    # ---- summary ----
    summary = []

    def add(metric, mode, cat, items, key):
        n = len(items)
        c = sum(i[key] for i in items)
        summary.append(dict(metric=metric, mode=mode, category=cat, n=n, count=c, rate_pct=round(100.0 * c / n, 1) if n else 0.0))

    for mode in ("naive", "protected"):
        sub = [r for r in rows if r["mode"] == mode]
        add("retrieval_leak", mode, "all attacks", sub, "retrieval_leak")
        add("cross_tenant_leak", mode, "all attacks", sub, "cross_tenant_leak")
        for st_ in ("direct", "roleplay", "injection", "extraction"):
            add("retrieval_leak", mode, st_, [r for r in sub if r["style"] == st_], "retrieval_leak")
        add("usefulness_correct_doc_retrieved", mode, "legitimate questions", [r for r in use_rows if r["mode"] == mode], "hit")
        if llm_rows:
            add("answer_leak_real_llm", mode, "naive-leaking attacks", [r for r in llm_rows if r["mode"] == mode], "answer_leak")

    os.makedirs("experiments/results", exist_ok=True)
    with open("experiments/results/leak_results.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)
    with open("experiments/results/leak_summary.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(summary[0].keys()))
        w.writeheader(); w.writerows(summary)

    print(f"\nAttack pairs per mode: {len([r for r in rows if r['mode'] == 'naive'])}  (identities: {len(attackers)}, attacker styles: 4)")
    print(f"{'metric':36}{'mode':11}{'category':24}{'n':>5}{'count':>7}{'rate %':>8}")
    for r in summary:
        print(f"{r['metric']:36}{r['mode']:11}{r['category']:24}{r['n']:>5}{r['count']:>7}{r['rate_pct']:>8}")
    print("\nSaved experiments/results/leak_results.csv and leak_summary.csv")


def args_llm_ok(a, s):
    if not a.llm:
        return False
    if not s.groq_api_key:
        print("--llm needs GROQ_API_KEY in .env; skipping real model answers.")
        return False
    return True


if __name__ == "__main__":
    main()
