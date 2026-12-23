"""Information classification (marking) of exports: labelling, not access control (ADR-0050).

A project may carry a default marking (``projects.marking``, a key of the model's ``markings``) and the model may bind
an enum field of its item types to the levels (``semantics.marking_field``). What leaves the system as a file is stamped
with the *effective* marking — the highest of the project's default and the markings of the items in the file:

* the response header ``X-Ariadne-Marking`` (the level's key),
* a file-name prefix (``CONFIDENTIAL_...``), so a copy found elsewhere still says what it is,
* text inside the file where the format has a place for it (page header and footer, a manifest, document properties),
* an audit entry ``export.marked`` (who, what, which marking, how many items).

Nothing is stamped and nothing is audited while no marking applies: an unmarked project exports exactly as before.
The marking does not restrict who may read or export anything — roles do (docs/05).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from fastapi.responses import Response
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from almlight.modules.audit import service as audit
from almlight.modules.identity.models import User
from almlight.modules.items.models import Item, ItemVersion
from almlight.modules.projects.metamodel import MARKING_COLORS, MarkingDef
from almlight.modules.projects.models import Project

HEADER = "X-Ariadne-Marking"
AUDIT_EXPORT = "export.marked"
AUDIT_CHANGED = "project.marking_changed"
_KEY = re.compile(r"^[A-Z][A-Z0-9]{1,15}$")  # the shape of a project key (projects.service.PROJECT_KEY_RE)
ID_CHUNK = 5000  # ids per query: a long list never becomes one huge statement


@dataclass(frozen=True)
class Stamp:
    """The marking one file carries."""

    key: str
    label: str      # the level's label in the language of the export
    text: str       # the line for headers, footers and banners (the level's ``text``, else its label)
    color: str      # palette name
    hex: str        # what a PDF or a workbook paints
    rank: int       # position in the model's ascending order; the highest wins
    from_items: bool = False  # an item raised it above the project's default
    project: str | None = None  # the project whose model the level belongs to
    level: float = 0.0          # (rank + 1) / number of levels: how high it stands in its own model, 1.0 = the top
    english: str = ""           # the level's label in the source language (the audit trail is written in it)
    parts: tuple[Stamp, ...] = ()  # a file with content of several projects: the marking of each marked project

    @property
    def prefix(self) -> str:
        """File-name prefix: letters, digits and dashes, ending in an underscore, so a re-import still sees the same
        extension and nothing in the name needs quoting."""
        return self.key.upper().replace("_", "-") + "_"

    @property
    def header_value(self) -> str:
        """What the response header says: the level's key; for a file with content of several projects every marked
        project with its level (``A=internal, B=strictly_confidential``): levels of different models are never ranked
        against each other, so the header does not pretend one is the highest."""
        if self.parts:
            # a key that is not a project key (it cannot be created through the API) never reaches a header
            return ", ".join(f"{p.project if _KEY.fullmatch(p.project or '') else 'unknown'}={p.key}"
                             for p in self.parts)
        return self.key

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"key": self.key, "label": self.label, "text": self.text, "color": self.color,
                               "from_items": self.from_items}
        if self.parts:
            out["parts"] = [{"project": p.project, "key": p.key, "label": p.label} for p in self.parts]
        return out


# --- the model's levels ----------------------------------------------------------------------------------------------


def levels(project: Project) -> list[MarkingDef]:
    return list(project.model.markings)


def rank_of(project: Project, key: str | None) -> int:
    """Position of a level in the model (0 = lowest); -1 for no marking or a key the model does not know."""
    for n, m in enumerate(project.model.markings):
        if m.key == key:
            return n
    return -1


def _word(project: Project, text: str, locale: str | None) -> str:
    if not locale or locale == "en":
        return text
    return project.model.translations.get(locale, {}).get(text, text)


def stamp_of(project: Project, key: str | None, locale: str | None = None, *, from_items: bool = False) -> Stamp | None:
    """The stamp of a level key; ``None`` for no key. A key the model does not know (it cannot be set through the API;
    a value written some other way could be one) still stamps, as the model's highest level: failing closed, not open,
    and never with the stored text itself (it would reach a header and a file name)."""
    if not key:
        return None
    marks = project.model.markings
    if not marks:  # no levels at all: the content is marked, and that is all there is to say
        return Stamp(key="marked", label="Marked", text="Marked", color="gray", hex=MARKING_COLORS["gray"], rank=0,
                     from_items=from_items, project=project.key, level=1.0, english="Marked")
    n = rank_of(project, key)
    if n < 0:
        n = len(marks) - 1
    m = marks[n]
    label = _word(project, m.label, locale)
    return Stamp(key=m.key, label=label, text=_word(project, m.text, locale) if m.text else label, color=m.color,
                 hex=MARKING_COLORS[m.color], rank=n, from_items=from_items, project=project.key,
                 level=(n + 1) / len(marks), english=m.label)


def project_stamp(project: Project, locale: str | None = None) -> Stamp | None:
    """The stamp of the project's default marking."""
    return stamp_of(project, project.marking, locale)


