from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from .models import AuditEvent, User


def write_audit(
    db: Session,
    actor: User | None,
    action: str,
    target_type: str,
    target_id: str | int = "",
    detail: dict[str, Any] | None = None,
) -> AuditEvent:
    ev = AuditEvent(
        actor_id=actor.id if actor else None,
        actor_name=actor.display_name if actor else "system",
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        detail_json=json.dumps(detail or {}, ensure_ascii=False),
    )
    db.add(ev)
    return ev
