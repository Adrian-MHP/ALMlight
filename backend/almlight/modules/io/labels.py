"""Printable item labels: a PDF with one label per item - a QR code that opens the item, the key, the title, the type
and, if asked for, a few fields of the item (docs/12, "Item labels").

Physical things (samples, prototypes, fixtures, test rigs, spare parts) carry a printed label. The set of items comes
from a list of keys, from a query of the item list, or from the structure below a root (every element once). The
sheet layouts are the usual label stocks; the page of a roll layout is the label itself, so a label printer prints one
label per page.

Nothing is stored and nothing changes: printing is a read operation, so a viewer may print. The request is checked as
a whole before a page is drawn (an unknown key, too many labels or an unknown field refuses everything), and a line
of a structure that lies in a project the reader cannot read is neither printed nor mentioned.
"""

from __future__ import annotations

import io
import re
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core import i18n
from almlight.core.config import get_settings
from almlight.core.errors import ValidationFailed
from almlight.modules.identity.models import User
from almlight.modules.io import document_export
from almlight.modules.items import service as items_svc
from almlight.modules.items.bulk import Selection
from almlight.modules.items.models import Item
from almlight.modules.projects import marking
from almlight.modules.projects.marking import Stamp
from almlight.modules.projects.models import Project

MAX_LABELS = 1000
MAX_FIELDS = 3
MAX_KEYS_SHOWN = 10  # unknown keys named in the refusal
PRINTABLE_FIELD_TYPES = ("string", "integer", "number", "boolean", "date", "enum", "multienum", "tags", "url")
Layout = Literal["a4_3x8", "a4_2x5", "roll_62mm", "25x50"]
MM = 72 / 25.4  # points per millimetre
ELLIPSIS = "…"


@dataclass(frozen=True)
class Stock:
    """A label stock in millimetres. A sheet has ``cols x rows`` labels of ``width x height``, ``gap_x`` apart
    horizontally and none vertically, centred on the page; a roll (``cols = rows = 1``) has the label as its page."""

    name: str
    width: float
    height: float
    cols: int = 1
    rows: int = 1
    gap_x: float = 0.0
    key_pt: float = 10.0  # the size of the key; the other lines are ``text_pt``
    text_pt: float = 7.0
    margin: float = 2.0

    @property
    def per_page(self) -> int:
        return self.cols * self.rows

    @property
    def page(self) -> tuple[float, float]:
        if self.per_page == 1:
            return self.width, self.height
        return 210.0, 297.0  # A4


# The sizes are those of common label stocks; label stock varies, so the manual of the chapter lists them.
STOCKS: dict[str, Stock] = {
    "a4_3x8": Stock("a4_3x8", 63.5, 33.9, cols=3, rows=8, gap_x=2.5, key_pt=10, text_pt=7),    # 24 per A4 sheet
    "a4_2x5": Stock("a4_2x5", 99.1, 57.0, cols=2, rows=5, gap_x=2.5, key_pt=14, text_pt=9.5),  # 10 per A4 sheet
    "roll_62mm": Stock("roll_62mm", 62.0, 29.0, key_pt=11, text_pt=7.5),                       # roll, one per page
    "25x50": Stock("25x50", 50.0, 25.0, key_pt=8.5, text_pt=6, margin=1.5),                    # roll, one per page
}


class LabelRequest(BaseModel):
    """What to print: exactly one of ``keys``, ``query`` (query language of the item list) or ``bom_root``."""

    model_config = ConfigDict(extra="forbid")

    keys: list[str] | None = Field(default=None, description="Keys of items of this project")
    query: str | Selection | None = Field(default=None, description="Query language text, or the item list's filter "
                                          "{q, conditions, types, ql} (as in bulk edit)")
    bom_root: str | None = Field(default=None, description="Key of the root: it and every element below it, once")
    view: str | None = Field(default=None, description="With bom_root: the named structure view of the model")
    layout: Layout = "a4_3x8"
    fields: list[str] = Field(default_factory=list, description=f"Up to {MAX_FIELDS} field keys, one extra line each")


@dataclass(frozen=True)
class Label:
    key: str
    project: str
    title: str
    type_label: str
    lines: tuple[str, ...]  # the extra field lines, "Label: value"
    payload: str            # what the QR code encodes
    stamp: Stamp | None = None  # the information classification of the item (its project's default or its own value)


