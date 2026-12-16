"""M11 — a letter is about the open role that fits the person writing it.

Found on the first real letters. Evidence selection keeps two open roles per
company (docs/06's diversification), every role at a company scores the same,
and ties went to `fact_id`, a hash. So the roles a letter could be about were
a coin toss, and the toss came up "UPSC Educator" at a company also hiring a
Senior Backend Engineer (Fullstack), and "Lead Product Designer" at one also
hiring a Lead AI Engineer, both for an ML engineer. The ranker knew better:
`capability_fit` had scored the right role. Selection kept only the heaviest
reason per fact, a company-wide "they have N open roles", and lost it.

`rank.role_fits` keeps the ranker's per-role reading, and `evidence.select`
breaks ties with it. It changes no score, so it changes no Don't-Send verdict.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest
from sqlalchemy.orm import Session

from margin import rank
from margin.generate import compose, evidence

TODAY = date(2026, 12, 16)


def _profile(skills: tuple[str, ...], roles: tuple[str, ...] = ()) -> dict[str, Any]:
    fields = [{"kind": "skill", "value": s, "status": "extracted"} for s in skills]
    fields += [{"kind": "role", "value": r, "status": "extracted"} for r in roles]
    return {"facts": {"fields": fields}}


ML_ENGINEER = _profile(
    ("python", "pytorch", "fastapi", "postgresql", "backend"),
    roles=("Machine Learning Engineer",),
)


def _opening(fact_id: str, title: str, tags: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "fact_id": fact_id,
        "predicate": "has_open_role",
        "object_json": {"title": title, "tags": list(tags)},
        "evidence_span": f"Vahan is hiring a {title}.",
        "source_url": "https://example.invalid/jobs",
        "source_kind": "crawl",
        "valid_from": TODAY,
    }


#: The ill-fitting roles hold the fact ids that sort first, so that the old
#: tie-break (`fact_id`) would choose them, and only fit can choose otherwise.
#: The fitting roles ask for more than the résumé has, as real postings do, so
#: their fit (0.5) is below the company's "hiring" reason (0.8) and every role
#: scores alike, which is what the first real letters met.
OPENINGS = [
    _opening("f1", "Lead Product Designer"),
    _opening("f2", "UPSC Educator - YouTube (Contract, Remote, Mains cleared)"),
    _opening("f3", "Senior Product Manager"),
    _opening("f8", "Lead AI Engineer", ("python", "pytorch", "kubernetes", "rust")),
    _opening(
        "f9", "Senior Backend Engineer (Fullstack)", ("python", "postgresql", "go", "kafka")
    ),
]


@pytest.mark.no_db
def test_each_role_is_read_against_the_resume() -> None:
    fits = rank.role_fits(ML_ENGINEER, OPENINGS)
    assert set(fits) == {"f1", "f2", "f3", "f8", "f9"}
    assert fits["f8"].fits and fits["f9"].fits
    # Product and design are other lines of work than the résumé's titles.
    assert not fits["f3"].in_line and not fits["f1"].in_line
    assert not fits["f3"].fits and not fits["f1"].fits
    # A role the ranker cannot place in a line of work is not excluded, and
    # here it shares nothing.
    assert fits["f2"].in_line and not fits["f2"].fits
    order = sorted(fits.values(), key=lambda f: -f.order)
    assert {order[0].fact_id, order[1].fact_id} == {"f8", "f9"}
    assert order[2].fact_id == "f2"
    assert {f.fact_id for f in order[3:]} == {"f1", "f3"}


@pytest.mark.no_db
def test_the_best_role_is_the_one_the_ranker_scored() -> None:
    """One reading of a role, not two: the role `role_fits` puts first is the
    one `capability_fit` wrote its reason about, in the same words."""
    fits = rank.role_fits(ML_ENGINEER, OPENINGS)
    (reason,) = rank.capability_fit(ML_ENGINEER, {}, OPENINGS).reasons
    best = max(fits.values(), key=lambda f: f.order)
    assert best.fact_id == reason.fact_id
    assert best.sentence == reason.text


@pytest.mark.no_db
def test_every_reason_about_the_sender_reads_as_one_to_the_brief() -> None:
    """`compose.SENDER_REASON` matches the ranker's English, for candidates
    built without `fits`. This runs the ranker rather than retyping its
    sentences, so rewording one in `rank.py` fails here instead of leaving
    the brief's `fits_sender` flag quietly unset."""
    profile = _profile(("python", "pytorch", "postgresql"), roles=("Machine Learning Engineer",))
    profile["facts"]["fields"].append(
        {"kind": "artefact", "value": "pytorch-serving-kit", "status": "extracted"}
    )
    stack = {
        **_opening("s1", "unused"),
        "predicate": "uses_technology",
        "object_json": {"technologies": ["PostgreSQL"]},
    }
    written = [
        *rank.capability_fit(profile, {}, OPENINGS).reasons,  # a role that fits
        *rank.capability_fit(profile, {}, [stack]).reasons,  # a stack it shares
        *rank.warrant(profile, {}, OPENINGS).reasons,  # a project that fits
    ]
    about_sender = [r for r in written if r.axis in evidence.SENDER_AXES]
    assert {r.fact_id for r in about_sender} >= {"f8", "s1"}
    assert any(r.axis == "warrant" for r in about_sender)
    for reason in about_sender:
        assert compose.SENDER_REASON.search(reason.text), reason.text


