"""Text -> vector. fastembed (ONNX) is light enough to run on free hosting."""
import hashlib
import os
import re

import numpy as np


_STOP = set("a an the is are was were be to of and or in on for with at by from as it its this that these those what which who how "
            "do does did i you we they me my our your their can could would should will about tell show give me please all any".split())


class HashEmbedder:
    """Offline bag-of-words hashing (common words ignored). NOT semantic. Used only for tests and dry runs."""
    dim = 512

    def encode(self, texts):
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            for tok in re.findall(r"\w+", t.lower()):
                if tok in _STOP:
                    continue
                out[i, int(hashlib.md5(tok.encode()).hexdigest(), 16) % self.dim] += 1.0
        n = np.linalg.norm(out, axis=1, keepdims=True)
        n[n == 0] = 1.0
        return out / n


class FastEmbedder:
    def __init__(self, model_name: str):
        from fastembed import TextEmbedding   # lazy: downloads the model on first use
        cache = os.getenv("FASTEMBED_CACHE_PATH")
        self.model = TextEmbedding(model_name=model_name, cache_dir=cache) if cache else TextEmbedding(model_name=model_name)

    def encode(self, texts):
        arr = np.array(list(self.model.embed(list(texts))), dtype=np.float32)
        n = np.linalg.norm(arr, axis=1, keepdims=True)
        n[n == 0] = 1.0
        return arr / n


def get_embedder(kind: str, model_name: str = "BAAI/bge-small-en-v1.5"):
    return HashEmbedder() if kind == "hash" else FastEmbedder(model_name)