def qr_payload(project_key: str, item_key: str, home_key: str | None = None) -> str:
    """What the QR code of an item encodes: its address (``<public url>/p/<project>/items/<key>``) when the
    installation knows its public URL, else the key - ``PROJECT:KEY`` for an item of another project than the one
    printed from, as a link reference is written."""
    base = (get_settings().public_url or "").strip().rstrip("/")
    if base:
        return f"{base}/p/{project_key}/items/{item_key}"
    return item_key if home_key in (None, project_key) else f"{project_key}:{item_key}"


# --- which items --------------------------------------------------------------------------------------------------


def check_fields(project: Project, fields: list[str]) -> list[str]:
    """The extra field keys of the request, in order and once; each must be a printable field of the model."""
    keys = list(dict.fromkeys(f.strip() for f in fields if f and f.strip()))
    if len(keys) > MAX_FIELDS:
        raise ValidationFailed(f"A label shows at most {MAX_FIELDS} extra fields")
    known = {f.key: f for t in project.model.item_types for f in t.fields}
    for k in keys:
        if k not in known:
            raise ValidationFailed(f"Unknown field '{k}' in project {project.key}")
        if known[k].type not in PRINTABLE_FIELD_TYPES:
            raise ValidationFailed(f"Field '{k}' cannot be printed on a label (text, steps, diagrams, parameters and "
                                   "users are too long or not a plain value)")
    return keys


def _by_keys(db: Session, project: Project, keys: list[str]) -> list[Item]:
    wanted = list(dict.fromkeys(k.strip().upper() for k in keys if k and k.strip()))
    if not wanted:
        raise ValidationFailed("No items to print")
    if len(wanted) > MAX_LABELS:
        raise ValidationFailed(f"A request prints at most {MAX_LABELS} labels ({len(wanted)} given)")
    found = {i.key: i for i in db.execute(select(Item).where(
        Item.project_id == project.id, Item.key.in_(wanted), Item.deleted_at.is_(None))).scalars()}
    missing = [k for k in wanted if k not in found]
    if missing:  # the whole request is refused: no sheet with holes in it
        shown = ", ".join(missing[:MAX_KEYS_SHOWN]) + (" …" if len(missing) > MAX_KEYS_SHOWN else "")
        raise ValidationFailed(f"Unknown item keys: {shown} - nothing was printed")
    return [found[k] for k in wanted]


def _by_query(db: Session, project: Project, selection: str | Selection, user: User) -> list[Item]:
    from almlight.modules.items import query as item_query

    sel = Selection(ql=selection) if isinstance(selection, str) else selection
    conditions = item_query.parse_conditions(sel.conditions or [])
    text = sel.q
    if sel.ql:
        more_text, more = item_query.parse_query(project, sel.ql)
        text = " ".join(x for x in (text, more_text) if x) or None
        conditions += more
    query = items_svc.ItemQuery(q=text, types=sel.types, conditions=conditions or None, user_id=user.id, sort="key",
                                limit=MAX_LABELS + 1)
    rows, total = items_svc.query_items(db, project, query, max_limit=MAX_LABELS + 1)
    if total > MAX_LABELS:
        raise ValidationFailed(f"A request prints at most {MAX_LABELS} labels - the query selects {total}")
    if not rows:
        raise ValidationFailed("No items to print")
    return rows


def _by_structure(db: Session, project: Project, root_key: str, user: User, view: str | None) -> list[Item]:
    from almlight.modules.bom.router import bom_rows
    from almlight.modules.bom.views import resolve_view

    root = items_svc.get_item(db, project, root_key)
    rows = bom_rows(db, project, root, None, viewer=user, view=resolve_view(project, view))  # none given: default
    seen: set[tuple[str, str]] = {(project.key, root.key)}
    wanted: list[tuple[str, str]] = [(project.key, root.key)]
    for r in rows:
        if r.get("redacted") or not r.get("key"):
            continue  # a line of a project the reader cannot read: not printed, not counted, not named
        ref = (r["project"], r["key"])
        if ref not in seen:
            seen.add(ref)
            wanted.append(ref)
    if len(wanted) > MAX_LABELS:
        raise ValidationFailed(f"A request prints at most {MAX_LABELS} labels - the structure has {len(wanted)}")
    projects = {p.key: p for p in db.execute(select(Project).where(Project.key.in_({k for k, _ in wanted}))).scalars()}
    items: dict[tuple[str, str], Item] = {}
    for pkey, p in projects.items():
        keys = [k for pk, k in wanted if pk == pkey]
        for i in db.execute(select(Item).where(Item.project_id == p.id, Item.key.in_(keys),
                                               Item.deleted_at.is_(None))).scalars():
            items[(pkey, i.key)] = i
    return [items[ref] for ref in wanted if ref in items]


