"""Write links made in Ariadne into a Requirements Toolbox link set (.slmx) — the write-back of the Simulink connector.

A link is added to the link item of its model element (``:SID``) as an ``outgoingLinks`` entry with the elements
MATLAB R2026a/R2026b writes (``createdBy``/``createdOn``, a reference to the link set, ``revision``, a ``sid`` from
the link set's ``lastNumericID``, ``typeName``) and a destination:

* an Ariadne item: a URL link (``linktype_rmi_url``) to the item's page — the connector reads it back as a link to
  that item, MATLAB opens the page;
* a requirement of a Simulink requirement set: ``linktype_rmi_slreq`` with the set file and the requirement's SID.

Every other part of an existing link set is kept byte for byte; the link set gets the new links, their entries in
``links`` and the raised ``lastNumericID``. Without a link set, a new one is made for the model. The structure
follows link sets saved by MATLAB; whether MATLAB loads a written file has not been checked with MATLAB (docs 17.5).
"""

from __future__ import annotations

import io
import uuid
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from xml.etree import ElementTree as ET  # noqa: S405 — serialising only; parsing goes through defusedxml
from xml.etree.ElementTree import Element as XmlElement

from defusedxml import ElementTree as SafeET

from almlight.core.errors import ValidationFailed
from almlight.modules.connectors.simulink import _Package

DATA = "slrequirements/data.xml"
REQ_DATA_TYPE = "application/vnd.mathworks.simulink.requirementsData"


@dataclass(frozen=True)
class NewLink:
    source: str                           # link set item id: ":7", ":5:3", "<set>.slreqx~3"
    kind: str                             # Implement, Verify, …
    domain: str                           # linktype_rmi_url | linktype_rmi_slreq
    artifact: str                         # URL, or requirement set file name
    artifact_id: str = ""                 # requirement SID in the set


def _now() -> str:
    return datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="microseconds")


def _el(tag: str, text: str | None = None, **attrs: str) -> XmlElement:
    el = ET.Element(tag, attrs)
    if text is not None:
        el.text = text
    return el


def _insert(parent: XmlElement, child: XmlElement, level: int) -> None:
    """Put ``child`` where MATLAB keeps it — after the last sibling with its tag, else before the first sibling whose
    tag sorts after it (MATLAB writes the elements of an object in name order) — indented like its siblings."""
    kids = list(parent)
    same = [i for i, k in enumerate(kids) if k.tag == child.tag]
    pos = same[-1] + 1 if same else next((i for i, k in enumerate(kids) if k.tag > child.tag), len(kids))
    ET.indent(child, space="  ", level=level)
    pad = "\n" + "  " * level
    if pos > 0:
        child.tail = kids[pos - 1].tail
        kids[pos - 1].tail = pad
    else:
        child.tail = parent.text if parent.text and parent.text.strip() == "" else pad
        parent.text = pad
    parent.insert(pos, child)


def _new_package(artifact: str, release: str | None) -> dict[str, bytes]:
    release = release or "R2026b"
    rels = "http://schemas.openxmlformats.org/package/2006/relationships"
    data = ('<?xml version="1.0"?>\n<MF0 version="1.1" packageUris="http://schema.mathworks.com/mf0/RootElement/'
            f'19700101">\n  <datamodel.LinkSet type="datamodel.LinkSet" uuid="{uuid.uuid4()}">\n'
            f"    <artifactUri>{_xml_text(artifact)}</artifactUri>\n    <domain>linktype_rmi_simulink</domain>\n"
            "    <lastNumericID>0</lastNumericID>\n    <revision>1</revision>\n  </datamodel.LinkSet>\n</MF0>\n")
    return {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n<Types xmlns="http://schemas.openxmlformats.'
            'org/package/2006/content-types">\n  <Default ContentType="application/vnd.openxmlformats-package.'
            'relationships+xml" Extension="rels"/>\n  <Default ContentType="application/vnd.mathworks.simulink.'
            'requirements.setData" Extension="xml"/>\n  <Override ContentType="application/vnd.mathworks.package.'
            'coreProperties+xml" PartName="/metadata/mwcoreProperties.xml"/>\n</Types>\n').encode(),
        "_rels/.rels": (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n<Relationships xmlns="{rels}">\n'
            f'  <Relationship Id="rId1" Target="{DATA}" Type="http://schemas.mathworks.com/simulink/2016/'
            'relationships/reqData"/>\n  <Relationship Id="rId2" Target="metadata/mwcoreProperties.xml" '
            'Type="http://schemas.mathworks.com/package/2012/relationships/coreProperties"/>\n'
            "</Relationships>\n").encode(),
        "metadata/mwcoreProperties.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n<mwcoreProperties xmlns="http://schemas.'
            f'mathworks.com/package/2012/coreProperties">\n  <contentType>{REQ_DATA_TYPE}</contentType>\n'
            "  <contentTypeFriendlyName>Requirements Toolbox Data</contentTypeFriendlyName>\n"
            f"  <matlabRelease>{release}</matlabRelease>\n</mwcoreProperties>\n").encode(),
        DATA: data.encode(),
    }


