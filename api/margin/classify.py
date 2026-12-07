"""Sector classification — the other half of ADR-0001.

ADR-0001 decided *what the tree is*. It did not decide how a row becomes a path
in it, and `company.sector` is foreign-keyed to `sector_node`, so an extractor
that invents a path fails on write. This module is the only thing allowed to
produce one.

**The shape of the problem is set by ADR-0001's own argument.** NIC 2008 cannot
separate the companies `domain_fit` exists to choose between — a D2C skincare
brand and a contract manufacturer share NIC 20237. So NIC is used for exactly
what it can do, which is the *arena*, and the rest of the path comes from text.
Two stages, and each is allowed to abstain:

1. **NIC -> arena.** A division-level map, deliberately coarse. Where a division
   spans two arenas the map returns nothing rather than guessing, because a
   wrong arena is worse than no arena: `ltree` prefix matching makes a missing
   path merely unselectable, and a wrong one makes the company appear in
   someone's list under a false heading.
2. **Text -> path.** An ordered rule list over the company's own words — the
   principal-activity line, the one-liner, the description, the tags, the name.
   The first rule that matches wins, and the rules are ordered most specific
   first, so `fintech.lending.bnpl` is tested before `fintech.lending`.

When the two stages disagree — and on this corpus they disagree often — **the
more specific claim wins, and the disagreement is recorded either way.** A
depth-2 or depth-3 text match is a specific claim in the company's own words; a
NIC division is two digits chosen once at incorporation and never revisited. A
depth-1 text match is the opposite: it comes from a catch-all rule like
"trading", which is weaker than the division, so there the division wins.

ADR-0001 is what forces that asymmetry rather than a flat precedence. Its
example is exactly this case: a D2C skincare brand and a contract manufacturer
both file NIC 20237, so for the brand the division is *known* to be unable to
express the answer, and "skincare" in the company's own description is. Keeping
`infra` there because the registrar said chemicals would put a cosmetics brand
in an industrials list, which is the failure ADR-0001 was written about.

Every disagreement is kept on the `focus_sector` fact, so the rate is
measurable and a rule that routinely loses to NIC can be found and fixed
instead of quietly mis-filing companies.

**Abstention is a result, not a failure.** doc 04's freshness rule — "a stale
source must stop contributing, not start penalising" — has the same shape here:
a company we cannot place sits at `NULL`, or at its arena, and never at a
plausible guess.
"""

from __future__ import annotations

import dataclasses
import re
from typing import Final

from margin.taxonomy import is_legal

# ======================================================================
# Stage 1 - NIC 2008 division -> arena
# ======================================================================
#
# Keyed on the first two digits of the NIC code (the division), because that is
# the level at which the code is reliable in the Company Master: the five-digit
# sub-class is self-declared at incorporation and frequently stale, while the
# division ("62 - computer programming") is what the registrar actually filed
# under. A division that spans arenas is absent from this map on purpose, and
# `_AMBIGUOUS_DIVISIONS` names those so the omission reads as a decision.

NIC_ARENA: Final[dict[str, str]] = {
    # agriculture, forestry, fishing
    "01": "agritech", "02": "agritech", "03": "agritech",
    # mining - nothing in the tree sells into it
    # manufacturing
    "10": "commerce", "11": "commerce",            # food and beverage products
    "13": "commerce", "14": "commerce", "15": "commerce",   # textiles, apparel, leather
    "20": "infra", "21": "healthtech",             # chemicals; pharmaceuticals
    "26": "infra", "27": "infra", "28": "infra",   # electronics, electrical, machinery
    "29": "mobility", "30": "mobility",            # motor vehicles, other transport
    "31": "commerce", "32": "commerce",            # furniture, other manufacturing
    # utilities
    "35": "infra", "36": "infra", "37": "infra", "38": "infra", "39": "infra",
    # construction
    "41": "services", "42": "services", "43": "services",
    # trade
    "45": "mobility", "46": "commerce", "47": "commerce",
    # transport and storage
    "49": "logistics", "50": "logistics", "51": "logistics",
    "52": "logistics", "53": "logistics",
    # accommodation and food service
    "55": "commerce", "56": "commerce",
    # information and communication
    "58": "media", "59": "media", "60": "media",
    "61": "devtools",                              # telecommunications
    "62": "saas", "63": "saas",                    # programming, consultancy, information
    # financial and insurance
    "64": "fintech", "65": "fintech", "66": "fintech",
    # real estate
    "68": "services",
    # professional, scientific, technical
    "69": "services", "70": "services", "71": "services",
    "72": "infra",                                 # scientific research and development
    "73": "media",                                 # advertising and market research
    "74": "services", "75": "healthtech",
    # administrative and support
    "77": "mobility", "78": "services", "79": "commerce",
    "80": "services", "81": "services", "82": "services",
    # education
    "85": "edtech",
    # health and social work
    "86": "healthtech", "87": "healthtech", "88": "healthtech",
    # arts, entertainment, recreation
    "90": "media", "91": "media", "92": "media", "93": "media",
    # other service activities
    "95": "services", "96": "services",
}

