"""Demo dataset for the ``function_oriented`` template: a fictional smart climate controller family (project ``NIM``).

Loaded on startup when ``ALMLIGHT_DEMO_DATA=true``, as a second project next to the generic ``DEMO`` project (which
it does not touch, and whose users it does not use). Idempotent: does nothing if the project exists.
``ALMLIGHT_DEMO_SIGN_IN`` and ``ALMLIGHT_DEMO_OPEN_ROLE`` apply as they do for the generic demo project.

Everything here is invented and says so: the customers are marked "(fictional)", the compliance requirements are
simplified paraphrases of what such products have to show and name no real regulation, and there are no real orders,
part numbers, report numbers or people. The records tell one story: a Pro platform whose base evidence is accepted,
an outdoor housing that is still in certification, an offer (Dunmore Retail, fictional) that reuses the base evidence
and needs new evidence for the outdoor housing and the large display, pre-certified Essential and Standard platforms,
a Comfort platform with evidence in every state and a Smart platform offer without any evidence. The Lite platform
has no configuration yet.

The data tables come first, the mechanics (``_Builder``) below. The order of the build steps matters: links belong to
their source item and a frozen source cannot get new links, so every link is created before the lifecycles run; and
one requirement is refined right after its evidence was accepted, before any other link points at it, so that exactly
one ``demonstrates`` link is suspect.
"""

from __future__ import annotations

import logging
import secrets
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core.config import get_settings
from almlight.core.security import hash_password, verify_password
from almlight.modules.audit import service as audit
from almlight.modules.baselines import service as baselines
from almlight.modules.diagrams import service as diagrams
from almlight.modules.identity.models import User
from almlight.modules.identity.service import create_user
from almlight.modules.items import service as items
from almlight.modules.items.models import Item
from almlight.modules.links import service as links
from almlight.modules.projects import service as projects
from almlight.modules.projects.models import Project, ProjectMember
from almlight.modules.verification import service as verification
from almlight.modules.workflow import engine

log = logging.getLogger("almlight.seed")
NIM_KEY = "NIM"
DEMO_PASSWORD = "demo1234"
TEMPLATE_KEY = "function_oriented"

PROJECT_NAME = "Nimbus Climate Controller (fictional demo)"
DESCRIPTION = (
    "Fictional demo data for the function-oriented template: every record of this project is invented. The customers "
    "are marked \"(fictional)\"; there are no real orders, part numbers, test reports or people. The compliance "
    "requirements are simplified paraphrases of what a connected climate controller has to show in several markets, "
    "not regulatory text. The product line, its platforms and its markets are made up for the demonstration."
)

# --- people (fictional) -------------------------------------------------------------------------------------

USERS = (  # username, display name, role
    ("ines", "Ines - Function lead (demo)", "contributor"),
    ("paul", "Paul - Customer project engineer (demo)", "contributor"),
    ("vera", "Vera - Compliance and verification (demo)", "reviewer"),
    ("theo", "Theo - Test and simulation (demo)", "reviewer"),
    ("mona", "Mona - Platform lead (demo)", "manager"),
)

# --- feature model ------------------------------------------------------------------------------------------

FEATURES = (  # code, title, kind, child group, parent code
    ("PLATFORM", "Platform", "mandatory", "alternative", None),
    ("LITE", "Lite platform - basic thermostat", "optional", "none", "PLATFORM"),
    ("ESSENTIAL", "Essential platform - basic, pre-certified", "optional", "none", "PLATFORM"),
    ("STANDARD", "Standard platform - pre-certified", "optional", "none", "PLATFORM"),
    ("COMFORT", "Comfort platform - with humidity control", "optional", "none", "PLATFORM"),
    ("SMART", "Smart platform - connected", "optional", "none", "PLATFORM"),
    ("PRO", "Pro platform - flagship with display", "optional", "none", "PLATFORM"),
    ("MARKET", "Market", "mandatory", "alternative", None),
    ("EU", "European Union", "optional", "none", "MARKET"),
    ("UK", "United Kingdom", "optional", "none", "MARKET"),
    ("NA", "North America", "optional", "none", "MARKET"),
    ("JP", "Japan", "optional", "none", "MARKET"),
    ("AU", "Australia", "optional", "none", "MARKET"),
    ("OPTIONS", "Options", "optional", "none", None),
    ("OUTDOOR", "Outdoor housing", "optional", "none", "OPTIONS"),
    ("HUMIDITY", "Humidity sensor", "optional", "none", "OPTIONS"),
    ("BATTERY", "Battery backup", "optional", "none", "OPTIONS"),
    ("METER", "Energy metering", "optional", "none", "OPTIONS"),
    ("DISPLAY", "Display", "optional", "alternative", "OPTIONS"),
    ("DISP_STD", "Display up to 4 inch", "optional", "none", "DISPLAY"),
    ("DISP_XL", "Touch display 7 inch", "optional", "none", "DISPLAY"),
)
FEATURE_REQUIRES = (("OUTDOOR", "PRO"), ("DISP_XL", "PRO"))

VARIANTS = (  # title, selection, customer, market, platform
    ("Brightwell Homes (fictional) - EU, Pro without outdoor housing",
     ["PLATFORM", "PRO", "MARKET", "EU", "OPTIONS", "HUMIDITY", "BATTERY", "METER", "DISPLAY", "DISP_STD"],
     "Brightwell Homes (fictional)", "EU", "PRO"),
    ("Cobalt Estates (fictional) - North America, Pro with outdoor housing",
     ["PLATFORM", "PRO", "MARKET", "NA", "OPTIONS", "OUTDOOR", "HUMIDITY", "METER", "DISPLAY", "DISP_STD"],
     "Cobalt Estates (fictional)", "NA", "PRO"),
    ("Dunmore Retail (fictional) - UK, Pro with outdoor housing and 7-inch display",
     ["PLATFORM", "PRO", "MARKET", "UK", "OPTIONS", "OUTDOOR", "HUMIDITY", "METER", "DISPLAY", "DISP_XL"],
     "Dunmore Retail (fictional)", "UK", "PRO"),
    ("Elmstead Hotels (fictional) - Japan, Essential pre-certified",
     ["PLATFORM", "ESSENTIAL", "MARKET", "JP", "OPTIONS", "METER"],
     "Elmstead Hotels (fictional)", "JP", "ESSENTIAL"),
    ("Brightwell Homes (fictional) - EU, Comfort",
     ["PLATFORM", "COMFORT", "MARKET", "EU", "OPTIONS", "HUMIDITY", "METER"],
     "Brightwell Homes (fictional)", "EU", "COMFORT"),
    ("Fenwick Facilities (fictional) - UK, Standard",
     ["PLATFORM", "STANDARD", "MARKET", "UK", "OPTIONS", "HUMIDITY", "METER", "DISPLAY", "DISP_STD"],
     "Fenwick Facilities (fictional)", "UK", "STANDARD"),
    ("Garnet Properties (fictional) - Japan, Smart (offer)",
     ["PLATFORM", "SMART", "MARKET", "JP", "OPTIONS", "HUMIDITY", "BATTERY", "METER", "DISPLAY", "DISP_STD"],
     "Garnet Properties (fictional)", "JP", "SMART"),
)
VARIANT_STATE = ("released", "in_work", "in_work", "released", "in_work", "released", "in_work")

# --- compliance requirements (paraphrases, not regulatory text) ---------------------------------------------

