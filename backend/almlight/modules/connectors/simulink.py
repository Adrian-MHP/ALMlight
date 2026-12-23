"""MATLAB/Simulink (R2026a, R2026b): Simulink models, System Composer architectures and Stateflow charts with the
requirement links of Requirements Toolbox — read straight from the files, no MATLAB on the server.

All three file kinds are Open Packaging Conventions packages (a ZIP of XML and JSON parts):

* ``.slx`` model: ``metadata/mwcoreProperties.xml`` (content type and the release that saved it), the block diagram
  as ``simulink/blockdiagram.xml`` (R2026a) or ``simulink/blockDiagram.json`` (R2026b), the blocks in
  ``simulink/systems/system_*.xml`` (``<Block BlockType Name SID>``, nested systems through ``<System Ref>``),
  Stateflow charts in ``simulink/stateflow/`` (states and transitions by SSID; ``machine.xml`` names the block
  each chart lives in) and, for architectures, ``simulink/systemcomposer/``.
* Link set ``<model>~mdl.slmx`` (or ``<model>.slmx``): linkable items by id — ``:SID`` for a block, ``:SID:SSID``
  for a Stateflow object — with outgoing links (``typeName`` Implement, Verify, Derive, Refine, Relate, Confirm)
  to a requirement of a requirement set (``linktype_rmi_slreq``: file + requirement SID) or to a URL.
* Requirement set ``.slreqx``: requirements with SID, custom id, summary, description and rationale.

Identity of a model element is Simulink's own SID (``Simulink.ID.getSID``): ``<model>:<SID>``, and
``<model>:<chart SID>:<SSID>`` inside a chart. It survives renames and moves, so a re-sync updates the same item.
"""

from __future__ import annotations

import html
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any
from urllib.parse import quote
from xml.etree.ElementTree import Element as XmlElement

from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException

from almlight.core.errors import ValidationFailed
from almlight.modules.connectors.base import ExtModel, ExtObject, ExtRelation, Suggestion
from almlight.modules.projects.models import Project

SYSTEM = "simulink"
RELEASES = ("R2026a", "R2026b")              # tested releases (Polarion R26.12 supports the same two)
MODEL_TYPES = {"application/vnd.mathworks.simulink.model": "model",
               "application/vnd.mathworks.systemcomposer.architecture": "architecture",
               "application/vnd.mathworks.simulink.library": "library",
               "application/vnd.mathworks.simulink.subsystem": "subsystem"}
REQ_TYPE = "application/vnd.mathworks.simulink.requirementsdata"
MAX_MEMBERS = 20_000
MAX_PART = 64 * 1024 * 1024
MAX_READ = 512 * 1024 * 1024
MAX_RATIO = 200
MAX_OBJECTS = 10_000
SCOPES = ("structure", "linked", "all")

# Kinds of model elements. Structural ones are synchronised in the default scope; the others only when they carry
# requirement links (or in scope "all").
ROOT_KINDS = {"model": "Model", "architecture": "Architecture", "library": "Library", "subsystem": "Subsystem"}
SF_KINDS = {"Chart": "Chart", "State Transition Table": "Chart", "Truth Table": "Truth Table",
            "MATLAB Function": "MATLAB Function", "Test Sequence": "Test Sequence",
            "Requirements Table": "Requirements Table"}
STRUCTURAL = {"Model", "Architecture", "Library", "Test harness", "Subsystem", "Component", "Model reference", "Chart",
              "Truth Table", "MATLAB Function", "Test Sequence", "Requirements Table"}
ELEMENT_KINDS = [*STRUCTURAL, "Block", "Port", "State", "Transition"]
REQUIREMENT_KINDS = ["Requirement", "Requirement heading", "Requirement (informational)"]
LINK_KINDS = ["part of", "Implement", "Verify", "Derive", "Refine", "Relate", "Confirm"]
PORT_BLOCKS = {"Inport", "Outport", "InportShadow", "PMIOPort", "Connection Port"}

