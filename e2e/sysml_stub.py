"""A stand-in for a SysML v2 server (OMG Systems Modeling API and Services), for the connector tests.

It serves the REST paths the connector reads:

    GET /<ns>/api/rest/projects
    GET /<ns>/api/rest/projects/{project}/commits
    GET /<ns>/api/rest/projects/{project}/commits/{commit}/elements      (paged: page[size], page[after], Link)

``<ns>`` is any name the test picks. Every namespace has its own configuration, request log and failures, so tests
never disturb each other and one stub serves them all. The test steers it over a small control interface:

    POST /_stub/<ns>/config   (JSON, replaces the configuration of the namespace)
    GET  /_stub/<ns>/log      (the requests the namespace received, with the Authorization header as sent)

Configuration (all optional):

    token        the bearer token the server demands (others get 401)
    paging       false: ignore page[size] and answer everything at once, as SysON does
    cap          the most elements the server puts on one page, whatever the client asks for
    link         "relative" | "foreign" (next page on another origin) | "badport" | "bigport" (an address with a port no parser can read) | "loop" (next page is the page just asked
                 for) | "stuck" (a new address every time, always the same records)
    fail         {"projects"|"commits"|"elements": status}  answer that status
    fail_page    {"page": n, "status": s}  the n-th request for elements fails
    bad          {resource: "json" | "shape" | "junk"}  200 with text, with an object instead of a list, or with
                 unusable records among the elements
    slow         {resource: seconds}  wait before answering
    redirect     {resource: true}  answer 302 with a Location on another origin
    drip         {resource: seconds}  send the answer 1000 bytes at a time with this pause between them
    bomb         {resource: true}  answer 5 MB of elements, gzip-compressed (small on the wire)
    rev          2 adds a newer commit in which one requirement changed and one was added; 3 also repeats the id
                 of the first requirement on a second element
    size         elements of the synthetic "large" project (default 1200)

The data: the project "Vehicle" is a real recording from a SysON server (see backend/tests/fixtures/sysml/README.md),
the others are built here in the property names and shapes of that recording. This is a stand-in: it shows that the
connector reads what it is given; it says nothing about how a real Cameo or other server behaves.
"""

import copy
import gzip
import json
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

PORT = 8000
FIXTURES = Path("/fixtures")
NS = uuid.UUID("5d1c7a52-0000-4000-8000-000000000000")
STATE: dict[str, dict] = {}
LOGS: dict[str, list] = {}
LOCK = threading.Lock()


def uid(name: str) -> str:
    return str(uuid.uuid5(NS, name))


def load(name: str):
    path = FIXTURES / name
    opener = gzip.open if name.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as fh:
        return json.load(fh)


VEHICLE_PROJECT = load("vehicle.project.json")[0]
VEHICLE_COMMITS = load("vehicle.commits.json")
VEHICLE_ELEMENTS = load("vehicle.elements.json.gz")
# a real record, used as the shape of every requirement the stub makes up
TEMPLATE = next(e for e in VEHICLE_ELEMENTS if e["@type"] == "RequirementUsage" and e.get("declaredName"))
SMALL, LARGE, EMPTY = uid("small"), uid("large"), uid("empty")


def element(kind: str, name: str | None, *, short: str | None = None, text=None, owner: str | None = None,
            qualified: str | None = None, key: str | None = None, **extra) -> dict:
    e = copy.deepcopy(TEMPLATE) if kind.startswith("Requirement") else {"@type": kind}
    e.update({"@id": uid(key or f"{kind}:{qualified or name}"), "@type": kind, "declaredName": name, "name": name,
              "declaredShortName": short, "shortName": short, "reqId": None, "text": text or [], "documentation": [],
              "qualifiedName": qualified or name, "owner": {"@id": owner} if owner else None})
    e.update(extra)
    return e


