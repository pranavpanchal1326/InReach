"""`GET /list` — the data behind S2, the screen M7 builds.

docs/16's S2 is "a decision surface, not a table": tiers rather than ranks, a
reason on every row, three axis bars never collapsed into one number, and a
90-day signal strip. Every one of those is a property of this response, so the
screen can be rebuilt without rediscovering them.

Two claims in the response need a test of their own because they are the kind
a reader will otherwise take on trust:

- **`capped` is honest.** The tier a row lands in reads `fuse()` (§7.7), which
  is abstention-aware and cannot be done in SQL, so at most `MAX_SCORED`
  candidates are tiered per request and the flag says when there were more.
  Counts over a truncated set presented as counts over the whole set would be
  the one thing a decision surface must not do.
- **`fitted: false`.** §8.4's reproducibility floor is 0.058 and nothing in
  this repository has fitted the weights. The field says so rather than the
  product implying a model.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import listing, rank
from margin.account import auth, consent
from margin.app import app
from tests.sending import a_draft
from tests.world import RESUME, THICK_SAMPLES, build_world, give_address

KEY = {"Idempotency-Key": "m7-test-key-0001"}


@pytest.fixture
def client(engine):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def signed_in(client, session: Session):
    link = auth.request_link(session, "m7@example.invalid")
    session.commit()
    assert client.get("/auth/callback", params={"token": link.token}).status_code == 200
    user_id = str(
        session.execute(
            text("SELECT user_id FROM app_user WHERE email = 'm7@example.invalid'")
        ).scalar_one()
    )
    return client, user_id


def _scored(
    session: Session,
    user_id: str,
    *,
    fit: float,
    warrant: float,
    receptivity: float,
    version: int = 1,
    company: str = "Jodo",
    domain: str = "jodo.in",
    founder: str = "Aditi Rao",
    address: str | None = "founder@jodo.in",
) -> str:
    """One candidate with a stored score, which is what `/list` reads."""
    world = build_world(session, company=company, domain=domain, founder=founder)
    if address:
        give_address(session, world.person_id, address)
    session.execute(
        text(
            "INSERT INTO candidate_score (user_id, person_id, profile_version, "
            "        fit, warrant, receptivity) "
            "VALUES (CAST(:u AS uuid), CAST(:p AS uuid), :v, :f, :w, :r)"
        ),
        {
            "u": user_id,
            "p": world.person_id,
            "v": version,
            "f": fit,
            "w": warrant,
            "r": receptivity,
        },
    )
    session.commit()
    return world.person_id


def _profile(client) -> dict:
    response = client.post(
        "/profile", json={"resume_text": RESUME, "samples": THICK_SAMPLES}, headers=KEY
    )
    assert response.status_code == 201, response.text
    return response.json()


# ════════════════════════════════════════════════════════════════════════
# the shape of the answer
# ════════════════════════════════════════════════════════════════════════


def test_the_list_returns_tiers_counts_and_a_reason_on_every_row(
    signed_in, session: Session
) -> None:
    client, user_id = signed_in
    _profile(client)
    _scored(session, user_id, fit=0.8, warrant=0.7, receptivity=0.6)

    response = client.get("/list")
    assert response.status_code == 200, response.text
    body = response.json()

    assert set(body["tiers"]) == set(listing.TIERS)
    assert sum(body["tiers"].values()) == body["scored"] == 1
    row = body["rows"][0]
    assert row["tier"] in listing.TIERS
    assert row["name"] == "Aditi Rao"
    assert row["company"]["name"] == "Jodo"
    assert row["company"]["domain"] == "jodo.in"
    # Three axes, never collapsed into one number for display (§7.7).
    assert set(row["axes"]) == {"fit", "warrant", "receptivity"}
    assert "value" in row["axes"]["fit"]
    # And the reasons are the thing a reviewer reads, so there is at least the
    # structure for them on every row.
    assert isinstance(row["reasons"], list)
    assert isinstance(row["abstentions"], list)


def test_the_signal_strip_is_ten_buckets_over_ninety_days(
    signed_in, session: Session
) -> None:
    """§5.2's `▁▂▅█▆▃`. Nine days a bucket, which is the resolution the glyph
    can actually show — a 90-bar sparkline 80 px wide would be drawing noise."""
    client, user_id = signed_in
    _profile(client)
    _scored(session, user_id, fit=0.6, warrant=0.6, receptivity=0.6)

    body = client.get("/list").json()

    assert body["signal_days"] == listing.SIGNAL_DAYS == 90
    assert len(body["rows"][0]["signal"]) == listing.SIGNAL_BUCKETS == 10
    assert sum(body["rows"][0]["signal"]) > 0, (
        "the fixture asserts five dated facts; the strip has to show them"
    )


def test_the_weights_are_equal_and_the_response_says_so(signed_in, session: Session) -> None:
    """§7.7: "the weights are equal and the product says so in S2's tooltip".
    This is the field that tooltip reads, and `fitted: false` is the claim §8.4
    requires next to it."""
    client, user_id = signed_in
    _profile(client)

    body = client.get("/list").json()

    assert body["weights"] == {k: pytest.approx(round(v, 4)) for k, v in rank.WEIGHTS.items()}
    assert len(set(body["weights"].values())) == 1, "equal, not fitted"
    assert body["fitted"] is False
    assert body["tier_floors"]["strong"] == rank.TIER_STRONG_FLOOR
    assert body["tier_floors"]["min_reasons"] == rank.MIN_REASONS_TO_RECOMMEND


def test_the_cap_is_reported_rather_than_hidden(
    signed_in, session: Session, monkeypatch
) -> None:
    """Counts over a truncated set presented as counts over the whole set is
    the one thing a decision surface must not do. The cap is lowered here
    rather than seeding 500 candidates, because the behaviour under test is the
    reporting and not the number."""
    client, user_id = signed_in
    _profile(client)
    monkeypatch.setattr(listing, "MAX_SCORED", 2)
    for n in range(3):
        _scored(
            session,
            user_id,
            fit=0.5,
            warrant=0.5,
            receptivity=0.5,
            company=f"Co {n}",
            domain=f"co{n}.invalid",
            founder=f"Founder {n}",
            address=f"founder@co{n}.invalid",
        )

    body = client.get("/list").json()

    assert body["cap"] == 2
    assert body["scored"] == 2
    assert body["capped"] is True


# ════════════════════════════════════════════════════════════════════════
# tiers, not ranks
# ════════════════════════════════════════════════════════════════════════


def test_a_candidate_with_no_address_is_thin_whatever_it_scores(
    signed_in, session: Session
) -> None:
    """§5.2's question is "who is worth a letter", and there is no letter to a
    person this corpus has no address for. A hard gate rather than a column,
    because a `strong` row with no address is a button that cannot be pressed."""
    client, user_id = signed_in
    _profile(client)
    _scored(session, user_id, fit=0.95, warrant=0.95, receptivity=0.95, address=None)

    body = client.get("/list").json()

    row = body["rows"][0]
    assert row["has_address"] is False
    assert row["address_status"] is None
    assert row["tier"] == "thin"
    assert body["tiers"]["thin"] == 1


def test_an_opted_out_person_stops_appearing_rather_than_appearing_disabled(
    signed_in, session: Session
) -> None:
    """§11.5: an opted-out company must "stop appearing in lists, not keep
    appearing with a disabled button". The same reasoning applies to a person,
    and this is where it is enforced for one."""
    client, user_id = signed_in
    _profile(client)
    _scored(session, user_id, fit=0.9, warrant=0.9, receptivity=0.9)
    assert client.get("/list").json()["rows"][0]["has_address"] is True

    session.execute(
        text("INSERT INTO suppression (address_sha256, reason) VALUES (:h, 'unsubscribe')"),
        {"h": consent.address_hash("founder@jodo.in")},
    )
    session.commit()

    after = client.get("/list").json()
    assert after["rows"][0]["has_address"] is False
    assert after["rows"][0]["tier"] == "thin"


def test_filtering_by_tier_narrows_the_rows_and_not_the_counts(
    signed_in, session: Session
) -> None:
    """The counts are the shape of the whole decision; the rows are the page.
    A filter that changed both would make the chips unable to show what they
    are hiding."""
    client, user_id = signed_in
    _profile(client)
    _scored(session, user_id, fit=0.9, warrant=0.9, receptivity=0.9)
    _scored(
        session,
        user_id,
        fit=0.01,
        warrant=0.01,
        receptivity=0.01,
        company="Thin Co",
        domain="thin.invalid",
        founder="Nobody Much",
        address=None,
    )

    everything = client.get("/list").json()
    assert everything["scored"] == 2
    thin = client.get("/list", params={"tier": "thin"}).json()

    assert thin["tiers"] == everything["tiers"], "the counts are over everything"
    assert all(r["tier"] == "thin" for r in thin["rows"])
    assert thin["total"] == thin["tiers"]["thin"]


def test_an_unknown_tier_is_a_422_that_names_the_vocabulary(signed_in) -> None:
    client, _ = signed_in
    _profile(client)
    response = client.get("/list", params={"tier": "promising"})

    assert response.status_code == 422
    assert "worth" in response.text


# ════════════════════════════════════════════════════════════════════════
# the filters docs/16's chips need
# ════════════════════════════════════════════════════════════════════════


def test_free_text_matches_a_person_or_a_company(signed_in, session: Session) -> None:
    client, user_id = signed_in
    _profile(client)
    _scored(session, user_id, fit=0.5, warrant=0.5, receptivity=0.5)
    _scored(
        session,
        user_id,
        fit=0.5,
        warrant=0.5,
        receptivity=0.5,
        company="Zerodha",
        domain="zerodha.com",
        founder="Nithin K",
        address="founder@zerodha.com",
    )

    assert client.get("/list", params={"q": "Zerodha"}).json()["scored"] == 1
    assert client.get("/list", params={"q": "Aditi"}).json()["scored"] == 1
    assert client.get("/list", params={"q": "nobody here"}).json()["scored"] == 0


def test_free_text_matches_a_company_domain(signed_in, session: Session) -> None:
    """S2's search box says "Search name, company or domain" (`ListScreen.tsx`).

    The query read the name columns only, so a domain pasted from a founder's
    site found nobody while the company's name found them. The company here is
    one whose domain is not its name, so only the domain can match.
    """
    client, user_id = signed_in
    _profile(client)
    _scored(
        session,
        user_id,
        fit=0.5,
        warrant=0.5,
        receptivity=0.5,
        company="Weekday",
        domain="weekday.works",
        founder="Chetan D",
        address="founder@weekday.works",
    )

    assert client.get("/list", params={"q": "weekday.works"}).json()["scored"] == 1
    assert client.get("/list", params={"q": ".works"}).json()["scored"] == 1


def test_city_and_hiring_filter_independently(signed_in, session: Session) -> None:
    client, user_id = signed_in
    _profile(client)
    _scored(session, user_id, fit=0.5, warrant=0.5, receptivity=0.5)
    session.execute(text("UPDATE company SET hq_city = 'Bengaluru'"))
    session.commit()

    assert client.get("/list", params={"city": "Bengaluru"}).json()["scored"] == 1
    assert client.get("/list", params={"city": "Pune"}).json()["scored"] == 0
    # The fixture asserts two `has_open_role` facts, so the hiring chip finds it.
    assert client.get("/list", params={"hiring": True}).json()["scored"] == 1


def test_the_sector_filter_is_a_subtree_and_not_a_string_match(
    signed_in, session: Session
) -> None:
    """`ltree`'s `<@`, which is why §7.3 made sector a path: filtering on
    `india.fintech` has to find `fintech.payments.gateway` without the client
    enumerating the children."""
    client, user_id = signed_in
    _profile(client)
    _scored(session, user_id, fit=0.5, warrant=0.5, receptivity=0.5)
    session.execute(
        text("UPDATE company SET sector = CAST('fintech.payments.gateway' AS ltree)")
    )
    session.commit()

    assert client.get("/list", params={"sector": "fintech.payments"}).json()["scored"] == 1
    assert client.get("/list", params={"sector": "fintech.lending"}).json()["scored"] == 0


# ════════════════════════════════════════════════════════════════════════
# the two refusals
# ════════════════════════════════════════════════════════════════════════


def _settle_score_items(session: Session, user_id: str, state: str) -> None:
    """End this user's queued `score` items the way the worker would."""
    session.execute(
        text(
            "UPDATE work_item SET state = :s, finished_at = now() "
            "WHERE kind = 'score' AND user_id = CAST(:u AS uuid)"
        ),
        {"s": state, "u": user_id},
    )
    session.commit()


