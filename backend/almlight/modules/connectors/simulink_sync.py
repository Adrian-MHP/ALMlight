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

A line can name Simulink Test files (.mldatx) read at the same commit — their test cases become test case surrogates
with the test case UUID as automation id, so CI results (Simulink Test result files) find them — and a line it
inherits from: a surrogate created in a new branch line takes over the links made in Ariadne on the same element of
that line. The write-back puts links made in Ariadne into the model's link set and commits it on a new branch for
review (never on the line's branch); for uploaded models it returns the link set for download.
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
from almlight.core.errors import Conflict, DomainError, NotFound, ValidationFailed
from almlight.modules.audit import service as audit
from almlight.modules.branches.models import Branch, BranchItem
from almlight.modules.connectors import pipeline
from almlight.modules.connectors import simulink as sl
from almlight.modules.connectors import simulink_tests as slt
from almlight.modules.connectors import simulink_write as slw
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
MAX_TESTS = 20
TEST_EXT = ".mldatx"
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
    names = {ln["id"]: ln["name"] for ln in cfg.get("lines", [])}
    lines = [{"tests": [], "inherit_from": None, **ln, "repository": repos.get(ln.get("repository_id") or ""),
              "document_branch": branches.get(ln.get("document_branch_id") or ""),
              "inherits": names.get(ln.get("inherit_from") or "")} for ln in cfg.get("lines", [])]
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
        raw_tests = raw.get("tests") or []
        if len(raw_tests) > MAX_TESTS:
            raise ValidationFailed(f"At most {MAX_TESTS} test files per model line")
        tests: list[str] = []
        for test in raw_tests:
            test_path = git._clean_path(str(test))
            if not test_path.lower().endswith(TEST_EXT):
                raise ValidationFailed(f"'{test_path[:200]}' is no Simulink Test file — name .mldatx files, e.g. "
                                       "tests/cruise_tests.mldatx")
            if test_path not in tests:
                tests.append(test_path)
        line_id = raw.get("id") if raw.get("id") in old else uuid.uuid4().hex[:8]
        line = {"id": line_id, "name": name, "repository_id": str(repo.id), "path": path, "branch": branch,
                "document_branch_id": doc_branch, "tests": tests,
                "inherit_from": (str(raw.get("inherit_from")) if raw.get("inherit_from") else None)}
        if line_id in old and "last" in old[line_id]:
            line["last"] = old[line_id]["last"]
        lines.append(line)
    ids = {ln["id"] for ln in lines}
    for line in lines:
        if line["inherit_from"] is not None and (line["inherit_from"] not in ids or line["inherit_from"] == line["id"]):
            raise ValidationFailed(f"Model line '{line['name']}' can inherit links only from another saved model line "
                                   "of this project")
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
                 details={"lines": [{k: ln[k] for k in ("name", "path", "branch", "tests")} for ln in lines],
                          "scope": scope, "protected_states": protected})
    db.flush()
    return settings_out(db, project)


# --- reading a line from Git ----------------------------------------------------------------------------------


def _pick_linkset(external: sl.LinkSet | None, model: sl.SlModel, warnings: list[str]) -> sl.LinkSet | None:
    """The link set file next to the model; else the links the model stores inside."""
    if external is not None and model.linkset is not None:
        warnings.append(f"{model.name} also stores links inside the model file — the link set file is read")
    return external if external is not None else model.linkset


def _linkset_at(mirror: Any, sha: str, folder: str, names: tuple[str, ...]) -> sl.LinkSet | None:
    for name in names:
        data = git.read_file(mirror, sha, posixpath.join(folder, name), MAX_SIDE_FILE)
        if data is not None:
            return sl.read_linkset(data, name)
    return None


def _wanted_sets(linksets: list[sl.LinkSet | None], model: sl.SlModel) -> list[str]:
    """The requirement sets the link sets point to (those of the model's Requirements Tables are in the model)."""
    return sorted({sl.file_stem(lk.artifact) for ls in linksets if ls for lk in ls.links
                   if lk.domain == "linktype_rmi_slreq"} - set(model.tables))


def _side_files(mirror: Any, sha: str, path: str, model: sl.SlModel, test_paths: list[str],
                ) -> tuple[sl.LinkSet | None, dict[str, sl.ReqSet], list[sl.TestInput], list[str]]:
    """The model's links (the link set next to it, else those stored in the model), its Simulink Test files with
    their link sets, and the requirement sets all of them link to (found next to the model, else anywhere in the
    commit by file name)."""
    folder, base = posixpath.split(path)
    stem = sl.file_stem(base)
    warnings: list[str] = []
    linkset = _pick_linkset(_linkset_at(mirror, sha, folder, (f"{stem}~mdl.slmx", f"{stem}.slmx")), model, warnings)
    tests: list[sl.TestInput] = []
    for test_path in test_paths:
        data = git.read_file(mirror, sha, test_path, MAX_MODEL)
        if data is None:
            warnings.append(f"Test file {test_path} is not in this commit — its test cases are not read")
            continue
        tf = slt.read_testfile(data, posixpath.basename(test_path))
        tests.append(sl.TestInput(file=tf, path=test_path, linkset=_linkset_at(
            mirror, sha, posixpath.dirname(test_path), (f"{tf.name}~mldatx.slmx", f"{tf.name}.slmx"))))
    reqsets: dict[str, sl.ReqSet] = {}
    wanted = _wanted_sets([linkset, *(t.linkset for t in tests)], model)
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
    return linkset, reqsets, tests, warnings


