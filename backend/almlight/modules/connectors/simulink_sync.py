"""Simulink connector service: per-project configuration, model lines, synchronisation, cleanup and look-up.

A *model line* is one model file on one branch of a repository connected on the Code page ("models/cruise.slx on
main"). A sync reads the model, its link set and the requirement sets it links to **at the commit the branch points
to** and runs them through the connector pipeline: model elements become surrogate items (identity: line + SID),
requirement links become links, requirements of Simulink requirement sets that are not Ariadne items become items.

Version-aware, as Polarion's connector since R26.12:

* every surrogate version is written with the change note ``Simulink import (<path> @ <branch> <commit>)``; its
  external reference records the commit it was last read at (``seen``) and the commit its content last changed in
  (``changed_in``), and its link opens the model file at that commit — never at a moving branch head;
* each branch is a line of its own, so ``main`` and ``release/2.0`` have their own surrogates and links;
* a line can be paired with a document branch of Ariadne: keys found in the model then resolve to the branch copies
  of the requirements (Polarion moves the links of a branched document the same way).

Per project (manager): lines, scope, the mapping of element kinds and Simulink link types, the protected workflow
states — a surrogate in one of them is never updated, re-linked or deleted by a sync — and whether elements that
left the model are deleted. Links that came from the model follow it: a link removed in Simulink is removed here.
"""

from __future__ import annotations

import hashlib
import posixpath
import re
import uuid
from typing import Any
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core.db import utcnow
from almlight.core.errors import DomainError, NotFound, ValidationFailed
from almlight.modules.audit import service as audit
from almlight.modules.branches.models import Branch, BranchItem
from almlight.modules.connectors import pipeline
from almlight.modules.connectors import simulink as sl
from almlight.modules.identity.models import User
from almlight.modules.integrations.models import ExternalRef, IntegrationSetting
from almlight.modules.items import service as items_svc
from almlight.modules.items.lifecycle import is_frozen
from almlight.modules.items.models import Item
from almlight.modules.links import service as links_svc
from almlight.modules.links.models import Link
from almlight.modules.projects.models import Project
from almlight.modules.vcs import git
from almlight.modules.vcs import service as vcs
from almlight.modules.vcs.models import Repository

SYSTEM = sl.SYSTEM
MAX_LINES = 50
MAX_MODEL = 100 * 1024 * 1024
MAX_SIDE_FILE = 20 * 1024 * 1024
MAX_REQSETS = 50
BRANCH_RE = re.compile(r"^(?!-)(?!.*\.\.)[^\s~^:?*\[\\]{1,255}$")
LINE_ID_RE = re.compile(r"^[a-z0-9]{8}$")


# --- configuration ----------------------------------------------------------------------------------------------


def _setting(db: Session, project: Project, *, lock: bool = False) -> IntegrationSetting | None:
    stmt = select(IntegrationSetting).where(IntegrationSetting.project_id == project.id,
                                            IntegrationSetting.system == SYSTEM)
    return db.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()


def _states(project: Project) -> dict[str, str]:
    out: dict[str, str] = {}
    for wf in project.model.workflows:
        for s in wf.states:
            out.setdefault(s.key, s.label)
    return out


def settings_out(db: Session, project: Project) -> dict[str, Any]:
    s = _setting(db, project)
    cfg = s.settings if s else {}
    repos = {str(r.id): r.name for r in db.execute(select(Repository).where(
        Repository.project_id == project.id)).scalars()}
    branches = {str(b.id): b.name for b in db.execute(select(Branch).where(Branch.project_id == project.id)).scalars()}
    lines = [{**ln, "repository": repos.get(ln.get("repository_id") or ""),
              "document_branch": branches.get(ln.get("document_branch_id") or "")} for ln in cfg.get("lines", [])]
    default = sl.suggestion(project, sl.ExtModel(system=SYSTEM, source=""))
    return {"configured": s is not None, "lines": lines, "scope": cfg.get("scope", "structure"),
            "protected_states": cfg.get("protected_states", []), "cleanup": bool(cfg.get("cleanup", False)),
            "mapping": cfg.get("mapping", {"types": {}, "relations": {}}),
            "suggestion": {"types": default.types, "relations": default.relations},
            "kinds": sl.ELEMENT_KINDS + sl.REQUIREMENT_KINDS, "link_kinds": sl.LINK_KINDS,
            "states": [{"key": k, "label": v} for k, v in _states(project).items()],
            "releases": list(sl.RELEASES), "scopes": list(sl.SCOPES)}