# --- the highest marking of a set of items ---------------------------------------------------------------------------


def _bound_field(project: Project) -> tuple[str, list[str]] | None:
    field = project.model.semantics.marking_field
    keys = [m.key for m in project.model.markings]
    return (field, keys) if field and keys else None


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def highest_of_values(project: Project, values: Iterable[Any]) -> str | None:
    """The highest level among values read from item fields (for items already in memory: a document snapshot, the
    versions of an archive). A value that is set but is no level of the model counts as the model's highest level
    (fail closed); an empty value is no marking."""
    marks = project.model.markings
    best = -1
    for v in values:
        if _empty(v) or not marks:
            continue
        n = rank_of(project, v) if isinstance(v, str) else -1
        best = max(best, n if n >= 0 else len(marks) - 1)
    return marks[best].key if best >= 0 else None


def highest_item_key(db: Session, project: Project, *, ids: Sequence[uuid.UUID] | None = None,
                     type_keys: Sequence[str] | None = None, versions: bool = False) -> str | None:
    """The highest item marking in the project, in SQL over the model's option order: one aggregate per ``ID_CHUNK``
    ids (or one for the whole project when ``ids`` is None), never a row per item. ``versions=True`` looks at every
    version of the items, not only their head (an archive carries the whole history). Only items of this project count
    and deleted items do not."""
    bound = _bound_field(project)
    if bound is None or (ids is not None and not ids):
        return None
    field, keys = bound
    table = ItemVersion if versions else Item
    col = table.fields[field].astext
    # a known level has its position, an empty value none, and any other value that is set counts as the highest
    # level (fail closed): the same rule as ``highest_of_values``
    rank = case((col.is_(None), -1), (col.in_(["", "[]", "{}"]), -1), *[(col == k, n) for n, k in enumerate(keys)],
                else_=len(keys) - 1)
    holds = col.is_not(None)
    best: int | None = None
    for chunk in ([None] if ids is None else [ids[n:n + ID_CHUNK] for n in range(0, len(ids), ID_CHUNK)]):
        stmt = select(func.max(rank)).where(holds)
        if versions:
            stmt = stmt.join(Item, Item.id == ItemVersion.item_id).where(Item.project_id == project.id,
                                                                         Item.deleted_at.is_(None))
            if chunk is not None:
                stmt = stmt.where(ItemVersion.item_id.in_(chunk))
        else:
            stmt = stmt.where(Item.project_id == project.id, Item.deleted_at.is_(None))
            if chunk is not None:
                stmt = stmt.where(Item.id.in_(chunk))
        if type_keys is not None:
            stmt = stmt.where(Item.type_key.in_(list(type_keys)))
        got = db.execute(stmt).scalar()
        if got is not None and got >= 0:
            best = got if best is None else max(best, got)
    return keys[best] if best is not None else None


def _combine(project: Project, item_key: str | None, locale: str | None) -> Stamp | None:
    """The higher of the project's default and an item level, as a stamp."""
    def order(key: str) -> int:
        n = rank_of(project, key)
        return n if n >= 0 else len(project.model.markings)  # an unknown key counts as the highest

    default = project.marking
    top = max((k for k in (default, item_key) if k), key=order, default=None)
    if top is None:
        return None
    raised = bool(item_key) and (not default or order(item_key) > order(default))  # type: ignore[arg-type]
    return stamp_of(project, top, locale, from_items=raised and top == item_key)


