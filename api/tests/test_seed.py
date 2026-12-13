"""`margin.seed` — the committed real sample, and the loader compose runs.

Two kinds of claim, so two kinds of test:

- **About the file** (`no_db`): it parses, every company passed the stated
  criteria, and it carries no email address. The last one is the one that
  matters most and would be easiest to lose: the builder drops YC's founder
  bios precisely because a bio sometimes has an address in it, and a
  committed list of founders' addresses is a contact list. A rebuild that
  started keeping bios would fail here before it was ever pushed.
- **About the loader** (database): it lands companies through the live YC
  adapter, founders with their YC page as provenance, queues M2's address
  stage with discovery off, and a second load writes nothing.
"""

from __future__ import annotations

import json
import re

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import seed
from margin.ingest.sources import yc

ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _sample(n: int = 4) -> dict:
    data = seed.read()
    return {**data, "companies": data["companies"][:n]}


@pytest.mark.no_db
def test_the_committed_seed_parses_and_every_company_meets_the_criteria() -> None:
    data = seed.read()
    companies = data["companies"]
    assert len(companies) >= 100, "the sample is meant to be a real sample, not a fixture"
    criteria = data["criteria"]
    for entry in companies:
        row = entry["yc"]
        assert yc.is_india(row), row["name"]
        assert row["status"] == criteria["status"], row["name"]
        low, high = criteria["team_size"]
        assert low <= row["team_size"] <= high, row["name"]
        assert entry["founders"], f"{row['name']} has nobody to write to"
        assert entry["why"], f"{row['name']} carries no reason for being here"
    assert data["counts"]["kept"] == len(companies)


@pytest.mark.no_db
def test_the_committed_seed_contains_no_email_address() -> None:
    raw = seed.default_path().read_text(encoding="utf-8")
    found = sorted(set(ADDRESS.findall(raw)))
    assert found == [], f"the seed must not carry addresses; found {found[:5]}"
    for entry in json.loads(raw)["companies"]:
        for founder in entry["founders"]:
            assert set(founder) == {"full_name", "title"}, founder


def test_load_lands_companies_founders_and_the_address_stage(session: Session) -> None:
    data = _sample()
    out = seed.load(session, data)

    assert out["already_loaded"] is False
    assert out["companies"]["companies_created"] == len(data["companies"])
    founders = sum(len(e["founders"]) for e in data["companies"])
    assert out["founders"]["people_created"] + out["founders"]["skipped"] == founders
    assert out["queued"]["enrich"] == len(data["companies"])

    payloads = [
        json.loads(r[0]) if isinstance(r[0], str) else r[0]
        for r in session.execute(
            text("SELECT payload FROM work_item WHERE kind = 'enrich'")
        ).all()
    ]
    assert payloads and all(p == {"discover": False, "probe_smtp": False} for p in payloads)

    roles = session.execute(
        text(
            "SELECT count(*) FROM fact WHERE predicate = 'declares_role' "
            "   AND extractor = :x AND evidence_span LIKE '%named as a founder on https://%'"
        ),
        {"x": seed.FOUNDER_EXTRACTOR},
    ).scalar_one()
    assert roles == out["founders"]["people_created"]

    status = seed.status(session, data)
    assert status["companies"] == len(data["companies"])
    assert status["founders"] == out["founders"]["people_created"]


def test_a_second_load_is_a_no_op_and_a_forced_one_duplicates_nothing(
    session: Session,
) -> None:
    data = _sample()
    seed.load(session, data)
    counts = session.execute(
        text(
            "SELECT (SELECT count(*) FROM company), (SELECT count(*) FROM person), "
            "       (SELECT count(*) FROM fact), (SELECT count(*) FROM work_item)"
        )
    ).one()

    again = seed.load(session, data)
    assert again["already_loaded"] is True

    forced = seed.load(session, data, force=True)
    assert forced["companies"]["companies_created"] == 0
    assert forced["founders"]["people_created"] == 0
    assert forced["queued"] == {"embed": 0, "enrich": 0}
    after = session.execute(
        text(
            "SELECT (SELECT count(*) FROM company), (SELECT count(*) FROM person), "
            "       (SELECT count(*) FROM fact), (SELECT count(*) FROM work_item)"
        )
    ).one()
    assert tuple(after) == tuple(counts)