def _known_keys(db: Session, project: Project, linkset: sl.LinkSet | None,
                reqsets: dict[str, sl.ReqSet], tests: list[sl.TestInput] | None = None) -> set[str]:
    """The item keys of this project that the link sets or requirement sets name."""
    candidates = sorted(sl.key_candidates(linkset, reqsets, [t.linkset for t in tests or []]))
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
    linkset, reqsets, tests, side_warnings = _side_files(mirror, sha, path, model, line.get("tests") or [])

    def url_of(file: str) -> str:
        return vcs.web_link(repo, "file", sha, file) or \
            f"/p/{project.key}/code?repo={repo.id}&tab=files&path={quote(file)}&ref={sha}"

    for t in tests:
        t.url = url_of(t.path)
    branch_key = hashlib.sha1(f"{repo.id}|{branch}".encode()).hexdigest()[:12]
    built = sl.to_model(model, linkset, reqsets, line=line["id"], branch_key=branch_key,
                        source=f"{path} @ {branch} {sha[:10]}", scope=s.settings.get("scope", "structure"),
                        url=url_of(path), ref_data={"repository": str(repo.id), "branch": branch, "path": path,
                                                    "release": model.release},
                        known_keys=_known_keys(db, project, linkset, reqsets, tests), tests=tests)
    built.model.warnings.extend(side_warnings)
    result = _run(db, project, actor, built, s, line["id"], rev=sha, dry_run=dry_run, mapping=mapping,
                  cleanup=cleanup, document_branch=line.get("document_branch_id"),
                  inherit_from=line.get("inherit_from"))
    result.update({"line": {k: line.get(k) for k in ("id", "name", "path")}, "branch": branch, "commit": sha,
                   "release": model.release, "links_from": _links_from(linkset),
                   "test_cases": sum(len(t.file.cases) for t in tests)})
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
    """A model uploaded by hand (with its link set, requirement sets and Simulink Test files with their link sets),
    for models outside a repository."""
    models = [(n, d) for n, d in files if n.lower().endswith((".slx", ".mdl"))]
    if len(models) != 1:
        raise ValidationFailed("Upload exactly one model (.slx), optionally with its link set (.slmx), "
                               "requirement sets (.slreqx) and Simulink Test files (.mldatx)")
    name, data = models[0]
    model = sl.read_model(data, name)
    test_files = [slt.read_testfile(d, n) for n, d in files if n.lower().endswith(TEST_EXT)]
    if len(test_files) > MAX_TESTS:
        raise ValidationFailed(f"At most {MAX_TESTS} test files per model line")
    test_names = {tf.name for tf in test_files}
    linksets = [sl.read_linkset(d, n) for n, d in files if n.lower().endswith(".slmx")]
    model_sets = [ls for ls in linksets if ls.model not in test_names and ls.domain != "linktype_rmi_testmgr"]
    warnings: list[str] = []
    linkset = _pick_linkset(next((ls for ls in model_sets if ls.model in (None, model.name)), None), model, warnings)
    tests = [sl.TestInput(file=tf, path=f"{tf.name}{TEST_EXT}", linkset=next(
        (ls for ls in linksets if ls.model == tf.name), None)) for tf in test_files]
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
                        known_keys=_known_keys(db, project, linkset, reqsets, tests), tests=tests)
    if model_sets and (linkset is None or linkset.embedded):
        built.model.warnings.append(f"The link set does not belong to {model.name} — links not read")
    built.model.warnings.extend(warnings)
    rev = hashlib.sha1(data).hexdigest()[:12]
    result = _run(db, project, actor, built, s, line_id, rev=rev, dry_run=dry_run, mapping=mapping,
                  cleanup=cleanup, document_branch=None)
    result.update({"line": {"id": line_id, "name": model.name, "path": name}, "commit": None,
                   "release": model.release, "links_from": _links_from(linkset),
                   "test_cases": sum(len(t.file.cases) for t in tests)})
    return result


def _links_from(linkset: sl.LinkSet | None) -> str | None:
    """Where the model's links were read from: ``model`` (stored inside the .slx), ``file`` (.slmx) or None."""
    return None if linkset is None else "model" if linkset.embedded else "file"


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