def _check_mapping(project: Project, mapping: Any) -> dict[str, dict[str, str]]:
    if not isinstance(mapping, dict) or set(mapping) - {"types", "relations"}:
        raise ValidationFailed('mapping must be {"types": {...}, "relations": {...}}')
    types, relations = mapping.get("types") or {}, mapping.get("relations") or {}
    if not isinstance(types, dict) or not isinstance(relations, dict):
        raise ValidationFailed('mapping must be {"types": {...}, "relations": {...}}')
    kinds = set(sl.ELEMENT_KINDS + sl.REQUIREMENT_KINDS)
    for kind, target in types.items():
        if kind not in kinds:
            raise ValidationFailed(f"Unknown Simulink element kind '{kind}'")
        if target != "skip" and project.model.item_type(str(target)) is None:
            raise ValidationFailed(f"Unknown item type '{target}' for '{kind}'")
    for kind, target in relations.items():
        if not isinstance(kind, str) or not 0 < len(kind) <= 60:
            raise ValidationFailed(f"Unknown Simulink link type '{kind}'")
        if target != "skip" and project.model.link_type(str(target).split(":")[0]) is None:
            raise ValidationFailed(f"Unknown link type '{target}' for '{kind}'")
    return {"types": {k: str(v) for k, v in types.items()}, "relations": {k: str(v) for k, v in relations.items()}}


def configure(db: Session, project: Project, actor: User, body: dict[str, Any]) -> dict[str, Any]:
    """Store the project's Simulink configuration (validated as a whole)."""
    s = _setting(db, project, lock=True)
    old = {ln["id"]: ln for ln in (s.settings.get("lines", []) if s else [])}
    raw_lines = body.get("lines") or []
    if len(raw_lines) > MAX_LINES:
        raise ValidationFailed(f"At most {MAX_LINES} model lines per project")
    lines, names = [], set()
    for raw in raw_lines:
        name = (raw.get("name") or "").strip()
        if not name or len(name) > 100:
            raise ValidationFailed("Give each model line a name (at most 100 characters)")
        if name.lower() in names:
            raise ValidationFailed(f"Two model lines are named '{name}'")
        names.add(name.lower())
        repo = vcs.get_repo(db, project, raw.get("repository_id") or "")
        path = git._clean_path(raw.get("path") or "")
        if not path.lower().endswith(".slx"):
            raise ValidationFailed("The model path must name a .slx file in the repository, e.g. models/cruise.slx")
        branch = (raw.get("branch") or "").strip() or None
        if branch is not None and not BRANCH_RE.match(branch):
            raise ValidationFailed(f"'{branch}' is not a valid branch name")
        doc_branch = raw.get("document_branch_id") or None
        if doc_branch is not None:
            try:
                bid = uuid.UUID(str(doc_branch))
            except ValueError:
                raise NotFound("Document branch not found") from None
            found = db.get(Branch, bid)
            if found is None or found.project_id != project.id:
                raise NotFound("Document branch not found")
            doc_branch = str(bid)
        line_id = raw.get("id") if raw.get("id") in old else uuid.uuid4().hex[:8]
        line = {"id": line_id, "name": name, "repository_id": str(repo.id), "path": path, "branch": branch,
                "document_branch_id": doc_branch}
        if line_id in old and "last" in old[line_id]:
            line["last"] = old[line_id]["last"]
        lines.append(line)
    scope = body.get("scope") or "structure"
    if scope not in sl.SCOPES:
        raise ValidationFailed(f"Unknown scope '{scope}' — choose structure, linked or all")
    states = _states(project)
    protected = []
    for st in body.get("protected_states") or []:
        if st not in states:
            raise ValidationFailed(f"Unknown workflow state '{st}'")
        if st not in protected:
            protected.append(st)
    settings = {"lines": lines, "scope": scope, "protected_states": protected,
                "cleanup": bool(body.get("cleanup", False)),
                "mapping": _check_mapping(project, body.get("mapping") or {})}
    if s is None:
        s = IntegrationSetting(project_id=project.id, system=SYSTEM, enabled=True, secret="", settings=settings)
        db.add(s)
    else:
        s.settings = settings
    audit.record(db, actor=actor, action="connector.configured", entity_type="project", entity_id=project.id,
                 project_id=project.id, summary=f"Configured the Simulink connector of {project.key}: "
                 f"{len(lines)} model line(s)",
                 details={"lines": [{k: ln[k] for k in ("name", "path", "branch")} for ln in lines],
                          "scope": scope, "protected_states": protected})
    db.flush()
    return settings_out(db, project)