#: Divisions that genuinely span two arenas, with the pair, so that a later
#: reader can see this map is incomplete by choice.
_AMBIGUOUS_DIVISIONS: Final[dict[str, str]] = {
    "12": "tobacco - nothing in the tree",
    "16": "wood - infra or commerce, no way to tell from the code",
    "17": "paper - infra or commerce",
    "18": "printing - media or services",
    "19": "coke and petroleum - infra, but never a startup arena",
    "22": "rubber and plastics - infra or commerce",
    "23": "non-metallic minerals - infra or services (construction)",
    "24": "basic metals - infra, but never a startup arena",
    "25": "fabricated metal - infra or commerce",
    "33": "repair and installation - services or mobility",
    "84": "public administration - out of scope",
    "94": "membership organisations - out of scope",
    "97": "households as employers - out of scope",
    "98": "undifferentiated goods - by definition no arena",
    "99": "extraterritorial bodies - out of scope",
}


def arena_from_nic(nic: str | None) -> str | None:
    """The arena a NIC code implies, or `None`.

    Accepts the two-to-five digit forms the Company Master contains, and the
    `"Unclassified"` and blank values it also contains.
    """
    if not nic:
        return None
    digits = re.sub(r"\D", "", str(nic))
    if len(digits) < 2:
        return None
    return NIC_ARENA.get(digits[:2])


# ======================================================================
# Stage 2 - text -> path
# ======================================================================
#
# One tuple per rule: (path, pattern). Ordered most specific first; the first
# match wins. Patterns are word-bounded so that "pos" does not match
# "position" and "ai" does not match "air".


def _w(*terms: str) -> re.Pattern[str]:
    body = "|".join(terms)
    return re.compile(rf"(?<![a-z0-9])(?:{body})(?![a-z0-9])", re.IGNORECASE)