# Layout and display parameters: a moved or recoloured block is not a changed element.
LAYOUT = frozenset({
    "Position", "ZOrder", "Location", "Open", "ZoomFactor", "SystemRect", "ScreenColor", "Ports", "PortSchema",
    "ContentPreviewEnabled", "FontName", "FontSize", "FontWeight", "FontAngle", "ForegroundColor", "BackgroundColor",
    "DropShadow", "NamePlacement", "ShowName", "HideAutomaticName", "Orientation", "BlockMirror", "BlockRotation",
    "IconShape", "IconDisplay", "ReportName", "SIDHighWatermark", "SIDPrevWatermark", "PaperOrientation",
    "PaperPositionMode", "PaperType", "PaperUnits", "TiledPaperMargins", "TiledPageScale", "ShowPageBoundaries",
    "VirtualScrollbars", "ShowPortLabels", "Description", "SFBlockType", "LibraryVersion",
    "PortBlocksUseCompactNotation", "SimulinkSubDomain", "RequirementInfo", "MaskIconFrame", "MaskIconOpaque",
    "MaskIconRotate", "MaskPortRotate", "MaskIconUnits", "MaskDisplay",
})
KEY = r"[A-Z][A-Z0-9]{0,7}-\d+"
KEY_RE = re.compile(rf"^{KEY}$")
KEY_PREFIX_RE = re.compile(rf"^({KEY})\b")
KEY_IN_URL_RE = re.compile(rf"(?:/items/|#item:|[?&]item=)({KEY})(?![0-9])")


@dataclass
class Element:
    sid: str                              # "" for the model itself, ":7" for a block, ":5:3" in a chart
    kind: str
    name: str
    path: str                             # Simulink path, "cruise/Controller/PID"
    parent: str | None                    # sid of the containing element
    block_type: str = ""
    description: str = ""
    params: dict[str, str] = field(default_factory=dict)
    code: str = ""                        # Stateflow label (actions)
    depth: int = 0


@dataclass
class SlModel:
    name: str
    kind: str                             # model | architecture | library | subsystem
    release: str | None
    version: str | None
    description: str
    elements: dict[str, Element] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


@dataclass
class LinkRef:
    source: str                           # ":7", ":5:3"
    kind: str                             # Implement, Verify, ...
    domain: str                           # linktype_rmi_slreq, linktype_rmi_url, ...
    artifact: str                         # requirement set file or URL
    artifact_id: str                      # requirement SID in the set, or an id of the target tool


@dataclass
class LinkSet:
    model: str | None                     # the model this link set belongs to (file stem)
    links: list[LinkRef]
    release: str | None


@dataclass
class Requirement:
    sid: str
    custom_id: str
    summary: str
    description: str
    rationale: str
    type_name: str


@dataclass
class ReqSet:
    name: str
    requirements: dict[str, Requirement]


# --- reading packages -----------------------------------------------------------------------------------------


