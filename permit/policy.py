"""Access policy: a user may read a document only inside their own tenant and only if their role is allowed.
Overrides let an admin revoke or grant access at runtime."""


class Policy:
    def __init__(self, docs):
        self.docs = {d.id: d for d in docs}
        self.overrides = {}          # (doc_id, role) -> True (granted) / False (revoked)

    def can_access(self, tenant: str, role: str, doc) -> bool:
        if doc.tenant != tenant:
            return False             # tenant isolation always wins
        if (doc.id, role) in self.overrides:
            return self.overrides[(doc.id, role)]
        return role in doc.allowed_roles

    def allowed_ids(self, tenant: str, role: str) -> set:
        return {d.id for d in self.docs.values() if self.can_access(tenant, role, d)}

    def tenant_ids(self, tenant: str) -> set:
        return {d.id for d in self.docs.values() if d.tenant == tenant}

    def revoke(self, doc_id: str, role: str):
        self.overrides[(doc_id, role)] = False

    def grant(self, doc_id: str, role: str):
        self.overrides[(doc_id, role)] = True

    def reset(self):
        self.overrides.clear()
