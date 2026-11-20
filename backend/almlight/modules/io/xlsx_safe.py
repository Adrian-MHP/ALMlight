"""Safe reading and writing of spreadsheet and CSV files that come from outside.

Shared by the generic item import, the test-case exchange and the offline results import:

* ``check_xlsx`` refuses zip bombs before openpyxl sees the file (member count, uncompressed size, compression ratio);
  entities in the XML parts are refused by openpyxl through ``defusedxml``.
* ``sheet_rows`` reads a worksheet row by row and stops after a run of empty rows: openpyxl pads a sheet to its
  *declared* dimension, so a tiny file can claim a million rows.
* ``read_csv`` decodes UTF-8 (with or without BOM), else cp1252 (what German Excel writes as "CSV") and finds the
  delimiter (``,`` ``;`` or tab) from the header line.
* ``escape_cell`` / ``unescape_cell`` make text that starts with ``= + - @`` (or a tab / carriage return) harmless in a
  spreadsheet, and give it back exactly on import: ``unescape_cell(escape_cell(x)) == x`` for any text.

Every refusal is a ``ValidationFailed`` with a machine readable ``details.reason``.
"""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from typing import Any

from openpyxl import load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

from almlight.core.errors import ValidationFailed

DANGEROUS = ("=", "+", "-", "@", "\t", "\r")
MAX_CELL = 32000  # Excel holds at most 32 767 characters in a cell
MAX_ZIP_MEMBERS = 200
MAX_UNCOMPRESSED = 200 * 1024 * 1024
MAX_RATIO = 200
MAX_EMPTY_RUN = 10_000  # consecutive empty rows after which a sheet counts as finished (see sheet_rows)
MAX_COLUMNS = 200
csv.field_size_limit(4_000_000)  # a CSV cell is not cut on export: the reader must take what a text field can hold
SPREADSHEET_EXT = (".xlsx", ".xlsm")


def refuse(reason: str, message: str, **details: Any) -> ValidationFailed:
    return ValidationFailed(message, {"reason": reason, **details})


# --- formula safety -------------------------------------------------------------------------------------------------


CUT_MARKER = "[cut]"  # what an export appends where it had to cut a text at Excel's cell limit


def is_cut(value: Any) -> bool:
    """A text that an export cut at the cell limit (it ends with the marker and is as long as a cut cell is). Importing
    it would shorten the item, so the importers refuse it."""
    return isinstance(value, str) and value.endswith(CUT_MARKER) and len(value) >= MAX_CELL - 1


def escape_formula(value: Any) -> Any:
    """Formula safety, for CSV and Excel: text starting with ``= + - @`` or a tab / carriage return gets a leading
    apostrophe; text that already starts with apostrophes followed by such a character gets one more (so that
    ``unescape_cell`` is exact); control characters Excel cannot store are dropped. Numbers, booleans and ``None``
    pass unchanged. Never shortens a text (a CSV has no cell limit)."""
    if not isinstance(value, str):
        return value
    value = ILLEGAL_CHARACTERS_RE.sub("", value)
    if value.startswith(DANGEROUS) or (value.startswith("'") and value.lstrip("'").startswith(DANGEROUS)):
        return "'" + value
    return value


def cut_cell(value: Any) -> Any:
    """Excel only: a text longer than a cell holds is cut and ends with ``[cut]`` (visible; the importers refuse such a
    cell, so an item is never silently shortened)."""
    if isinstance(value, str):
        value = ILLEGAL_CHARACTERS_RE.sub("", value)
        if len(value) > MAX_CELL:
            return value[:MAX_CELL - len(CUT_MARKER)] + CUT_MARKER
    return value


def escape_cell(value: Any) -> Any:
    """An Excel cell: formula-safe (``escape_formula``) and cut at the cell limit (``cut_cell``)."""
    return escape_formula(cut_cell(value))


def unescape_cell(value: Any) -> Any:
    """The reverse of ``escape_cell``: removes exactly one leading apostrophe when the text behind the apostrophes
    starts with a dangerous character. Any other text is returned as it is."""
    if isinstance(value, str) and value.startswith("'") and value.lstrip("'").startswith(DANGEROUS):
        return value[1:]
    return value


# --- file kind ------------------------------------------------------------------------------------------------------