class _Package:
    """A ZIP package read with limits: member count, size per part, total bytes read, compression ratio."""

    def __init__(self, data: bytes, what: str) -> None:
        self.what = what
        if not data.startswith(b"PK"):
            raise ValidationFailed(f"{what} is not a Simulink file (.slx, .slmx or .slreqx)")
        try:
            self.zf = zipfile.ZipFile(io.BytesIO(data))
            infos = self.zf.infolist()
        except (zipfile.BadZipFile, OSError, ValueError, EOFError):
            raise ValidationFailed(f"{what} cannot be read (damaged file)") from None
        if len(infos) > MAX_MEMBERS:
            raise ValidationFailed(f"{what} has too many parts")
        self.infos = {i.filename: i for i in infos if not i.is_dir()}
        self.read_total = 0

    def names(self) -> list[str]:
        return list(self.infos)

    def has(self, name: str) -> bool:
        return name in self.infos

    def read(self, name: str) -> bytes | None:
        info = self.infos.get(name)
        if info is None:
            return None
        if info.flag_bits & 0x1:
            raise ValidationFailed(f"{self.what} is encrypted")
        if info.file_size > MAX_PART or (info.file_size > 1_000_000
                                         and info.file_size / max(info.compress_size, 1) > MAX_RATIO):
            raise ValidationFailed(f"{self.what} unpacks to an unreasonable size")
        self.read_total += info.file_size
        if self.read_total > MAX_READ:
            raise ValidationFailed(f"{self.what} unpacks to an unreasonable size")
        try:
            return self.zf.read(info)
        except (zipfile.BadZipFile, OSError, ValueError, EOFError, NotImplementedError, RuntimeError):
            raise ValidationFailed(f"{self.what} cannot be read (damaged file)") from None

    def xml(self, name: str) -> XmlElement | None:
        data = self.read(name)
        if data is None:
            return None
        try:
            return SafeET.fromstring(data)
        except DefusedXmlException:
            raise ValidationFailed(f"{self.what} contains an XML declaration that is not allowed") from None
        except SafeET.ParseError:
            raise ValidationFailed(f"{self.what} cannot be read (damaged file)") from None

    def json(self, name: str) -> Any:
        data = self.read(name)
        if data is None:
            return None
        try:
            return json.loads(data)
        except ValueError:
            raise ValidationFailed(f"{self.what} cannot be read (damaged file)") from None

    def content_type(self) -> tuple[str | None, str | None]:
        """(content type, release) from the MathWorks core properties."""
        props = self.read("metadata/mwcoreProperties.xml")
        if props is None:
            return None, None
        text = props.decode("utf-8", "replace")
        ctype = re.search(r"<contentType>\s*([^<\s]+)\s*</contentType>", text)
        release = re.search(r"<matlabRelease>\s*(R\d{4}[ab])\s*</matlabRelease>", text)
        return (ctype.group(1).lower() if ctype else None), (release.group(1) if release else None)

    def version(self) -> str | None:
        info = self.read("metadata/mwcorePropertiesReleaseInfo.xml")
        found = re.search(rb"<version>\s*([0-9.]+)\s*</version>", info or b"")
        return found.group(1).decode() if found else None


def _p(el: XmlElement, name: str) -> str | None:
    for p in el.findall("P"):
        if p.get("Name") == name:
            return p.text or ""
    return None


def _clip(value: str, n: int = 200) -> str:
    value = re.sub(r"\s+", " ", value or "").strip()
    return value if len(value) <= n else value[: n - 1] + "…"


def file_stem(name: str) -> str:
    """Model name from a file name or a stored path (Windows or POSIX); ``m~mdl.slmx`` -> ``m``."""
    base = PureWindowsPath(name).name if "\\" in (name or "") else PurePosixPath(name or "").name
    stem = base.rsplit(".", 1)[0] if "." in base else base
    return stem.split("~", 1)[0]


# --- models ---------------------------------------------------------------------------------------------------


