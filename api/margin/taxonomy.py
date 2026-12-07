"""The sector taxonomy — ADR-0001.

Three levels: **arena . model . segment**.

- *arena* is the market the company sells into, never the stack it is built
  with. The buyer decides the arena.
- *model* is how it reaches that arena.
- *segment* is who inside it.

`company.sector` holds exactly one path. A company we cannot place confidently
sits on its deepest confident ancestor (`fintech`, never
`fintech.unknown.unknown`): `ltree` prefix matching makes a partial path useful
rather than wrong. Secondary arenas are `fact` rows with predicate
`operates_in_sector` — cited, dated and retractable — not a second column.

This file is the seed of record. A node added here is a forward-only migration
plus a rescore (ADR-0001, Consequences), because `candidate_score` is a
function of `sector`.
"""

from __future__ import annotations

import re
from typing import Final

#: ltree label grammar, narrowed from Postgres' own to keep paths greppable.
LABEL: Final = re.compile(r"^[a-z][a-z0-9_]{1,30}$")

MAX_DEPTH: Final = 3

TREE: Final[dict[str, dict[str, tuple[str, ...]]]] = {
    "fintech": {
        "payments": ("gateway", "upi", "cards", "crossborder", "pos"),
        "lending": ("sme", "consumer", "bnpl", "supplychain", "embedded"),
        "wealth": ("broking", "mutualfunds", "advisory", "digitalassets"),
        "insurtech": ("distribution", "claims", "embedded"),
        "banking": ("neobank", "corebanking", "prepaid"),
        "regtech": ("kyc", "aml", "fraud", "tax"),
    },
    "commerce": {
        "marketplace": ("horizontal", "vertical", "resale", "social"),
        "d2c": ("beauty", "apparel", "food", "home", "health"),
        "enablement": ("storefront", "checkout", "returns", "loyalty"),
        "quickcommerce": ("grocery", "pharmacy", "meals"),
        "b2b": ("retailtech", "wholesale", "procurement"),
    },
    "saas": {
        "gtm": ("crm", "salesengagement", "marketing", "support"),
        "people": ("hiring", "payroll", "engagement", "learning"),
        "finance": ("accounting", "spend", "billing", "treasury"),
        "ops": ("workflow", "documents", "scheduling", "fieldservice"),
        "vertical": ("clinics", "schools", "restaurants", "salons", "legal", "property"),
    },
    "devtools": {
        "infra": ("compute", "database", "observability", "cicd"),
        "dx": ("api", "testing", "documentation", "lowcode"),
        "security": ("appsec", "secrets", "identity", "compliance"),
        "data": ("pipelines", "warehouse", "catalog", "bi"),
    },
    "ai": {
        "infra": ("inference", "vectorstore", "orchestration", "evaluation"),
        "application": ("agents", "copilots", "search", "voice"),
        "vision": ("imaging", "inspection", "surveillance"),
        "speech": ("transcription", "synthesis", "translation"),
    },
    "healthtech": {
        "care": ("teleconsult", "clinics", "diagnostics", "homecare"),
        "pharma": ("epharmacy", "discovery", "trials"),
        "software": ("hospital", "records", "revenuecycle"),
        "wellness": ("fitness", "mentalhealth", "nutrition"),
    },
    "edtech": {
        "k12": ("supplemental", "school", "assessment"),
        "highered": ("testprep", "admissions", "campus"),
        "upskilling": ("technology", "finance", "language", "vocational"),
        "infra": ("learning", "proctoring", "content"),
    },
    "logistics": {
        "freight": ("trucking", "rail", "ocean", "air"),
        "lastmile": ("parcel", "hyperlocal", "returns"),
        "warehousing": ("fulfilment", "darkstores", "robotics"),
        "software": ("transport", "visibility", "routing"),
    },
    "mobility": {
        "passenger": ("ridehailing", "bus", "rental"),
        "electric": ("twowheeler", "threewheeler", "charging", "battery"),
        "fleet": ("telematics", "leasing", "maintenance"),
    },
    "agritech": {
        "inputs": ("seeds", "agrochemicals", "equipment"),
        "market": ("procurement", "exports", "farmgate"),
        "advisory": ("agronomy", "remotesensing", "weather"),
        "finance": ("credit", "insurance", "warehousereceipt"),
    },
    "media": {
        "content": ("streaming", "audio", "publishing", "news"),
        "creator": ("tools", "monetisation", "commerce"),
        "gaming": ("casual", "skill", "esports", "studio"),
        "adtech": ("demand", "supply", "measurement"),
    },
    "infra": {
        "energy": ("solar", "storage", "grid", "hydrogen"),
        "climate": ("carbon", "waste", "water", "materials"),
        "manufacturing": ("electronics", "automation", "additive", "textiles"),
        "deeptech": ("space", "semiconductors", "robotics", "defence"),
    },
    "services": {
        "talent": ("staffing", "outsourcing", "gig"),
        "professional": ("legal", "accounting", "consulting"),
        "property": ("brokerage", "coliving", "construction", "proptech"),
    },
}


def paths() -> list[str]:
    """Every legal path, shallowest first — the seed for `sector_node`."""
    out: list[str] = []
    for arena, models in TREE.items():
        out.append(arena)
        for model, segments in models.items():
            out.append(f"{arena}.{model}")
            out.extend(f"{arena}.{model}.{seg}" for seg in segments)
    return out


def is_legal(path: str) -> bool:
    """A path is legal if it is a prefix in the tree, at depth 1..3."""
    labels = path.split(".")
    if not 1 <= len(labels) <= MAX_DEPTH:
        return False
    if not all(LABEL.match(label) for label in labels):
        return False
    arena = TREE.get(labels[0])
    if arena is None:
        return False
    if len(labels) == 1:
        return True
    model = arena.get(labels[1])
    if model is None:
        return False
    return len(labels) == 2 or labels[2] in model
