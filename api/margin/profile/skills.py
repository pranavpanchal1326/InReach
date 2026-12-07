"""The one vocabulary both sides of §7.7's axis 1 are normalised into.

Axis 1 asks "does the sender's demonstrated skill match a stated need?", and
the two sides arrive in different handwriting. A résumé says `PostgreSQL`, a YC
tag says `postgres`, a careers page says `Postgres 15`. A set intersection over
raw strings scores that pair zero, and a fit score that is zero because of
capitalisation is worse than no fit score at all: it is a confident wrong
answer that moves a company down somebody's list.

**A hand-built alias table, and the ADR-0001 argument for one.** There is no
standard skill taxonomy that makes the distinctions this product needs — the
same objection ADR-0001 raised against NIC 2008 for sectors, and the same
answer. ESCO and O*NET are occupational classifications: they have "database
administrator", not "Postgres", and the whole of axis 1 is the difference.

**What the table is not.** It is not an ontology and it claims no coverage. It
normalises the aliases this corpus actually produces — YC's tag vocabulary,
DPIIT's activity lines and the technologies that appear in Indian startup job
posts — and an unknown token is **passed through casefolded rather than
dropped**. That is the right failure: an unrecognised skill still matches an
identical unrecognised skill on the other side, so the table's gaps cost
recall on *variants*, never on exact agreement.

Its coverage is therefore a measurable thing and it is measured where it
matters: `eval/e5_profile.py` reports how many gold skills survive
normalisation, and a fit score computed with this table names it as the
vocabulary it used.
"""

from __future__ import annotations

import re
from typing import Final

#: alias -> canonical. Deliberately one-directional and deliberately small.
#:
#: Entries earn their place by being a pair this corpus *produces*, not by
#: being a pair that exists. `golang`/`go` is here because YC tags say the
#: first and résumés say the second; `k8s`/`kubernetes` because job posts say
#: both in one sentence.
SKILL_ALIASES: Final[dict[str, str]] = {
    # languages
    "golang": "go",
    "go lang": "go",
    "js": "javascript",
    "node": "node.js",
    "nodejs": "node.js",
    "node js": "node.js",
    "ts": "typescript",
    "py": "python",
    "python3": "python",
    "c sharp": "c#",
    "csharp": "c#",
    "cpp": "c++",
    "c plus plus": "c++",
    "objective c": "objective-c",
    # data stores
    "postgres": "postgresql",
    "postgre sql": "postgresql",
    "psql": "postgresql",
    "pgsql": "postgresql",
    "mysql": "mysql",
    "mongo": "mongodb",
    "elastic": "elasticsearch",
    "es": "elasticsearch",
    "redis cache": "redis",
    "dynamo": "dynamodb",
    "clickhouse db": "clickhouse",
    # infrastructure
    "k8s": "kubernetes",
    "kube": "kubernetes",
    "tf": "terraform",
    "gcp": "google cloud",
    "google cloud platform": "google cloud",
    "amazon web services": "aws",
    "ci/cd": "ci",
    "cicd": "ci",
    "github actions": "ci",
    "docker compose": "docker",
    # web and mobile
    "react.js": "react",
    "reactjs": "react",
    "react js": "react",
    "next": "next.js",
    "nextjs": "next.js",
    "vue.js": "vue",
    "vuejs": "vue",
    "rn": "react native",
    "react-native": "react native",
    "tailwindcss": "tailwind",
    "rails": "ruby on rails",
    "ror": "ruby on rails",
    "dj": "django",
    # data and ml
    "ml": "machine learning",
    "dl": "deep learning",
    "nlp": "natural language processing",
    "llms": "llm",
    "large language models": "llm",
    "pytorch lightning": "pytorch",
    "sklearn": "scikit-learn",
    "scikit learn": "scikit-learn",
    "pandas dataframe": "pandas",
    "spark": "apache spark",
    "airflow": "apache airflow",
    "kafka": "apache kafka",
    "rag": "retrieval augmented generation",
    # The analytics and warehouse stack. Absent entirely until E5's r02 — a
    # résumé with no skills section, whose every capability had to be mined
    # from experience bullets — missed `sql`, `dbt`, `redshift` and
    # `snowflake` in one document. The gap was a category, not four tokens:
    # the table had the ML vocabulary above and the backend vocabulary below
    # it and nothing in between, so a data engineer's résumé mined almost
    # nothing. Added as the category rather than as the four E5 asked for,
    # which is the distinction between fixing the table and fitting the eval.
    "sql": "sql",
    "t-sql": "sql",
    "pl/sql": "sql",
    "ansi sql": "sql",
    "dbt": "dbt",
    "data build tool": "dbt",
    "redshift": "redshift",
    "amazon redshift": "redshift",
    "snowflake": "snowflake",
    "bigquery": "bigquery",
    "big query": "bigquery",
    "databricks": "databricks",
    "clickhouse": "clickhouse",
    "duckdb": "duckdb",
    "pyspark": "apache spark",
    "etl": "etl",
    "elt": "etl",
    "data warehouse": "data warehousing",
    "data warehousing": "data warehousing",
    "tableau": "tableau",
    "looker": "looker",
    "metabase": "metabase",
    "superset": "apache superset",
    "apache superset": "apache superset",
    # the Indian-market vocabulary this corpus is actually full of
    "razorpay integration": "razorpay",
    "upi payments": "upi",
    "payment gateway": "payments",
    "payments integration": "payments",
    "gst filing": "gst",
    "aadhaar ekyc": "ekyc",
    "kyc": "ekyc",
    "onboarding flows": "onboarding",
    # function words that are skills in a job post and not in a résumé
    "backend": "backend",
    "back end": "backend",
    "back-end": "backend",
    "frontend": "frontend",
    "front end": "frontend",
    "front-end": "frontend",
    "full stack": "fullstack",
    "full-stack": "fullstack",
    "devops": "devops",
    "sre": "site reliability",
    "qa": "testing",
    "test automation": "testing",
    "product management": "product",
    "pm": "product",
    "ui/ux": "design",
    "ux": "design",
    "ui": "design",
}