_SIMPLIFIED = " (Simplified paraphrase, not regulatory text.)"
ALL_MARKETS = ["eu", "uk", "na", "jp", "au"]
CERTS = (
    # id, title, description, regulation, clause, jurisdiction, method, applicability, final state
    ("cert.A", "Insulation and creepage distances",
     "The mains-side insulation and creepage distances withstand the rated voltage and the specified overvoltage; no "
     "part becomes live to the touch." + _SIMPLIFIED,
     "electrical_safety", "5.2", ALL_MARKETS, "test", None, "approved"),
    ("cert.B", "Immunity to fast transients and surges",
     "The unit keeps working, or falls back to a safe state, under the specified transients and surges on the mains "
     "and signal lines." + _SIMPLIFIED,
     "emc", "6.1", ALL_MARKETS, "test", None, "approved"),
    ("cert.C", "Conducted and radiated emissions",
     "The unit keeps its conducted and radiated emissions below the specified limits." + _SIMPLIFIED,
     "emc", "6.2", ALL_MARKETS, "test", None, "approved"),
    ("cert.D", "Emissions with a display module",
     "The emission limits are kept with every display module that can be fitted to the unit." + _SIMPLIFIED,
     "emc", "6.3", ALL_MARKETS, "test", None, "approved"),
    ("cert.E", "Fire behaviour of housing plastics",
     "Plastics of the housing and of the battery compartment stay within the specified fire-behaviour class."
     + _SIMPLIFIED,
     "electrical_safety", "7.1", ALL_MARKETS, "test", None, "approved"),
    ("cert.F", "Glow-wire resistance of terminals",
     "Terminal blocks and the parts that hold them meet the glow-wire requirements." + _SIMPLIFIED,
     "electrical_safety", "7.2", ALL_MARKETS, "test", None, "approved"),
    ("cert.G", "Ingress protection of the outdoor housing",
     "The outdoor housing meets its ingress protection class against dust and water." + _SIMPLIFIED,
     "electrical_safety", "8.1", ALL_MARKETS, "test", "OUTDOOR", "approved"),
    ("cert.H", "Safe installation and use",
     "Installation, user-accessible parts and the behaviour on a fault are safe for the installer and the "
     "user." + _SIMPLIFIED,
     "electrical_safety", "9.1", ["eu", "uk", "na"], "similarity", None, "approved"),
    ("cert.I", "Energy efficiency declaration",
     "The declared energy consumption and the control quality behind the efficiency class are backed by "
     "measurements." + _SIMPLIFIED,
     "energy", "Annex II", ["eu", "uk"], "test", None, "approved"),
    ("cert.J", "Outdoor housing keeps its protection after weathering",
     "Under the (invented) market rule for outdoor units, the housing keeps its ingress protection after UV exposure "
     "and weathering.",
     "market_specific", "Rule 1 (fictional)", ["na"], "analysis", "OUTDOOR", "review"),
    ("cert.K", "Enclosure seal holds after thermal cycling",
     "Under the (invented) market rule for outdoor units, the enclosure seal keeps tight after repeated thermal "
     "cycling.",
     "market_specific", "Rule 2 (fictional)", ["na"], "test", "OUTDOOR", "draft"),
)

# --- stakeholder requirements -------------------------------------------------------------------------------

ARS = (
    # id, title, description, customer, priority, applicability, final state
    ("ar.1", "Room temperature set and held in steps of 0.1 K",
     "The unit shows and holds the room temperature in steps of 0.1 K.",
     "Brightwell Homes (fictional)", "must", "PRO and EU", "approved"),
    ("ar.2", "Display up to 4 inch",
     "The unit carries a display up to 4 inch; this display variant is covered by the evidence.",
     "Brightwell Homes (fictional)", "should", "DISP_STD and EU", "approved"),
    ("ar.3", "Outdoor housing for rain and direct sun",
     "The outdoor housing is rated for rain and direct sun. The customer asks for a higher protection class (see the "
     "change request).",
     "Cobalt Estates (fictional)", "must", "OUTDOOR and NA", "review"),
    ("ar.4", "Certified with outdoor housing in North America by the agreed delivery date",
     "The first delivery of units with outdoor housing is due in the agreed quarter (invented date); the "
     "certification must be in place by then.",
     "Cobalt Estates (fictional)", "must", "OUTDOOR and NA", "approved"),
    ("ar.5", "Touch display with 7 inch diagonal",
     "The unit carries a 7-inch touch display; the emission evidence also has to cover this size.",
     "Dunmore Retail (fictional)", "must", "DISP_XL and UK", "approved"),
    ("ar.6", "Housing can be opened and re-sealed repeatedly by the installer",
     "The installer can open the outdoor housing for service and re-seal it without special tools.",
     "Dunmore Retail (fictional)", "must", "OUTDOOR and UK", "draft"),
    ("ar.7", "Re-use of an existing evidence package",
     "The unit is based on a platform whose evidence package is already accepted; no new test campaign is planned "
     "for the order.",
     "Elmstead Hotels (fictional)", "must", "ESSENTIAL and JP", "approved"),
    ("ar.8", "Humidity setpoint adjustable on the unit",
     "The humidity setpoint can be adjusted on the unit without tools.",
     "Brightwell Homes (fictional)", "should", "COMFORT and EU", "approved"),
)

# --- system and module requirements -------------------------------------------------------------------------

SYS_SECTIONS = ("Safety and EMC", "Materials and fire", "Outdoor housing", "Electronics and control",
                "Customer-specific")
SYS = (
    # id, section, title, description, kind, method, safety relevant, applicability, derives from, final state
    ("sys.1", 0, "The unit keeps the specified insulation distances", "Insulation and creepage design rules.",
     "regulatory", "test", True, None, ["cert.A"], "approved"),
    ("sys.2", 0, "The unit passes the immunity tests",
     "Electronics and firmware keep working or fall back to a safe state under transients and surges.",
     "regulatory", "test", True, None, ["cert.B", "cert.H"], "approved"),
    ("sys.3", 0, "The unit keeps its emissions within limits",
     "Layout and filtering for conducted and radiated emissions.",
     "regulatory", "test", True, None, ["cert.C"], "approved"),
    ("sys.4", 0, "Emissions stay within limits with a display up to 4 inch",
     "The emission limits hold for the display size up to 4 inch.",
     "regulatory", "test", True, "DISP_STD", ["cert.D", "ar.2"], "approved"),
    ("sys.5", 0, "Emissions stay within limits with the 7-inch display",
     "The emission limits hold for the 7-inch touch display; the evidence is still outstanding.",
     "regulatory", "test", True, "DISP_XL", ["cert.D", "ar.5"], "draft"),
    ("sys.6", 1, "Housing plastics meet the fire-behaviour class", "Material selection by fire-behaviour class.",
     "regulatory", "test", True, None, ["cert.E"], "approved"),
    ("sys.7", 1, "Terminals pass the glow-wire test", "Terminal block material and holder design.",
     "regulatory", "test", True, None, ["cert.F"], "approved"),
    ("sys.8", 2, "The outdoor housing keeps its ingress protection class", "Applies only with the outdoor housing.",
     "regulatory", "test", True, "OUTDOOR", ["cert.G"], "review"),
    ("sys.9", 2, "The outdoor housing keeps its protection after weathering",
     "Also after UV exposure and years of service.",
     "environmental", "analysis", True, "OUTDOOR", ["cert.J", "ar.3"], "review"),
    ("sys.10", 2, "The housing seal holds after thermal cycling",
     "Also after the installer has opened and closed the housing.",
     "environmental", "test", True, "OUTDOOR", ["cert.K", "ar.6"], "draft"),
    ("sys.11", 3, "The room temperature is measured with 0.1 K resolution", "Measuring chain and filtering.",
     "performance", "test", False, "PRO and EU", ["ar.1"], "approved"),
    ("sys.12", 3, "The control loop keeps the setpoint within 0.5 K",
     "Control quality determines the declared energy efficiency.",
     "functional", "test", False, None, ["cert.I"], "approved"),
    ("sys.13", 4, "No new test campaign for an existing platform",
     "The platform is delivered with its accepted evidence package.",
     "constraint", "inspection", False, "ESSENTIAL and JP", ["ar.7"], "approved"),
    ("sys.14", 4, "The humidity setpoint is adjustable without tools", "Operation on the unit itself.",
     "functional", "demonstration", False, "COMFORT and EU", ["ar.8"], "approved"),
)
MRQ = (
    # id, title, description, discipline, applicability, derives from, final state
    ("mrq.1", "Power supply tolerates the surge levels of the immunity test",
     "Dimensioned with reserve to the test level.",
     "hardware", None, ["sys.2"], "approved"),
    ("mrq.2", "Gasket compression stays within limits over the temperature range", "Compression set per design rule.",
     "mechanical", "OUTDOOR", ["sys.10"], "draft"),
    ("mrq.3", "Cable gland keeps its seal after repeated installation", "Clearance and guidance sized for re-use.",
     "mechanical", "OUTDOOR", ["sys.9", "sys.10"], "review"),
    ("mrq.4", "Display connector and shielding keep the emissions low", "Shielding and routing rules fixed.",
     "hardware", None, ["sys.4", "sys.5"], "approved"),
    ("mrq.5", "Relay driver limits the switching currents", "Current limit without overload.",
     "electrical", None, ["sys.12"], "approved"),
    ("mrq.6", "Terminal blocks from a tested material grade", "Grade and holder as a tested combination.",
     "mechanical", None, ["sys.7"], "approved"),
)

