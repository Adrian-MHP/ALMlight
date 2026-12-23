"""Synthetic MATLAB/Simulink files for tests and the samples folder: a cruise-control model saved as R2026a (block
diagram as XML) or R2026b (block diagram as JSON), a System Composer architecture, a test harness kept in its own
file, the Requirements Toolbox link set (``~mdl.slmx``) and a requirement set (``.slreqx``).

The packages have the parts, relationships and element names that MATLAB R2026a/R2026b write (checked against
models saved by those releases); the content is made up.

Regenerate the samples:  python tests/simulink_fixtures.py <output dir>
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import zipfile
from xml.sax.saxutils import escape

CT = "http://schemas.openxmlformats.org/package/2006/content-types"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
QT_HTML = ('<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.0//EN" "http://www.w3.org/TR/REC-html40/strict.dtd">\n'
           '<html><head><meta name="qrichtext" content="1" /><style type="text/css">\np, li { white-space: '
           'pre-wrap; }\n</style></head><body style=" font-family:\'Arial\'; font-size:10pt;">\n'
           '<p style=" margin-top:0px;">{}</p></body></html>')


def _zip(parts: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data if isinstance(data, bytes) else data.encode("utf-8"))
    return buf.getvalue()


def _core(content_type: str, friendly: str, release: str) -> dict[str, str]:
    version = {"R2026a": "26.1.0.3276743", "R2026b": "26.2.0.3386108"}.get(release, "25.2.0.2998904")
    return {
        "[Content_Types].xml": f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Types xmlns="{CT}">'
                               '<Default Extension="xml" ContentType="application/vnd.mathworks.simulink.part+xml"/>'
                               '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
                               'relationships+xml"/></Types>',
        "_rels/.rels": f'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n<Relationships xmlns="{RELS}">'
                       '<Relationship Id="rId1" Target="metadata/mwcoreProperties.xml" Type="http://schemas.'
                       'mathworks.com/package/2012/relationships/coreProperties"/></Relationships>',
        "metadata/mwcoreProperties.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n'
                                         '<mwcoreProperties xmlns="http://schemas.mathworks.com/package/2012/'
                                         f'coreProperties">\n  <contentType>{content_type}</contentType>\n'
                                         f'  <contentTypeFriendlyName>{friendly}</contentTypeFriendlyName>\n'
                                         f'  <matlabRelease>{release}</matlabRelease>\n</mwcoreProperties>\n',
        "metadata/mwcorePropertiesReleaseInfo.xml": f'<?xml version="1.0" encoding="UTF-8"?>\n<!-- Version '
                                                    f'information for MathWorks {release} Release -->\n'
                                                    f'<MathWorks_version_info>\n  <version>{version}</version>\n'
                                                    f'  <release>{release}</release>\n</MathWorks_version_info>\n',
    }


def _block(btype: str, name: str, sid: int, body: str = "", position: str = "[100, 50, 160, 90]") -> str:
    return (f'  <Block BlockType="{btype}" Name="{escape(name)}" SID="{sid}">\n    <P Name="Position">{position}</P>\n'
            f'    <P Name="ZOrder">{sid}</P>\n{body}  </Block>\n')


def _p(name: str, value: str) -> str:
    return f'    <P Name="{name}">{escape(value)}</P>\n'


def _system(blocks: str) -> str:
    return (f'<?xml version="1.0" encoding="utf-8"?>\n<System>\n  <P Name="SystemRect">[0, 0, 800, 600]</P>\n'
            f'  <P Name="SIDHighWatermark">20</P>\n{blocks}</System>\n')


def slx(release: str = "R2026b", *, pid: bool = True,
        pid_description: str = "Proportional-integral speed controller", kp: str = "0.5",
        pid_position: str = "[200, 40, 300, 120]", extra_subsystem: bool = False, architecture: bool = False) -> bytes:
    """The cruise-control model: Inport speed (1), Outport throttle (2), Controller (3) with PID (7, containing the
    Gain Kp (8)) and the Stateflow chart ModeLogic (5: states Off 2, On 3, a note box 4, transition 6), and the
    model reference Plant (9). ``architecture`` saves it as a System Composer architecture instead."""
    ctype = "application/vnd.mathworks.systemcomposer.Architecture" if architecture else \
        "application/vnd.mathworks.simulink.model"
    parts: dict[str, str | bytes] = _core(ctype, "System Composer Model" if architecture else "Simulink Model",
                                          release)
    description = "Adaptive cruise control: speed controller with mode logic"
    if release == "R2026b":   # R2026b writes the block diagram as JSON
        parts["simulink/blockDiagram.json"] = json.dumps({"BlockDiagram": {
            "Description": description, "ModelUUID": "6f0c3c0e-1b9a-4a7e-9e55-0d3b6f2a7c10",
            "SLXCompressionType": "None", "System": {"Ref": "system_root"}}}, indent=2)
    else:
        parts["simulink/blockdiagram.xml"] = (
            '<?xml version="1.0" encoding="utf-8"?>\n<ModelInformation Version="1.0">\n  <Model>\n'
            '    <P Name="ModelUUID">6f0c3c0e-1b9a-4a7e-9e55-0d3b6f2a7c10</P>\n'
            f'    <P Name="Description">{escape(description)}</P>\n    <System Ref="system_root"/>\n'
            '  </Model>\n</ModelInformation>\n')
    root = (_block("Inport", "speed", 1) + _block("Outport", "throttle", 2, _p("Port", "1"))
            + _block("SubSystem", "Controller", 3, '    <PortCounts in="1" out="1"/>\n    <System Ref="system_3"/>\n')
            + _block("ModelReference", "Plant", 9, _p("ModelNameDialog", "vehicle_plant")
                     + '    <PortCounts in="1" out="1"/>\n'))
    if extra_subsystem:
        root += _block("SubSystem", "Diagnostics", 11, '    <System Ref="system_11"/>\n')
        parts["simulink/systems/system_11.xml"] = _system(_block("Inport", "fault", 12))
    controller = _block("SubSystem", "ModeLogic", 5, _p("SFBlockType", "Chart") + '    <System Ref="system_5"/>\n')
    if pid:
        controller += _block("SubSystem", "PID", 7, _p("Description", pid_description)
                             + _p("TreatAsAtomicUnit", "on") + '    <System Ref="system_7"/>\n', pid_position)
        parts["simulink/systems/system_7.xml"] = _system(_block("Gain", "Kp", 8, _p("Gain", kp)))
    parts["simulink/systems/system_root.xml"] = _system(root)
    parts["simulink/systems/system_3.xml"] = _system(controller)
    parts["simulink/systems/system_5.xml"] = _system(_block("S-Function", " SFunction ", 6))
    parts["simulink/stateflow/machine.xml"] = (
        '<?xml version="1.0" encoding="utf-8"?>\n<Stateflow>\n  <machine id="10">\n    <Children>\n'
        '      <chart Ref="chart_20"/>\n    </Children>\n  </machine>\n  <instance id="30">\n'
        '    <P Name="machine">10</P>\n    <P Name="name">Controller/ModeLogic</P>\n    <P Name="chart">20</P>\n'
        '  </instance>\n</Stateflow>\n')
    parts["simulink/stateflow/chart_20.xml"] = (
        '<?xml version="1.0" encoding="utf-8"?>\n<chart id="20">\n  <P Name="name">ModeLogic</P>\n  <Children>\n'
        '    <state SSID="2">\n      <P Name="labelString">Off\nen: active = 0;</P>\n'
        '      <P Name="position">[40 40 120 60]</P>\n      <P Name="type">OR_STATE</P>\n    </state>\n'
        '    <state SSID="3">\n      <P Name="labelString">On\nen: active = 1;</P>\n'
        '      <P Name="type">OR_STATE</P>\n    </state>\n'
        '    <state SSID="4">\n      <P Name="labelString">Note: modes per the cruise control concept</P>\n'
        '      <P Name="isNoteBox">1</P>\n    </state>\n'
        '    <transition SSID="6">\n      <P Name="labelString">[enable &amp;&amp; speed &gt; 30]</P>\n'
        '    </transition>\n  </Children>\n</chart>\n')
    if architecture:
        parts["simulink/systemcomposer/architecture.xml"] = '<?xml version="1.0"?>\n<MF0 version="1.1"/>\n'
    return _zip(parts)


def harness_slx(owner: str = "cruise_control") -> bytes:
    """A test harness saved in a file of its own (R2026a): the system sits inline in the block diagram part."""
    parts = _core("application/vnd.mathworks.simulink.model", "Simulink Model", "R2026a")
    parts["simulink/blockdiagram.xml"] = (
        '<?xml version="1.0" encoding="utf-8"?>\n<ModelInformation Version="1.0">\n  <TestHarness>\n'
        f'    <P Name="OwnerBDName">{owner}</P>\n    <System>\n      <P Name="SIDHighWatermark">4</P>\n'
        + _block("Constant", "SetSpeed", 1, _p("Value", "30"))
        + _block("SubSystem", "Input\nConversion\nSubsystem", 2, '    <System>\n'
                 + _block("SignalConversion", "Conv", 3) + '    </System>\n')
        + '    </System>\n  </TestHarness>\n</ModelInformation>\n')
    return _zip(parts)


def _h(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def _link(sid: str, kind: str, dest: str) -> str:
    return (f'    <items type="datamodel.LinkableItem" uuid="00000000-0000-4000-8000-{_h(sid)}">\n'
            f'      <id>{sid}</id>\n      <outgoingLinks type="datamodel.Link" uuid="11111111-0000-4000-8000-'
            f'{_h(sid + kind)}">\n        <revision>1</revision>\n'
            f'        <typeName>{kind}</typeName>\n{dest}      </outgoingLinks>\n    </items>\n')


def _req_dest(reqset: str, sid: str) -> str:
    return (f'        <dest type="datamodel.Reference">\n          <artifactId>{sid}</artifactId>\n'
            f'          <artifactUri>{reqset}.slreqx</artifactUri>\n          <domain>linktype_rmi_slreq</domain>\n'
            f'          <reqSetUri>{reqset}:{sid}</reqSetUri>\n        </dest>\n')


def _url_dest(url: str) -> str:
    return (f'        <dest type="datamodel.Reference">\n          <artifactId></artifactId>\n'
            f'          <artifactUri>{escape(url)}</artifactUri>\n          <domain>linktype_rmi_url</domain>\n'
            '        </dest>\n')


def slmx(*, model: str = "cruise_control", url_key: str = "PX-2", controller_link: bool = True,
         release: str = "R2026b") -> bytes:
    """Link set of the model: Controller implements CruiseReqs:1 (an Ariadne key as custom id), PID implements
    CruiseReqs:2 (a requirement written in Simulink), state On implements an Ariadne item by URL, the transition
    verifies CruiseReqs:99 (not in the set), Inport speed relates to CruiseReqs:3, and a link from :42 (no such
    block)."""
    items = ""
    if controller_link:
        items += _link(":3", "Implement", _req_dest("CruiseReqs", "1"))
    items += (_link(":7", "Implement", _req_dest("CruiseReqs", "2"))
              + _link(":5:3", "Implement", _url_dest(f"https://ariadne.example/p/PX/items/{url_key}"))
              + _link(":5:6", "Verify", _req_dest("CruiseReqs", "99"))
              + _link(":1", "Relate", _req_dest("CruiseReqs", "3"))
              + _link(":42", "Relate", _req_dest("CruiseReqs", "3")))
    data = ('<?xml version="1.0"?>\n<MF0 version="1.1" packageUris="http://schema.mathworks.com/mf0/RootElement/'
            '19700101">\n  <datamodel.LinkSet type="datamodel.LinkSet" uuid="2c7d9f1e-5b8a-4c3d-9e2f-6a1b0c9d8e7f">\n'
            f'    <MATLABVersion>26.2.0.3386108 ({release})</MATLABVersion>\n'
            f'    <artifactUri>C:\\work\\cruise\\models\\{model}.slx</artifactUri>\n'
            f'    <domain>linktype_rmi_simulink</domain>\n{items}  </datamodel.LinkSet>\n</MF0>\n')
    parts = _core("application/vnd.mathworks.simulink.requirementsData", "Requirements Link Set", release)
    parts["slrequirements/data.xml"] = data
    return _zip(parts)


def _req(sid: int, custom_id: str, summary: str, description: str, *, type_name: str = "Functional",
         rationale: str = "") -> str:
    return (f'    <items type="datamodel.MwRequirement" uuid="33333333-0000-4000-8000-{sid:012d}">\n'
            f'      <customId>{escape(custom_id)}</customId>\n      <description>{escape(description)}</description>\n'
            f'      <rationale>{escape(rationale)}</rationale>\n      <sid>{sid}</sid>\n'
            f'      <summary>{escape(summary)}</summary>\n      <typeName>{type_name}</typeName>\n    </items>\n')


def slreqx(*, key: str = "PX-1", hold_text: str = "The controller shall hold the set speed within 2 km/h.") -> bytes:
    """Requirement set CruiseReqs: 1 carries an Ariadne key (imported from Ariadne's ReqIF), 2 and 3 were written in
    Simulink, 4 is a heading."""
    items = (_req(1, key, "Keep the set speed", "Imported from Ariadne.")
             + _req(2, "CC-002", "Hold the set speed", QT_HTML.replace("{}", escape(hold_text)),
                    rationale="Comfort & fuel economy")
             + _req(3, "CC-003", "Read the vehicle speed", "The speed is read from the wheel sensors.")
             + _req(4, "", "Cruise control", "", type_name="Container"))
    data = ('<?xml version="1.0"?>\n<MF0 version="1.1" packageUris="http://schema.mathworks.com/mf0/RootElement/'
            '19700101">\n  <datamodel.RequirementSet type="datamodel.RequirementSet" '
            'uuid="4d5e6f70-8192-4a3b-9c4d-5e6f708192a3">\n    <MATLABVersion>26.2.0.3386108 (R2026b)</MATLABVersion>\n'
            f'    <defaultTypeName>Functional</defaultTypeName>\n{items}  </datamodel.RequirementSet>\n</MF0>\n')
    parts = _core("application/vnd.mathworks.simulink.requirementsData", "Requirement Set", "R2026b")
    parts["slrequirements/data.xml"] = data
    return _zip(parts)


def write_samples(out: str) -> None:
    os.makedirs(out, exist_ok=True)
    files = {"cruise_control.slx": slx("R2026b"), "cruise_control~mdl.slmx": slmx(),
             "CruiseReqs.slreqx": slreqx(key="CC-001"), "cruise_control_r2026a.slx": slx("R2026a"),
             "cruise_architecture.slx": slx("R2026a", architecture=True),
             "cruise_control_harness.slx": harness_slx()}
    for name, data in files.items():
        with open(os.path.join(out, name), "wb") as f:
            f.write(data)


if __name__ == "__main__":
    write_samples(sys.argv[1] if len(sys.argv) > 1 else "samples/simulink")