def read_model(data: bytes, filename: str) -> SlModel:
    """The elements of a Simulink model or System Composer architecture (.slx)."""
    low = (filename or "").lower()
    if low.endswith(".mdl"):
        raise ValidationFailed("Text models (.mdl) are not read — save the model as .slx in MATLAB R2026a or R2026b")
    pkg = _Package(data, filename or "The model")
    ctype, release = pkg.content_type()
    if ctype == REQ_TYPE:
        raise ValidationFailed(f"{filename} is a requirement set or link set, not a model — choose the .slx file")
    kind = MODEL_TYPES.get(ctype or "")
    if kind is None:
        if not pkg.has("simulink/systems/system_root.xml"):
            raise ValidationFailed(f"{filename} is not a Simulink model (.slx)")
        kind = "model"
    name = file_stem(filename) or "model"
    model = SlModel(name=name, kind=kind, release=release, version=pkg.version(), description="")
    if release is None:
        model.warnings.append(f"{filename}: the release that saved the model is not recorded — the connector is "
                              "tested with MATLAB R2026a and R2026b")
    elif release not in RELEASES:
        model.warnings.append(f"{filename} was saved with MATLAB {release}; the connector is tested with R2026a and "
                              "R2026b — check the preview")
    root_ref = "system_root"
    inline_root: XmlElement | None = None
    root_kind = ROOT_KINDS[kind]
    if pkg.has("simulink/blockDiagram.json"):              # R2026b
        bd = (pkg.json("simulink/blockDiagram.json") or {}).get("BlockDiagram") or {}
        model.description = str(bd.get("Description") or "")
        root_ref = str((bd.get("System") or {}).get("Ref") or root_ref)
    elif pkg.has("simulink/blockdiagram.xml"):             # R2026a and earlier
        info = pkg.xml("simulink/blockdiagram.xml")
        top = None
        for tag in ("Model", "Library", "Subsystem", "TestHarness"):
            if top is None and info is not None:
                top = info.find(tag)
        if top is not None:
            model.description = _p(top, "Description") or ""
            if top.tag == "TestHarness":                   # a test harness saved in a file of its own
                root_kind = "Test harness"
                owner = _p(top, "OwnerBDName")
                model.description = model.description or (f"Test harness of {owner}" if owner else "")
            sysref = top.find("System")
            if sysref is not None and sysref.get("Ref"):
                root_ref = sysref.get("Ref") or root_ref
            elif sysref is not None and sysref.find("Block") is not None:
                inline_root = sysref                       # the system is kept inside the block diagram part
    model.elements[""] = Element(sid="", kind=root_kind, name=name, path=name, parent=None,
                                 description=model.description, block_type=root_kind)
    systems = {n[len("simulink/systems/"):-4]: n for n in pkg.names()
               if n.startswith("simulink/systems/") and n.endswith(".xml") and "/_rels/" not in n}
    if inline_root is not None:
        _walk_system(pkg, systems, None, inline_root, "", name, 1, model, set())
    elif root_ref in systems:
        _walk_system(pkg, systems, root_ref, None, "", name, 1, model, set())
    else:
        raise ValidationFailed(f"{filename} has no block diagram — is it a Simulink model?")
    _read_stateflow(pkg, model)
    if pkg.has("simulink/stateflow.xml"):
        model.warnings.append(f"{filename}: Stateflow content in the single-part layout of old releases is not read")
    return model


def _walk_system(pkg: _Package, systems: dict[str, str], ref: str | None, inline: XmlElement | None, parent: str,
                 prefix: str, depth: int, model: SlModel, seen: set[str]) -> None:
    if inline is not None:
        root = inline
    else:
        if ref is None or ref in seen or ref not in systems:
            return
        seen.add(ref)
        root = pkg.xml(systems[ref])
        if root is None:
            return
    architecture = model.kind == "architecture"
    for b in root.findall("Block"):
        sid = (b.get("SID") or "").strip()
        if not sid or len(sid) > 60 or any(ch.isspace() for ch in sid):
            continue
        block_type = b.get("BlockType") or ""
        name = re.sub(r"\s+", " ", b.get("Name") or "").strip() or block_type or sid
        params: dict[str, str] = {}
        for p in b.findall("P"):
            key = p.get("Name") or ""
            if key and key not in LAYOUT and not key.startswith(("Mask", "Font")):
                params[key] = _clip(p.text or "")
        for arr in b.findall("Array"):
            key = arr.get("PropName") or ""
            values = [_clip(x.text or "", 60) for x in arr if x.text]
            if key and values:
                params[key] = _clip(", ".join(values))
        counts = b.find("PortCounts")
        if counts is not None:
            params["Ports"] = ", ".join(f"{k} {v}" for k, v in sorted(counts.attrib.items()))
        description = _p(b, "Description") or ""
        mask = b.find("Mask")
        if mask is not None:
            if mask.findtext("Type"):
                params["Mask type"] = _clip(mask.findtext("Type") or "")
            description = description or (mask.findtext("Description") or "")
        sf = _p(b, "SFBlockType")
        if block_type == "SubSystem":
            kind = SF_KINDS.get(sf, "Subsystem") if sf else "Component" if architecture else "Subsystem"
        elif block_type == "ModelReference":
            kind = "Model reference"
        elif architecture and block_type in PORT_BLOCKS:
            kind = "Port"
        else:
            kind = "Block"
        el = Element(sid=f":{sid}", kind=kind, name=name, path=f"{prefix}/{name.replace('/', '//')}", parent=parent,
                     block_type=block_type if not sf else f"{block_type} ({sf})", description=description,
                     params=dict(sorted(params.items())[:40]), depth=depth)
        if len(model.elements) >= MAX_OBJECTS * 5:
            raise ValidationFailed("The model has too many blocks to be read")
        model.elements[el.sid] = el
        if sf:
            continue   # a chart's system holds the blocks MATLAB generates for it; its content is Stateflow
        for sub in b.findall("System"):
            if sub.get("Ref"):
                _walk_system(pkg, systems, sub.get("Ref"), None, el.sid, el.path, depth + 1, model, seen)
            elif sub.find("Block") is not None:
                _walk_system(pkg, systems, None, sub, el.sid, el.path, depth + 1, model, seen)