RULES: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    # -- fintech ---------------------------------------------------------
    ("fintech.payments.upi", _w("upi", "unified payments interface", "bhim")),
    ("fintech.payments.gateway", _w("payment gateway", "payment aggregator", "payment processing")),
    ("fintech.payments.pos", _w("point of sale", "pos terminal", "card machine", "soundbox")),
    ("fintech.payments.crossborder", _w("cross.?border payments", "remittance", "remittances", "forex transfer")),
    ("fintech.payments.cards", _w("prepaid card", "credit card issu\\w*", "card issuing", "co.?branded card")),
    ("fintech.lending.bnpl", _w("buy now pay later", "bnpl", "pay later")),
    ("fintech.lending.supplychain", _w("supply chain financ\\w*", "invoice discounting", "channel financ\\w*", "bill discounting")),
    ("fintech.lending.embedded", _w("embedded lending", "lending as a service", "loan origination system")),
    ("fintech.lending.sme", _w("msme lend\\w*", "sme lend\\w*", "business loan", "working capital loan")),
    ("fintech.lending.consumer", _w("personal loan", "consumer lend\\w*", "microfinance", "gold loan", "nbfc")),
    ("fintech.wealth.broking", _w("stock broking", "discount broker\\w*", "trading platform", "demat")),
    ("fintech.wealth.mutualfunds", _w("mutual fund", "sip", "asset management compan\\w*")),
    ("fintech.wealth.digitalassets", _w("crypto\\w*", "web3", "blockchain", "digital assets?", "tokenis\\w*")),
    ("fintech.wealth.advisory", _w("wealth management", "financial advis\\w*", "robo.?advis\\w*")),
    ("fintech.insurtech.claims", _w("claims? (?:processing|management|settlement)")),
    ("fintech.insurtech.distribution", _w("insurance broking", "insurance distribution", "insurance aggregator", "posp")),
    ("fintech.insurtech", _w("insurtech", "insurance")),
    ("fintech.banking.neobank", _w("neobank\\w*", "digital bank\\w*", "challenger bank")),
    ("fintech.banking.corebanking", _w("core banking", "banking as a service", "baas")),
    ("fintech.banking.prepaid", _w("wallet", "prepaid instrument", "ppi")),
    ("fintech.regtech.kyc", _w("kyc", "know your customer", "video kyc", "identity verification")),
    ("fintech.regtech.aml", _w("aml", "anti.?money.?laundering", "sanctions screening")),
    ("fintech.regtech.fraud", _w("fraud (?:detection|prevention)", "risk scoring", "transaction monitoring")),
    ("fintech.regtech.tax", _w("gst", "tax filing", "e.?invoicing", "tds", "income tax return")),
    ("fintech", _w("fintech", "financial technology", "financial services", "lending", "payments?")),
    # -- commerce --------------------------------------------------------
    ("commerce.quickcommerce.grocery", _w("quick commerce", "10.?minute", "instant grocery", "online grocery")),
    ("commerce.quickcommerce.pharmacy", _w("online pharmac\\w*", "medicine deliver\\w*", "epharmac\\w*")),
    ("commerce.quickcommerce.meals", _w("food deliver\\w*", "cloud kitchen", "meal deliver\\w*")),
    ("commerce.d2c.beauty", _w("skincare", "cosmetics?", "beauty", "personal care", "haircare")),
    ("commerce.d2c.apparel", _w("apparel", "clothing", "fashion", "footwear", "ethnic wear")),
    ("commerce.d2c.food", _w("packaged food", "snacks?", "beverages?", "nutraceutical\\w*", "millet\\w*")),
    ("commerce.d2c.home", _w("home decor", "furniture", "kitchenware", "homeware")),
    ("commerce.d2c.health", _w("supplements?", "ayurved\\w*", "wellness products?")),
    ("commerce.b2b.retailtech", _w("retailtech", "kirana", "retailer app", "b2b retail")),
    ("commerce.b2b.procurement", _w("procurement", "sourcing platform", "indirect spend")),
    ("commerce.b2b.wholesale", _w("wholesale", "distribut\\w* network", "b2b marketplace")),
    ("commerce.enablement.storefront", _w("storefront", "online store builder", "d2c enablement", "headless commerce")),
    ("commerce.enablement.checkout", _w("checkout", "cart recovery", "one.?click checkout")),
    ("commerce.enablement.returns", _w("returns? management", "reverse logistics")),
    ("commerce.enablement.loyalty", _w("loyalty", "rewards? program\\w*", "cashback")),
    ("commerce.marketplace.resale", _w("resale", "refurbished", "pre.?owned", "recommerce")),
    ("commerce.marketplace.social", _w("social commerce", "reseller\\w*", "group buying")),
    ("commerce.marketplace.vertical", _w("vertical marketplace")),
    ("commerce.marketplace.horizontal", _w("e.?commerce marketplace", "online marketplace")),
    ("commerce.d2c", _w("d2c", "direct.to.consumer")),
    ("commerce", _w("e.?commerce", "retail", "online shopping", "consumer brand")),
    # -- ai --------------------------------------------------------------
    ("ai.infra.inference", _w("inference", "model serving", "gpu cloud", "llm infrastructure")),
    ("ai.infra.vectorstore", _w("vector (?:database|store|search)", "embedding store")),
    ("ai.infra.orchestration", _w("llm orchestration", "agent framework", "prompt management")),
    ("ai.infra.evaluation", _w("model evaluation", "llm eval\\w*", "guardrails?")),
    ("ai.application.agents", _w("ai agents?", "autonomous agents?", "agentic")),
    ("ai.application.copilots", _w("copilot", "ai assistant", "ai.?powered assistant")),
    ("ai.application.search", _w("semantic search", "enterprise search", "rag")),
    ("ai.application.voice", _w("voice ai", "conversational ai", "voice bot", "ivr automation")),
    ("ai.vision.imaging", _w("medical imaging", "radiolog\\w*")),
    ("ai.vision.inspection", _w("visual inspection", "defect detection", "quality inspection")),
    ("ai.vision.surveillance", _w("video analytics", "surveillance", "anpr", "face recognition")),
    ("ai.speech.transcription", _w("transcription", "speech.to.text", "asr")),
    ("ai.speech.synthesis", _w("text.to.speech", "voice cloning", "speech synthesis")),
    ("ai.speech.translation", _w("machine translation", "real.?time translation")),
    ("ai", _w("artificial intelligence", "machine learning", "deep learning", "generative ai", "llms?")),
    # -- devtools --------------------------------------------------------
    ("devtools.infra.observability", _w("observability", "apm", "log management", "tracing")),
    ("devtools.infra.database", _w("databases?", "data store", "postgres\\w*", "olap")),
    ("devtools.infra.cicd", _w("ci.?cd", "continuous (?:integration|deployment)", "build pipeline")),
    ("devtools.infra.compute", _w("serverless", "kubernetes", "container platform", "paas", "iaas")),
    ("devtools.dx.api", _w("api (?:gateway|management|platform)", "developer api")),
    ("devtools.dx.testing", _w("test automation", "qa automation", "end.?to.?end testing")),
    ("devtools.dx.documentation", _w("developer documentation", "api docs")),
    ("devtools.dx.lowcode", _w("low.?code", "no.?code", "internal tools?")),
    ("devtools.security.appsec", _w("appsec", "application security", "sast", "dast", "pentest\\w*")),
    ("devtools.security.secrets", _w("secrets? management", "key management", "pki")),
    ("devtools.security.identity", _w("sso", "single sign.?on", "iam", "identity provider", "passwordless")),
    ("devtools.security.compliance", _w("soc ?2", "iso ?27001", "compliance automation")),
    ("devtools.data.pipelines", _w("etl", "elt", "data pipelines?", "cdc", "ingestion pipeline")),
    ("devtools.data.warehouse", _w("data warehouse", "lakehouse", "data lake")),
    ("devtools.data.catalog", _w("data catalog", "data governance", "lineage")),
    ("devtools.data.bi", _w("business intelligence", "dashboards?", "analytics platform")),
    ("devtools", _w("developer tools?", "devops", "cloud infrastructure", "cybersecurity")),
    # -- saas ------------------------------------------------------------
    ("saas.gtm.crm", _w("crm", "customer relationship management", "sales pipeline")),
    ("saas.gtm.salesengagement", _w("sales engagement", "cold email", "outbound", "lead generation")),
    ("saas.gtm.marketing", _w("marketing automation", "email marketing", "seo tool")),
    ("saas.gtm.support", _w("helpdesk", "customer support software", "ticketing", "live chat")),
    ("saas.people.hiring", _w("applicant tracking", "ats", "recruit\\w*", "hiring platform", "interview\\w*")),
    ("saas.people.payroll", _w("payroll", "hrms", "compliance payroll", "epf")),
    ("saas.people.engagement", _w("employee engagement", "performance management", "okrs?")),
    ("saas.people.learning", _w("lms", "learning management", "corporate training")),
    ("saas.finance.accounting", _w("accounting software", "bookkeep\\w*", "ledger software")),
    ("saas.finance.spend", _w("expense management", "spend management", "corporate card")),
    ("saas.finance.billing", _w("subscription billing", "invoicing", "revenue recognition")),
    ("saas.finance.treasury", _w("treasury", "cash management", "fx hedging")),
    ("saas.ops.workflow", _w("workflow automation", "bpm", "process automation", "rpa")),
    ("saas.ops.documents", _w("document management", "e.?signature", "contract management", "clm")),
    ("saas.ops.scheduling", _w("scheduling", "appointment booking", "rostering")),
    ("saas.ops.fieldservice", _w("field service", "field force", "beat plan")),
    ("saas.vertical.clinics", _w("clinic management", "practice management")),
    ("saas.vertical.schools", _w("school erp", "school management", "institute management")),
    ("saas.vertical.restaurants", _w("restaurant (?:pos|management)", "fnb software")),
    ("saas.vertical.salons", _w("salon (?:software|management)", "spa management")),
    ("saas.vertical.legal", _w("legaltech", "legal research", "case management")),
    ("saas.vertical.property", _w("property management software", "society management")),
    ("saas", _w("saas", "software as a service", "b2b software", "enterprise software")),
    # -- healthtech ------------------------------------------------------
    ("healthtech.care.teleconsult", _w("telemedicine", "teleconsult\\w*", "online doctor")),
    ("healthtech.care.diagnostics", _w("diagnostics?", "pathology", "lab test\\w*")),
    ("healthtech.care.homecare", _w("home ?care", "home nursing", "elder care")),
    ("healthtech.care.clinics", _w("clinics?", "polyclinic", "hospital chain")),
    ("healthtech.pharma.epharmacy", _w("e.?pharmac\\w*")),
    ("healthtech.pharma.discovery", _w("drug discovery", "molecule discovery")),
    ("healthtech.pharma.trials", _w("clinical trials?", "cro")),
    ("healthtech.software.hospital", _w("his", "hospital information system", "hospital software")),
    ("healthtech.software.records", _w("electronic (?:health|medical) records?", "ehr", "emr", "abdm")),
    ("healthtech.software.revenuecycle", _w("revenue cycle", "medical billing", "claims adjudication")),
    ("healthtech.wellness.mentalhealth", _w("mental health", "therapy", "counsell?ing")),
    ("healthtech.wellness.fitness", _w("fitness", "gym", "yoga")),
    ("healthtech.wellness.nutrition", _w("nutrition", "diet(?:ician|etics)?")),
    ("healthtech", _w("healthtech", "healthcare", "medtech", "pharmaceutical\\w*", "medical device")),
    # -- edtech ----------------------------------------------------------
    ("edtech.highered.testprep", _w("test prep\\w*", "jee", "neet", "upsc", "cat coaching", "gre", "gmat")),
    ("edtech.highered.admissions", _w("admissions?", "study abroad", "counsell?ing for colleges?")),
    ("edtech.highered.campus", _w("campus (?:placement|hiring|erp)")),
    ("edtech.k12.supplemental", _w("after.?school", "tuition", "k.?12 learning", "homework help")),
    ("edtech.k12.assessment", _w("assessments?", "question banks?", "exam platform")),
    ("edtech.k12.school", _w("school (?:learning|curriculum)")),
    ("edtech.upskilling.technology", _w("coding bootcamp", "upskilling", "tech courses?", "full.?stack course")),
    ("edtech.upskilling.language", _w("english (?:learning|speaking)", "language learning", "spoken english")),
    ("edtech.upskilling.vocational", _w("vocational", "skill development", "iti", "apprenticeship")),
    ("edtech.upskilling.finance", _w("finance courses?", "cfa", "financial literacy")),
    ("edtech.infra.proctoring", _w("proctoring", "remote exam")),
    ("edtech.infra.learning", _w("learning platform", "cohort.?based")),
    ("edtech.infra.content", _w("educational content", "courseware")),
    ("edtech", _w("edtech", "education technology", "e.?learning", "education")),
    # -- logistics -------------------------------------------------------
    ("logistics.lastmile.hyperlocal", _w("hyperlocal deliver\\w*", "last.?mile deliver\\w*", "intracity deliver\\w*")),
    ("logistics.lastmile.parcel", _w("courier", "parcel", "shipping aggregator")),
    ("logistics.lastmile.returns", _w("reverse pickup", "return pickup")),
    ("logistics.freight.trucking", _w("trucking", "full truck load", "ftl", "ptl", "road freight")),
    ("logistics.freight.ocean", _w("ocean freight", "container shipping", "nvocc")),
    ("logistics.freight.air", _w("air (?:freight|cargo)")),
    ("logistics.freight.rail", _w("rail freight")),
    ("logistics.warehousing.fulfilment", _w("fulfil?ment", "3pl", "third party logistics")),
    ("logistics.warehousing.darkstores", _w("dark stores?", "micro.?fulfil?ment")),
    ("logistics.warehousing.robotics", _w("warehouse (?:robotics|automation)", "asrs")),
    ("logistics.software.transport", _w("tms", "transport management")),
    ("logistics.software.visibility", _w("shipment (?:tracking|visibility)", "supply chain visibility")),
    ("logistics.software.routing", _w("route (?:optimis|optimiz)\\w*", "dispatch planning")),
    ("logistics", _w("logistics", "freight", "supply chain", "warehous\\w*")),
    # -- mobility --------------------------------------------------------
    ("mobility.electric.charging", _w("ev charging", "charging (?:network|station)")),
    ("mobility.electric.battery", _w("batter\\w*", "battery swapping", "cells?")),
    ("mobility.electric.twowheeler", _w("electric (?:two.?wheeler|scooter|bike)", "e.?scooter")),
    ("mobility.electric.threewheeler", _w("electric (?:three.?wheeler|rickshaw)", "e.?rickshaw")),
    ("mobility.passenger.ridehailing", _w("ride.?hail\\w*", "cab aggregator", "taxi app")),
    ("mobility.passenger.bus", _w("bus (?:ticket|aggregat|service)\\w*", "intercity bus")),
    ("mobility.passenger.rental", _w("self.?drive", "car rental", "bike rental")),
    ("mobility.fleet.telematics", _w("telematics", "vehicle tracking", "gps tracking")),
    ("mobility.fleet.leasing", _w("vehicle leasing", "fleet leasing")),
    ("mobility.fleet.maintenance", _w("vehicle (?:service|maintenance)", "car service", "garage")),
    ("mobility", _w("mobility", "automotive", "electric vehicles?", "ev")),
    # -- agritech --------------------------------------------------------
    ("agritech.market.procurement", _w("farm procurement", "mandi", "agri.?procurement")),
    ("agritech.market.exports", _w("agri.?export\\w*")),
    ("agritech.market.farmgate", _w("farm.?gate", "farmer producer organis\\w*", "fpo")),
    ("agritech.advisory.agronomy", _w("agronom\\w*", "crop advisory")),
    ("agritech.advisory.remotesensing", _w("remote sensing", "satellite (?:imagery|crop)", "ndvi")),
    ("agritech.advisory.weather", _w("weather (?:forecast|advisory)")),
    ("agritech.finance.credit", _w("farmer (?:credit|loan)", "kisan credit")),
    ("agritech.finance.warehousereceipt", _w("warehouse receipt")),
    ("agritech.inputs.seeds", _w("seeds?", "seed production")),
    ("agritech.inputs.agrochemicals", _w("agrochemical\\w*", "fertiliser\\w*", "fertilizer\\w*", "pesticides?")),
    ("agritech.inputs.equipment", _w("farm (?:equipment|machinery)", "tractors?")),
    ("agritech", _w("agritech", "agriculture", "farming", "aquaculture", "dairy")),
    # -- media -----------------------------------------------------------
    ("media.gaming.esports", _w("esports?")),
    ("media.gaming.skill", _w("real money gam\\w*", "fantasy sports", "rummy", "skill gam\\w*")),
    ("media.gaming.casual", _w("casual gam\\w*", "hyper.?casual", "mobile games?")),
    ("media.gaming.studio", _w("game studio", "game development")),
    ("media.content.streaming", _w("ott", "video streaming", "streaming platform")),
    ("media.content.audio", _w("podcast\\w*", "audio streaming", "music streaming")),
    ("media.content.news", _w("news (?:platform|publisher|media)", "journalism")),
    ("media.content.publishing", _w("publishing", "ebooks?", "audiobooks?")),
    ("media.creator.monetisation", _w("creator (?:economy|monetis|monetiz)\\w*", "fan subscription")),
    ("media.creator.tools", _w("creator tools?", "video editing", "short.?form video")),
    ("media.creator.commerce", _w("influencer (?:marketing|commerce)")),
    ("media.adtech.measurement", _w("attribution", "ad measurement", "mmp")),
    ("media.adtech.demand", _w("dsp", "demand side platform")),
    ("media.adtech.supply", _w("ssp", "supply side platform", "ad network")),
    ("media", _w("adtech", "advertising", "gaming", "entertainment", "media")),
    # -- infra -----------------------------------------------------------
    ("infra.energy.solar", _w("solar", "rooftop pv", "photovoltaic")),
    ("infra.energy.storage", _w("energy storage", "bess", "grid battery")),
    ("infra.energy.grid", _w("smart grid", "grid management", "discom")),
    ("infra.energy.hydrogen", _w("green hydrogen", "electrolys\\w*")),
    ("infra.climate.carbon", _w("carbon (?:credits?|accounting|capture)", "net zero")),
    ("infra.climate.waste", _w("waste management", "recycling", "circular economy")),
    ("infra.climate.water", _w("water (?:treatment|management)", "desalination")),
    ("infra.climate.materials", _w("sustainable materials", "bioplastics?")),
    ("infra.deeptech.space", _w("space ?tech", "satellites?", "launch vehicle")),
    ("infra.deeptech.semiconductors", _w("semiconductors?", "chip design", "fabless", "asic")),
    ("infra.deeptech.robotics", _w("robotics?", "autonomous (?:mobile )?robots?", "amr")),
    ("infra.deeptech.defence", _w("defence", "defense", "uav", "drones?")),
    ("infra.manufacturing.electronics", _w("electronics manufacturing", "esdm", "pcb")),
    ("infra.manufacturing.automation", _w("industrial automation", "industry 4", "iiot")),
    ("infra.manufacturing.additive", _w("3d printing", "additive manufacturing")),
    ("infra.manufacturing.textiles", _w("textiles?", "yarn", "spinning mill")),
    ("infra", _w("cleantech", "climate tech", "renewable energy", "manufacturing", "deeptech")),
    # -- services --------------------------------------------------------
    ("services.property.proptech", _w("proptech", "real estate platform", "property listing")),
    ("services.property.coliving", _w("co.?living", "student housing", "managed accommodation")),
    ("services.property.construction", _w("construction", "contracting", "infrastructure projects?")),
    ("services.property.brokerage", _w("real estate broker\\w*")),
    ("services.talent.staffing", _w("staffing", "manpower", "contract staffing")),
    ("services.talent.outsourcing", _w("bpo", "kpo", "outsourcing", "managed services")),
    ("services.talent.gig", _w("gig (?:work|economy|workers?)", "blue.?collar")),
    ("services.professional.legal", _w("law firm", "legal services")),
    ("services.professional.accounting", _w("chartered accountant", "audit firm", "tax consultanc\\w*")),
    ("services.professional.consulting", _w("consulting", "consultanc\\w*", "advisory services")),
    ("services", _w("business services", "facility management", "trading")),
)