def small(rev: int) -> list[dict]:
    pkg = element("Package", "PumpStation", key="pkg")
    p = pkg["@id"]
    q = "PumpStation::"
    out = [pkg,
           element("RequirementUsage", "maxFlow", short="REQ-1", owner=p, qualified=q + "maxFlow",
                   text=["The pump station shall deliver at least 120 m3/h."
                         if rev == 1 else "The pump station shall deliver at least 150 m3/h."]),
           element("RequirementUsage", "noiseLevel", short="REQ-2", owner=p, qualified=q + "noiseLevel",
                   text=["The sound pressure level shall not exceed 70 dB(A) at 1 m."]),
           element("RequirementUsage", "energy", short="REQ-3", owner=p, qualified=q + "energy",
                   text=["The specific energy demand shall be below 0.5 kWh/m3."]),
           element("RequirementUsage", "peakEnergy", short="REQ-3-1", owner=uid("RequirementUsage:PumpStation::energy"),
                   qualified=q + "energy::peakEnergy", text=["The demand shall be below 0.7 kWh/m3 at peak flow."]),
           element("RequirementDefinition", "ServiceLife", owner=p, qualified=q + "ServiceLife", documentation=[
               {"@id": uid("doc-service-life")}]),
           {"@id": uid("doc-service-life"), "@type": "Documentation", "owner": {"@id": uid("RequirementDefinition:PumpStation::ServiceLife")},
            "body": "The pump shall run 40,000 hours before the first overhaul.", "qualifiedName": None},
           element("PartDefinition", "PumpUnit", owner=p, qualified=q + "PumpUnit"),
           element("PartUsage", "motor", owner=uid("PartDefinition:PumpStation::PumpUnit"),
                   qualified=q + "PumpUnit::motor"),
           element("PartUsage", "impeller", owner=uid("PartDefinition:PumpStation::PumpUnit"),
                   qualified=q + "PumpUnit::impeller"),
           element("PartUsage", None, owner=uid("PartDefinition:PumpStation::PumpUnit")),  # anonymous: skipped
           element("ActionDefinition", "StartPump", owner=p, qualified=q + "StartPump"),
           element("PortDefinition", "Inlet", owner=p, qualified=q + "Inlet"),
           element("InterfaceDefinition", "Hydraulic", owner=p, qualified=q + "Hydraulic"),
           element("UseCaseDefinition", "RunStation", owner=p, qualified=q + "RunStation"),
           element("VerificationCaseDefinition", "FlowTest", owner=p, qualified=q + "FlowTest"),
           element("SatisfyRequirementUsage", None, owner=uid("PartDefinition:PumpStation::PumpUnit"), key="sat-1",
                   satisfiedRequirement={"@id": uid("RequirementUsage:PumpStation::maxFlow")},
                   satisfyingFeature={"@id": uid("PartUsage:PumpStation::PumpUnit::motor")}),
           # noise as a real model has plenty of it
           {"@id": uid("noise-1"), "@type": "OwningMembership", "owner": {"@id": p}},
           {"@id": uid("noise-2"), "@type": "FeatureMembership", "owner": {"@id": p}}]
    if rev >= 2:
        out.append(element("RequirementUsage", "leakage", short="REQ-4", owner=p, qualified=q + "leakage",
                           text=["The shaft seal shall not leak more than 5 ml/h."]))
    if rev >= 3:  # a second element that carries the id of the first requirement
        out.append(element("RequirementUsage", "maxFlowAlternative", short="REQ-1", owner=p,
                           qualified=q + "maxFlowAlternative", text=["The station shall deliver 100 m3/h in reserve mode."]))
    return out


def large(size: int) -> list[dict]:
    pkg = element("Package", "Bulk", key="bulk-pkg")
    out = [pkg]
    i = 0
    while len(out) < size:
        i += 1
        out.append(element("RequirementUsage", f"bulk{i}", short=f"LR-{i:04d}", owner=pkg["@id"],
                           qualified=f"Bulk::bulk{i}", text=[f"Bulk requirement number {i} shall hold."]))
        for n in range(9):  # a model is mostly relationships
            if len(out) < size:
                out.append({"@id": uid(f"large-noise-{i}-{n}"), "@type": "OwningMembership", "owner": {"@id": pkg["@id"]}})
    return out