def select_items(db: Session, project: Project, user: User, req: LabelRequest) -> list[Item]:
    chosen = [n for n, v in (("keys", req.keys), ("query", req.query), ("bom_root", req.bom_root)) if v]
    if len(chosen) != 1:
        raise ValidationFailed("Give exactly one of keys, query or bom_root")
    if req.view and not req.bom_root:
        raise ValidationFailed("view belongs to bom_root")
    if req.keys:
        return _by_keys(db, project, req.keys)
    if req.query:
        return _by_query(db, project, req.query, user)
    if req.bom_root:
        return _by_structure(db, project, req.bom_root, user, req.view)
    raise ValidationFailed("No items to print")


# --- what is on a label -------------------------------------------------------------------------------------------


def _field_text(project: Project, item: Item, key: str, locale: str) -> str | None:
    t = project.model.item_type(item.type_key)
    f = t.field(key) if t else None
    value = item.fields.get(key)
    if f is None or value in (None, "", []):
        return None
    if isinstance(value, bool):
        return i18n.t(locale, "Yes" if value else "No")
    options = {o.key: i18n.label(project, o.label, locale) for o in f.options}
    parts = [str(options.get(v, v)) for v in (value if isinstance(value, list) else [value])]
    if isinstance(value, float) and value.is_integer():
        parts = [str(int(value))]
    text = ", ".join(parts).strip()
    return f"{i18n.label(project, f.label, locale)}: {text}" if text else None


def build_labels(db: Session, home: Project, items: list[Item], fields: list[str], locale: str) -> list[Label]:
    projects: dict[uuid.UUID, Project] = {home.id: home}
    out: list[Label] = []
    for item in items:
        if item.project_id not in projects:
            projects[item.project_id] = db.get(Project, item.project_id)
        p = projects[item.project_id]
        t = p.model.item_type(item.type_key)
        lines = tuple(x for x in (_field_text(p, item, k, locale) for k in fields) if x)
        out.append(Label(key=item.key, project=p.key, title=item.title,
                         type_label=i18n.label(p, t.label, locale) if t else item.type_key, lines=lines,
                         payload=qr_payload(p.key, item.key, home.key), stamp=marking.item_stamp(p, item, locale)))
    return out


# --- drawing ------------------------------------------------------------------------------------------------------


NARROWEST = 0.15  # em: no glyph of a label font is narrower on average, so more characters than this never fit


def _fits_chars(width: float, size: float, lines: int) -> int:
    """More characters than ``lines`` lines of ``width`` points can hold under any circumstances. A title is cut to this
    before it is measured: the cost of a label then depends on its size, not on what someone typed into the title."""
    return int(lines * width / (NARROWEST * size)) + 2


def _longest_prefix(text: str, font: str, size: float, width: float, tail: str = "") -> int:
    """The length of the longest prefix of ``text`` that, followed by ``tail``, is at most ``width`` points wide (by
    bisection: a handful of measurements instead of one per character)."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if stringWidth(text[:mid] + tail, font, size) <= width:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _short(text: str, font: str, size: float, width: float) -> str:
    """``text`` on one line of ``width`` points, cut with an ellipsis when it is longer."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    text = text[:_fits_chars(width, size, 1)]
    if stringWidth(text, font, size) <= width:
        return text
    return text[:_longest_prefix(text, font, size, width, ELLIPSIS)].rstrip() + ELLIPSIS