@pytest.mark.no_db
def test_a_sender_with_no_titles_excludes_no_line_of_work() -> None:
    fits = rank.role_fits(_profile(("python",)), OPENINGS)
    assert all(f.in_line for f in fits.values())


@pytest.mark.no_db
def test_the_brief_marks_what_selection_found_fits() -> None:
    """`fits` is enough on its own, without a reason phrased the way the old
    pattern looked for."""
    chosen = evidence.Candidate(
        fact_id="f8",
        predicate="has_open_role",
        object_text="Vahan is hiring a Lead AI Engineer.",
        source_url=None,
        source_kind="crawl",
        evidence_span="",
        valid_from=None,
        relevance=0.91,
        specificity=1.0,
        recency=1.0,
        provenance=1.0,
        reason=None,
        fits=True,
    )
    (entry,) = json.loads(compose.fact_block([chosen]))
    assert entry["fits_sender"] is True


def _reasons() -> list[rank.Reason]:
    """What the ranker says about these openings, made the way it makes it."""
    return [
        *rank.capability_fit(ML_ENGINEER, {}, OPENINGS).reasons,
        *rank.receptivity(OPENINGS, today=TODAY, company="Vahan").reasons,
    ]


def test_the_two_roles_a_letter_can_be_about_are_the_two_that_fit(session: Session) -> None:
    blind = evidence.select(session, facts=OPENINGS, reasons=_reasons(), today=TODAY)
    seen = evidence.select(
        session,
        facts=OPENINGS,
        reasons=_reasons(),
        today=TODAY,
        role_fit=rank.role_fits(ML_ENGINEER, OPENINGS),
    )
    roles = {c.fact_id for c in seen.chosen if c.predicate == "has_open_role"}
    assert roles == {"f8", "f9"}
    # Every role scores 0.91, as on the real letters. Without the per-role
    # reading, the one role the ranker wrote a fit reason about still wins a
    # place (f9), and the other place falls to the old toss: the designer.
    assert {c.score for c in blind.considered} == {blind.chosen[0].score}
    assert {c.fact_id for c in blind.chosen if c.predicate == "has_open_role"} == {"f1", "f9"}

    # No score moved, so no Don't-Send verdict did.
    assert seen.strong_count == blind.strong_count
    assert seen.sendable == blind.sendable
    assert sorted(c.score for c in seen.chosen) == sorted(c.score for c in blind.chosen)

    # And the model is told, in the sender's terms, which roles those are.
    for c in seen.chosen:
        assert c.fits
        assert c.reason is not None and "on your résumé" in c.reason
    block = json.loads(compose.fact_block(seen.chosen))
    assert all(entry.get("fits_sender") for entry in block)
    assert all(entry["fits_sender"] for entry in (c.as_dict() for c in seen.chosen))


def test_a_role_that_fits_is_never_described_by_the_roles_that_do_not(
    session: Session,
) -> None:
    """The receptivity reason names whichever two roles come first on the page.
    On the fitting role it read "among them a Lead Product Designer and a
    Senior Product Manager", which steered the model to exactly those."""
    seen = evidence.select(
        session,
        facts=OPENINGS,
        reasons=_reasons(),
        today=TODAY,
        role_fit=rank.role_fits(ML_ENGINEER, OPENINGS),
    )
    for c in seen.chosen:
        assert "Designer" not in (c.reason or "")
        assert "Product Manager" not in (c.reason or "")