# Every rule's path must exist in the tree. Checked at import: a typo in a path
# here would otherwise surface as a foreign-key violation on row 90,000 of an
# import, which is the most expensive place for it to surface.
_bad = [p for p, _ in RULES if not is_legal(p)]
if _bad:  # pragma: no cover - import-time guard
    raise RuntimeError(f"classify.RULES contains paths not in the taxonomy: {_bad}")


@dataclasses.dataclass(frozen=True, slots=True)
class Verdict:
    """What the classifier concluded, and why.

    `sector` is what goes in `company.sector`. Everything else exists so the
    decision can be read back: the rule of record is that nothing is said that
    is not cited, and a sector that appears in a letter's first line ("you are
    one of the few UPI-native lenders in Bengaluru") is said.
    """

    sector: str | None
    arena_from_nic: str | None = None
    rule: str | None = None
    evidence: str | None = None
    #: Set when a text rule matched outside the arena NIC gave. The arena is
    #: kept; this records what was rejected, which is the signal that one of
    #: the two stages is wrong about this company.
    disagreement: str | None = None

    @property
    def depth(self) -> int:
        return 0 if self.sector is None else self.sector.count(".") + 1

    def as_signals(self) -> dict[str, object]:
        return {
            k: v
            for k, v in (
                ("sector", self.sector),
                ("nic_arena", self.arena_from_nic),
                ("rule", self.rule),
                ("evidence", self.evidence),
                ("disagreement", self.disagreement),
            )
            if v is not None
        }