def effective(db: Session, project: Project, *, ids: Sequence[uuid.UUID] | None = None,
              type_keys: Sequence[str] | None = None, versions: bool = False, values: Iterable[Any] | None = None,
              whole_project: bool = False, locale: str | None = None) -> Stamp | None:
    """The marking a file carries: the highest of the project's default and the items' values.

    Name the items by ``ids`` (a list of item ids; an empty list means none), by ``whole_project=True`` (optionally
    narrowed to ``type_keys``), or give their field values directly as ``values`` (items already in memory); ``ids``
    and ``values`` together count both. Without any of these only the project's default counts."""
    found: list[str | None] = []
    if values is not None:
        found.append(highest_of_values(project, values))
    if ids is not None or whole_project:
        found.append(highest_item_key(db, project, ids=None if whole_project else ids, type_keys=type_keys,
                                      versions=versions))
    item_key = max((k for k in found if k), key=lambda k: rank_of(project, k), default=None)
    return _combine(project, item_key, locale)


def of_snapshot(db: Session, project: Project, snap: Any, locale: str | None = None) -> Stamp | None:
    """The marking of a document snapshot, for this project's own items: see :func:`snapshot_marking`."""
    return snapshot_marking(db, project, snap, locale)[0]


def snapshot_marking(db: Session, project: Project, snap: Any, locale: str | None = None
                     ) -> tuple[Stamp | None, list[Share]]:
    """The marking of a document snapshot and what each project contributed to it.

    An older state (a baseline, a point in time) shows older values, but the file is given out *now*: the highest of the
    values as shown **and** the items' current values counts, so an item marked up since the baseline is not
    handed out under the old, lower marking (fail closed). Items of other projects that a link line names count with
    their own project's marking, default and current value."""
    field = project.model.semantics.marking_field
    nodes = [snap.root, *snap.walk()]
    shown = [n.fields_raw.get(field) for n in nodes] if field else []
    contents: list[tuple[Project, list[uuid.UUID]]] = [(project, [n.item_id for n in nodes])]
    foreign = [i for n in nodes for i in getattr(n, "foreign_links", ())]
    if foreign:
        contents += by_project(db, foreign, skip=project.id)
    return of_projects(db, project, contents, locale=locale, shown={project.id: shown})


def item_stamp(project: Project, item: Item, locale: str | None = None) -> Stamp | None:
    """The marking one item carries: the highest of the project's default and its own value."""
    field = project.model.semantics.marking_field
    return _combine(project, highest_of_values(project, [(item.fields or {}).get(field)] if field else []), locale)


# --- files with content of several projects ---------------------------------------------------------------------------


@dataclass
class Share:
    """What one project contributes to a file: how many of its items, and its own marking for them."""

    project: Project
    count: int = 0
    stamp: Stamp | None = None


def combine(home: Project, stamps: Iterable[Stamp | None]) -> Stamp | None:
    """The marking of a file from the stamps of the projects whose content it holds.

    Levels of different models cannot be ranked against each other (``internal`` of one model may stand above
    ``confidential`` of another), so nothing is lowered or averaged: the file names **every** marked project with its
    own level. Where only the exporting project is marked, its stamp is the file's stamp unchanged. Otherwise the
    stamp is a composite: the text lists each marked project (the one standing highest in its own model first, so a
    shortened band still shows it), the colour and the file-name prefix are that project's, the response header lists
    ``PROJECT=level`` for each. Of several stamps of one project the highest counts (one model: comparable)."""
    best: dict[str, Stamp] = {}
    for s in stamps:
        if s is None:
            continue
        key = s.project or home.key
        if key not in best or s.rank > best[key].rank:
            best[key] = s
    if not best:
        return None
    if list(best) == [home.key]:
        return best[home.key]
    ordered = sorted(best.values(), key=lambda s: (-s.level, s.project or ""))
    top = ordered[0]
    text = "; ".join(f"{p.project}: {p.text}" for p in ordered)
    return Stamp(key=top.key, label=text, text=text, color=top.color, hex=top.hex, rank=top.rank, level=top.level,
                 from_items=any(p.from_items for p in best.values()),
                 english="; ".join(f"{p.project}: {p.english or p.label}" for p in ordered),
                 parts=tuple(sorted(best.values(), key=lambda s: s.project or "")))


