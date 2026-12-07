"""§7.6's four stages, and §11.5's exclusions, as properties of a query.

Two of these tests are the ones worth reading, because they assert decisions
§8.9 measured rather than behaviour anybody would guess:

- **the weight is not 1.** Equal-weight RRF was the worst configuration tested
  (R@1 −0.140 against dense alone), because the lexical arm usually *has* the
  gold document and ranks it badly. `test_the_lexical_weight_decides_the_order`
  drives both ends of that trade deliberately.
- **exclusions happen inside the arms.** §11.5 wants an opted-out company to
  stop appearing, and filtering the fused result instead would let it consume
  one of the 200 slots that feed stage 2 — a cost paid by some other company,
  invisibly. `test_suppression_does_not_consume_a_candidate_slot` is the one
  that would catch a refactor moving the filter outward.

The embedder under test is the hashing provider (see `retrieval.embed`), so
nothing here measures retrieval *quality*. It measures that the pipeline is
wired the way §7.6 specifies — which is the part a test can own. Quality is
`eval/e0_retrieval.py` and `eval/e0b_rerank.py`, against a real corpus.
"""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.handlers import handler_for
from margin.retrieval import search as search_mod
from margin.retrieval.mmr import cosine, mmr_select
from margin.work import Lease

PAYMENTS = "razorpay webhook replay idempotency for payments"
OBSERVABILITY = "kubernetes log shipping and trace sampling"


def _company(session: Session, name: str, **cols: object) -> str:
    entity_id = str(
        session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('company', :n) "
                "RETURNING entity_id"
            ),
            {"n": name},
        ).scalar_one()
    )
    keys = ["entity_id", "name", *cols]
    values = ["CAST(:entity_id AS uuid)", ":name", *(f":{k}" for k in cols)]
    return str(
        session.execute(
            text(
                f"INSERT INTO company ({', '.join(keys)}) VALUES ({', '.join(values)}) "
                "RETURNING company_id"
            ),
            {"entity_id": entity_id, "name": name, **cols},
        ).scalar_one()
    )


def _embed_all(session: Session) -> None:
    session.commit()
    handler_for("embed")(
        session,
        Lease(
            work_id=1,
            kind="embed",
            subject_id=None,
            user_id=None,
            priority=7,
            payload={},
            attempts=1,
        ),
    )


def _person_with_address(session: Session, company_id: str, address: str) -> str:
    entity_id = str(
        session.execute(
            text(
                "INSERT INTO entity (kind, canonical_name) VALUES ('person', :n) "
                "RETURNING entity_id"
            ),
            {"n": address},
        ).scalar_one()
    )
    person_id = str(
        session.execute(
            text(
                "INSERT INTO person (entity_id, name, public_role) "
                "VALUES (CAST(:e AS uuid), :n, 'founder') RETURNING person_id"
            ),
            {"e": entity_id, "n": address.split("@")[0]},
        ).scalar_one()
    )
    session.execute(
        text(
            "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
            "VALUES (CAST(:p AS uuid), CAST(:c AS uuid), 'founder', current_date)"
        ),
        {"p": person_id, "c": company_id},
    )
    session.execute(
        text(
            "INSERT INTO email_candidate (person_id, address, address_sha256, status, "
            "                              confidence, found_via) "
            "VALUES (CAST(:p AS uuid), :a, :h, 'inferred', 0.6, 'pattern')"
        ),
        {
            "p": person_id,
            "a": address,
            "h": hashlib.sha256(address.encode()).hexdigest(),
        },
    )
    return person_id


def _suppress_address(session: Session, address: str) -> None:
    session.execute(
        text(
            "INSERT INTO suppression (address_sha256, reason) VALUES (:h, 'unsubscribe')"
        ),
        {"h": hashlib.sha256(address.encode()).hexdigest()},
    )


# ── the arms ────────────────────────────────────────────────────────────


def test_the_lexical_arm_works_before_anything_is_embedded(session):
    """A corpus with no vectors is a degraded retriever that must still answer.

    And it must *say* that it is degraded: `dense_arm_empty` is the difference
    between "nothing matched" and "half the pipeline is not built yet".
    """
    _company(session, "Razorpay Software", description=PAYMENTS)
    session.commit()
    report = search_mod.retrieve(session, "webhook replay")
    assert [c.name for c in report.candidates] == ["Razorpay Software"]
    assert report.candidates[0].lexical_rank == 1
    assert report.candidates[0].dense_rank is None
    assert report.dense_arm_empty is True


def test_both_arms_report_their_own_rank(session):
    _company(session, "Razorpay Software", description=PAYMENTS)
    _company(session, "Acme Observability", description=OBSERVABILITY)
    _embed_all(session)
    report = search_mod.retrieve(session, "webhook replay payments")
    top = report.candidates[0]
    assert top.name == "Razorpay Software"
    assert top.lexical_rank == 1
    assert top.dense_rank == 1
    assert report.dense_arm_empty is False
    assert report.lexical_hits >= 1 and report.dense_hits >= 1