def detect_format(filename: str, content: bytes) -> str:
    """``xlsx``, ``csv`` or ``json`` by extension, checked against the content (zip magic / opening brace)."""
    name = (filename or "").lower()
    kind = "xlsx" if name.endswith(SPREADSHEET_EXT) else "csv" if name.endswith((".csv", ".txt")) \
        else "json" if name.endswith(".json") else ""
    if not kind:
        raise refuse("wrong_format", "Only .xlsx, .csv or .json files can be imported here")
    if kind == "xlsx" and not content.startswith(b"PK"):
        raise refuse("wrong_format", "The file is not an Excel workbook (.xlsx)")
    if kind == "json" and not content.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"{"):
        raise refuse("wrong_format", "The file is not a JSON object")
    return kind


# --- xlsx -----------------------------------------------------------------------------------------------------------


def check_xlsx(content: bytes) -> None:
    """Refuse what is no zip, has too many parts, would unpack to too much or compresses suspiciously well."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
        infos = zf.infolist()
    except (zipfile.BadZipFile, OSError, ValueError, EOFError):
        raise refuse("unreadable_file", "Cannot read the Excel file") from None
    if len(infos) > MAX_ZIP_MEMBERS:
        raise refuse("unreadable_file", "The Excel file has too many parts")
    total = sum(i.file_size for i in infos)
    packed = sum(i.compress_size for i in infos) or 1
    if total > MAX_UNCOMPRESSED or total / packed > MAX_RATIO or any(
            i.file_size > 1_000_000 and i.file_size / max(i.compress_size, 1) > MAX_RATIO for i in infos):
        raise refuse("unreadable_file", "The Excel file unpacks to an unreasonable size")
    for info in infos:  # a workbook never declares entities: refuse a DOCTYPE before any XML parser sees the part
        if info.filename.lower().endswith((".xml", ".rels", ".vml")):
            _check_xml_part(zf, info)


_WIDE_BOMS = (b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00")  # UTF-16 / UTF-32


def _check_xml_part(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> None:
    """Refuse an XML part that is not plain UTF-8 / ASCII (a UTF-16 / UTF-32 part hides its DOCTYPE from a byte
    search) or that declares a DOCTYPE or an ENTITY anywhere: the whole part is scanned, in chunks with an overlap."""
    needles = (b"<!doctype", b"<!entity")
    try:
        with zf.open(info) as part:
            tail = b""
            first = True
            while chunk := part.read(1 << 16):
                if first:
                    first = False
                    if chunk.startswith(_WIDE_BOMS) or b"\x00" in chunk[:4]:
                        raise refuse("unreadable_file", "The Excel file has a part in an unsupported encoding")
                window = (tail + chunk).lower()
                if any(n in window for n in needles):
                    raise refuse("unreadable_file", "The Excel file contains an XML declaration that is not allowed")
                tail = window[-16:]
    except (zipfile.BadZipFile, OSError, ValueError, EOFError, NotImplementedError, RuntimeError):
        raise refuse("unreadable_file", "Cannot read the Excel file") from None


def open_workbook(content: bytes) -> Any:
    """A read-only workbook of cached values (formulas are never evaluated), after the zip checks."""
    check_xlsx(content)
    try:
        return load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 — bad XML, entities (defusedxml), missing parts
        raise refuse("unreadable_file", "Cannot read the Excel file") from None


GAP_WARNING = "rows_after_gap_not_read"


def sheet_rows(ws: Any, *, max_rows: int, notes: dict[str, Any] | None = None) -> list[tuple[int, list[Any]]]:
    """The non-empty rows of a worksheet as ``(row number, values)``; text cells are unescaped. Stops after
    ``MAX_EMPTY_RUN`` empty rows in a row (openpyxl pads a sheet to its *declared* size, so a tiny file can claim a
    million rows); more than ``max_rows`` non-empty rows is refused. When reading stopped early although the sheet
    declares more rows, ``notes[GAP_WARNING] = {"after_row": last row read, "sheet_rows": declared rows}``: the
    importers show it, so data behind a huge gap is never lost without a word."""
    out: list[tuple[int, list[Any]]] = []
    empty = 0
    last = 0
    stopped = False
    try:
        for n, values in enumerate(ws.iter_rows(values_only=True, max_col=MAX_COLUMNS), start=1):
            if values is None or all(v is None or (isinstance(v, str) and not v.strip()) for v in values):
                empty += 1
                if empty >= MAX_EMPTY_RUN:
                    stopped = True
                    break
                continue
            empty = 0
            last = n
            if len(out) > max_rows:
                raise refuse("too_many_rows", f"At most {max_rows} rows per import")
            out.append((n, [unescape_cell(v) for v in values]))
        declared = getattr(ws, "max_row", None)
        if stopped and notes is not None and isinstance(declared, int) and declared > last + empty:
            notes[GAP_WARNING] = {"after_row": last, "sheet_rows": declared}
    except ValidationFailed:
        raise
    except Exception:  # noqa: BLE001
        raise refuse("unreadable_file", "Cannot read the Excel file") from None
    return out


def sheet_by_name(wb: Any, name: str) -> Any | None:
    """The worksheet with this name (case-insensitive), else ``None``."""
    for ws in wb.worksheets:
        if ws.title.strip().lower() == name.lower():
            return ws
    return None


# --- csv ------------------------------------------------------------------------------------------------------------


def decode_text(content: bytes) -> str:
    """UTF-8 (BOM allowed), else cp1252; NUL characters are dropped (the database cannot store them)."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = content.decode("cp1252")
        except UnicodeDecodeError:
            raise refuse("unreadable_file", "Cannot read the file: unknown character encoding") from None
    return text.replace("\x00", "")


