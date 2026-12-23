"""SysML v2 API (OMG Systems Modeling API and Services) — SysON, Cameo/MagicDraw with SysML v2, and other servers.

Reads the latest commit of a project: requirement, concern, part, action, interface, port, use case and verification
definitions and usages with their names, short names (requirement ids), texts and documentation; satisfy relations
(``SatisfyRequirementUsage``), part decomposition (part owned by a part) and sub-requirements. Elements are
identified by their element id; the short name (requirement id) is offered to the pipeline as the id by which an
item that already exists in the project can be recognised (see ``pipeline.find_matches``).

Collections are read page by page as the API specification defines: the request carries ``page[size]``, and the
response names the next page in a ``Link`` header (``rel="next"``). A server that does not page simply answers with
everything in one response. Large models are cached for an hour so that the preview and the import read the model
once.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from almlight.core.config import get_settings
from almlight.core.errors import ValidationFailed
from almlight.modules.connectors.base import ExtModel, ExtObject, ExtRelation, Suggestion, clean_text
from almlight.modules.projects.models import Project

SYSTEM = "sysml"
KEEP = {"RequirementDefinition", "RequirementUsage", "ConcernDefinition", "ConcernUsage", "PartDefinition",
        "PartUsage", "ActionDefinition", "ActionUsage", "InterfaceDefinition", "InterfaceUsage", "PortDefinition",
        "UseCaseDefinition", "UseCaseUsage", "VerificationCaseDefinition", "VerificationCaseUsage"}
CACHE_SECONDS = 3600
PAGE_SIZE = 500            # asked for with page[size]; a server may answer with fewer per page
MAX_PAGES = 5000           # hard stop against a server whose paging never ends
READ_TIMEOUT = 600.0       # seconds without an answer; large models take minutes on some servers
MAX_SECONDS = 1800.0       # the whole read of one server (all pages together)
MAX_BYTES = 256 * 2**20    # everything one read may receive, after decompression (the largest model seen: 15 MB)
MAX_RECORDS = 500_000      # records (elements, commits, projects) one read may receive
DEFAULT_LINK = "{base}/api/rest/projects/{project}/commits/{commit}/elements/{element}"
PLACEHOLDERS = ("{base}", "{project}", "{commit}", "{element}")


def check_base(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    try:
        u = urlparse(url)
    except ValueError:  # e.g. an IPv6 address that is never closed
        raise ValidationFailed(
            "Enter the base URL of the SysML v2 server, e.g. http://host.docker.internal:8080") from None
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValidationFailed("Enter the base URL of the SysML v2 server, e.g. http://host.docker.internal:8080")
    if u.username or u.password:
        raise ValidationFailed("Do not put a user name or password into the URL; use the token field")
    if u.query or u.fragment:
        raise ValidationFailed("Enter the base URL of the SysML v2 server without parameters")
    if _origin(url) is None:  # a port that is no number or out of range
        raise ValidationFailed("Enter the base URL of the SysML v2 server, e.g. http://host.docker.internal:8080")
    return url


def check_link_template(template: str | None) -> str | None:
    """The link every imported item gets back to its element. ``None``/empty: the API's own element URL."""
    template = (template or "").strip()
    if not template:
        return None
    probe = render_link(template, "http://server", "p", "c", "e")
    problem = ValidationFailed("The element link must be an http(s) address built from {base}, {project}, "
                               "{commit} and {element}")
    try:
        u = urlparse(probe)
        port = u.port  # raises for a port that is no number
    except ValueError:
        raise problem from None
    del port
    if len(template) > 500 or u.scheme not in ("http", "https") or not u.hostname or "{" in probe or "}" in probe:
        raise problem
    return template


def render_link(template: str | None, base: str, project_id: str, commit: str, element: str) -> str:
    out = template or DEFAULT_LINK
    # plain replacement, not str.format: the template comes from a user
    for token, value in zip(PLACEHOLDERS, (base, project_id, commit, element), strict=True):
        out = out.replace(token, value)
    return out