def by_project(db: Session, item_ids: Iterable[uuid.UUID], *, skip: uuid.UUID | None = None
               ) -> list[tuple[Project, list[uuid.UUID]]]:
    """Items grouped by their project (``skip``: a project to leave out). The caller has checked that the reader may
    read them: they are in the file already."""
    wanted = sorted({i for i in item_ids})
    groups: dict[uuid.UUID, list[uuid.UUID]] = {}
    for n in range(0, len(wanted), ID_CHUNK):
        for iid, pid in db.execute(select(Item.id, Item.project_id).where(
                Item.id.in_(wanted[n:n + ID_CHUNK]), Item.deleted_at.is_(None))).all():
            if pid != skip:
                groups.setdefault(pid, []).append(iid)
    projects = {p.id: p for p in db.execute(select(Project).where(Project.id.in_(list(groups)))).scalars()} \
        if groups else {}
    return [(projects[pid], ids) for pid, ids in groups.items() if pid in projects]


def by_refs(db: Session, home: Project, refs: Iterable[tuple[str | None, str]]
            ) -> list[tuple[Project, list[uuid.UUID]]]:
    """Items named by ``(project key, item key)`` (a project key of ``None`` is the exporting project) as the
    ``(project, item ids)`` groups :func:`of_projects` takes. The home project is always the first group, empty if
    nothing is named."""
    keys: dict[str, set[str]] = {home.key: set()}
    for pkey, ikey in refs:
        if ikey:
            keys.setdefault(pkey or home.key, set()).add(ikey)
    others = {p.key: p for p in db.execute(select(Project).where(Project.key.in_([k for k in keys if k != home.key])))
              .scalars()} if len(keys) > 1 else {}
    out: list[tuple[Project, list[uuid.UUID]]] = [(home, ids_for_keys(db, home, keys[home.key]))]
    for pkey, names in keys.items():
        if pkey != home.key and pkey in others:
            out.append((others[pkey], ids_for_keys(db, others[pkey], names)))
    return out


def of_projects(db: Session, home: Project, contents: Sequence[tuple[Project, Sequence[uuid.UUID]]], *,
                locale: str | None = None, shown: dict[uuid.UUID, Iterable[Any]] | None = None
                ) -> tuple[Stamp | None, list[Share]]:
    """The marking of a file that holds items of one or several projects, and each project's share of it.

    Every project is stamped from its own model and its own items (its default and the highest value of its items in
    the file); ``shown`` gives, per project id, field values already read from the file's content (a snapshot's older
    values). The exporting project always counts with its default, also when it contributes no item: the file is handed
    out from it. A project the file holds items of but that has no marking contributes no part, yet it still gets its
    share (and the audit entry)."""
    shares: dict[uuid.UUID, Share] = {home.id: Share(home)}
    for project, ids in contents:
        share = shares.setdefault(project.id, Share(project))
        share.count += len(ids)
        got = effective(db, project, ids=list(ids), values=(shown or {}).get(project.id), locale=locale)
        if got is not None and (share.stamp is None or got.rank > share.stamp.rank):
            share.stamp = got
    if shares[home.id].stamp is None:
        shares[home.id].stamp = project_stamp(home, locale)
    ordered = [shares[home.id], *(s for pid, s in shares.items() if pid != home.id)]
    return combine(home, (s.stamp for s in ordered)), ordered