def test_an_empty_list_says_scoring_is_still_running_after_a_resume(signed_in) -> None:
    """`POST /profile` queues the sweep, so the first `/list` after it is a
    wait rather than an answer, and S2 must be able to tell the two apart."""
    client, _ = signed_in
    _profile(client)

    body = client.get("/list").json()
    assert body["scored"] == 0
    assert body["scoring"] is True


@pytest.mark.parametrize("ended", ["done", "failed"])
def test_a_finished_sweep_that_found_nobody_is_not_reported_as_running(
    signed_in, session: Session, ended: str
) -> None:
    """Otherwise S2 keeps saying "Still looking" about work that is not coming.
    A failed item counts as finished: it is not retried on its own."""
    client, user_id = signed_in
    _profile(client)
    _settle_score_items(session, user_id, ended)

    body = client.get("/list").json()
    assert body["scored"] == 0
    assert body["scoring"] is False


def test_rescore_puts_a_finished_list_back_to_scoring(signed_in, session: Session) -> None:
    """S2's "Look again": the sweep is queued, and the list says so."""
    client, user_id = signed_in
    _profile(client)
    _settle_score_items(session, user_id, "done")
    assert client.get("/list").json()["scoring"] is False

    response = client.post("/profile/rescore", headers={"Idempotency-Key": "m7-rescore-0001"})
    assert response.status_code == 202, response.text
    assert response.json()["enqueued"] is True
    assert client.get("/list").json()["scoring"] is True