# --- reading a line from Git ----------------------------------------------------------------------------------


def _side_files(mirror: Any, sha: str, path: str) -> tuple[sl.LinkSet | None, dict[str, sl.ReqSet], list[str]]:
    """The link set next to the model and the requirement sets it links to (found next to the model, else anywhere
    in the commit by file name)."""
    folder, base = posixpath.split(path)
    stem = sl.file_stem(base)
    warnings: list[str] = []
    linkset = None
    for name in (f"{stem}~mdl.slmx", f"{stem}.slmx"):
        data = git.read_file(mirror, sha, posixpath.join(folder, name), MAX_SIDE_FILE)
        if data is not None:
            linkset = sl.read_linkset(data, name)
            break
    reqsets: dict[str, sl.ReqSet] = {}
    if linkset is None:
        return None, reqsets, warnings
    wanted = sorted({sl.file_stem(lk.artifact) for lk in linkset.links if lk.domain == "linktype_rmi_slreq"})
    files: list[str] | None = None
    for rs_name in wanted[:MAX_REQSETS]:
        candidate = posixpath.join(folder, f"{rs_name}.slreqx")
        data = git.read_file(mirror, sha, candidate, MAX_SIDE_FILE)
        if data is None:
            files = files if files is not None else git.list_files(mirror, sha)
            hits = sorted((p for p in files if posixpath.basename(p) == f"{rs_name}.slreqx"),
                          key=lambda p: (not p.startswith(folder), len(p)))
            if hits:
                candidate, data = hits[0], git.read_file(mirror, sha, hits[0], MAX_SIDE_FILE)
        if data is None:
            warnings.append(f"Requirement set {rs_name}.slreqx is not in the repository — its links are not read")
            continue
        reqsets[rs_name] = sl.read_reqset(data, posixpath.basename(candidate))
    return linkset, reqsets, warnings


def _known_keys(db: Session, project: Project, linkset: sl.LinkSet | None,
                reqsets: dict[str, sl.ReqSet]) -> set[str]:
    """The item keys of this project that the link set or requirement sets name."""
    candidates = sorted(sl.key_candidates(linkset, reqsets))
    found: set[str] = set()
    for chunk in [candidates[i:i + 500] for i in range(0, len(candidates), 500)]:
        found.update(db.execute(select(Item.key).where(Item.project_id == project.id, Item.key.in_(chunk),
                                                       Item.deleted_at.is_(None))).scalars())
    return found


def get_line(db: Session, project: Project, line_id: str) -> tuple[IntegrationSetting, dict[str, Any]]:
    s = _setting(db, project, lock=True)
    line = next((ln for ln in (s.settings.get("lines", []) if s else []) if ln["id"] == line_id), None)
    if s is None or line is None:
        raise NotFound("Model line not found")
    return s, line