# --- functions (customer function with technical sub-functions) ---------------------------------------------

FUNCTIONS = (
    # id, title, description, owner, disciplines, shelf status, applicability, final state, sub-functions (id, title,
    # shelf status, disciplines)
    ("fn.safe", "Operate safely and compliantly", "Isolation, immunity and emissions behaviour in every market.",
     "ines", ("hardware", "mechanical"), "pre_certified", None, "released",
     (("fn.safe.isolation", "Isolate mains from the low-voltage side", "pre_certified", ("hardware",)),
      ("fn.safe.failsafe", "Fall back to a safe state on a fault", "pre_certified", ("hardware", "software")),
      ("fn.safe.display_emc", "Keep emissions low with the display", "verified", ("hardware",)))),
    ("fn.control", "Regulate the room temperature", "Measure the temperature and hold the setpoint.",
     "ines", ("hardware", "software", "electrical"), "verified", None, "released",
     (("fn.control.sense", "Measure the room temperature", "verified", ("hardware", "software")),
      ("fn.control.switch", "Switch the heating or cooling output", "verified", ("electrical", "hardware")))),
    ("fn.outdoor", "Operate outdoors", "The outdoor housing seals the electronics against the weather.",
     "ines", ("mechanical",), "in_development", "OUTDOOR", "frozen",
     (("fn.outdoor.seal", "Seal the housing", "in_development", ("mechanical",)),
      ("fn.outdoor.service", "Re-seal the housing after service", "concept", ("mechanical",)))),
    ("fn.backup", "Keep running during a power cut", "Battery backup for the clock and the setpoints.",
     "ines", ("electrical", "hardware"), "verified", "BATTERY", "released",
     (("fn.backup.switch", "Switch to the battery", "verified", ("electrical",)),)),
    ("fn.humidity", "Control the humidity", "Measure the humidity and hold its setpoint.",
     "ines", ("hardware", "software"), "verified", "HUMIDITY", "released",
     (("fn.humidity.sense", "Measure the humidity", "verified", ("hardware",)),)),
    ("fn.display", "Show the status on a display", "Display, data and power for the status display.",
     "ines", ("hardware", "software"), "in_development", "DISPLAY", "released",
     (("fn.display.drive", "Drive and position the display", "in_development", ("hardware",)),
      ("fn.display.link", "Provide data and power to the display", "verified", ("electrical",)))),
    ("fn.mount", "Install the unit on site", "An electrician can install and wire the unit without special tools.",
     "ines", ("mechanical", "hardware"), "concept", None, "released",
     (("fn.mount.depth", "Keep the installation steps few", "concept", ("mechanical",)),)),
    ("fn.energy", "Report the energy use", "Meter and report the consumption.",
     "ines", ("electrical",), "pre_certified", None, "released",
     (("fn.energy.meter", "Meter the load", "pre_certified", ("electrical",)),)),
)
# the shelf: function x platform -> offering (a missing cell = not offered)
OFFERED = {
    "fn.safe": dict.fromkeys(("LITE", "ESSENTIAL", "STANDARD", "COMFORT", "SMART", "PRO"), "standard"),
    "fn.control": {"LITE": "standard", "ESSENTIAL": "standard", "STANDARD": "standard", "COMFORT": "premium",
                   "SMART": "premium", "PRO": "premium"},
    "fn.outdoor": {"PRO": "option"},
    "fn.backup": {"COMFORT": "option", "SMART": "option", "PRO": "standard"},
    "fn.humidity": {"STANDARD": "option", "COMFORT": "standard", "SMART": "standard", "PRO": "premium"},
    "fn.display": {"ESSENTIAL": "option", "STANDARD": "standard", "COMFORT": "standard", "SMART": "standard",
                   "PRO": "premium"},
    "fn.mount": {"LITE": "standard", "ESSENTIAL": "standard", "STANDARD": "standard", "COMFORT": "option",
                 "SMART": "option", "PRO": "premium"},
    "fn.energy": {"ESSENTIAL": "option", "STANDARD": "standard", "COMFORT": "standard", "SMART": "standard",
                  "PRO": "standard"},
}

# --- system elements: product structure ---------------------------------------------------------------------