def classify(*texts: str | None, nic: str | None = None) -> Verdict:
    """Place a company in the tree, or abstain.

    `texts` are searched in the order given, so the caller puts the company's
    most self-descriptive field first: a one-liner beats a principal-activity
    line beats a name. The name is worth including last and no earlier -
    "Shree Ram Finance" is evidence and "Shree Ram Enterprises" is not.
    """
    arena = arena_from_nic(nic)
    for text in texts:
        if not text:
            continue
        blob = str(text)
        for path, pattern in RULES:
            m = pattern.search(blob)
            if m is None:
                continue
            span = blob[max(0, m.start() - 40) : m.end() + 40].strip()
            if arena is None or path.split(".", 1)[0] == arena:
                return Verdict(sector=path, arena_from_nic=arena, rule=path, evidence=span)
            # The registrar and the company disagree. The more specific claim
            # wins; a depth-1 rule is a catch-all and loses to the division.
            if path.count(".") >= 1:
                return Verdict(
                    sector=path,
                    arena_from_nic=arena,
                    rule=path,
                    evidence=span,
                    disagreement=f"nic arena {arena!r} overruled by {path} from {m.group(0)!r}",
                )
            return Verdict(
                sector=arena,
                arena_from_nic=arena,
                disagreement=f"{path} from {m.group(0)!r} overruled by nic arena {arena!r}",
            )
    return Verdict(sector=arena, arena_from_nic=arena)