def sync_line(db: Session, project: Project, actor: User, line_id: str, *, dry_run: bool = True,
              mapping: dict[str, Any] | None = None, fetch: bool = False,
              cleanup: bool | None = None) -> dict[str, Any]:
    s, line = get_line(db, project, line_id)
    repo = vcs.get_repo(db, project, line["repository_id"])
    if fetch:
        fetched = vcs.sync(db, repo)
        if not fetched.get("ok"):
            raise ValidationFailed(f"Fetching {repo.name} failed: {fetched.get('error')}")
    mirror = vcs.ready_mirror(repo)
    branch = line.get("branch") or repo.default_branch or "HEAD"
    sha = git.resolve(mirror, branch)
    path = line["path"]
    data = git.read_file(mirror, sha, path, MAX_MODEL)
    if data is None:
        raise ValidationFailed(f"{path} does not exist on {branch} of {repo.name}")
    model = sl.read_model(data, posixpath.basename(path))
    linkset, reqsets, side_warnings = _side_files(mirror, sha, path)
    url = vcs.web_link(repo, "file", sha, path) or \
        f"/p/{project.key}/code?repo={repo.id}&tab=files&path={quote(path)}&ref={sha}"
    branch_key = hashlib.sha1(f"{repo.id}|{branch}".encode()).hexdigest()[:12]
    built = sl.to_model(model, linkset, reqsets, line=line["id"], branch_key=branch_key,
                        source=f"{path} @ {branch} {sha[:10]}", scope=s.settings.get("scope", "structure"),
                        url=url, ref_data={"repository": str(repo.id), "branch": branch, "path": path,
                                           "release": model.release},
                        known_keys=_known_keys(db, project, linkset, reqsets))
    built.model.warnings.extend(side_warnings)
    result = _run(db, project, actor, built, s, line["id"], rev=sha, dry_run=dry_run, mapping=mapping,
                  cleanup=cleanup, document_branch=line.get("document_branch_id"))
    result.update({"line": {k: line.get(k) for k in ("id", "name", "path")}, "branch": branch, "commit": sha,
                   "release": model.release})
    if result["applied"]:
        lines = [dict(ln) for ln in s.settings.get("lines", [])]
        for ln in lines:
            if ln["id"] == line["id"]:
                ln["last"] = {"commit": sha, "branch": branch, "release": model.release, "at": utcnow().isoformat(),
                              "by": actor.username, **{k: result["summary"].get(k, 0) for k in
                                                       ("created", "updated", "unchanged", "removed", "links")}}
        s.settings = {**s.settings, "lines": lines}
    return result


def import_files(db: Session, project: Project, actor: User, files: list[tuple[str, bytes]], *,
                 dry_run: bool = True, mapping: dict[str, Any] | None = None,
                 cleanup: bool | None = None) -> dict[str, Any]:
    """A model uploaded by hand (with its link set and requirement sets), for models outside a repository."""
    models = [(n, d) for n, d in files if n.lower().endswith((".slx", ".mdl"))]
    if len(models) != 1:
        raise ValidationFailed("Upload exactly one model (.slx), optionally with its link set (.slmx) and "
                               "requirement sets (.slreqx)")
    name, data = models[0]
    model = sl.read_model(data, name)
    linksets = [sl.read_linkset(d, n) for n, d in files if n.lower().endswith(".slmx")]
    linkset = next((ls for ls in linksets if ls.model in (None, model.name)), None)
    reqsets = {}
    for n, d in files:
        if n.lower().endswith(".slreqx"):
            rs = sl.read_reqset(d, n)
            reqsets[rs.name] = rs
    s = _setting(db, project, lock=True)
    line_id = f"file-{model.name}"[:80]
    built = sl.to_model(model, linkset, reqsets, line=line_id, branch_key="file", source=name,
                        scope=(s.settings.get("scope") if s else None) or "structure",
                        ref_data={"file": name, "release": model.release},
                        known_keys=_known_keys(db, project, linkset, reqsets))
    if linksets and linkset is None:
        built.model.warnings.append(f"The link set does not belong to {model.name} — links not read")
    rev = hashlib.sha1(data).hexdigest()[:12]
    result = _run(db, project, actor, built, s, line_id, rev=rev, dry_run=dry_run, mapping=mapping,
                  cleanup=cleanup, document_branch=None)
    result.update({"line": {"id": line_id, "name": model.name, "path": name}, "commit": None,
                   "release": model.release})
    return result


# --- the run --------------------------------------------------------------------------------------------------


def _relations_map(project: Project, built: sl.Built, mapping: dict[str, Any]) -> dict[str, str | None]:
    suggested = sl.suggestion(project, built.model).relations
    chosen = {}
    for kind in {r.kind for r in built.model.relations}:
        value = (mapping.get("relations") or {}).get(kind, suggested.get(kind))
        chosen[kind] = None if value in (None, "skip") or project.model.link_type(str(value).split(":")[0]) \
            is None else str(value)
    return chosen