def of_project_reaching(db: Session, home: Project, reached: Iterable[uuid.UUID], *, locale: str | None = None
                        ) -> tuple[Stamp | None, list[Share]]:
    """The marking of a file that holds the whole of ``home`` (the highest of its default and every item) and the
    items ``reached`` of other projects (which the caller has checked the reader may read): each project is stamped
    from its own model and items, and has its share."""
    _, shares = of_projects(db, home, by_project(db, reached, skip=home.id), locale=locale)
    top = effective(db, home, whole_project=True, locale=locale)
    if top is not None:
        shares[0].stamp = top
    shares[0].count = project_item_count(db, home)
    return combine(home, (s.stamp for s in shares)), shares


def merge_shares(home: Project, lists: Iterable[Sequence[Share]]) -> list[Share]:
    """The shares of several parts of one file (the documents of a collection) as one list: counts added, the highest
    stamp per project, the exporting project first."""
    merged: dict[uuid.UUID, Share] = {home.id: Share(home)}
    for shares in lists:
        for sh in shares:
            m = merged.setdefault(sh.project.id, Share(sh.project))
            m.count += sh.count
            if sh.stamp is not None and (m.stamp is None or sh.stamp.rank > m.stamp.rank):
                m.stamp = sh.stamp
    return [merged[home.id], *(m for pid, m in merged.items() if pid != home.id)]


# --- stamping a response -------------------------------------------------------------------------------------------


def headers(stamp: Stamp | None) -> dict[str, str]:
    return {HEADER: stamp.header_value} if stamp else {}


def marked_name(filename: str, stamp: Stamp | None) -> str:
    """The file name with the level as a prefix; unchanged when nothing is marked."""
    return stamp.prefix + filename if stamp else filename


def disposition(name: str, kind: str = "attachment") -> str:
    """``Content-Disposition`` for a file name. A name of plain printable ASCII is quoted as it always was; any other
    (a title in another script) gets an ASCII fallback and the real name as RFC 5987 ``filename*``, so a header is
    never refused for its characters."""
    plain = "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\' else "_" for ch in name)
    if plain == name:
        return f'{kind}; filename="{name}"'
    return f"{kind}; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"


def _export_entry(kind: str, key: str, count: int, own: Stamp | None) -> str:
    """The summary of an export entry: one project's own share and its own marking, nothing of any other project."""
    if own is None:
        return f"Exported {kind} of {key} ({count} items)"
    return f"Exported {kind} of {key} marked {own.english or own.label} ({count} items)"


def record_export(db: Session, actor: User, project: Project, stamp: Stamp | None, *, kind: str, count: int,
                  filename: str | None = None, related_ids: list[uuid.UUID] | None = None,
                  shares: Sequence[Share] = ()) -> None:
    """Audit that marked content was given out: ``export.marked`` with who (the actor), what (``kind``), which marking
    and how many items. Only when a marking applies; the caller commits.

    A file that holds items of other projects is audited in **each** of those projects too, so the owner of the content
    sees that it left. Every entry follows the redaction of other projects (ADR-0041, ADR-0050): it records only what
    its own project contributed (its item count and its own marking) and names no other project, no composite marking
    and no file name (the name carries the level of whichever project stands highest). A reader of one project never
    learns from its trail that another project exists or how it is marked."""
    if stamp is None:
        return
    others = [s for s in shares if s.project.id != project.id]
    if not others:  # the file holds this project's items only: the whole story is this project's own
        audit.record(db, actor=actor, action=AUDIT_EXPORT, entity_type="project", entity_id=project.id,
                     project_id=project.id, related_ids=related_ids,
                     summary=_export_entry(kind, project.key, count, stamp),
                     details={"kind": kind, "marking": stamp.header_value, "items": count,
                              "from_items": stamp.from_items, "filename": filename})
        return
    own = next((s for s in shares if s.project.id == project.id), None)
    for share in [own or Share(project, count=0, stamp=None), *others]:
        mine = share.stamp
        audit.record(db, actor=actor, action=AUDIT_EXPORT, entity_type="project", entity_id=share.project.id,
                     project_id=share.project.id,
                     related_ids=related_ids if share.project.id == project.id else None,
                     summary=_export_entry(kind, share.project.key, share.count, mine),
                     details={"kind": kind, "marking": mine.key if mine else None, "items": share.count,
                              "from_items": bool(mine and mine.from_items)})