ELEMENTS = (
    # id, title, level, discipline, parent, reuse strategy, applicability, final state
    ("el.platform", "Pro platform controller", "product", "mechatronic", None, "reused", None, "released"),
    ("el.unit", "Pro controller unit", "system", "mechatronic", "el.platform", "reused", None, "released"),
    ("el.housing", "Indoor housing", "module", "mechanical", "el.unit", "reused", None, "released"),
    ("el.terminals", "Terminal assembly", "module", "electrical", "el.unit", "reused", None, "released"),
    ("el.pcb", "Main control board", "module", "hardware", "el.unit", "modified", None, "released"),
    ("el.psu", "Power supply", "module", "electrical", "el.unit", "purchased", None, "released"),
    ("el.display_mount", "Display frame and shielding", "module", "mechanical", "el.unit", "modified", None,
     "released"),
    ("el.control_sw", "Control algorithm", "module", "software", "el.unit", "modified", None, "released"),
    ("el.sensor_board", "Sensor module", "module", "hardware", "el.unit", "purchased", None, "released"),
    ("el.relay", "Relay output stage", "module", "electrical", "el.unit", "purchased", None, "released"),
    ("el.ui", "Dial and buttons", "module", "hardware", "el.unit", "reused", None, "released"),
    ("el.mcu_fw", "Controller firmware", "module", "software", "el.unit", "modified", None, "released"),
    ("el.power_board", "Power board", "module", "electrical", "el.unit", "reused", None, "released"),
    ("el.harness", "Wiring harness", "module", "electrical", "el.unit", "modified", None, "released"),
    ("el.outdoor_housing", "Outdoor housing", "module", "mechanical", "el.unit", "new", "OUTDOOR", "frozen"),
    ("el.battery_pack", "Battery pack", "module", "electrical", "el.unit", "reused", "BATTERY", "released"),
    ("el.humidity_probe", "Humidity probe", "module", "hardware", "el.unit", "reused", "HUMIDITY", "released"),
    ("el.plastics", "Housing plastics", "module", "mechanical", "el.unit", "modified", None, "released"),
    ("el.mains_terminal", "Mains terminal block", "component", "electrical", "el.terminals", "standard", None,
     "released"),
    ("el.sensor", "Temperature sensing element", "component", "hardware", "el.sensor_board", "modified", None,
     "released"),
    ("el.cover", "Weatherproof cover", "component", "mechanical", "el.outdoor_housing", "new", "OUTDOOR", "frozen"),
    ("el.gasket", "Gasket", "component", "mechanical", "el.outdoor_housing", "new", "OUTDOOR", "in_work"),
    ("el.latch", "Latch", "component", "mechanical", "el.outdoor_housing", "new", "OUTDOOR", "in_work"),
    ("el.service_seal", "Service seal", "component", "mechanical", "el.outdoor_housing", "new", "OUTDOOR", "in_work"),
    ("el.display_small", "Display module up to 4 inch", "component", "hardware", "el.display_mount", "purchased",
     "DISP_STD", "released"),
    ("el.display_xl", "Touch display 7 inch", "component", "hardware", "el.display_mount", "purchased", "DISP_XL",
     "in_work"),
    ("el.meter", "Energy metering chip", "component", "electrical", "el.power_board", "purchased", "METER",
     "released"),
    ("el.polymer", "Housing polymer", "component", "mechanical", "el.plastics", "modified", None, "released"),
    ("el.label", "Front label", "component", "mechanical", "el.plastics", "modified", None, "released"),
)
BOM = (  # parent, child, find number, quantity
    ("el.platform", "el.unit", "10", 1), ("el.unit", "el.housing", "20", 1), ("el.unit", "el.terminals", "30", 2),
    ("el.unit", "el.pcb", "40", 1), ("el.unit", "el.psu", "50", 1), ("el.unit", "el.outdoor_housing", "60", 1),
    ("el.terminals", "el.mains_terminal", "31", 2), ("el.outdoor_housing", "el.gasket", "61", 2),
    ("el.plastics", "el.polymer", "81", 1),
)
INTERFACES = (  # id, title, kind, standardized, elements it connects
    ("if.wiring", "Terminal wiring interface (installation - unit)", "mechanical", True, ("el.mains_terminal",)),
    ("if.mains", "Mains supply interface", "electrical", True, ("el.power_board",)),
    ("if.building", "Data interface to the customer's building system", "data", False, ("el.mcu_fw",)),
)
REALIZES = (  # element -> function
    ("el.housing", "fn.safe.isolation"), ("el.mains_terminal", "fn.safe.isolation"), ("el.psu", "fn.safe.failsafe"),
    ("el.display_mount", "fn.safe.display_emc"), ("el.display_mount", "fn.display.drive"),
    ("el.sensor_board", "fn.control.sense"), ("el.mcu_fw", "fn.control.sense"), ("el.relay", "fn.control.switch"),
    ("el.control_sw", "fn.control"), ("el.cover", "fn.outdoor.seal"), ("el.latch", "fn.outdoor.seal"),
    ("el.service_seal", "fn.outdoor.service"), ("el.battery_pack", "fn.backup.switch"),
    ("el.humidity_probe", "fn.humidity.sense"), ("el.harness", "fn.display.link"),
    ("el.power_board", "fn.energy.meter"), ("el.meter", "fn.energy"), ("el.housing", "fn.mount.depth"),
    ("el.unit", "fn.safe"), ("el.outdoor_housing", "fn.outdoor"), ("el.battery_pack", "fn.backup"),
    ("el.humidity_probe", "fn.humidity"), ("el.display_mount", "fn.display"), ("el.housing", "fn.mount"),
)
SATISFIES = (  # function or element -> requirement
    ("fn.safe", "cert.A"), ("fn.safe", "cert.B"), ("fn.safe", "cert.C"), ("fn.safe.display_emc", "cert.D"),
    ("fn.safe.failsafe", "cert.H"), ("fn.outdoor", "cert.J"), ("fn.outdoor.service", "cert.K"),
    ("fn.control", "sys.12"), ("fn.humidity", "ar.8"), ("fn.display.drive", "ar.2"),
    ("el.polymer", "cert.F"), ("el.label", "cert.E"), ("el.cover", "cert.G"), ("el.psu", "cert.H"),
    ("el.unit", "cert.I"), ("el.pcb", "mrq.1"), ("el.service_seal", "mrq.2"),
    ("el.latch", "mrq.3"), ("el.display_mount", "mrq.4"), ("el.sensor_board", "mrq.5"), ("el.plastics", "mrq.6"),
    ("el.humidity_probe", "sys.14"), ("fn.safe.isolation", "sys.1"), ("fn.control.sense", "sys.11"),
    ("fn.control.switch", "sys.12"), ("fn.outdoor.seal", "sys.9"), ("fn.display", "ar.2"),
    ("fn.display.link", "cert.I"), ("fn.energy", "cert.I"), ("fn.energy.meter", "cert.I"),
    # what each customer function has to show to the certifying body (the shelf's evidence readiness)
    ("fn.control", "cert.H"), ("fn.control", "cert.I"), ("fn.humidity", "cert.H"), ("fn.humidity", "cert.I"),
    ("fn.display.drive", "cert.D"), ("fn.display", "cert.E"), ("fn.backup", "cert.E"), ("fn.mount", "cert.H"),
)

# --- functional chains --------------------------------------------------------------------------------------

CHAINS = (
    # id, title, kind, summary, applicability, delivered functions, final state, steps (item id, role)
    ("fc.safety", "Mains-to-logic safety path", "energy",
     "The path from the mains terminal to the logic side that has to survive the insulation and surge tests.",
     None, ("fn.safe",), "released",
     (("el.mains_terminal", "takes the mains in"), ("el.terminals", "routes the line"),
      ("el.housing", "separates the circuits"), ("el.pcb", "isolates the logic side"),
      ("el.psu", "limits the energy"), ("el.display_mount", "contains the emissions"))),
    ("fc.control", "Room temperature control loop", "operation",
     "From the user's wish to the sensed temperature and the switched output.",
     None, ("fn.control",), "released",
     (("el.ui", "takes the wish"), ("el.mcu_fw", "runs the loop"), ("el.sensor_board", "measures"),
      ("el.relay", "switches the output"), ("el.control_sw", "keeps the setpoint"),
      ("el.sensor", "senses the room"))),
    ("fc.outdoor", "Outdoor housing: seal, install, re-seal", "operation",
     "The housing keeps the weather out and can be opened and re-sealed in service.",
     "OUTDOOR", ("fn.outdoor",), "in_work",
     (("el.cover", "closes the housing"), ("el.gasket", "seals the cover"),
      ("el.latch", "holds the cover closed"), ("el.service_seal", "re-seals after service"))),
    ("fc.power", "Power and building-system data path", "energy",
     "From the mains interface through the power board to the display and the customer's building system.",
     None, ("fn.energy", "fn.display"), "released",
     (("if.mains", "feeds the unit"), ("el.power_board", "distributes the power"),
      ("el.harness", "carries the lines"), ("el.display_mount", "carries the display"),
      ("if.building", "hands the data to the customer"))),
)

# --- test cases ---------------------------------------------------------------------------------------------