#: Trailing noise that carries no capability: a version, a parenthetical level.
#: `postgres 15` and `postgres` are one skill; `python (advanced)` is one too,
#: and the self-assessment is not information this product has any use for.
_TRAILING = re.compile(
    r"\s*(?:\(.*?\)|\[.*?\]|v?\d+(?:\.\d+)*|"
    r"(?:basic|beginner|intermediate|advanced|expert|proficient|fluent))\s*$",
    re.IGNORECASE,
)

#: Separators a résumé's skills line uses. Not `.` — it is inside `node.js`.
SPLIT = re.compile(r"[,;|/•·\u2022\u2023\u25cf]|\s{3,}|\s+[-–—]\s+")

#: Words that are never a skill on their own. A skills line that reads
#: "Languages: Python, Go" must not yield "languages".
_LABELS: Final[frozenset[str]] = frozenset(
    {
        "languages",
        "language",
        "frameworks",
        "framework",
        "tools",
        "tooling",
        "databases",
        "database",
        "technologies",
        "tech",
        "stack",
        "skills",
        "other",
        "others",
        "misc",
        "platforms",
        "libraries",
        "cloud",
        "infra",
        "infrastructure",
        "and",
        "etc",
    }
)


def normalise_skill(raw: str | None) -> str:
    """Casefold, strip the noise, then map through the alias table.

    Returns `""` for anything that is not a skill — a label, a bare number,
    a single character. The caller filters on falsiness rather than on a
    sentinel, which is the shape every other normaliser in `margin.normalize`
    uses.
    """
    if not raw:
        return ""
    s = raw.strip().strip("•·-–—:").strip()
    s = re.sub(r"\s+", " ", s).casefold()
    # Twice: `python (advanced) 3.11` has two trailing groups.
    for _ in range(2):
        s = _TRAILING.sub("", s).strip()
    s = s.strip(".,;:")
    if len(s) < 2 and s not in {"r", "c"}:
        return ""
    if s in _LABELS:
        return ""
    if s.isdigit():
        return ""
    return SKILL_ALIASES.get(s, s)


def skill_set(raw: str | None) -> frozenset[str]:
    """Split one line or one CSV into canonical skills.

    Used on both sides of axis 1: a résumé's skills line, and a company's
    `tech_csv`. One function, so the two sides cannot be normalised
    differently — which is the only way a set intersection between them means
    anything.
    """
    if not raw:
        return frozenset()
    out = {normalise_skill(part) for part in SPLIT.split(raw)}
    return frozenset(s for s in out if s)