def test_another_users_sweep_is_not_reported_as_this_users(client, session: Session) -> None:
    ids = {}
    for email in ("c@example.invalid", "d@example.invalid"):
        link = auth.request_link(session, email)
        session.commit()
        client.get("/auth/callback", params={"token": link.token})
        ids[email] = str(
            session.execute(
                text("SELECT user_id FROM app_user WHERE email = :e"), {"e": email}
            ).scalar_one()
        )
        client.post(
            "/profile",
            json={"resume_text": RESUME, "samples": THICK_SAMPLES},
            headers={"Idempotency-Key": f"k-{email}"},
        )
    # Only `c@`'s sweep is still queued; the client is holding `d@`'s cookie.
    _settle_score_items(session, ids["d@example.invalid"], "done")

    assert client.get("/list").json()["scoring"] is False


def test_the_list_needs_a_profile_and_says_which_route_makes_one(
    signed_in,
) -> None:
    client, _ = signed_in
    response = client.get("/list")

    assert response.status_code == 409
    assert "POST /profile" in response.text


def test_the_list_needs_a_session(client) -> None:
    assert client.get("/list").status_code == 401


def test_a_draft_already_written_is_reported_on_the_row(
    signed_in, session: Session
) -> None:
    """So S2 can show "drafted" rather than offering to draft it again — and so
    the keyboard path from the list to the draft exists at all."""
    client, user_id = signed_in
    profile = _profile(client)
    person_id = _scored(session, user_id, fit=0.7, warrant=0.7, receptivity=0.7)
    draft_id = a_draft(
        session,
        user_id=user_id,
        person_id=person_id,
        profile_id=profile["profile_id"],
        state="review",
    )

    row = client.get("/list").json()["rows"][0]
    assert row["draft"] == {"draft_id": draft_id, "state": "review"}


