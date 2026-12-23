# Sample files for the connectors

Small, generic files to try the connectors (Project → Connectors) and for the automated tests.

| File | Tool | What it shows |
|---|---|---|
| `enterprise-architect/pressure-transmitter.qea` | Enterprise Architect 16+ model (SQLite) | Packages, requirements with notes, alias, status and tagged values, blocks, an activity, an interface, a test case; satisfy, deriveReqt, verify, trace, realisation and composition connectors. Also the target for *Write back into .qea*. |
| `enterprise-architect/pressure-transmitter.xmi` | EA XMI 2.1 export | The same elements in EA's XMI structure, incl. a SysML «requirement» stereotype application |
| `medini-analyze/hara.xlsx` | medini analyze HARA | Hazardous events with S/E/C, ASIL, safety goals, safe state, FTTI (HE-003 deliberately states QM where ISO 26262 gives ASIL A — the import reports it) |
| `medini-analyze/fmea.csv` | FMEA worksheet | German column names, semicolon-separated; the measure of FM-1 mentions `SYS-1` and is linked as mitigation |
| `simulink/cruise_control.slx` | MATLAB/Simulink model, as saved by R2026b (block diagram as JSON) | Subsystem Controller with the Stateflow chart ModeLogic (states, a transition, a note box) and the atomic subsystem PID, a model reference, ports and blocks |
| `simulink/cruise_control~mdl.slmx` | Requirements Toolbox link set | Implement links from Controller, PID and the state On (the latter to an Ariadne item URL), Verify from the transition, Relate from a port; one link names a requirement that is not in the set and one a block that is not in the model — the import reports both |
| `simulink/CruiseReqs.slreqx` | Requirements Toolbox requirement set | Requirements written in Simulink (CC-001 … CC-003, rich-text description, rationale) and a heading; give a requirement an Ariadne key as Custom ID to link to that item instead |
| `simulink/cruise_control_r2026a.slx` | The same model saved by R2026a (block diagram as XML) | A model is named after its file: saved as `cruise_control.slx` and imported after the R2026b one, it changes nothing — another supported release is no content change |
| `simulink/cruise_architecture.slx` | System Composer architecture (R2026a) | Components and ports instead of subsystems and blocks |
| `simulink/cruise_control_harness.slx` | Simulink Test harness kept in its own file | A harness with an inline system |

The `.qea` file contains the tables of EA's repository schema that the connector reads; it is not a complete EA
project. Regenerate the files with `python backend/tests/connector_fixtures.py samples` (inside the test container).
The Simulink files are synthetic as well: their packages have the parts and element names MATLAB R2026a and R2026b write,
the content is made up (`python backend/tests/simulink_fixtures.py samples/simulink`).