def _xml_text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def add_links(existing: bytes | None, filename: str, links: list[NewLink], *, artifact: str, user: str,
              release: str | None = None) -> bytes:
    """The link set ``existing`` (or a new one for the model ``artifact``) with ``links`` added."""
    if existing is not None:
        pkg = _Package(existing, filename)
        parts = {name: pkg.read(name) or b"" for name in pkg.names()}
        if DATA not in parts:
            raise ValidationFailed(f"{filename} is not a Requirements Toolbox link set (.slmx)")
        order = [i.filename for i in pkg.zf.infolist() if not i.is_dir()]
    else:
        parts = _new_package(artifact, release)
        order = list(parts)
    try:
        root = SafeET.fromstring(parts[DATA])
    except Exception:  # noqa: BLE001 — defusedxml raises several kinds; all mean "not a readable link set"
        raise ValidationFailed(f"{filename} cannot be read (damaged file)") from None
    ls = root.find("datamodel.LinkSet")
    if ls is None:
        raise ValidationFailed(f"{filename} is not a Requirements Toolbox link set (.slmx)")
    ls_uuid = ls.get("uuid") or str(uuid.uuid4())
    sids = [int(s.text) for s in ls.iter("sid") if (s.text or "").strip().isdigit()]
    last_el = ls.find("lastNumericID")
    last = max([int(last_el.text) if last_el is not None and (last_el.text or "").strip().isdigit() else 0, *sids])
    items = {(it.findtext("id") or "").strip(): it for it in ls.findall("items")}
    now = _now()
    for link in links:
        item = items.get(link.source)
        if item is None:
            item = _el("items", type="datamodel.LinkableItem", uuid=str(uuid.uuid4()))
            item.append(_el("id", link.source))
            _insert(ls, item, 2)
            items[link.source] = item
        last += 1
        luid = str(uuid.uuid4())
        out = _el("outgoingLinks", type="datamodel.Link", uuid=luid)
        for tag, text in (("createdBy", user), ("createdOn", now)):
            out.append(_el(tag, text))
        out.append(_el("linkSet", type="datamodel.LinkSet", uuid=ls_uuid))
        for tag, text in (("linkedVersion", "N/A"), ("modifiedBy", user), ("modifiedOn", now), ("revision", "1"),
                          ("sid", str(last)), ("typeName", link.kind)):
            out.append(_el(tag, text))
        dest = _el("dest", type="datamodel.Reference", uuid=str(uuid.uuid4()))
        dest.append(_el("artifactId", link.artifact_id))
        dest.append(_el("artifactUri", link.artifact))
        dest.append(_el("domain", link.domain))
        dest.append(_el("linkedTime", now))
        if link.domain == "linktype_rmi_slreq":
            dest.append(_el("reqSetUri", f"{link.artifact.rsplit('.', 1)[0]}:{link.artifact_id}"))
        out.append(dest)
        _insert(item, out, 3)
        _insert(ls, _el("links", type="datamodel.Link", uuid=luid), 2)
    if last_el is None:
        last_el = _el("lastNumericID")
        _insert(ls, last_el, 2)
    last_el.text = str(last)
    body = ET.tostring(root, encoding="unicode")
    parts[DATA] = ('<?xml version="1.0"?>\n' + body + ("\n" if not body.endswith("\n") else "")).encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in order:
            z.writestr(name, parts[name])
    return buf.getvalue()
