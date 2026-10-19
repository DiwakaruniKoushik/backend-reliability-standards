# app/services/fmeda_sync.py
"""Keep one component's FMEDA rows in step with its effective failure modes.

WHY IN PLACE
    Regenerating the sheet throws away every residual / latent judgement a
    person made. A change to one component's modes (percent, label, removal,
    addition, simulate-as) or to its lambda (a rate override, a recompute) must
    therefore touch only that component's rows and keep their judgements
    (feature batch 13-17, F13 D11, contract C6).

CALLERS (A1)
    After a modes PUT, apply-to-type (once per updated component), a
    source-scope PUT, a rate-override PATCH, and every recompute in
    update_component.

STATUS
    Scaffold: the signature is the binding contract; the body is a no-op until
    the FMEDA task implements it. It is also a no-op, permanently, when the
    document has no stored sheet.
"""

from __future__ import annotations

from typing import Any


async def sync_component_rows(db: Any, document_id: str, component_id: str, *,
                              reason: str) -> None:
    """Re-sync the stored FMEDA rows of one component.

    `reason` names the trigger ("modes_put", "apply_to_type", "source_scope",
    "rate_override", "recompute", ...) for logging and the row audit.
    Currently a no-op (see the module docstring).
    """
    return None