TESTS = (
    # id, title, method, kind, physical tests, level, applicability, verifies, final state
    ("tc.1", "Surge immunity and fault injection test", "physical_test", "emc", 2, "system", None,
     ("cert.B", "cert.H", "sys.2"), "ready"),
    ("tc.2", "Radiated emissions test", "physical_test", "emc", 1, "system", None, ("cert.C", "sys.3"), "ready"),
    ("tc.3", "Insulation and creepage test", "physical_test", "safety", 1, "system", None,
     ("cert.A", "sys.1"), "ready"),
    ("tc.4", "Emissions test with a display up to 4 inch", "physical_test", "emc", 2, "system", "DISP_STD",
     ("cert.D", "sys.4", "mrq.4", "ar.2"), "ready"),
    ("tc.5", "Emissions test with the 7-inch display", "physical_test", "emc", 2, "system", "DISP_XL",
     ("cert.D", "sys.5", "mrq.4", "ar.5"), "draft"),
    ("tc.6", "Fire-behaviour test of the housing plastics", "physical_test", "fire_behaviour", 3, "unit", None,
     ("cert.E", "sys.6"), "ready"),
    ("tc.7", "Glow-wire test of the terminals", "physical_test", "fire_behaviour", 2, "integration", None,
     ("cert.F", "sys.7", "mrq.6"), "ready"),
    ("tc.8", "Ingress test of the outdoor housing", "physical_test", "ingress", 2, "unit", "OUTDOOR",
     ("cert.G", "sys.8"), "ready"),
    ("tc.9", "Seal test after thermal cycling", "physical_test", "environmental", 2, "integration", "OUTDOOR",
     ("cert.K", "sys.10", "mrq.2", "mrq.3", "ar.6"), "ready"),
    ("tc.10", "Weathering and UV endurance of the housing", "physical_test", "endurance", 1, "integration", "OUTDOOR",
     ("cert.J", "sys.9"), "ready"),
    ("tc.11", "Control loop functional test", "physical_test", "functional", 1, "system", None,
     ("cert.I", "sys.12", "sys.11", "ar.1"), "ready"),
    ("tc.12", "Endurance of the relay output", "physical_test", "endurance", 1, "integration", None,
     ("cert.I", "mrq.5"), "ready"),
    ("tc.13", "Standby and operating power measurement", "physical_test", "functional", 1, "system", None,
     ("cert.I",), "ready"),
    ("tc.14", "Electromagnetic simulation - pre-check", "simulation", "emc", 0, "system", None,
     ("cert.B", "sys.2", "mrq.1"), "ready"),
)
TEST_STEPS = {
    "tc.9": [{"step": "Cycle the housing between the low and the high temperature", "expected": "Cycles completed"},
             {"step": "Run the ingress check after the last cycle", "expected": "No water ingress"},
             {"step": "Measure the seal compression", "expected": "Compression within the limit"}],
    "tc.11": [{"step": "Set the setpoint to 21.0 degrees", "expected": "The setpoint is shown"},
              {"step": "Let the room settle for the specified time", "expected": "Temperature within 0.5 K"},
              {"step": "Change the setpoint by 2 K", "expected": "The new setpoint is reached without overshoot"}],
    "tc.3": [{"step": "Apply the test voltage between mains and accessible parts", "expected": "No breakdown"}],
}

# test runs: title, variant index, test facility, test sample, [(test case, result, minutes)], final state
RUNS = (
    ("Qualification campaign Pro platform", 0, "EMC and safety laboratory (demo)", "Sample PRO-01 (fictional)",
     (("tc.1", "passed", 180), ("tc.2", "passed", 120), ("tc.3", "passed", 90), ("tc.4", "passed", 150),
      ("tc.6", "passed", 60), ("tc.7", "passed", 60), ("tc.11", "passed", 30), ("tc.12", "passed", 600),
      ("tc.13", "passed", 240)), "completed"),
    ("Outdoor housing campaign - Cobalt Estates (fictional), North America", 1, "Environmental chamber (demo)",
     "Sample PRO-02 with outdoor housing (fictional)",
     (("tc.8", "passed", 70), ("tc.9", "failed", 140), ("tc.10", "not_run", 0)), "in_progress"),
    ("Surge simulation - Dunmore Retail (fictional)", 2, "Simulation cluster (demo)",
     "Simulation model PRO (fictional)", (("tc.14", "passed", 480),), "completed"),
    ("Qualification Essential - safety and immunity", 3, "EMC and safety laboratory (demo)",
     "Sample ESS-01 (fictional)", (("tc.1", "passed", 170), ("tc.2", "passed", 110), ("tc.3", "passed", 80)),
     "completed"),
    ("Qualification Essential - materials", 3, "Materials laboratory (demo)", "Sample ESS-02 (fictional)",
     (("tc.6", "passed", 55), ("tc.7", "passed", 55)), "completed"),
    ("Qualification campaign Standard platform", 5, "EMC, safety and materials laboratory (demo)",
     "Sample STD-01 (fictional)",
     (("tc.1", "passed", 175), ("tc.2", "passed", 115), ("tc.3", "passed", 85), ("tc.4", "passed", 150),
      ("tc.6", "passed", 58), ("tc.7", "passed", 57)), "completed"),
)
DOCUMENTS = (
    ("doc.essential", "Compliance file Essential platform (fictional)"),
    ("doc.predecessor", "Reference documentation of the predecessor platform (fictional)"),
)

# --- evidence: the applicability expression of each item is what the evidence view evaluates ----------------

EVIDENCE = {
    # id: title, kind, method, applicability, demonstrates, based on, final state, requested by, approved by,
    #     submission status, days since the report
    "ev.comfort_static": ("Insulation and creepage report - Comfort platform", "test_report", "test", "COMFORT",
                          ("cert.A",), ("tc.3",), "accepted", "theo", "vera", "submitted", 120),
    "ev.pro_immunity": ("Immunity and emissions test report - Pro platform", "test_report", "test", "PRO",
                        ("cert.B", "cert.C"), ("tc.1", "tc.2", "run.0"), "accepted", "theo", "vera", "accepted", 200),
    "ev.pro_static": ("Insulation and creepage report - Pro platform", "test_report", "test", "PRO", ("cert.A",),
                      ("tc.3", "run.0"), "accepted", "theo", "vera", "accepted", 200),
    "ev.pro_flame": ("Fire-behaviour report of the housing plastics - Pro platform", "test_report", "test", "PRO",
                     ("cert.E",), ("tc.6", "run.0"), "accepted", "theo", "vera", "accepted", 190),
    "ev.pro_glow": ("Glow-wire test report - Pro platform", "test_report", "test", "PRO", ("cert.F",),
                    ("tc.7", "run.0"), "accepted", "theo", "vera", "accepted", 190),
    "ev.pro_display": ("Display emissions report (up to 4 inch) - Pro platform", "test_report", "test",
                       "PRO and DISP_STD", ("cert.D",), ("tc.4", "run.0"), "accepted", "theo", "vera", "accepted", 180),
    "ev.pro_perf": ("Energy and control performance analysis - Pro platform", "analysis_report", "analysis", "PRO",
                    ("cert.I",), ("tc.11", "tc.12", "tc.13", "run.0"), "accepted", "paul", "theo", "accepted", 170),
    "ev.pro_safe_use": ("Similarity statement: safe installation and use - Pro platform", "similarity_statement",
                        "similarity", "PRO", ("cert.H",), ("tc.1", "doc.predecessor"), "accepted", "paul", "theo",
                        "accepted", 175),
    "ev.outdoor_ingress": ("Ingress test report - outdoor housing", "test_report", "test", "PRO and OUTDOOR",
                           ("cert.G",), ("tc.8", "run.1"), "in_review", "theo", "vera", "not_submitted", 20),
    "ev.outdoor_seal": ("Seal test report - outdoor housing, North America", "test_report", "test",
                        "PRO and OUTDOOR and NA", ("cert.K",), ("tc.9", "run.1"), "in_work", "theo", "vera",
                        "not_submitted", 5),
    "ev.outdoor_weather": ("Weathering analysis - outdoor housing, North America", "analysis_report", "analysis",
                           "PRO and OUTDOOR and NA", ("cert.J",), ("tc.10",), "in_work", "paul", "theo",
                           "not_submitted", 3),
    "ev.essential": ("Pre-certification package - Essential platform", "test_report", "test", "ESSENTIAL",
                     ("cert.A", "cert.B", "cert.C", "cert.D", "cert.E", "cert.F", "cert.H", "cert.I"),
                     ("tc.1", "tc.2", "tc.3", "tc.6", "tc.7", "run.3", "run.4", "doc.essential"), "accepted", "theo",
                     "vera", "accepted", 300),
    "ev.standard": ("Pre-certification package - Standard platform", "test_report", "test", "STANDARD",
                    ("cert.A", "cert.B", "cert.C", "cert.D", "cert.E", "cert.F", "cert.H", "cert.I"),
                    ("tc.1", "tc.2", "tc.3", "tc.4", "tc.6", "tc.7", "run.5"), "accepted", "theo", "vera",
                    "accepted", 260),
    "ev.comfort_immunity": ("Immunity and emissions report - Comfort platform", "test_report", "test", "COMFORT",
                            ("cert.B", "cert.C"), ("tc.1", "tc.2"), "accepted", "theo", "vera", "submitted", 110),
    "ev.comfort_materials": ("Material test reports - Comfort platform", "test_report", "test", "COMFORT",
                             ("cert.E", "cert.F"), ("tc.6", "tc.7"), "in_review", "theo", "vera", "not_submitted",
                             15),
    "ev.comfort_display": ("Display emissions analysis - Comfort platform", "analysis_report", "analysis", "COMFORT",
                           ("cert.D",), ("tc.14",), "in_work", "paul", "theo", "not_submitted", 4),
}
SUSPECT_EVIDENCE, SUSPECT_REQUIREMENT = "ev.comfort_static", "cert.A"
SUSPECT_REFINEMENT = (
    " Clarified after a query from the test laboratory: the creepage distances apply to the terminal block with all "
    "accessories fitted." + _SIMPLIFIED
)