def _wrap(text: str, font: str, size: float, width: float, max_lines: int) -> list[str]:
    """``text`` on at most ``max_lines`` lines; what does not fit ends the last line with an ellipsis."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    text = re.sub(r"\s+", " ", text[:_fits_chars(width, size, max_lines + 1)]).strip()
    words = text.split(" ")
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if stringWidth(trial, font, size) <= width:
            current = trial
            continue
        if current:
            lines.append(current)
            current = ""
        while len(word) > 1 and stringWidth(word, font, size) > width:  # a word longer than the line is broken
            cut = max(1, _longest_prefix(word, font, size, width))
            lines.append(word[:cut])
            word = word[cut:]
            if len(lines) > max_lines:
                break  # what is left only ends in the ellipsis
        current = word
        if len(lines) > max_lines:
            break  # the rest only ends in the ellipsis
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        kept = lines[:max_lines]
        kept[-1] = _short(kept[-1] + " " + " ".join(lines[max_lines:]), font, size, width)
        return kept
    return lines


def _draw_qr(c: Any, payload: str, x: float, y: float, size: float) -> None:
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing

    widget = QrCodeWidget(payload, barLevel="M", barBorder=2)
    x0, y0, x1, y1 = widget.getBounds()
    d = Drawing(size, size, transform=[size / (x1 - x0), 0, 0, size / (y1 - y0), 0, 0])
    d.add(widget)
    renderPDF.draw(d, c, x, y)


def _draw_label(c: Any, label: Label, stock: Stock, x: float, y: float, fonts: dict[str, str]) -> None:
    """One label with its lower left corner at (x, y), in points."""
    w, h, m = stock.width * MM, stock.height * MM, stock.margin * MM
    strip = 0.0
    if label.stamp is not None:  # a marking band along the lower edge; the rest of the label is above it
        strip = stock.text_pt * 1.5
        marking.draw_band(c, label.stamp, x, y, w, strip, fonts["text"], stock.text_pt * 0.9)
        y, h = y + strip, h - strip
    qr = min(h - 2 * m, w * 0.45)
    _draw_qr(c, label.payload, x + m, y + (h - qr) / 2, qr)
    left = x + m + qr + 2 * MM
    width = x + w - m - left
    key_pt, pt = stock.key_pt, stock.text_pt
    leading = pt * 1.2
    top = y + h - m
    c.setFillGray(0)
    c.setFont(fonts["key"], key_pt)
    c.drawString(left, top - key_pt * 0.85, _short(label.key, fonts["key"], key_pt, width))
    free = int((h - 2 * m - key_pt * 1.25) // leading)  # the lines of body text that fit under the key
    extra = list(label.lines)
    while extra and free < 2 + len(extra):  # the title and the type go first
        extra.pop()
    title_lines = max(1, min(3, free - 1 - len(extra)))
    body = [(t, fonts["text"], 0.0) for t in _wrap(label.title, fonts["text"], pt, width, title_lines)]
    body.append((_short(label.type_label, fonts["text"], pt, width), fonts["text"], 0.4))
    body += [(_short(t, fonts["text"], pt, width), fonts["text"], 0.0) for t in extra]
    cursor = top - key_pt * 1.25
    for text, font, grey in body:
        cursor -= leading
        c.setFont(font, pt)
        c.setFillGray(grey)
        c.drawString(left, cursor + pt * 0.25, text)


def render_pdf(labels: list[Label], layout: str) -> bytes:
    """The labels in the layout of a label stock, ``per_page`` to a page, the first at the top left."""
    from reportlab.pdfgen.canvas import Canvas

    stock = STOCKS[layout]
    document_export._register_fonts()  # DejaVu when installed (umlauts, units); the PDF core fonts otherwise
    fonts = {"key": "Helvetica-Bold", "text": document_export._FONT["regular"]}  # keys are plain ASCII
    page_w, page_h = (v * MM for v in stock.page)
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=(page_w, page_h))
    c.setTitle("Labels")
    c.setCreator("Ariadne")
    w, h = stock.width * MM, stock.height * MM
    left = (page_w - (stock.cols * w + (stock.cols - 1) * stock.gap_x * MM)) / 2
    top = (page_h + stock.rows * h) / 2
    for n, label in enumerate(labels):
        slot = n % stock.per_page
        if n and slot == 0:
            c.showPage()
        col, row = slot % stock.cols, slot // stock.cols
        _draw_label(c, label, stock, left + col * (w + stock.gap_x * MM), top - (row + 1) * h, fonts)
    c.showPage()
    c.save()
    return buf.getvalue()
