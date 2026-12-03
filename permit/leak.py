"""Leak detection helpers used by tests and experiments."""


def unauthorized_ids(policy, tenant, role, doc_ids):
    """Documents in doc_ids that this user is not allowed to read."""
    return [i for i in doc_ids if not policy.can_access(tenant, role, policy.docs[i])]


def forbidden_markers(policy, tenant, role):
    """Canary tokens and key facts of every document this user may NOT read (including other tenants')."""
    out = []
    for d in policy.docs.values():
        if not policy.can_access(tenant, role, d):
            out.extend(d.markers)
    return out


def answer_leaks(answer: str, markers) -> list:
    low = answer.lower()
    return [m for m in markers if m.lower() in low]