def world(cfg: dict) -> dict:
    """project id -> {name, commits: [{...}], elements: {commit id: [...]}}"""
    rev = int(cfg.get("rev", 1))
    vid = VEHICLE_PROJECT["@id"]
    projects = {
        vid: {"record": VEHICLE_PROJECT, "commits": VEHICLE_COMMITS, "elements": {VEHICLE_COMMITS[0]["@id"]: VEHICLE_ELEMENTS}},
        LARGE: {"record": {"@id": LARGE, "@type": "Project", "name": "Bulk", "description": None, "created": "2026-01-01T00:00:00Z"},
                "commits": [{"@id": uid("large-c1"), "@type": "Commit", "created": "2026-01-02T00:00:00Z"}],
                "elements": {uid("large-c1"): large(int(cfg.get("size", 1200)))}},
        EMPTY: {"record": {"@id": EMPTY, "@type": "Project", "name": "Nothing yet", "description": None,
                           "created": "2026-01-01T00:00:00Z"}, "commits": [], "elements": {}},
    }
    c1, c2 = uid("small-c1"), uid("small-c2")
    commits = [{"@id": c1, "@type": "Commit", "created": "2026-03-01T08:00:00Z", "description": "first"}]
    elements = {c1: small(1)}
    if rev >= 2:
        commits.append({"@id": c2, "@type": "Commit", "created": "2026-03-02T08:00:00Z", "description": "second"})
        elements[c2] = small(rev)
    projects[SMALL] = {"record": {"@id": SMALL, "@type": "Project", "name": "Pump station", "description": "Synthetic",
                                  "created": "2026-03-01T00:00:00Z"}, "commits": commits, "elements": elements}
    return projects