def _resolve_keys(db: Session, project: Project, built: sl.Built, document_branch: str | None) -> dict[str, Item]:
    """Items named by key in the model's links; with a paired document branch, the branch copy where one exists.
    Keys that are no item of this project are reported and dropped."""
    keys = sorted({r.target[4:] for r in built.model.relations if r.target.startswith("key:")})
    found: dict[str, Item] = {}
    for chunk in [keys[i:i + 500] for i in range(0, len(keys), 500)]:
        for item in db.execute(select(Item).where(Item.project_id == project.id, Item.key.in_(chunk),
                                                  Item.deleted_at.is_(None))).scalars():
            found[item.key] = item
    if document_branch and found:
        copies = dict(db.execute(select(BranchItem.source_item_id, BranchItem.branch_item_id).where(
            BranchItem.branch_id == uuid.UUID(document_branch),
            BranchItem.source_item_id.in_([i.id for i in found.values()]))).all())
        for key, item in list(found.items()):
            copy = db.get(Item, copies[item.id]) if item.id in copies else None
            if copy is not None and copy.deleted_at is None:
                found[key] = copy
    missing = [k for k in keys if k not in found]
    built.unresolved.extend(missing)
    kept = []
    for rel in built.model.relations:
        if rel.target.startswith("key:"):
            item = found.get(rel.target[4:])
            if item is None:
                continue
            rel.target = f"key:{item.key}"
        kept.append(rel)
    built.model.relations = kept
    return {k: i for k, i in found.items()} | {i.key: i for i in found.values()}


def _run(db: Session, project: Project, actor: User, built: sl.Built, s: IntegrationSetting | None, line_id: str, *,
         rev: str, dry_run: bool, mapping: dict[str, Any] | None, cleanup: bool | None,
         document_branch: str | None) -> dict[str, Any]:
    cfg = s.settings if s else {}
    stored = cfg.get("mapping") or {}
    given = _check_mapping(project, mapping or {})
    merged = {"types": {**stored.get("types", {}), **given["types"]},
              "relations": {**stored.get("relations", {}), **given["relations"]}}
    protected = frozenset(cfg.get("protected_states", []))
    do_cleanup = bool(cfg.get("cleanup", False)) if cleanup is None else cleanup
    by_key = _resolve_keys(db, project, built, document_branch)
    rel_of = _relations_map(project, built, merged)
    prefix = f"{line_id}/"
    refs_before = {r.external_id: r for r in db.execute(select(ExternalRef).where(
        ExternalRef.project_id == project.id, ExternalRef.system == SYSTEM, ExternalRef.kind == "element",
        ExternalRef.external_id.startswith(prefix, autoescape=True))).scalars()}
    before = {ext: (r.data.get("hash"), r.data.get("links", []), r.data.get("changed_in"))
              for ext, r in refs_before.items()}
    # the pipeline refreshes the address of an unchanged element (so that a new SysML link template arrives); a
    # surrogate's link must keep opening the model at the commit its content last changed in
    url_before = {ext: r.url for ext, r in refs_before.items()}
    present = {o.ext_id for o in built.model.objects}
    ref_data_of = {o.ext_id: o.ref_data for o in built.model.objects}

    def finish(item_of: dict[str, Item], actions: dict[str, int], warnings: list[str],
               protected_ids: set[uuid.UUID]) -> None:
        now = utcnow().isoformat()
        refs = {r.external_id: r for r in db.execute(select(ExternalRef).where(
            ExternalRef.project_id == project.id, ExternalRef.system == SYSTEM, ExternalRef.kind == "element",
            ExternalRef.external_id.startswith(prefix, autoescape=True))).scalars()}
        # links that come from the model, per source item
        desired: dict[uuid.UUID, set[tuple[str, str]]] = {}
        for rel in built.model.relations:
            link = rel_of.get(rel.kind)
            if not link:
                continue
            link_type, _, direction = link.partition(":")
            src = item_of.get(rel.source)
            tgt = by_key.get(rel.target[4:]) if rel.target.startswith("key:") else item_of.get(rel.target)
            if src is None or tgt is None:
                continue
            if direction == "reverse":
                src, tgt = tgt, src
            desired.setdefault(src.id, set()).add((link_type, str(tgt.id)))
        # the links that exist: only those are recorded as the model's (one the template refused is not)
        live: set[tuple[uuid.UUID, str, str]] = set()
        ids = [i.id for i in item_of.values()]
        for chunk in (ids[n:n + 1000] for n in range(0, len(ids), 1000)):
            live.update((s, t, str(g)) for t, s, g in db.execute(select(
                Link.type_key, Link.source_id, Link.target_id).where(Link.source_id.in_(chunk),
                                                                     Link.deleted_at.is_(None))).all())
        actions.setdefault("links_removed", 0)
        for ext_id, item in item_of.items():
            ref = refs.get(ext_id)
            if ref is None or not ext_id.startswith(prefix):
                continue
            old_hash, prev_links, changed_in = before.get(ext_id, (None, [], None))
            data = {**ref.data, **ref_data_of.get(ext_id, {})}   # release, branch, path of this read
            data.update({"seen": rev, "seen_at": now,
                         "changed_in": rev if old_hash != data.get("hash") or not changed_in else changed_in})
            previous = {(t, i) for t, i in prev_links}
            current = desired.get(item.id, set())
            if item.id in protected_ids:
                data["links"] = sorted([t, i] for t, i in previous)
            else:
                owned = {(t, i) for t, i in current if (item.id, t, i) in live}
                for link_type, target in sorted(previous - current):
                    link = db.execute(select(Link).where(Link.type_key == link_type, Link.source_id == item.id,
                                                         Link.target_id == uuid.UUID(target),
                                                         Link.deleted_at.is_(None))).scalar_one_or_none()
                    if link is None:
                        continue
                    try:
                        links_svc.delete_link(db, project, actor, link)
                        actions["links_removed"] += 1
                    except DomainError as exc:
                        owned.add((link_type, target))   # still the model's: tried again with the next sync
                        warnings.append(f"{item.key}: link {link_type} no longer in the model, not removed: "
                                        f"{exc.message}")
                data["links"] = sorted([t, i] for t, i in owned)
            if data["changed_in"] != rev and url_before.get(ext_id):
                ref.url = url_before[ext_id]
            ref.data, ref.status = data, None
        # elements that left the model
        actions.setdefault("removed", 0)
        gone_kept = 0
        for ext_id, ref in refs.items():
            if ext_id in present:
                continue
            item = db.get(Item, ref.item_id)
            if item is None or item.deleted_at is not None:
                continue
            actions["removed"] += 1
            keep = item.state in protected or is_frozen(project, item) or item.released_version_id is not None
            if do_cleanup and not keep:
                try:
                    items_svc.delete_item(db, project, actor, item)
                    continue
                except DomainError as exc:
                    warnings.append(f"{item.key} is no longer in the model and was not deleted: {exc.message}")
            elif do_cleanup:
                warnings.append(f"{item.key} is no longer in the model but protected or released — kept")
            else:
                gone_kept += 1
            ref.status = "removed"
        if gone_kept:
            warnings.append(f"{gone_kept} element(s) are no longer in the model — their items are kept and marked; "
                            "remove them with the cleanup option")

    result = pipeline.run_import(db, project, actor, built.model, sl.suggestion(project, built.model),
                                 mapping=merged, dry_run=dry_run, protected=protected, finish=finish)
    if built.unresolved:
        shown = ", ".join(sorted(set(built.unresolved))[:8])
        result["warnings"].append(f"{len(built.unresolved)} link(s) point to requirements that are neither Ariadne "
                                  f"items nor in a requirement set of the model: {shown}")
    result["unresolved"] = sorted(set(built.unresolved))[:100]
    result["cleanup"] = do_cleanup
    return result