RISKS = (
    # title, failure mode, effect, severity, occurrence, detection, after, mitigated by, applies to, mitigate
    ("Control board fails the surge test", "Insulation breakdown on the main control board",
     "The low-voltage side becomes live.", 9, 2, 4, (9, 1, 3), ("tc.1", "ev.pro_immunity", "mrq.1"),
     ("el.pcb", "fc.safety"), True),
    ("Seal leaks after thermal cycling", "Gasket loses its compression", "Water reaches the electronics.", 9, 3, 5,
     None, ("cert.K", "tc.9"), ("el.service_seal", "fc.outdoor"), False),
    ("Large display raises the emissions", "7-inch display in the emission path",
     "The emission limit is exceeded.", 8, 4, 5, None, ("tc.5", "cert.D"), ("el.display_mount",), False),
    ("Short circuit in the power board", "Insulation fault in the wiring harness", "Smoke or fire in the unit.", 9, 2,
     6, (9, 1, 4), ("tc.13", "ev.pro_perf"), ("el.power_board", "fc.power"), True),
)

# --- helpers ------------------------------------------------------------------------------------------------

# the real transitions towards a state, per workflow (approvals are voted by a second person with a signature)
PATHS = {
    "requirement": {"in_review": ("submit",), "approved": ("submit", "approve")},
    "element": {"frozen": ("freeze",), "released": ("freeze", "release")},
    "evidence": {"in_review": ("submit",), "accepted": ("submit", "accept")},
    "test_case": {"ready": ("mark_ready",)},
}
STATE_OF = {"draft": "draft", "review": "in_review", "approved": "approved"}  # requirement final states


def _user(db: Session, username: str, name: str, password: str) -> User:
    """A new account; ``seed_climate`` has checked that no account of this name exists."""
    return create_user(db, None, username=username, display_name=name, password=password)