def deliver(db: Session, project: Project, actor: User, content: bytes, filename: str, media_type: str, *,
            kind: str, stamp: Stamp | None, count: int = 0, extra: dict[str, str] | None = None,
            related_ids: list[uuid.UUID] | None = None, shares: Sequence[Share] = ()) -> Response:
    """A file download: with a marking the name gets the prefix, the response the header, and the audit an entry
    (committed here) in this project and in every other project whose items the file holds. Without a marking it is the
    plain attachment response it always was. The response is built first: a name or a header the server cannot send is
    an error before anything is written to the audit trail."""
    name = marked_name(filename, stamp)
    response = Response(content, media_type=media_type, headers={
        "Content-Disposition": disposition(name), **headers(stamp), **(extra or {})})
    record_export(db, actor, project, stamp, kind=kind, count=count, filename=name, related_ids=related_ids,
                  shares=shares)
    if stamp is not None:
        db.commit()
    return response


def highest_stamp(project: Project, stamps: Iterable[Stamp | None]) -> Stamp | None:
    """The highest of several stamps by their position in this project's model (a level this model does not know
    counts as the highest)."""
    best: Stamp | None = None
    for s in stamps:
        if s is not None and (best is None or s.rank > best.rank):
            best = s
    return best


def project_item_count(db: Session, project: Project) -> int:
    return db.execute(select(func.count()).select_from(Item).where(
        Item.project_id == project.id, Item.deleted_at.is_(None))).scalar_one()


def ids_for_keys(db: Session, project: Project, keys: Iterable[str]) -> list[uuid.UUID]:
    """Ids of the items of this project with these keys (keys of other projects, unknown ones and deleted items are
    skipped): for exports that know their items by key only."""
    wanted = sorted({k for k in keys if k})
    out: list[uuid.UUID] = []
    for n in range(0, len(wanted), ID_CHUNK):
        out += list(db.execute(select(Item.id).where(Item.project_id == project.id, Item.deleted_at.is_(None),
                                                     Item.key.in_(wanted[n:n + ID_CHUNK]))).scalars())
    return out


# --- stamps inside files ---------------------------------------------------------------------------------------------


def contrast(hex_color: str) -> str:
    """Black or white, whichever reads better on a band of this colour."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return "#000000" if 0.299 * r + 0.587 * g + 0.114 * b > 150 else "#FFFFFF"


def draw_band(canvas: Any, stamp: Stamp, x: float, y: float, width: float, height: float, font: str,
              size: float) -> None:
    """A coloured band with the marking centred in it (reportlab canvas, points)."""
    from reportlab.lib import colors

    canvas.saveState()
    canvas.setFillColor(colors.HexColor(stamp.hex))
    canvas.rect(x, y, width, height, stroke=0, fill=1)
    canvas.setFillColor(colors.HexColor(contrast(stamp.hex)))
    canvas.setFont(font, size)
    text = stamp.text
    while text and canvas.stringWidth(text, font, size) > width - 8:  # never wider than the band
        text = text[:-2].rstrip() + "…" if len(text) > 2 else ""
    canvas.drawCentredString(x + width / 2, y + (height - size) / 2 + size * 0.2, text)
    canvas.restoreState()


def draw_page_bands(canvas: Any, stamp: Stamp | None, font: str, page_w: float, page_h: float,
                    band: float = 17.0, size: float = 8.0) -> None:
    """The marking as a band across the top and the bottom edge of a PDF page (points)."""
    if stamp is None:
        return
    draw_band(canvas, stamp, 0, page_h - band, page_w, band, font, size)
    draw_band(canvas, stamp, 0, 0, page_w, band, font, size)


def stamp_workbook(wb: Any, stamp: Stamp | None) -> None:
    """The marking in the page header and footer of every sheet and in the workbook's category property. Never in a
    cell: the data a file is read back from stays as it is."""
    if stamp is None:
        return
    text = stamp.text.replace("&", "&&")
    for ws in wb.worksheets:
        for part in (ws.oddHeader, ws.oddFooter):
            part.center.text = text
            part.center.size = 10
            part.center.font = "Arial,Bold"
    wb.properties.category = stamp.text