def _label_name(label: str, fallback: str) -> str:
    first = (label or "").strip().split("\n", 1)[0]
    first = re.split(r"[/{\[]", first, maxsplit=1)[0].strip()
    return _clip(first, 120) or fallback


def _read_stateflow(pkg: _Package, model: SlModel) -> None:
    machine = pkg.xml("simulink/stateflow/machine.xml")
    if machine is None:
        return
    chart_blocks: dict[str, Element] = {}
    by_path = {el.path[len(model.name) + 1:]: el for el in model.elements.values() if el.sid}
    for inst in machine.iter("instance"):
        name, chart = _p(inst, "name"), _p(inst, "chart")
        name = re.sub(r"\s+", " ", name).strip() if name is not None else None
        if name is not None and chart and name in by_path:
            chart_blocks[chart] = by_path[name]
    for part in pkg.names():
        if not (part.startswith("simulink/stateflow/chart_") and part.endswith(".xml")):
            continue
        chart = pkg.xml(part)
        if chart is None or chart.tag != "chart":
            continue
        block = chart_blocks.get(chart.get("id") or "")
        if block is None:
            continue
        _walk_chart(chart, block, block, model)


def _walk_chart(node: XmlElement, block: Element, parent: Element, model: SlModel) -> None:
    children = node.find("Children")
    if children is None:
        return
    for child in children:
        ssid = (child.get("SSID") or "").strip()
        if child.tag not in ("state", "transition") or not ssid.isdigit():
            continue
        label = _p(child, "labelString") or ""
        if child.tag == "state":
            if _p(child, "isNoteBox") == "1":
                continue
            el = Element(sid=f"{block.sid}:{ssid}", kind="State", name=_label_name(label, f"State {ssid}"),
                         path="", parent=parent.sid, block_type="Stateflow state",
                         description=_p(child, "description") or "", code=label.strip(), depth=parent.depth + 1)
            el.path = f"{parent.path}/{el.name}"
            model.elements[el.sid] = el
            _walk_chart(child, block, el, model)
        else:
            el = Element(sid=f"{block.sid}:{ssid}", kind="Transition",
                         name=_clip(label.strip().split("\n", 1)[0], 120) or f"Transition {ssid}",
                         path="", parent=parent.sid, block_type="Stateflow transition",
                         description=_p(child, "description") or "", code=label.strip(), depth=parent.depth + 1)
            el.path = f"{parent.path}/{el.name}"
            model.elements[el.sid] = el


# --- link sets and requirement sets ---------------------------------------------------------------------------


