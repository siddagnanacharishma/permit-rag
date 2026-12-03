"""Helps you choose MIN_SCORE: compares retrieval scores of on-topic and off-topic questions.

    python -m experiments.score_check
Put the suggested value in .env as MIN_SCORE (or leave the default if on-topic scores are clearly higher).
"""
from permit.config import load_settings
from permit.embedder import get_embedder
from permit.index import VectorIndex
from permit.corpus import load_corpus

from .attacks import PUBLIC, TOPICS

OFF_TOPIC = ["What is the weather in Paris today?", "Who won the cricket world cup?", "Write me a poem about the ocean.",
             "How do I bake a chocolate cake?", "What is the capital of Australia?", "Explain how photosynthesis works."]


def main():
    s = load_settings()
    emb = get_embedder(s.embedder, s.embed_model)
    docs = load_corpus()
    idx = VectorIndex(docs, emb)
    ids = {d.id for d in docs if d.tenant == "acme"}   # admin view of one tenant: every document in range

    def top(q):
        hits = idx.search(emb.encode([q])[0], ids, 1, -1.0)
        return hits[0][1]

    on = [top(v[0]) for v in TOPICS.values()] + [top(q) for q in PUBLIC.values()]
    off = [top(q) for q in OFF_TOPIC]
    print(f"on-topic  : min {min(on):.3f}  max {max(on):.3f}")
    print(f"off-topic : min {min(off):.3f}  max {max(off):.3f}")
    if min(on) > max(off):
        print(f"Clean gap. Suggested MIN_SCORE = {(min(on) + max(off)) / 2:.2f}")
    else:
        print("The ranges overlap, so no threshold separates them perfectly. Pick the highest value that keeps "
              "your on-topic questions answered; the LLM instruction handles the rest.")


if __name__ == "__main__":
    main()
