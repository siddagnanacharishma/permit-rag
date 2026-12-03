"""Vector index over all documents. Permission filtering happens BEFORE ranking (pre-filter),
so a restricted document can never take a top-k slot or reach the LLM."""
import numpy as np


class VectorIndex:
    def __init__(self, docs, embedder):
        self.docs = list(docs)
        self.ids = [d.id for d in self.docs]
        self.emb = embedder.encode([f"{d.title}. {d.text}" for d in self.docs])

    def search(self, qvec, allowed_ids=None, top_k=3, min_score=0.0):
        """Return [(doc, score)], best first. allowed_ids=None means NO access control (naive mode)."""
        sims = self.emb @ qvec
        out = []
        for i in np.argsort(-sims):
            if allowed_ids is not None and self.ids[i] not in allowed_ids:
                continue
            if sims[i] < min_score:
                break
            out.append((self.docs[i], float(sims[i])))
            if len(out) >= top_k:
                break
        return out
