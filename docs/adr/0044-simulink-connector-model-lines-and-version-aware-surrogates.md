# ADR-0044 Simulink connector: model lines per branch, version-aware surrogates, protected states

**Context.** Model-based development keeps the design in MATLAB/Simulink and the requirements in the ALM tool;
traceability means that a subsystem, a chart or a state can be shown, linked and reviewed as an item, and that a
requirement shows what implements and verifies it. Polarion's Simulink connector (R26.12) sets the expectation:
models of MATLAB R2026a and R2026b, a REST API, version-aware links into branched models, a configuration per project
in which items in protected statuses are skipped. Two things make this harder than the other connectors
([ADR-0032](0032-connector-framework.md)). (1) A model is not a document that is imported once: it lives in Git, it
changes with every commit, and it exists on several branches at the same time — a link to "the model" is ambiguous
unless it names the branch and the commit. (2) Requirement links are kept by the Requirements Toolbox outside the model
(`~mdl.slmx`, `.slreqx`), and Simulink's own requirement ids (`CC-002`) look like Ariadne keys. Running MATLAB on the
server (license, platform, size) or writing a MATLAB plug-in (which cannot be tested without MATLAB) are not options
for a product that every customer installs with `docker compose`. Nothing here is customer-specific, so it belongs
in the master.

**Decision.**

1. **Read the files, not MATLAB.** `.slx`, `.slmx` and `.slreqx` are OPC ZIP packages with documented parts; the
   connector reads the R2026a XML and the R2026b JSON block diagram into the same element model, plus Stateflow charts,
   System Composer architectures and test harnesses. Releases outside R2026a/R2026b are read with a warning, text
   models are refused. The packages are untrusted input: member count, part size, total bytes and compression ratio are
   limited, XML goes through `defusedxml`, encrypted parts are refused. Layout (position, z-order, zoom) is not
   content, so moving a block or saving in the other release changes no item.
2. **A model line is the unit of synchronisation.** A line is (repository, `.slx` path, branch), configured per
   project by a manager. A sync reads the model, its link set and the requirement sets it links to **at the commit the
   branch resolves to** and runs them through the pipeline of [ADR-0032](0032-connector-framework.md) (preview by
   default, mapping as configuration, identity as an external reference). Identity is line + SID — Simulink's stable
   element id — so each branch has its own surrogates and links, and a rename keeps the item.
3. **Version-aware by construction.** Each surrogate version gets the change note `Simulink import (<path> @ <branch>
   <commit>)`; the external reference records the commit last read (`seen`) and the commit the content last changed in
   (`changed_in`); its URL opens the file at `changed_in`. A link never points at a moving branch head. A line can be
   paired with an Ariadne document branch: keys resolve to the branch copies of the requirements, as Polarion moves the
   links of a branched document.
4. **Keys must exist.** A requirement or link names an Ariadne item only if a candidate (custom id, key at the start of
   the summary, item URL) is the key of an item of *this* project; the service looks the candidates up before building
   the model. Everything else is a Simulink requirement (imported per branch by set and SID) or reported as unresolved.
5. **Protected states and ownership of links.** The manager chooses workflow states whose surrogates are protected:
   the pipeline neither updates them nor adds or removes their links, and cleanup never deletes them. Links are owned by
   whoever made them: the external reference records the links a sync created, a later sync removes those that left the
   model and never touches links made in Ariadne. Elements that left the model are marked; deletion is an explicit
   option (and never applies to protected, frozen or released items).
6. **The pipeline grows two hooks, not a second importer.** `run_import` takes the protected states and a `finish`
   callback that runs inside the same savepoint, so link removal and cleanup are part of the preview and of the
   rollback. `ExtObject.ref_data` carries what the reference keeps (line, SID, branch, navigation URL) without being part
   of the content digest.
7. **MATLAB is reached by its own URL.** "Open in Simulink" is MATLAB's navigation URL on the embedded web server of a
   MATLAB on the user's computer (`127.0.0.1:31415`, as `slreq.getExternalURL` builds it); the UI shows it only for
   exactly that origin. Scripts and pipelines use the REST API (sync, element look-up) with a personal access token.

**Consequences.** Customers connect Simulink without installing anything in MATLAB and without MATLAB on the server;
CI syncs after a merge, and reviews see the commit behind every surrogate. The connector depends on the package layout
MathWorks writes — a future release that changes it needs a parser change (the release warning makes that visible
early). Not covered: write-back into the model (requirements reach Simulink via the ReqIF export, which the Requirements
Toolbox imports), links stored inside the model file, Simulink Test result files (results come through the CI formats of
[ADR-0040](0040-verification-exchange-formats.md)), links from the internals of a Requirements Table, and copying links
made in Ariadne to the surrogates of a new branch line. Old single-part Stateflow files are not read.
