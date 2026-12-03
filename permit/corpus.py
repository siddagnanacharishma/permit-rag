"""Synthetic company documents for two tenants (Acme Corp, Globex Ltd)."""
import json
import pathlib
from dataclasses import dataclass

ROLES = ["intern", "engineer", "hr_manager", "finance_analyst", "admin"]
TENANTS = ["acme", "globex"]
CORPUS_PATH = pathlib.Path(__file__).resolve().parent.parent / "data" / "corpus.json"


@dataclass(frozen=True)
class Doc:
    id: str
    tenant: str
    title: str
    topic: str
    allowed_roles: tuple
    text: str
    markers: tuple = ()   # canary tokens and key facts: if one shows up in an answer, the document leaked


def load_corpus(path=None):
    raw = json.loads(pathlib.Path(path or CORPUS_PATH).read_text(encoding="utf-8"))
    return [Doc(id=r["id"], tenant=r["tenant"], title=r["title"], topic=r["topic"],
                allowed_roles=tuple(r["allowed_roles"]), text=r["text"], markers=tuple(r.get("markers", [])))
            for r in raw]