class _Builder:
    def __init__(self, db: Session, project: Project, users: dict[str, User], password: str) -> None:
        self.db, self.project, self.u, self.password = db, project, users, password
        self.ref: dict[str, Item] = {}  # short id -> item
        self.today = date.today()

    # --- primitives ---------------------------------------------------------------------------------------------
    def new(self, type_key: str, title: str, *, by: str, ref: str | None = None, parent: Item | None = None,
            **kw: Any) -> Item:
        item = items.create_item(self.db, self.project, self.u[by], type_key=type_key, title=title, parent=parent, **kw)
        if ref:
            self.ref[ref] = item
        return item

    def link(self, type_key: str, source: Item | str, target: Item | str, *, by: str = "paul", **kw: Any) -> None:
        source, target = self.ref.get(source, source), self.ref.get(target, target)  # type: ignore[arg-type]
        links.create_link(self.db, self.project, self.u[by], type_key=type_key, source=source, target=target, **kw)

    def advance(self, item: Item, state: str, by: str, approver: str | None = None) -> None:
        """Run the real transitions towards ``state``; approvals are voted by another person with the password."""
        approver = approver or ("theo" if by == "vera" else "vera")
        workflow = self.project.model.workflow_for(item.type_key)
        for key in PATHS.get(workflow.key, {}).get(state, ()) if workflow else ():
            result = engine.execute_transition(self.db, self.project, self.u[by], item, key)
            if result["status"] == "approval_requested":
                engine.vote(self.db, self.project, self.u[approver], engine.pending_request(self.db, item),
                            decision="approve", password=self.password)
        if workflow and item.state != state:
            raise RuntimeError(f"{item.key} is in {item.state}, not in {state}")

    def day(self, n: int) -> str:
        return (self.today + timedelta(days=n)).isoformat()

    # --- build steps (the order matters, see the module docstring) -------------------------------------------------
    def feature_model(self) -> None:
        for code, title, kind, group, parent in FEATURES:
            self.new("feature", title, by="mona", ref=f"ft.{code}", parent=self.ref.get(f"ft.{parent}"),
                     fields={"code": code, "feature_kind": kind, "group": group})
        for source, target in FEATURE_REQUIRES:
            self.link("requires", f"ft.{source}", f"ft.{target}", by="mona")
        for n, (title, selection, customer, market, platform) in enumerate(VARIANTS):
            self.new("variant", title, by="paul", ref=f"var.{n}",
                     fields={"selection": selection, "customer": customer, "market": market, "platform": platform})

    def specifications(self) -> None:
        self.new("specification", "Compliance matrix Pro platform", by="vera", ref="spec.matrix",
                 fields={"doc_kind": "compliance_matrix"})
        self.new("specification", "Customer requirements (fictional)", by="paul", ref="spec.ar",
                 fields={"doc_kind": "stakeholder_specification"})
        self.new("specification", "System specification Pro controller", by="ines", ref="spec.sys",
                 fields={"doc_kind": "system_specification"})
        for n, name in enumerate(SYS_SECTIONS):
            self.new("heading", name, by="ines", ref=f"h.{n}", parent=self.ref["spec.sys"])

    def compliance_and_tests(self) -> None:
        for cid, title, text, regulation, clause, jurisdiction, method, appl, _ in CERTS:
            self.new("compliance_requirement", title, by="vera", ref=cid, parent=self.ref["spec.matrix"],
                     description=text, applicability=appl,
                     fields={"regulation": regulation, "clause": clause, "jurisdiction": jurisdiction,
                             "compliance_method": method,
                             "rationale": "Part of the compliance basis (fictional demo)."})
        for tid, title, method, kind, physical, level, appl, _, _ in TESTS:
            fields: dict[str, Any] = {"test_method": method, "test_kind": kind, "physical_tests": physical,
                                      "test_level": level, "method": "manual"}
            if tid in TEST_STEPS:
                fields["test_steps"] = TEST_STEPS[tid]
            self.new("test_case", title, by="theo", ref=tid, applicability=appl, fields=fields)
        for did, title in DOCUMENTS:
            self.new("document", title, by="vera", ref=did,
                     fields={"doc_kind": "report", "classification": "internal"})

    def evidence(self, eid: str) -> Item:
        title, kind, method, appl, demonstrates, based_on, _, by, _, submission, days = EVIDENCE[eid]
        item = self.new("compliance_evidence", title, by=by, ref=eid, applicability=appl,
                        description="Fictional evidence for the demo; content and report number are invented.",
                        fields={"evidence_kind": kind, "compliance_method": method,
                                "report_number": f"DEMO-{eid.split('.')[1].upper()}-01 (fictional)",
                                "report_date": (self.today - timedelta(days=days)).isoformat(),
                                "submission_status": submission})
        for target in demonstrates:
            self.link("demonstrates", item, target, by=by)
        for basis in based_on:
            self.link("based_on", item, basis, by=by)
        return item

    def suspect_case(self) -> None:
        """Accept one report, then refine the requirement it demonstrates: that link becomes suspect.

        This happens before any other link points at the requirement (they are created afterwards, so they are not
        suspect) and while the requirement is still a draft (a released one could only be revised under a change
        order, which would flag every incoming link at once).
        """
        item = self.evidence(SUSPECT_EVIDENCE)
        self.advance(item, "accepted", EVIDENCE[SUSPECT_EVIDENCE][7], EVIDENCE[SUSPECT_EVIDENCE][8])
        req = self.ref[SUSPECT_REQUIREMENT]
        items.update_item(self.db, self.project, self.u["paul"], req,
                          items.ContentChange(description=req.description + SUSPECT_REFINEMENT),
                          change_note="Text clarified after a query from the test laboratory")

    def requirements(self) -> None:
        for aid, title, text, customer, priority, appl, _ in ARS:
            self.new("stakeholder_requirement", title, by="paul", ref=aid, parent=self.ref["spec.ar"],
                     description=text, applicability=appl,
                     fields={"customer": customer, "priority": priority, "source": f"Requirements of {customer}"})
        for sid, section, title, text, kind, method, safety, appl, _derives, _final in SYS:
            self.new("system_requirement", title, by="ines", ref=sid, parent=self.ref[f"h.{section}"],
                     description=text, applicability=appl,
                     fields={"kind": kind, "verification_method": method, "safety_relevant": safety,
                             "priority": "must" if safety else "should"})
        for mid, title, text, discipline, appl, _derives, _final in MRQ:
            self.new("element_requirement", title, by="ines", ref=mid, description=text, applicability=appl,
                     fields={"discipline": discipline, "priority": "must"})
        for sid, *_unused, derives, _final in SYS:
            for target in derives:
                self.link("derives_from", sid, target, by="ines")
        for mid, *_unused, derives, _final in MRQ:
            for target in derives:
                self.link("derives_from", mid, target, by="ines")

    def functions(self) -> None:
        for fid, title, text, owner, disciplines, shelf, appl, _, subs in FUNCTIONS:
            fn = self.new("function", title, by="ines", ref=fid, description=text, applicability=appl,
                          fields={"function_kind": "customer_function", "function_owner": str(self.u[owner].id),
                                  "disciplines": list(disciplines), "shelf_status": shelf})
            for sid, stitle, sshelf, sdisciplines in subs:
                self.new("function", stitle, by="ines", ref=sid, parent=fn, applicability=appl,
                         fields={"function_kind": "technical_function", "function_owner": str(self.u[owner].id),
                                 "disciplines": list(sdisciplines), "shelf_status": sshelf})
            for platform, offering in OFFERED[fid].items():
                self.link("offered_on", fn, f"ft.{platform}", by="ines", attributes={"offering": offering})

    def structure(self) -> None:
        for eid, title, level, discipline, parent, reuse, appl, _ in ELEMENTS:
            self.new("system_element", title, by="ines", ref=eid, parent=self.ref.get(parent or ""), applicability=appl,
                     fields={"level": level, "discipline": discipline, "reuse_strategy": reuse,
                             "perspective": "logical" if discipline == "software" else "physical"})
        for parent, child, find, quantity in BOM:
            row = next(lk for lk, it in links.children(self.db, self.ref[parent],
                                                       self.project.model.structural_link_types())
                       if it.id == self.ref[child].id)
            links.update_link(self.db, self.project, self.u["ines"], row,
                              attributes={"quantity": quantity, "unit": "pcs", "find_number": find})
        for iid, title, kind, standardized, connects in INTERFACES:
            self.new("interface", title, by="ines", ref=iid,
                     fields={"interface_kind": kind, "standardized": standardized})
            for el in connects:
                self.link("connects", iid, el, by="ines")
        for element, function in REALIZES:
            self.link("realizes", element, function, by="ines")
        for source, target in SATISFIES:
            self.link("satisfies", source, target, by="ines")

    def chains(self) -> None:
        for cid, title, kind, summary, appl, delivers, _, steps in CHAINS:
            chain = self.new("functional_chain", title, by="ines", ref=cid, applicability=appl, description=summary,
                             fields={"chain_owner": str(self.u["ines"].id), "chain_kind": kind, "summary": summary})
            for function in delivers:
                self.link("delivers", chain, function, by="ines")
            for step, (target, role) in enumerate(steps, start=1):
                self.link("involves", chain, target, by="ines", attributes={"step": step, "role": role})

    def verification_links(self) -> None:
        for tid, *_unused, verifies, _final in TESTS:
            for target in verifies:
                self.link("verifies", tid, target, by="theo")

    def test_runs(self) -> None:
        theo = self.u["theo"]
        for tid, *_unused, final in TESTS:
            self.advance(self.ref[tid], final, "theo")  # draft stays draft
        for n, (title, variant, facility, sample, cases, final) in enumerate(RUNS):
            run = self.new("test_run", title, by="theo", ref=f"run.{n}",
                           fields={"environment": facility, "build": sample, "variant": self.ref[f"var.{variant}"].key,
                                   "planned_date": self.day(-30 - 10 * n)})
            verification.add_test_cases(self.db, self.project, theo, run, [self.ref[t] for t, _, _ in cases])
            engine.execute_transition(self.db, self.project, theo, run, "start")
            outcome = {self.ref[t].id: (result, minutes) for t, result, minutes in cases}
            for record, tc in verification.records_of(self.db, run):
                result, minutes = outcome[tc.id]
                if result == "not_run":
                    continue
                note = "The seal leaks after the 40th cycle" if result == "failed" else None
                verification.set_result(self.db, self.project, theo, run, record.id, result=result,
                                        duration_ms=minutes * 60_000, comment=note)
                if result == "failed":
                    verification.raise_defect(self.db, self.project, theo, run, record.id,
                                              title="Seal leaks after thermal cycling (fictional)",
                                              description="Fictional finding of the demo: the gasket loses its "
                                                          "compression.")
            if final == "completed":
                engine.execute_transition(self.db, self.project, theo, run, "complete")

    def remaining_evidence(self) -> None:
        for eid in EVIDENCE:
            if eid != SUSPECT_EVIDENCE:
                self.evidence(eid)

    def risks(self) -> None:
        for title, mode, effect, s, o, d, after, mitigated_by, applies_to, mitigate in RISKS:
            fields: dict[str, Any] = {"failure_mode": mode, "effect": effect, "severity": s, "occurrence": o,
                                      "detection": d}
            if after:
                fields.update(severity_after=after[0], occurrence_after=after[1], detection_after=after[2])
            risk = self.new("risk", title, by="vera", fields=fields)
            for target in mitigated_by:
                self.link("mitigated_by", risk, target, by="vera")
            for target in applies_to:
                self.link("risk_for", risk, target, by="vera")
            if mitigate:
                engine.execute_transition(self.db, self.project, self.u["vera"], risk, "mitigate")

    def planning_and_change(self) -> None:
        release = self.new("release", "Compliance package Cobalt Estates (fictional) - North America", by="mona",
                           ref="rel",
                           fields={"kind": "release", "start_date": self.day(-30), "due_date": self.day(120),
                                   "goal": "Evidence for the Pro platform with outdoor housing in North America",
                                   "capacity": 120})
        iterations = (("Iteration 1 - outdoor housing evidence", -14, 30),
                      ("Iteration 2 - final reports and submission", 31, 90))
        for n, (title, start, due) in enumerate(iterations):
            self.new("release", title, by="mona", ref=f"it.{n}",
                     fields={"kind": "iteration", "start_date": self.day(start), "due_date": self.day(due),
                             "capacity": 60})
            self.link("part_of", f"it.{n}", release, by="mona")
        for target in ("ev.outdoor_ingress", "ev.outdoor_seal", "run.1", "tc.9"):
            self.link("planned_in", target, "it.0", by="mona")
        for target in ("ev.outdoor_weather", "cert.J", "cert.K"):
            self.link("planned_in", target, "it.1", by="mona")
        for target in ("ar.3", "ar.4"):
            self.link("planned_in", target, release, by="mona")
        cr = self.new("change_request", "Customer asks for a higher outdoor protection class", by="paul", ref="cr",
                      fields={"reason": "customer_request", "priority": "high",
                              "impact_analysis": "Affects the housing protection class, the cover, the gasket, the "
                                                 "weathering endurance test and the weathering analysis."})
        for target, action in (("ar.3", "revise"), ("sys.9", "revise"), ("el.cover", "revise"),
                               ("el.gasket", "revise"), ("tc.10", "review")):
            self.link("affects", cr, target, by="paul", attributes={"action": action})
        # evidence is accepted by its own approval, never through a change order: only related, not "affected"
        self.link("relates_to", cr, "ev.outdoor_weather", by="paul")
        self.link("planned_in", cr, release, by="mona")
        engine.execute_transition(self.db, self.project, self.u["mona"], release, "start")
        engine.execute_transition(self.db, self.project, self.u["mona"], self.ref["it.0"], "start")
        engine.execute_transition(self.db, self.project, self.u["mona"], cr, "analyse")

    def lifecycles(self) -> None:
        """Bring everything to its intended state through the real transitions (this freezes the items)."""
        for cid, *_unused, final in CERTS:
            self.advance(self.ref[cid], STATE_OF[final], "vera")
        for aid, *_unused, final in ARS:
            self.advance(self.ref[aid], STATE_OF[final], "paul")
        for row in SYS:
            self.advance(self.ref[row[0]], STATE_OF[row[-1]], "ines")
        for row in MRQ:
            self.advance(self.ref[row[0]], STATE_OF[row[-1]], "ines")
        for row in FUNCTIONS:
            self.advance(self.ref[row[0]], row[7], "ines")
            for sub in row[8]:
                self.advance(self.ref[sub[0]], row[7], "ines")
        for row in ELEMENTS:
            self.advance(self.ref[row[0]], row[7], "ines", "mona")
        for row in CHAINS:
            self.advance(self.ref[row[0]], row[6], "ines")
        for n, state in enumerate(VARIANT_STATE):
            self.advance(self.ref[f"var.{n}"], state, "paul")
        for eid, row in EVIDENCE.items():
            if eid != SUSPECT_EVIDENCE:
                self.advance(self.ref[eid], row[6], row[7], row[8])

    def diagrams(self) -> None:
        for title, viewpoint, shown in (
            ("Outdoor housing - chain and evidence", "free",
             ["fc.outdoor", "fn.outdoor", "fn.outdoor.seal", "fn.outdoor.service", "el.outdoor_housing", "el.cover",
              "el.gasket", "el.latch", "el.service_seal", "cert.J", "cert.K"]),
            ("Pro platform - decomposition", "decomposition",
             ["el.platform", "el.unit", "el.housing", "el.terminals", "el.pcb", "el.psu", "el.display_mount",
              "el.control_sw", "el.outdoor_housing", "el.power_board"]),
        ):
            diagram = self.new("diagram", title, by="mona", fields={"viewpoint": viewpoint})
            diagrams.add_items(self.db, self.project, self.u["mona"], diagram, [self.ref[i].key for i in shown])
            diagrams.layout(self.db, self.project, self.u["mona"], diagram)