def test_the_dense_arm_reaches_a_company_the_lexical_arm_cannot(session):
    """The narrow, measured argument for hybrid (§7.6): the two arms miss
    different queries. Here the query shares no token with the company's text,
    so `search @@ q` cannot match and only the vector arm can rank it."""
    _company(session, "Acme Observability", description=OBSERVABILITY)
    _embed_all(session)
    report = search_mod.retrieve(session, "kubernetes trace sampling")
    assert report.candidates
    # The lexical arm is reachable for this query; force the case by asking for
    # something with no shared token at all.
    report = search_mod.retrieve(session, "zzzqqq unrelated nonsense tokens")
    assert report.candidates, "the dense arm must still return its top 200"
    assert report.candidates[0].lexical_rank is None
    assert report.candidates[0].dense_rank == 1


def test_the_lexical_weight_decides_the_order(session):
    """§8.9's finding, driven from both ends.

    The two arms have to genuinely disagree for the weight to be observable,
    and the way to make them disagree is §7.6's own caveat: `ts_rank_cd` has
    **no document-length normalisation and no saturating term frequency**,
    while a normalised embedding has both by construction. So a padded
    document that repeats the query's terms outranks a short exact one
    lexically and loses to it on cosine — which is the disagreement, and it is
    a real property of this retriever rather than a contrivance.

    `w_lex = 0.1` is the measured default and must pick the dense arm's answer.
    The same query with the lexical arm weighted far above the dense one must
    be able to invert that, or the parameter is a decoration.
    """
    padding = " ".join(f"filler{n}" for n in range(60))
    lexical_favourite = _company(
        session,
        "Verbose Webhook Shop",
        description=" ".join([PAYMENTS] * 6) + " " + padding,
    )
    dense_favourite = _company(session, "Razorpay Software", description=PAYMENTS)
    _embed_all(session)

    low = search_mod.retrieve(session, PAYMENTS, w_lex=0.1)
    high = search_mod.retrieve(session, PAYMENTS, w_lex=50.0)

    by_id = {c.company_id: c for c in low.candidates}
    assert by_id[lexical_favourite].lexical_rank == 1
    assert by_id[dense_favourite].dense_rank == 1

    assert low.candidates[0].company_id == dense_favourite
    assert high.candidates[0].company_id == lexical_favourite
    assert low.w_lex == 0.1 and high.w_lex == 50.0


def test_the_report_names_the_model_it_searched_with(session):
    """Two models' vectors are not comparable, and §7.6's measured figures
    apply to one of them. A result set that does not say which model produced
    it invites those numbers to be quoted for a corpus they do not describe."""
    _company(session, "Acme Labs", description=OBSERVABILITY)
    _embed_all(session)
    report = search_mod.retrieve(session, "logs")
    assert report.embed_model.startswith("hashing-")
    assert report.reranked is False
    assert report.rerank_model == "none"


def test_an_empty_corpus_returns_an_empty_report_not_an_error(session):
    report = search_mod.retrieve(session, "anything at all")
    assert report.candidates == []
    assert report.fused == 0


# ── §11.5's exclusions ──────────────────────────────────────────────────


def test_a_company_whose_domain_opted_out_stops_appearing(session):
    """§11.5: "stop appearing in lists, not keep appearing with a disabled
    button"."""
    _company(session, "Razorpay Software", domain="razorpay.com", description=PAYMENTS)
    _embed_all(session)
    assert search_mod.retrieve(session, "webhook replay").candidates

    session.execute(
        text("INSERT INTO suppression (domain, reason) VALUES ('razorpay.com', 'unsubscribe')")
    )
    session.commit()
    report = search_mod.retrieve(session, "webhook replay")
    assert report.candidates == []
    assert report.excluded_suppressed == 1


def test_suppression_does_not_consume_a_candidate_slot(session):
    """The filter is inside the arms, not over the fused result.

    Driven with `depth = 1`: the suppressed company is the best lexical match,
    so a filter applied *after* the arm's `LIMIT` would leave the arm with
    nothing and the second company unretrieved by it.
    """
    _company(session, "Webhook Replay Systems", domain="replay.example", description="webhook replay")
    keeper = _company(session, "Second Webhook Shop", description="webhook replay later")
    session.execute(
        text("INSERT INTO suppression (domain, reason) VALUES ('replay.example', 'unsubscribe')")
    )
    session.commit()
    report = search_mod.retrieve(session, "webhook replay", depth=1)
    assert [c.company_id for c in report.candidates] == [keeper]
    assert report.candidates[0].lexical_rank == 1