# --- look-up ----------------------------------------------------------------------------------------------------


def lookup(db: Session, project: Project, sid: str, branch: str | None = None) -> list[dict[str, Any]]:
    """The surrogate items of a model element (``model:SID``), one per line (branch) it is synchronised in."""
    sid = (sid or "").strip()
    if not sid or len(sid) > 300:
        raise ValidationFailed("Give the element as model:SID, e.g. cruise_control:7")
    stmt = select(ExternalRef, Item).join(Item, Item.id == ExternalRef.item_id).where(
        ExternalRef.project_id == project.id, ExternalRef.system == SYSTEM, ExternalRef.kind == "element",
        ExternalRef.data["sid"].astext == sid, Item.deleted_at.is_(None))
    if branch:
        stmt = stmt.where(ExternalRef.data["branch"].astext == branch)
    out = []
    for ref, item in db.execute(stmt).all():
        out.append({"key": item.key, "title": item.title, "state": item.state, "type": item.type_key,
                    "line": ref.data.get("line"), "branch": ref.data.get("branch"), "path": ref.data.get("path"),
                    "commit": ref.data.get("seen"), "changed_in": ref.data.get("changed_in"),
                    "removed": ref.status == "removed", "url": ref.url, "navigate": ref.data.get("navigate")})
    return sorted(out, key=lambda r: (r["branch"] or "", r["key"]))