def _client(token: str | None) -> httpx.Client:
    headers = {"Accept": "application/json", "User-Agent": "Ariadne-ALM"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.Client(timeout=httpx.Timeout(READ_TIMEOUT, connect=10.0), headers=headers, follow_redirects=False)


class _Budget:
    """What one read of a server may use in total, across all its pages: time, bytes and records."""

    def __init__(self) -> None:
        self.deadline = time.monotonic() + MAX_SECONDS
        self.bytes = 0
        self.records = 0

    def left(self) -> float:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise ValidationFailed(f"The SysML v2 server did not finish within {int(MAX_SECONDS)} seconds")
        return remaining


def _origin(url: str) -> tuple[str, str, int] | None:
    """Scheme, host and port of an address; ``None`` when it cannot be read (a hostile one is never "the same")."""
    try:
        u = urlparse(url)
        return u.scheme, (u.hostname or "").lower(), u.port or (443 if u.scheme == "https" else 80)
    except ValueError:
        return None


def _request(client: httpx.Client, url: str, params: dict[str, Any] | None,
             budget: _Budget) -> tuple[httpx.Response, bytes]:
    """One GET, read in pieces so that the size, the total time and a slow trickle are held to the budget."""
    path = urlparse(url).path
    allowed = min(READ_TIMEOUT, budget.left())  # no read may outlast what is left of the whole
    timeout = httpx.Timeout(allowed, connect=10.0)
    try:
        with client.stream("GET", url, params=params, timeout=timeout) as resp:
            if resp.status_code in (401, 403):
                raise ValidationFailed(f"The SysML v2 server refused access ({resp.status_code}); check the token")
            if resp.status_code != 200:
                raise ValidationFailed(f"The SysML v2 server answered {resp.status_code} for {path}")
            pieces = []
            for piece in resp.iter_bytes():  # decoded: a compressed answer counts by what it expands to
                budget.bytes += len(piece)
                if budget.bytes > MAX_BYTES:
                    raise ValidationFailed(f"The SysML v2 server sent more than {MAX_BYTES // 2**20} MB; "
                                           "refusing to read more")
                budget.left()
                pieces.append(piece)
            return resp, b"".join(pieces)
    except httpx.TimeoutException:
        if allowed < READ_TIMEOUT:  # it was the deadline of the whole read that ran out
            raise ValidationFailed(f"The SysML v2 server did not finish within {int(MAX_SECONDS)} seconds") from None
        raise ValidationFailed(f"The SysML v2 server did not answer within {int(READ_TIMEOUT)} seconds") from None
    except httpx.HTTPError as exc:
        raise ValidationFailed(f"The SysML v2 server is not reachable: {type(exc).__name__}") from None


def _json(body: bytes) -> Any:
    try:
        return json.loads(body)
    except ValueError:
        raise ValidationFailed("The SysML v2 server did not answer with JSON") from None


def _get_all(client: httpx.Client, url: str, base: str, budget: _Budget) -> list[Any]:
    """Every record of a collection endpoint, following ``Link: <…>; rel="next"`` from page to page.

    The next address must stay on the server the user configured (it is requested with the same token). The read
    ends with an error when the paging cannot finish (an address asked for twice, a next page without new records,
    more pages than any model needs) or when the server exceeds the budget (bytes, records, time).
    """
    out: list[Any] = []
    asked: set[str] = set()
    ids: set[str] = set()
    target, params = url, {"page[size]": PAGE_SIZE}
    for _ in range(MAX_PAGES):
        resp, body = _request(client, target, params, budget)
        asked.add(str(resp.url))
        page = _json(body)
        if not isinstance(page, list):
            raise ValidationFailed(f"The SysML v2 server answered with an unexpected structure for "
                                   f"{urlparse(url).path}")
        fresh = [r for r in page if not (isinstance(r, dict) and isinstance(r.get("@id"), str) and r["@id"] in ids)]
        ids.update(r["@id"] for r in fresh if isinstance(r, dict) and isinstance(r.get("@id"), str))
        out.extend(fresh)
        budget.records += len(page)
        if budget.records > MAX_RECORDS:
            raise ValidationFailed(f"The SysML v2 server has more than {MAX_RECORDS} elements; refusing to read "
                                   "them all")
        nxt = (resp.links.get("next") or {}).get("url")
        if not nxt:
            return out
        try:
            target, params = urljoin(str(resp.url), nxt), None
        except ValueError:  # an address that cannot even be put together is not one of the server's
            raise ValidationFailed("The SysML v2 server pointed to another server for the next page; "
                                   "not followed") from None
        origin = _origin(target)
        if origin is None or origin != _origin(base):
            raise ValidationFailed("The SysML v2 server pointed to another server for the next page; not followed")
        if target in asked or not fresh:
            raise ValidationFailed("The paging of the SysML v2 server does not advance")
    raise ValidationFailed(f"The SysML v2 server has more than {MAX_PAGES} pages; refusing to read them all")


def list_projects(base: str, token: str | None) -> list[dict[str, Any]]:
    base = check_base(base)
    with _client(token) as client:
        data = _get_all(client, f"{base}/api/rest/projects", base, _Budget())
    return [{"id": p.get("@id"), "name": p.get("name"), "description": p.get("description")}
            for p in data if isinstance(p, dict) and p.get("@id")]


def _cache_file(base: str, project_id: str, commit: str, owner: str, token: str | None) -> Path:
    """One file per server, model, commit, Ariadne project and token: what one project may read, another is not
    handed from the cache (the server decides afresh what a token may see)."""
    who = hashlib.sha256((token or "").encode()).hexdigest()
    key = hashlib.sha1(f"{base}|{project_id}|{commit}|{owner}|{who}".encode()).hexdigest()
    return get_settings().data_dir / "connector-cache" / f"sysml-{key}.json"


def _cached(cache: Path) -> list[dict[str, Any]] | None:
    """The cached elements when they are fresh and readable; a damaged file counts as no cache."""
    try:
        if time.time() - cache.stat().st_mtime >= CACHE_SECONDS:
            return None
        data = json.loads(cache.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, list) else None


def fetch(base: str, project_id: str, token: str | None, refresh: bool = False, *,
          owner: str) -> tuple[list[dict[str, Any]], str, str]:
    """All elements of the latest commit (cached per Ariadne project ``owner``).

    Returns (elements, project name, commit id)."""
    base = check_base(base)
    budget = _Budget()
    with _client(token) as client:
        projects = {p.get("@id"): p for p in _get_all(client, f"{base}/api/rest/projects", base, budget)
                    if isinstance(p, dict)}
        if project_id not in projects:
            raise ValidationFailed("The SysML v2 project does not exist on the server")
        commits = [c for c in _get_all(client, f"{base}/api/rest/projects/{project_id}/commits", base, budget)
                   if isinstance(c, dict) and c.get("@id")]
        if not commits:
            raise ValidationFailed("The SysML v2 project has no commits")
        commit = sorted(commits, key=lambda c: str(c.get("created") or ""))[-1]["@id"]
        cache = _cache_file(base, project_id, commit, owner, token)
        elements = None if refresh else _cached(cache)
        if elements is None:
            elements = _get_all(client, f"{base}/api/rest/projects/{project_id}/commits/{commit}/elements", base,
                                budget)
            cache.parent.mkdir(parents=True, exist_ok=True)
            # whole file or none: a reader never sees half. The temporary name is unique per call: two reads of the
            # same model at the same time (one worker, two requests) must not write into, or move, each other's file
            part = cache.with_name(f"{cache.name}.{uuid.uuid4().hex}.part")
            try:
                part.write_text(json.dumps(elements))
                part.replace(cache)
            finally:
                part.unlink(missing_ok=True)
    return elements, projects[project_id].get("name") or project_id, commit


def to_model(elements: list[dict[str, Any]], base: str, project_id: str, project_name: str, *, commit: str = "",
             link_template: str | None = None) -> ExtModel:
    elements_in = elements
    usable = [e for e in elements_in if isinstance(e, dict) and isinstance(e.get("@id"), str) and e["@id"]]
    by_id: dict[str, dict[str, Any]] = {}
    for e in usable:
        by_id.setdefault(e["@id"], e)
    elements = list(by_id.values())  # a server may repeat an element on two pages; it counts once
    model = ExtModel(system=SYSTEM, source=f"{project_name} ({urlparse(base).netloc})")
    if len(usable) < len(elements_in):
        model.warnings.append(f"{len(elements_in) - len(usable)} SysML v2 records without an element id were ignored")

    def ref(v: Any) -> str | None:
        return v.get("@id") if isinstance(v, dict) else None

    def text_of(e: dict[str, Any]) -> str:
        parts = [t for t in (e.get("text") or []) if isinstance(t, str) and t.strip()] \
            if isinstance(e.get("text"), list) else []
        if not parts:
            for d in e.get("documentation") or []:
                body = (by_id.get(ref(d)) or {}).get("body")  # type: ignore[arg-type]
                if isinstance(body, str) and body.strip():
                    parts.append(body)
        return clean_text("\n\n".join(parts))

    kept: set[str] = set()
    for e in elements:
        t = e.get("@type")
        if not isinstance(t, str) or t not in KEEP:
            continue
        text = text_of(e)
        name = e.get("declaredName") or e.get("name") or e.get("reqId") or e.get("declaredShortName")
        if not name or not isinstance(name, str):
            if not text:
                continue  # anonymous structural usage
            name = text.split("\n")[0][:80]
        short = e.get("reqId") or e.get("declaredShortName")
        short = short.strip() if isinstance(short, str) and short.strip() else None
        qualified = e.get("qualifiedName") if isinstance(e.get("qualifiedName"), str) else ""
        fields = {k: v for k, v in (("id", short), ("qualified_name", qualified)) if v}
        path = qualified.split("::")[:-1]
        model.objects.append(ExtObject(
            ext_id=e["@id"], kind=t, name=f"{short} {name}" if short and short not in name else name, text=text,
            fields=fields, parent=ref(e.get("owner")), path=path, match_id=short,
            url=render_link(link_template, base, project_id, commit, e["@id"])))
        kept.add(e["@id"])
    for e in elements:
        t, owner = e.get("@type"), ref(e.get("owner"))
        if t == "SatisfyRequirementUsage":
            req = ref(e.get("satisfiedRequirement"))
            by = ref(e.get("satisfyingFeature")) or owner
            if req in kept and by in kept:
                model.relations.append(ExtRelation(kind="satisfy", source=by, target=req, ext_id=e.get("@id")))  # type: ignore[arg-type]
        elif e.get("@id") in kept and owner in kept:
            parent_type = by_id[owner].get("@type", "")  # type: ignore[index]
            if t in ("PartUsage", "PartDefinition") and parent_type.startswith("Part"):
                model.relations.append(ExtRelation(kind="part of", source=e["@id"], target=owner))  # type: ignore[arg-type]
            elif t.startswith("Requirement") and parent_type.startswith("Requirement"):  # type: ignore[union-attr]
                model.relations.append(ExtRelation(kind="subrequirement of", source=e["@id"], target=owner))  # type: ignore[arg-type]
    return model


def suggestion(project: Project, model: ExtModel) -> Suggestion:
    has = lambda key: key if project.model.item_type(key) is not None else None  # noqa: E731
    types = {}
    for kind in {o.kind for o in model.objects}:
        if kind.startswith(("Requirement", "Concern")):
            types[kind] = has("system_requirement")
        elif kind.startswith("Part"):
            types[kind] = has("system_element")
        elif kind.startswith("Action"):
            types[kind] = has("function")
        elif kind.startswith(("Interface", "Port")):
            types[kind] = has("interface")
        elif kind.startswith("UseCase"):
            types[kind] = has("stakeholder_requirement")
        elif kind.startswith("VerificationCase"):
            types[kind] = has("test_case")
    return Suggestion(types=types, relations={"satisfy": "satisfies", "part of": "contains:reverse",
                                              "subrequirement of": "derives_from"})