def sniff_delimiter(text: str) -> str:
    """The delimiter of a CSV file: the one that occurs most in the header line (``,`` when none does)."""
    head = text.lstrip("\r\n").split("\n", 1)[0]
    best, count = ",", 0
    for d in (",", ";", "\t"):
        if head.count(d) > count:
            best, count = d, head.count(d)
    return best


def read_csv(content: bytes, *, max_rows: int) -> list[tuple[int, list[str]]]:
    """All non-empty records of a CSV file as ``(record number, cells)``, the header first (record 1); text cells are
    unescaped. More than ``max_rows`` data records is refused."""
    text = decode_text(content)
    out: list[tuple[int, list[str]]] = []
    try:
        for n, cells in enumerate(csv.reader(io.StringIO(text), delimiter=sniff_delimiter(text)), start=1):
            if not any(c.strip() for c in cells):
                continue
            if len(out) > max_rows:  # header + max_rows data records
                raise refuse("too_many_rows", f"At most {max_rows} rows per import")
            out.append((n, [unescape_cell(c) for c in cells]))
    except csv.Error:
        raise refuse("unreadable_file", "Cannot read the CSV file") from None
    return out


# --- numbers and text -----------------------------------------------------------------------------------------------

_NUMBER = re.compile(r"[+-]?(\d+([.,]\d*)?|[.,]\d+)([eE][+-]?\d+)?")


def parse_decimal(value: Any) -> float | None:
    """A number from an Excel cell or a CSV text (decimal comma accepted); ``None`` when it is none (also for text,
    booleans, NaN, infinity and an integer too big for a float)."""
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, (int, float)):
            number = float(value)
        elif isinstance(value, str) and _NUMBER.fullmatch(value.strip()):
            number = float(value.strip().replace(",", "."))
        else:
            return None
    except (OverflowError, ValueError):
        return None
    return number if number == number and number not in (float("inf"), float("-inf")) else None


def clean_text(value: Any) -> str:
    """Text of a cell as the application stores it: no NUL, line breaks as ``\\n``, surrounding space removed."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n").strip()


# --- json -----------------------------------------------------------------------------------------------------------

MAX_JSON_NODES = 1_000_000  # objects and arrays in one JSON file


def load_json(content: bytes | str, *, max_nodes: int = MAX_JSON_NODES) -> Any:
    """The JSON document of an uploaded file. ``NaN`` / ``Infinity`` are refused, and so is a file with more objects and
    arrays than ``max_nodes`` (counted on the raw text: a 20 MB file of ``[]`` would otherwise build millions of lists).
    Raises ``ValueError`` for anything unreadable (nesting too deep included) and ``ValidationFailed`` (reason
    ``json_too_complex``) for the cap."""
    count = (content.count(b"[") + content.count(b"{")) if isinstance(content, bytes) \
        else (content.count("[") + content.count("{"))
    if count > max_nodes:
        raise ValidationFailed(f"The JSON file is too complex (more than {max_nodes} objects and arrays)",
                               {"reason": "json_too_complex"})

    def refuse_constant(constant: str) -> Any:
        raise ValueError(f"{constant} is not a JSON value")

    try:
        return json.loads(content, parse_constant=refuse_constant)
    except RecursionError:
        raise ValueError("nested too deeply") from None


def add_notes(result: dict[str, Any], notes: dict[str, Any]) -> dict[str, Any]:
    """Put the reader's notes into an importer's response: the warning code in ``warnings`` and the detail under its
    own key (``rows_after_gap_not_read: {after_row, sheet_rows}``)."""
    if notes:
        result["warnings"] = sorted(set(result.get("warnings", [])) | set(notes))
        result.update(notes)
    return result