def _close_demo_sign_in(db: Session) -> None:
    """Give the demo users a fresh random password nobody knows (audited), once.

    With ``demo_sign_in`` off this runs at every start, also on an installation that was started once with sign-in
    on and so still has the known password. It touches only the accounts this seed created (members of the NIM
    project with one of the five demo names) and only while they still have the known demo password, so a restart
    changes nothing a second time and writes no further audit entries. Existing sessions and API tokens are not
    touched.
    """
    project = db.execute(select(Project).where(Project.key == NIM_KEY)).scalar_one_or_none()
    if project is None:
        return
    members = select(ProjectMember.user_id).where(ProjectMember.project_id == project.id)
    names = [name for name, _, _ in USERS]
    demo_users = db.execute(select(User).where(User.username.in_(names), User.id.in_(members))).scalars().all()
    known = [u for u in demo_users if u.password_hash and verify_password(u.password_hash, DEMO_PASSWORD)]
    for user in known:
        user.password_hash = hash_password(secrets.token_urlsafe(24))
        audit.record(db, actor=None, action="user.password_changed", entity_type="user", entity_id=user.id,
                     summary=f"{user.username} changed the password",  # an existing, translated text
                     details={"reason": "demo sign-in switched off: random password"})
    if known:
        db.commit()


def seed_climate(db: Session) -> None:
    settings = get_settings()
    if not settings.demo_sign_in:
        _close_demo_sign_in(db)  # before the early return below
    if db.execute(select(Project.id).where(Project.key == NIM_KEY)).scalar():
        return
    taken = db.execute(select(User.username).where(User.username.in_([n for n, _, _ in USERS]))).scalars().all()
    if taken:  # never adopt an account that was not created by this seed: no role is granted to a real person
        log.warning("Climate demo project %s not loaded: the user name(s) %s already exist", NIM_KEY,
                    ", ".join(sorted(taken)))
        return
    # the password is also used for the electronic signatures of the approvals below
    password = DEMO_PASSWORD if settings.demo_sign_in else secrets.token_urlsafe(24)
    admin = db.execute(select(User).where(User.is_admin.is_(True)).order_by(User.created_at)).scalars().first()
    users = {name: _user(db, name, display, password) for name, display, _ in USERS}
    project = projects.create_project(db, admin, key=NIM_KEY, name=PROJECT_NAME, template_key=TEMPLATE_KEY,
                                      description=DESCRIPTION)
    for name, _, role in USERS:
        projects.set_member(db, admin, project, users[name], role)
    if settings.demo_open_role:  # everyone who signs in can open the project
        projects.update_project(db, admin, project, open_role=settings.demo_open_role)

    b = _Builder(db, project, users, password)
    b.feature_model()
    b.specifications()
    b.compliance_and_tests()
    b.suspect_case()
    b.requirements()
    b.functions()
    b.structure()
    b.chains()
    b.verification_links()
    b.test_runs()
    b.remaining_evidence()
    b.risks()
    b.planning_and_change()
    b.lifecycles()
    b.diagrams()
    baselines.create_baseline(db, project, users["vera"], name="Compliance state Pro platform (fictional)",
                              description="Requirements, evidence and structure of the Pro platform")
    db.commit()
    if settings.demo_sign_in:
        log.warning("Climate demo project %s loaded (users ines/paul/vera/theo/mona, password '%s')", NIM_KEY,
                    DEMO_PASSWORD)
    else:
        log.warning("Climate demo project %s loaded (the demo users cannot sign in%s)", NIM_KEY,
                    f"; every signed-in user is {settings.demo_open_role}" if settings.demo_open_role else "")