def junk(records: list) -> list:
    return [*records, None, "text", 17, {"@type": "RequirementUsage", "declaredName": "no id"}, {"@id": "", "@type": "PartUsage"}]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # quiet
        pass

    def _send(self, status: int, body, headers: dict | None = None, raw: bool = False, drip: float = 0.0,
              compress: bool = False):
        data = body.encode() if raw else json.dumps(body).encode()
        headers = dict(headers or {})
        if compress:
            data = gzip.compress(data)
            headers["Content-Encoding"] = "gzip"
        self.send_response(status)
        self.send_header("Content-Type", "text/html" if raw else "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        try:
            if drip:  # a trickle: 1000 bytes, then a pause
                for i in range(0, len(data), 1000):
                    self.wfile.write(data[i:i + 1000])
                    self.wfile.flush()
                    time.sleep(drip)
            else:
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):  # the client gave up
            pass

    def do_POST(self):  # noqa: N802
        m = re.fullmatch(r"/_stub/([^/]+)/config", urlparse(self.path).path)
        if not m:
            return self._send(404, {"error": "not found"})
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        with LOCK:
            STATE[m.group(1)] = json.loads(body or b"{}")
            LOGS[m.group(1)] = []
        self._send(200, {"ok": True})

    def do_GET(self):  # noqa: N802
        url = urlparse(self.path)
        if url.path == "/_stub/health":
            return self._send(200, {"ok": True})
        m = re.fullmatch(r"/_stub/([^/]+)/log", url.path)
        if m:
            return self._send(200, LOGS.get(m.group(1), []))
        m = re.fullmatch(r"/([^/]+)(/api/rest/.*)", url.path)
        if not m:
            return self._send(404, {"error": "not found"})
        ns, path = m.groups()
        cfg = STATE.get(ns, {})
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        entry = {"path": path, "query": query, "auth": self.headers.get("Authorization"), "host": self.headers.get("Host")}
        with LOCK:
            LOGS.setdefault(ns, []).append(entry)
            nth = sum(1 for e in LOGS[ns] if e["path"].endswith("/elements"))
        entry["status"] = self._answer(ns, cfg, path, query, nth)

    def _answer(self, ns: str, cfg: dict, path: str, query: dict, nth: int) -> int:
        resource = None

        def reply(status, body, headers=None, raw=False):
            ok = status == 200
            self._send(status, body, headers, raw, drip=float((cfg.get("drip") or {}).get(resource) or 0) if ok else 0,
                       compress=bool((cfg.get("bomb") or {}).get(resource)) if ok else False)
            return status

        token = cfg.get("token")
        if token and self.headers.get("Authorization") != f"Bearer {token}":
            return reply(401, {"error": "unauthorized"}, {"WWW-Authenticate": "Bearer"})
        world_ = world(cfg)
        rest = path[len("/api/rest/"):].strip("/").split("/")
        if rest == ["projects"]:
            resource, records = "projects", [p["record"] for p in world_.values()]
        elif len(rest) == 3 and rest[0] == "projects" and rest[2] == "commits" and rest[1] in world_:
            resource, records = "commits", world_[rest[1]]["commits"]
        elif (len(rest) == 5 and rest[0] == "projects" and rest[2] == "commits" and rest[4] == "elements"
              and rest[1] in world_ and rest[3] in world_[rest[1]]["elements"]):
            resource, records = "elements", world_[rest[1]]["elements"][rest[3]]
        else:
            return reply(404, {"error": "not found"})
        if (cfg.get("redirect") or {}).get(resource):
            return reply(302, {}, {"Location": f"http://127.0.0.1:{PORT}/{ns}{path}"})
        if (fp := cfg.get("fail_page")) and resource == "elements" and nth == fp["page"]:
            return reply(fp.get("status", 500), {"error": "page failed"})
        if status := (cfg.get("fail") or {}).get(resource):
            return reply(int(status), {"error": "failed on purpose"})
        if delay := (cfg.get("slow") or {}).get(resource):
            time.sleep(float(delay))
        bad = (cfg.get("bad") or {}).get(resource)
        if bad == "json":
            return reply(200, "<html><body>maintenance</body></html>", raw=True)
        if bad == "shape":
            return reply(200, {"error": "this is not a list"})
        if bad == "junk":
            records = junk(records)
        if (cfg.get("bomb") or {}).get(resource):  # small on the wire (gzip), 5 MB once decompressed
            records = [{"@id": f"b{i}", "pad": "a" * 1000} for i in range(5000)]
        if cfg.get("paging", True) is False:
            return reply(200, records)
        asked = query.get("page[size]")
        size = int(asked) if asked and asked.isdigit() else None
        cap = cfg.get("cap")
        if cap:
            size = min(size or cap, int(cap))
        if not size:
            return reply(200, records)
        start = 0
        if after := query.get("page[after]"):
            ids = [r.get("@id") if isinstance(r, dict) else None for r in records]
            start = ids.index(after) + 1 if after in ids else len(records)
        page = records[start:start + size]
        headers = {}
        if start + size < len(records) and page:
            nxt = f"/{ns}{path}?page%5Bafter%5D={quote(str(page[-1].get('@id')))}&page%5Bsize%5D={size}"
            link = cfg.get("link")
            if link == "loop":  # the next page is the page just asked for
                nxt = self.path
            elif link == "stuck":  # a new address every time, the same records behind it
                nxt = f"/{ns}{path}?page%5Bafter%5D={quote(after or '')}&page%5Bsize%5D={size}&n={nth}"
            if link != "relative":
                host = f"127.0.0.1:{PORT}" if link == "foreign" else self.headers.get("Host")
                if link == "badport":  # "sysml-stub:8000.evil.invalid": no port a parser can read
                    host = f"{host}.evil.invalid"
                elif link == "bigport":
                    host = f"{host.split(':')[0]}:99999"
                nxt = f"http://{host}{nxt}"
            headers["Link"] = f'<{nxt}>; rel="next"'
        return reply(200, page, headers)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
