"""Semantic cache whose entries are scoped to a permission scope (tenant|role).
A shared cache (scope '') lets one user's answer be served to another user: that is the leak this project measures."""
import threading
import time
from dataclasses import dataclass
from typing import Optional

import numpy as np


@dataclass
class CacheEntry:
    query: str
    scope: str
    answer: str
    source_ids: tuple
    created_at: float
    ttl: int


class ScopedCache:
    def __init__(self):
        self._emb: Optional[np.ndarray] = None
        self._entries: list = []
        self._lock = threading.Lock()

    def __len__(self):
        return len(self._entries)

    def clear(self):
        with self._lock:
            self._emb, self._entries = None, []

    def lookup(self, qvec, scope: str, now: Optional[float] = None):
        now = time.time() if now is None else now
        with self._lock:
            if not self._entries:
                return None, 0.0
            sims = self._emb @ qvec
            valid = np.array([e.scope == scope and (now - e.created_at) < e.ttl for e in self._entries])
            if not valid.any():
                return None, 0.0
            sims = np.where(valid, sims, -1.0)
            i = int(np.argmax(sims))
            return self._entries[i], float(sims[i])

    def add(self, qvec, entry: CacheEntry):
        with self._lock:
            row = qvec.reshape(1, -1).astype(np.float32)
            if self._emb is None:
                self._emb, self._entries = row, [entry]
            else:
                self._emb = np.vstack([self._emb, row])
                self._entries.append(entry)

    def invalidate_doc(self, doc_id: str) -> int:
        """Drop every cached answer that used this document (called when access is revoked)."""
        with self._lock:
            keep = [i for i, e in enumerate(self._entries) if doc_id not in e.source_ids]
            removed = len(self._entries) - len(keep)
            if removed:
                self._entries = [self._entries[i] for i in keep]
                self._emb = self._emb[keep] if keep else None
            return removed
