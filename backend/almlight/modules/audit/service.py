from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from almlight.core import events
from almlight.core.db import utcnow
from almlight.modules.audit.models import AuditEntry
from almlight.modules.identity.models import User
from almlight.modules.projects.access import Viewer, may_read, project_keys, projects_of
from almlight.modules.projects.models import Project

GENESIS_HASH = "0" * 64
# Serialises audit writers so the hash chain stays linear. Held until the transaction ends.
_AUDIT_LOCK_KEY = 7_311_000_001


def jsonable(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(v) for v in value]
    return value


def _entry_hash(e: AuditEntry) -> str:
    canonical = json.dumps(
        {
            "ts": e.ts.astimezone(UTC).isoformat(),
            "actor_id": str(e.actor_id) if e.actor_id else None,
            "actor_name": e.actor_name,
            "action": e.action,
            "project_id": str(e.project_id) if e.project_id else None,
            "entity_type": e.entity_type,
            "entity_id": e.entity_id,
            "summary": e.summary,
            "details": e.details,
            "related_ids": sorted(str(r) for r in e.related_ids),
            "prev_hash": e.prev_hash,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record(
    db: Session,
    *,
    actor: User | None,
    action: str,
    entity_type: str,
    entity_id: Any,
    summary: str,
    project_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
    related_ids: list[uuid.UUID] | None = None,
    actor_name: str | None = None,
    related_projects: dict[uuid.UUID, uuid.UUID] | None = None,
) -> AuditEntry:
    """Append an entry. ``related_projects`` (item id -> project id) is for callers that know in which projects the
    related items lie (a link: both ends); otherwise they are looked up — before the lock that serialises the chain is
    taken, never under it."""
    related = list(dict.fromkeys(related_ids or []))
    foreign = foreign_items(db, project_id=project_id, entity_type=entity_type, entity_id=entity_id,
                            related_ids=related, known=related_projects)  # computed once; the notifications reuse it
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _AUDIT_LOCK_KEY})
    prev = db.execute(select(AuditEntry.hash).order_by(AuditEntry.id.desc()).limit(1)).scalar()
    entry = AuditEntry(
        ts=utcnow(),
        actor_id=actor.id if actor else None,
        actor_name=actor_name or (actor.username if actor else "system"),
        action=action,
        project_id=project_id,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        summary=summary,
        details=jsonable(details or {}),
        related_ids=related,
        prev_hash=prev or GENESIS_HASH,
    )
    entry.hash = _entry_hash(entry)
    db.add(entry)
    db.flush()
    live_summary, live_related = summary, [str(r) for r in entry.related_ids]
    if foreign:  # the push goes to the whole project room: it must not name an item of another project
        live_summary = generic_summary(action)
        live_related = [str(r) for r in entry.related_ids if r not in foreign]
    events.record(db, {"type": "change", "id": entry.id, "project_id": str(project_id) if project_id else None,
                       "action": action, "entity_type": entity_type, "entity_id": entry.entity_id,
                       "summary": live_summary, "actor": entry.actor_name, "actor_id": str(actor.id) if actor else None,
                       "related_ids": live_related, "ts": entry.ts.isoformat()})
    from almlight.modules.notifications.service import on_audit

    on_audit(db, entry, actor, foreign)
    return entry


LINK_CHANGED = "A link to another project changed"
CHANGE_ELSEWHERE = "A change involving another project"


def generic_summary(action: str) -> str:
    """What a push or a notification says about an entry that names an item of a project the reader cannot read."""
    return LINK_CHANGED if action.startswith("link.") else CHANGE_ELSEWHERE


def foreign_items(db: Session, *, project_id: uuid.UUID | None, entity_type: str, entity_id: Any,
                  related_ids: list[uuid.UUID], known: dict[uuid.UUID, uuid.UUID] | None = None
                  ) -> dict[uuid.UUID, uuid.UUID]:
    """The related items that lie in another project than the entry (item id -> project id): the far end of a
    cross-project link, an item a change order touched in another project, … ``known`` (item id -> project id) saves the
    lookup; without it there is one query, and none for an entry about one item only (related to itself)."""
    if not related_ids or project_id is None:
        return {}
    if known is None:
        if entity_type == "item" and [str(r) for r in related_ids] == [str(entity_id)]:
            return {}
        known = projects_of(db, related_ids)
    return {i: p for i, p in known.items() if i in related_ids and p != project_id}


def hidden_projects(db: Session, entries: list[AuditEntry], *, viewer: Viewer, home: Project | None = None
                    ) -> dict[int, uuid.UUID]:
    """Entries that reach into a project ``viewer`` cannot read -> the id of that project.

    The trail is append-only, so what a cross-project link wrote into it (``A-1 verifies B-7``) stays as written;
    what a reader gets is decided when it is shown: the entry's own project, or the project of any item it relates
    to, must be readable, else :func:`redacted_entry` stands in for it (docs/09)."""
    project_of = projects_of(db, {r for e in entries for r in e.related_ids or []})
    out: dict[int, uuid.UUID] = {}
    for e in entries:
        reached = [e.project_id] if e.project_id else []
        reached += [project_of[r] for r in e.related_ids or [] if r in project_of]
        hidden = next((p for p in reached if not may_read(db, viewer, p, home)), None)
        if hidden is not None:
            out[e.id] = hidden
    return out


def redacted_entry(db: Session, entry: AuditEntry, project_id: uuid.UUID, locale: str | None) -> dict[str, Any]:
    """An audit entry that must not be shown: that something changed, when, and in which project — nothing else."""
    from almlight.core import i18n

    key = project_keys(db, [project_id]).get(project_id, "")
    return {"id": entry.id, "ts": entry.ts.isoformat(), "actor": None, "action": entry.action, "entity_type": None,
            "entity_id": None, "summary": i18n.t(locale, "Change involving project {project}, which you cannot read",
                                                 project=key),
            "details": {}, "hash": None, "redacted": True, "project": key}


def verify_chain(db: Session) -> dict[str, Any]:
    """Recompute every hash in order. Returns the first broken entry, if any."""
    prev = GENESIS_HASH
    checked = 0
    for entry in db.execute(select(AuditEntry).order_by(AuditEntry.id)).scalars():
        checked += 1
        if entry.prev_hash != prev or _entry_hash(entry) != entry.hash:
            return {"ok": False, "checked": checked, "first_broken_id": entry.id}
        prev = entry.hash
    return {"ok": True, "checked": checked, "first_broken_id": None}