def test_the_list_is_scoped_to_the_signed_in_user(client, session: Session) -> None:
    """`candidate_score` is in the per-user half of Appendix B, and two users
    scoring the same corpus must not see each other's scores."""
    ids = {}
    for email in ("a@example.invalid", "b@example.invalid"):
        link = auth.request_link(session, email)
        session.commit()
        client.get("/auth/callback", params={"token": link.token})
        ids[email] = str(
            session.execute(
                text("SELECT user_id FROM app_user WHERE email = :e"), {"e": email}
            ).scalar_one()
        )
        client.post(
            "/profile",
            json={"resume_text": RESUME, "samples": THICK_SAMPLES},
            headers={"Idempotency-Key": f"k-{email}"},
        )
    # Only `a@` has a scored candidate; the client is holding `b@`'s cookie.
    _scored(session, ids["a@example.invalid"], fit=0.9, warrant=0.9, receptivity=0.9)

    assert client.get("/list").json()["scored"] == 0
    assert session.execute(text("SELECT count(*) FROM candidate_score")).scalar_one() == 1


def test_a_reason_names_skills_as_the_resume_writes_them(signed_in, session: Session) -> None:
    """The ranker matches on canonical names, which are lower-case, and S2
    showed them that way: "and kubernetes is on your résumé" to a person
    whose résumé says Kubernetes. Both copies of every reason are shown, flat
    and under its axis, so both are respelled."""
    client, user_id = signed_in
    _profile(client)
    _scored(session, user_id, fit=0.8, warrant=0.7, receptivity=0.6)

    row = client.get("/list").json()["rows"][0]
    flat = [r["text"] for r in row["reasons"]]
    nested = [r["text"] for axis in row["axes"].values() for r in axis["reasons"]]
    fits = [t for t in flat if t.endswith("on your résumé.")]
    assert fits, flat
    # The world's best-covered role is "Platform engineer", tagged kubernetes.
    assert any("and Kubernetes is on your résumé" in t for t in fits), fits
    assert not any("kubernetes" in t for t in flat + nested), flat + nested
    assert sorted(flat) == sorted(nested)