def read_linkset(data: bytes, filename: str) -> LinkSet:
    pkg = _Package(data, filename or "The link set")
    ctype, release = pkg.content_type()
    root = pkg.xml("slrequirements/data.xml")
    ls = root.find("datamodel.LinkSet") if root is not None else None
    if ls is None:
        raise ValidationFailed(f"{filename} is not a Requirements Toolbox link set (.slmx)")
    artifact = ls.findtext("artifactUri") or ""
    links: list[LinkRef] = []
    for item in ls.findall("items"):
        source = (item.findtext("id") or "").strip()
        for out in item.findall("outgoingLinks"):
            dest = out.find("dest")
            if dest is None or not source:
                continue
            links.append(LinkRef(source=source, kind=(out.findtext("typeName") or "Relate").strip() or "Relate",
                                 domain=(dest.findtext("domain") or "").strip(),
                                 artifact=(dest.findtext("artifactUri") or "").strip(),
                                 artifact_id=(dest.findtext("artifactId") or "").strip()))
    return LinkSet(model=file_stem(artifact) if artifact else None, links=links, release=release)


def _plain(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def _html_body(value: str) -> tuple[str, bool]:
    """Requirement texts are plain or Qt rich text (a whole HTML document): keep the body only."""
    value = value or ""
    if re.match(r"\s*(<!DOCTYPE HTML|<html)", value, re.I):
        body = re.search(r"<body[^>]*>(.*)</body>", value, re.S | re.I)
        return (body.group(1).strip() if body else ""), True
    return value, False


def read_reqset(data: bytes, filename: str) -> ReqSet:
    pkg = _Package(data, filename or "The requirement set")
    root = pkg.xml("slrequirements/data.xml")
    rs = root.find("datamodel.RequirementSet") if root is not None else None
    if rs is None:
        raise ValidationFailed(f"{filename} is not a Requirements Toolbox requirement set (.slreqx)")
    reqs: dict[str, Requirement] = {}
    for item in rs.findall("items"):
        if (item.get("type") or "").endswith("Justification"):
            continue
        sid = (item.findtext("sid") or "").strip()
        if not sid:
            continue
        reqs[sid] = Requirement(sid=sid, custom_id=(item.findtext("customId") or item.findtext("artifactId")
                                                    or "").strip(),
                                summary=(item.findtext("summary") or "").strip(),
                                description=item.findtext("description") or "",
                                rationale=item.findtext("rationale") or "",
                                type_name=(item.findtext("typeName") or "Functional").strip())
    return ReqSet(name=file_stem(filename), requirements=reqs)


# --- neutral model ----------------------------------------------------------------------------------------------


def navigate_url(model: str, sid: str) -> str | None:
    """MATLAB's navigation URL (as ``slreq.getExternalURL`` builds it): opens and highlights the element in a running
    MATLAB on this computer (embedded web server on port 31415)."""
    if not sid:
        return None
    args = quote(json.dumps([model, sid], separators=(",", ":")), safe="[],:")
    return f"http://127.0.0.1:31415/matlab/feval/rmiobjnavigate?arguments={args}"


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _element_html(model: SlModel, el: Element) -> str:
    sid = f"{model.name}{el.sid}"
    head = (f"<p><strong>Simulink</strong> <code>{_esc(el.path)}</code> · SID <code>{_esc(sid)}</code>"
            f"{' · ' + _esc(el.block_type) if el.block_type else ''}</p>")
    parts = [head]
    if el.description.strip():
        parts.append("".join(f"<p>{_esc(line)}</p>" for line in el.description.strip().split("\n") if line.strip()))
    if el.code:
        parts.append(f"<pre><code>{_esc(el.code[:4000])}</code></pre>")
    if el.params:
        rows = "".join(f"<tr><td>{_esc(k)}</td><td>{_esc(v)}</td></tr>" for k, v in el.params.items())
        parts.append(f"<table><tbody><tr><th>Parameter</th><th>Value</th></tr>{rows}</tbody></table>")
    nav = navigate_url(model.name, el.sid)
    if nav:
        parts.append(f'<p><a href="{_esc(nav)}">Open in Simulink</a> (MATLAB running on this computer, model on '
                     "the MATLAB path)</p>")
    return "".join(parts)


def _level(el: Element) -> str:
    if el.kind in ("Model", "Architecture", "Library", "Test harness"):
        return "system"
    if el.kind in ("Subsystem", "Component", "Model reference"):
        return "subsystem" if el.depth <= 1 else "module"
    if el.kind in STRUCTURAL:
        return "module"
    return "component"


def _key_candidates(req: Requirement | None, link: LinkRef | None) -> list[str]:
    """What may name an Ariadne item: the requirement's custom id (requirements imported from Ariadne's ReqIF keep
    the key there), a key at the start of its summary; for a link without a requirement, an Ariadne item URL."""
    out: list[str] = []
    if req is not None:
        if KEY_RE.match(req.custom_id):
            out.append(req.custom_id)
        if m := KEY_PREFIX_RE.match(req.summary):
            out.append(m.group(1))
    elif link is not None:
        if m := KEY_IN_URL_RE.search(link.artifact):
            out.append(m.group(1))
        if KEY_RE.match(link.artifact_id):
            out.append(link.artifact_id)
    return out


def key_candidates(linkset: LinkSet | None, reqsets: dict[str, ReqSet]) -> set[str]:
    """Every string in the link set and requirement sets that looks like an item key — to be looked up."""
    out: set[str] = set()
    for lk in linkset.links if linkset else []:
        if lk.domain != "linktype_rmi_slreq":
            out.update(_key_candidates(None, lk))
    for rs in reqsets.values():
        for req in rs.requirements.values():
            out.update(_key_candidates(req, None))
    return out


def ariadne_key(req: Requirement | None, link: LinkRef | None, known: set[str] | None = None) -> str | None:
    """The Ariadne item a requirement or link names. Simulink's own ids often look like keys too (``CC-002``), so
    a candidate counts only if it is in ``known`` — the keys that exist in the project (``None``: any)."""
    for key in _key_candidates(req, link):
        if known is None or key in known:
            return key
    return None


@dataclass
class Built:
    model: ExtModel
    element_ids: dict[str, str]           # ext_id -> SID of the elements synchronised
    unresolved: list[str]                 # link targets that name nothing Ariadne knows


def to_model(sl: SlModel, linkset: LinkSet | None, reqsets: dict[str, ReqSet], *, line: str, branch_key: str,
             source: str, scope: str = "structure", url: str | None = None,
             ref_data: dict[str, Any] | None = None, known_keys: set[str] | None = None) -> Built:
    """Surrogate objects for the model elements in scope, requirement objects for the requirements of the linked
    requirement sets that are not Ariadne items, and relations: ``part of`` (hierarchy) and the link types.
    ``known_keys``: the item keys of the project among ``key_candidates`` (``None``: every candidate is a key)."""
    if scope not in SCOPES:
        raise ValidationFailed(f"Unknown scope '{scope}' — choose structure, linked or all")
    ext = ExtModel(system=SYSTEM, source=source, warnings=list(sl.warnings))
    links = linkset.links if linkset else []
    if linkset and linkset.model and linkset.model != sl.name:
        ext.warnings.append(f"The link set belongs to model {linkset.model}, not to {sl.name} — links not read")
        links = []
    linked = {lk.source for lk in links}
    for sid in sorted(linked - set(sl.elements)):
        if sid.startswith(":") and len(ext.warnings) < 200:
            ext.warnings.append(f"The link set refers to {sl.name}{sid}, which is not in the model")

    def included(el: Element) -> bool:
        return (el.sid == "" or scope == "all" or el.sid in linked
                or (scope == "structure" and el.kind in STRUCTURAL))

    chosen = {sid: el for sid, el in sl.elements.items() if included(el)}
    if len(chosen) > MAX_OBJECTS:
        raise ValidationFailed(f"{len(chosen)} model elements are more than {MAX_OBJECTS} — choose the scope "
                               "'structure' or 'linked'")

    def eid(sid: str) -> str:
        return f"{line}/{sl.name}{sid}"

    element_ids: dict[str, str] = {}
    for sid, el in chosen.items():
        parent = el.parent
        while parent is not None and parent not in chosen:
            parent = sl.elements[parent].parent if parent in sl.elements else None
        fields = {"Level": _level(el), "Block type": el.block_type, "Simulink path": el.path,
                  "SID": f"{sl.name}{sid}", "Model": sl.name}
        data = {**(ref_data or {}), "line": line, "model": sl.name, "sid": f"{sl.name}{sid}",
                "element_path": el.path, "navigate": navigate_url(sl.name, sid)}
        ext.objects.append(ExtObject(ext_id=eid(sid), kind=el.kind, name=el.name, text=_element_html(sl, el),
                                     html=True, fields=fields, parent=eid(parent) if parent is not None else None,
                                     url=url, ref_data=data))
        element_ids[eid(sid)] = sid
        if parent is not None:
            ext.relations.append(ExtRelation(kind="part of", source=eid(sid), target=eid(parent)))
    # requirement links
    unresolved: list[str] = []
    wanted_reqs: dict[tuple[str, str], Requirement] = {}
    for lk in links:
        if lk.source not in chosen:
            continue
        req: Requirement | None = None
        rs: ReqSet | None = None
        if lk.domain == "linktype_rmi_slreq":
            rs = reqsets.get(file_stem(lk.artifact))
            req = rs.requirements.get(lk.artifact_id) if rs else None
            if req is None:
                unresolved.append(f"{file_stem(lk.artifact)}:{lk.artifact_id}")
                continue
        elif lk.domain == "linktype_rmi_simulink":
            continue                                   # model element to model element: not a requirement link
        key = ariadne_key(req, lk, known_keys)
        if key:
            ext.relations.append(ExtRelation(kind=lk.kind, source=eid(lk.source), target=f"key:{key}"))
        elif req is not None and rs is not None:
            rid = f"{branch_key}/req/{rs.name}:{req.sid}"
            wanted_reqs[(rs.name, req.sid)] = req
            ext.relations.append(ExtRelation(kind=lk.kind, source=eid(lk.source), target=rid))
        else:
            named = _key_candidates(None, lk)
            unresolved.append(named[0] if named else (lk.artifact[:120] or lk.artifact_id))
    # every requirement of a linked requirement set that is not an Ariadne item becomes an object
    for rs_name in sorted({n for n, _ in wanted_reqs}):
        for req in reqsets[rs_name].requirements.values():
            if ariadne_key(req, None, known_keys):
                continue
            body, is_html = _html_body(req.description)
            rationale, _ = _html_body(req.rationale)
            kind = {"Container": "Requirement heading", "Informational": "Requirement (informational)"}.get(
                req.type_name, "Requirement")
            title = req.summary or req.custom_id or f"{rs_name} {req.sid}"
            text = body if is_html else _esc(body).replace("\n", "<br>")
            ext.objects.append(ExtObject(
                ext_id=f"{branch_key}/req/{rs_name}:{req.sid}", kind=kind, name=title,
                text=f"<p>{text}</p>" if text and not is_html else text, html=True, path=[rs_name],
                fields={k: v for k, v in (("ID", req.custom_id), ("Rationale", _plain(rationale))) if v},
                ref_data={"requirement_set": rs_name, "requirement_sid": req.sid, "custom_id": req.custom_id}))
    return Built(model=ext, element_ids=element_ids, unresolved=unresolved)


def suggestion(project: Project, model: ExtModel) -> Suggestion:
    has = lambda key: key if project.model.item_type(key) is not None else None  # noqa: E731
    element = has("system_element")
    types: dict[str, str | None] = {kind: element for kind in ELEMENT_KINDS}
    types["Test Sequence"] = has("test_case") or element
    types["Requirement"] = has("system_requirement")
    types["Requirement heading"] = None
    types["Requirement (informational)"] = None
    relations: dict[str, str | None] = {"part of": "contains:reverse", "Implement": "satisfies", "Verify": "verifies",
                                        "Derive": "relates_to", "Refine": "relates_to", "Relate": "relates_to",
                                        "Confirm": "relates_to"}
    return Suggestion(types=types, relations=relations)
