"""`GET /person/{id}` — the data behind S3, the founder's profile.

docs/16's S3: "the timeline is the spine", and its signature interaction is
that "the overlap is drawn, not claimed". Every piece of that is a property of
this response, so each has a test:

- the recipient's affiliations, **ended ones included** — the screen exists to
  stop the letter that congratulates someone on a company they left;
- the sender's dated employment, paired the way the warrant axis pairs it;
- the overlap between the two, measured in months;
- the address a letter would use, and whether it could be sent.
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import rank
from margin.account import auth
from margin.app import app
from tests.world import RESUME, THICK_SAMPLES, build_world, give_address

KEY = {"Idempotency-Key": "s3-test-key-0001"}


@pytest.fixture
def signed_in(engine, session: Session):
    with TestClient(app) as client:
        link = auth.request_link(session, "s3@example.invalid")
        session.commit()
        assert client.get("/auth/callback", params={"token": link.token}).status_code == 200
        response = client.post(
            "/profile", json={"resume_text": RESUME, "samples": THICK_SAMPLES}, headers=KEY
        )
        assert response.status_code == 201, response.text
        yield client


def test_the_profile_draws_both_timelines_and_measures_the_overlap(
    signed_in, session: Session
) -> None:
    """The fixture résumé says "Jodo | Mar 2023 - Present"; the world's founder
    has been at Jodo since April 2021. Both are current, so they overlap from
    2023 (year precision) to today."""
    world = build_world(session)
    give_address(session, world.person_id, "aditi@jodo.in")

    body = signed_in.get(f"/person/{world.person_id}").json()

    assert body["affiliations"] == [
        {
            "company_id": body["company"]["company_id"],
            "company": "Jodo",
            "role": "CTO",
            "from": "2021-04-01",
            "to": None,
            "current": True,
            "from_known": True,
        }
    ]
    jodo = next(y for y in body["yours"] if y["employer"] == "Jodo")
    assert jodo["from"] == "2023-01-01" and jodo["to"] is None
    [overlap] = body["overlaps"]
    assert overlap["company"] == "Jodo"
    assert overlap["months"] == rank.overlap_months(
        date(2023, 1, 1), None, date(2021, 4, 1), None
    )
    assert overlap["months"] >= 36
    assert body["address"]["address"] == "aditi@jodo.in"
    assert body["address"]["sendable"] is True
    assert body["draft"] is None


def test_an_ended_affiliation_is_shown_as_ended_not_dropped(
    signed_in, session: Session
) -> None:
    world = build_world(session)
    session.execute(
        text("UPDATE affiliation SET valid_to = :t WHERE person_id = CAST(:p AS uuid)"),
        {"t": date(2022, 6, 30), "p": world.person_id},
    )
    session.commit()

    body = signed_in.get(f"/person/{world.person_id}").json()

    [ended] = body["affiliations"]
    assert ended["to"] == "2022-06-30"
    assert ended["current"] is False
    # The résumé's Jodo starts in 2023; a founder who left in mid-2022 shares
    # no time with it, and the response must not claim they did.
    assert body["overlaps"] == []


def test_a_start_that_is_only_the_day_it_was_read_is_not_drawn_as_one(
    signed_in, session: Session
) -> None:
    """A source that names a founder but not when they started leaves the
    crawl date in `valid_from`, because the column is NOT NULL. Drawn, that is
    a founder who "started this week"; the response says the start is unknown
    so the screen can say so instead."""
    world = build_world(session)
    body = signed_in.get(f"/person/{world.person_id}").json()
    read_on = min(f["asserted_at"] for f in body["timeline"] if f["asserted_at"])[:10]
    session.execute(
        text("UPDATE affiliation SET valid_from = :d WHERE person_id = CAST(:p AS uuid)"),
        {"d": date.fromisoformat(read_on), "p": world.person_id},
    )
    session.commit()

    [aff] = signed_in.get(f"/person/{world.person_id}").json()["affiliations"]

    assert aff["from"] == read_on
    assert aff["from_known"] is False
    # Still current, still listed: only the start is in doubt, not the role.
    assert aff["current"] is True and aff["role"] == "CTO"


def test_employment_pairs_employers_and_periods_the_way_the_warrant_axis_does() -> None:
    profile = {
        "facts": {
            "fields": [
                {"kind": "employer", "value": "Jodo", "status": "extracted"},
                {"kind": "employment_period", "value": "Mar 2023 - Present", "status": "extracted"},
                {"kind": "employer", "value": "Zerodha", "status": "extracted"},
                {"kind": "employment_period", "value": "2021 - 2022", "status": "extracted"},
                {"kind": "employer", "value": "Undated Co", "status": "extracted"},
            ]
        }
    }

    out = rank.employment(profile)

    assert [o["employer"] for o in out] == ["Jodo", "Zerodha", "Undated Co"]
    assert (out[0]["from"], out[0]["to"]) == ("2023-01-01", None)
    assert (out[1]["from"], out[1]["to"]) == ("2021-01-01", "2022-12-31")
    assert (out[2]["from"], out[2]["to"]) == (None, None), "no dates is not a guess"


def test_overlap_months_needs_two_starts_and_two_ranges_that_meet() -> None:
    assert rank.overlap_months(None, None, date(2020, 1, 1), None) == 0
    assert rank.overlap_months(date(2020, 1, 1), date(2020, 12, 31), date(2021, 1, 1), None) == 0
    assert rank.overlap_months(date(2020, 1, 1), date(2020, 12, 31), date(2020, 7, 1), None) == 6