def _branch_copies(db: Session, document_branch: str | None, ids: list[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    """Source item -> its copy in the paired document branch."""
    if not document_branch or not ids:
        return {}
    return dict(db.execute(select(BranchItem.source_item_id, BranchItem.branch_item_id).where(
        BranchItem.branch_id == uuid.UUID(document_branch), BranchItem.source_item_id.in_(ids))).all())


def _inherit_links(db: Session, project: Project, actor: User, *, line_id: str, source_line: str,
                   created: list[str], item_of: dict[str, Item], document_branch: str | None,
                   warnings: list[str]) -> int:
    """Copy the links made in Ariadne on the elements of ``source_line`` to the surrogates just created for the same
    elements in this line (Polarion copies them when a model is branched). Links that came from the model are not
    copied — the model gives them to this line itself; a link to another surrogate of the source line goes to that
    element's surrogate in this line, a link to an item with a copy in the paired document branch to the copy."""
    src_prefix, prefix = f"{source_line}/", f"{line_id}/"
    src_refs = {r.item_id: r for r in db.execute(select(ExternalRef).where(
        ExternalRef.project_id == project.id, ExternalRef.system == SYSTEM, ExternalRef.kind == "element",
        ExternalRef.external_id.startswith(src_prefix, autoescape=True))).scalars()}
    by_suffix = {r.external_id[len(src_prefix):]: r for r in src_refs.values()}
    mine = {ext[len(prefix):]: item for ext, item in item_of.items() if ext.startswith(prefix)}
    pairs = [(by_suffix[ext[len(prefix):]], item_of[ext]) for ext in created if ext[len(prefix):] in by_suffix]
    if not pairs:
        return 0
    source_ids = [ref.item_id for ref, _ in pairs]
    found = db.execute(select(Link).where(Link.deleted_at.is_(None), (Link.source_id.in_(source_ids))
                                          | (Link.target_id.in_(source_ids)))).scalars().all()
    others = sorted({end for lk in found for end in (lk.source_id, lk.target_id) if end not in src_refs})
    copies = _branch_copies(db, document_branch, others)
    # requirements written in Simulink: the source line's branch has its own surrogates of them, so has this one
    req_of = {r.item_id: r.external_id.split("/req/", 1)[1] for r in db.execute(select(ExternalRef).where(
        ExternalRef.project_id == project.id, ExternalRef.system == SYSTEM, ExternalRef.kind == "element",
        ExternalRef.item_id.in_(others), ExternalRef.external_id.contains("/req/", autoescape=True))).scalars()}
    req_here = {ext.split("/req/", 1)[1]: item for ext, item in item_of.items() if "/req/" in ext}
    copied = 0
    for ref, new in pairs:
        old = ref.item_id
        for lk in found:
            if old not in (lk.source_id, lk.target_id):
                continue
            outgoing = lk.source_id == old
            other = lk.target_id if outgoing else lk.source_id
            owner = src_refs[old] if outgoing else src_refs.get(other)
            if owner is not None and [lk.type_key, str(lk.target_id)] in owner.data.get("links", []):
                continue                              # the model's link: the model gives it to this line
            if other in src_refs:                     # another element of the source line: its surrogate here
                counterpart = mine.get(src_refs[other].external_id[len(src_prefix):])
                if counterpart is None:
                    continue
                other_item: Item | None = counterpart
            elif other in req_of:
                other_item = req_here.get(req_of[other])
            else:
                other_item = db.get(Item, copies.get(other, other))
            if other_item is None or other_item.deleted_at is not None or other_item.project_id != project.id:
                continue
            source, target = (new, other_item) if outgoing else (other_item, new)
            if db.execute(select(Link.id).where(Link.type_key == lk.type_key, Link.source_id == source.id,
                                                Link.target_id == target.id, Link.deleted_at.is_(None))).scalar():
                continue
            try:
                links_svc.create_link(db, project, actor, type_key=lk.type_key, source=source, target=target)
                copied += 1
            except DomainError as exc:
                warnings.append(f"Link {lk.type_key} {source.key} → {target.key} not taken over: {exc.message}")
    return copied


def _run(db: Session, project: Project, actor: User, built: sl.Built, s: IntegrationSetting | None, line_id: str, *,
         rev: str, dry_run: bool, mapping: dict[str, Any] | None, cleanup: bool | None,
         document_branch: str | None, inherit_from: str | None = None) -> dict[str, Any]:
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
        if inherit_from:
            created = [ext for ext in item_of if ext.startswith(prefix) and ext not in refs_before]
            actions["links_inherited"] = _inherit_links(db, project, actor, line_id=line_id,
                                                        source_line=inherit_from, created=created, item_of=item_of,
                                                        document_branch=document_branch, warnings=warnings)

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