def test_a_company_is_excluded_only_when_every_known_address_is_suppressed(session):
    one = _company(session, "One Founder Labs", description=OBSERVABILITY)
    two = _company(session, "Two Founder Labs", description=OBSERVABILITY)
    _person_with_address(session, one, "a@onefounder.example")
    _person_with_address(session, two, "b@twofounder.example")
    _person_with_address(session, two, "c@twofounder.example")
    _suppress_address(session, "a@onefounder.example")
    _suppress_address(session, "b@twofounder.example")
    _embed_all(session)

    names = {c.company_id for c in search_mod.retrieve(session, "logs kubernetes").candidates}
    assert one not in names
    assert two in names


def test_a_company_nobody_has_looked_for_addresses_at_is_not_excluded(session):
    """"We have not looked" and "there is nobody to write to" are different
    states, and conflating them would hide the whole of M2's queue."""
    cid = _company(session, "Unsearched Labs", description=OBSERVABILITY)
    _embed_all(session)
    assert [c.company_id for c in search_mod.retrieve(session, "logs").candidates] == [cid]


# ── stage 4 ─────────────────────────────────────────────────────────────


def test_mmr_prefers_a_different_company_to_a_second_near_duplicate():
    """§7.6's reason for stage 4: "eight companies in one sector produces eight
    nearly identical letters"."""
    near = [1.0, 0.0, 0.0]
    also_near = [0.99, 0.14, 0.0]
    different = [0.0, 0.0, 1.0]
    picked = mmr_select(
        relevance=[1.0, 0.95, 0.9],
        vectors=[near, also_near, different],
        k=2,
    )
    assert picked == [0, 2]


def test_lambda_one_is_pure_relevance():
    """The λ knob has to be real: at 1.0 MMR must be the identity on ordering,
    or the diversity term is not doing what it says."""
    near = [1.0, 0.0]
    picked = mmr_select(relevance=[1.0, 0.95, 0.9], vectors=[near, near, near], k=3, lambda_=1.0)
    assert picked == [0, 1, 2]


def test_an_item_with_no_vector_is_ranked_not_dropped():
    """A company whose embedding is not written yet can still be the best
    lexical match. Dropping it here would make a gap in the embed queue look
    like a gap in the corpus."""
    picked = mmr_select(relevance=[1.0, 0.5], vectors=[None, [1.0, 0.0]], k=2)
    assert picked == [0, 1]


def test_cosine_survives_a_zero_vector():
    assert cosine([0.0, 0.0], [1.0, 0.0]) == 0.0
    assert cosine([], [1.0]) == 0.0
    assert abs(cosine([2.0, 0.0], [1.0, 0.0]) - 1.0) < 1e-12


def test_mmr_runs_in_the_pipeline_and_bounds_the_result(session):
    for n in range(6):
        _company(session, f"Observability {n}", description=OBSERVABILITY)
    _embed_all(session)
    report = search_mod.retrieve(session, "kubernetes logs", k=3)
    assert len(report.candidates) == 3
    assert [c.position for c in report.candidates] == [1, 2, 3]
    assert len({c.company_id for c in report.candidates}) == 3


# ── stage 3 ─────────────────────────────────────────────────────────────


def test_a_reranker_reorders_and_says_so(session, monkeypatch):
    """`reranked` distinguishes "not run" from "ran and changed nothing", which
    are indistinguishable in the output ordering and must not be in the record."""

    class Reverse:
        name = "stub-reverse"
        active = True

        def score(self, query, documents):  # noqa: ANN001, ANN202, ARG002
            # Prefers whatever stage 2 liked least.
            return [float(i) for i in range(len(documents))]

    first = _company(session, "Webhook Replay Systems", description="webhook replay")
    second = _company(session, "Mentions Webhooks Once", description="webhook")
    _embed_all(session)

    plain = search_mod.retrieve(session, "webhook replay")
    assert plain.candidates[0].company_id == first
    assert plain.candidates[0].rerank_score is None

    monkeypatch.setattr(search_mod.rerank_mod, "reranker", lambda: Reverse())
    reranked = search_mod.retrieve(session, "webhook replay")
    assert reranked.reranked is True
    assert reranked.rerank_model == "stub-reverse"
    assert reranked.candidates[0].company_id == second
    assert reranked.candidates[0].rerank_score is not None


def test_an_unknown_reranker_is_refused_by_name():
    from margin.retrieval import rerank as rerank_mod

    with pytest.raises(RuntimeError, match="not a provider"):
        rerank_mod._build("colbert", "")


# ── coverage ────────────────────────────────────────────────────────────


def test_coverage_separates_the_embed_queue_from_the_retriever(session):
    _company(session, "Embedded Labs", description=OBSERVABILITY)
    before = search_mod.coverage(session)
    assert before["companies"] == 1
    assert before["embedded"] == 0
    assert before["embed_stale"] == 1
    _embed_all(session)
    after = search_mod.coverage(session)
    assert after == {
        "companies": 1,
        "embedded": 1,
        "searchable": 1,
        "embed_stale": 0,
        "embed_models": 1,
    }
