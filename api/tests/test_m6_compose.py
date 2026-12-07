"""M6 — composition, and `parse` as the place §7.8's contract is enforced.

§7.8 says every claim is bound to a fact. The prompt asks for that, and asking
is not enforcement: a model that ignores the instruction produces output that
looks exactly like output that followed it, right up to the moment someone
hovers a sentence. `parse` is where the contract is actually kept, and its four
refusals are the subject of most of this file.

The one that matters more than the others is **a binding to a fact that was not
offered**. The others are shape errors that fail loudly. A fabricated
`fact_id` is a broken link that reads as a working one — a citation to
something the system never saw, rendered beside a source URL the reviewer will
believe. §11.14's rule is that the binding chain *is* the product, so a
citation that cannot be resolved is not a cosmetic defect.

`TemplateComposer` is tested as a composer, not as a writer. It exists so that
M6 runs with no key and no model, and the only interesting claims about it are
that it is deterministic, that it binds what it cites, and that it refuses
rather than inventing when the facts will not carry a letter.
"""

from __future__ import annotations

import json

import pytest

from margin.generate import compose
from margin.generate.compose import (
    MAX_SENTENCES,
    MAX_WORDS,
    Brief,
    TemplateComposer,
    Unusable,
    parse,
)
from margin.generate.evidence import Candidate

FACT_A = "a" * 64
FACT_B = "b" * 64


def _candidate(fact_id: str, text: str, predicate: str = "has_open_role") -> Candidate:
    return Candidate(
        fact_id=fact_id,
        predicate=predicate,
        object_text=text,
        source_url="https://example.invalid/careers",
        source_kind="crawl",
        evidence_span=f"The careers page says: {text}.",
        valid_from=None,
        relevance=0.8,
        specificity=1.0,
        recency=0.9,
        provenance=1.0,
        reason="They are hiring for Go, which the sender writes.",
        strong=True,
        selected=True,
    )


def _brief(*facts: Candidate, **kw) -> Brief:
    return Brief(
        recipient_name="Aditi Rao",
        recipient_role="Founder",
        company_name="Jodo",
        facts=facts,
        sender_name="Aarti",
        **kw,
    )


def _payload(text: str, *, bindings: list[dict] | None = None, subject: str = "the role") -> str:
    return json.dumps(
        {
            "subject": subject,
            "sentences": [{"text": text, "bindings": bindings or []}],
        }
    )


# ════════════════════════════════════════════════════════════════════════
# parse — the contract
# ════════════════════════════════════════════════════════════════════════


def test_a_binding_to_a_fact_that_was_not_offered_is_refused() -> None:
    """The dangerous one. A fabricated citation reads as a grounded one.

    The draft would render with a source URL beside a sentence the system
    never had evidence for, and the reviewer whose job is to catch exactly
    that would be shown a working-looking link.
    """
    raw = _payload(
        "You are hiring a backend engineer.",
        bindings=[{"fact_id": FACT_B, "span": [0, 33]}],
    )
    with pytest.raises(Unusable, match="not in the brief"):
        parse(raw, model="m@1", allowed_facts=[FACT_A])

    # The same output with the offered fact parses.
    good = parse(
        _payload(
            "You are hiring a backend engineer.",
            bindings=[{"fact_id": FACT_A, "span": [0, 33]}],
        ),
        model="m@1",
        allowed_facts=[FACT_A],
    )
    assert good.sentences[0].bindings[0].fact_id == FACT_A


def test_a_span_outside_its_own_sentence_is_refused() -> None:
    """Spans are offsets into the sentence, and are checked as such.

    An out-of-range span either shows the wrong words on hover or crashes the
    renderer, depending on which end it runs off. Both are caught here, where
    the row has not been written yet.
    """
    for span in ([0, 400], [-1, 5], [5, 5], [7, 3]):
        with pytest.raises(Unusable):
            parse(
                _payload("Short sentence.", bindings=[{"fact_id": FACT_A, "span": span}]),
                model="m@1",
                allowed_facts=[FACT_A],
            )


def test_two_facts_cannot_support_the_same_words() -> None:
    """Overlapping spans are a redundancy G7 would read as specificity.

    The swap test measures the share of the draft inside a bound span. Two
    bindings over the same words would count those words twice, so a draft
    could score as more person-specific by citing the same clause twice.
    """
    raw = json.dumps(
        {
            "subject": "the role",
            "sentences": [
                {
                    "text": "You are hiring a backend engineer in Bengaluru.",
                    "bindings": [
                        {"fact_id": FACT_A, "span": [0, 33]},
                        {"fact_id": FACT_B, "span": [20, 40]},
                    ],
                }
            ],
        }
    )
    with pytest.raises(Unusable, match="overlapping"):
        parse(raw, model="m@1", allowed_facts=[FACT_A, FACT_B])


def test_prose_around_the_json_is_tolerated_but_nothing_else_is() -> None:
    """A model that says "Here's the email:" first made a formatting lapse.

    That is worth recovering from — the content obeyed the contract. Output
    with no JSON object at all did not, and the difference is why one is a
    salvage and the other is a refusal.
    """
    wrapped = "Sure! Here is the email:\n\n" + _payload("Hello there friend.") + "\n\nHope that helps!"
    parsed = parse(wrapped, model="m@1", allowed_facts=[FACT_A])
    assert parsed.sentences[0].text == "Hello there friend."

    for bad in ("", "   ", "I'd rather not.", "{not json at all}", json.dumps([1, 2])):
        with pytest.raises(Unusable):
            parse(bad, model="m@1", allowed_facts=[FACT_A])

    with pytest.raises(Unusable, match="no sentences"):
        parse(json.dumps({"subject": "x", "sentences": []}), model="m@1", allowed_facts=[])


def test_the_subject_is_normalised_and_never_required() -> None:
    """A missing subject is an empty string, not a refusal.

    The subject is generated separately in docs/06's pipeline, and G1 is where
    its shape is judged. `parse`'s job is the binding chain; refusing a whole
    composition over a colon would throw away the sentences with it.
    """
    parsed = parse(
        json.dumps({"sentences": [{"text": "A sentence.", "bindings": []}]}),
        model="m@1",
        allowed_facts=[],
    )
    assert parsed.subject == ""

    parsed = parse(_payload("A sentence.", subject="  careers page:  "), model="m@1", allowed_facts=[])
    assert parsed.subject == "careers page"


# ════════════════════════════════════════════════════════════════════════
# the prompt
# ════════════════════════════════════════════════════════════════════════


def test_the_system_prompt_is_a_constant_so_caching_is_structural() -> None:
    """§7.8: the prefix is stable and only the fact block varies.

    Written as one module constant with no interpolation of per-draft values,
    so a provider with prefix caching gets a hit by construction rather than
    because today's brief happened to produce the same bytes.
    """
    assert "{recipient" not in compose.SYSTEM_PROMPT
    assert "Jodo" not in compose.SYSTEM_PROMPT
    assert str(MAX_WORDS) in compose.SYSTEM_PROMPT
    assert str(MAX_SENTENCES) in compose.SYSTEM_PROMPT

    a = compose.user_prompt(_brief(_candidate(FACT_A, "backend engineer")))
    b = compose.user_prompt(_brief(_candidate(FACT_A, "platform engineer")))
    assert a != b, "the fact block is the varying part"


def test_the_fact_block_carries_the_id_the_model_must_cite() -> None:
    """And the rarity, which is the one scoring term the model can act on.

    The other three terms decided whether the fact is here at all. Rarity is
    handed over because "say the specific thing" is an instruction a model can
    follow, and because it is the term docs/06's UI reports back.
    """
    block = json.loads(compose.fact_block([_candidate(FACT_A, "backend engineer")]))
    assert block[0]["fact_id"] == FACT_A
    assert block[0]["source"] == "https://example.invalid/careers"
    assert "rarity" in block[0]
    assert "relevance" not in block[0], "relevance is ours, not the model's"


def test_feedback_reaches_the_prompt_verbatim() -> None:
    """docs/06's targeted regeneration: the gate's own words go into the retry.

    A regeneration that only says "try again" produces a different draft, not
    a better one. The structured form of the same thing lives in
    `gate_result.detail`, which is where a reader needs it; the prompt gets
    the line.
    """
    prompt = compose.user_prompt(
        _brief(_candidate(FACT_A, "backend engineer"), feedback=("gate=G6 sentence=2 entail=0.41",))
    )
    assert "gate=G6 sentence=2 entail=0.41" in prompt
    assert "change nothing else" in prompt


def test_never_mention_is_stated_in_the_prompt_as_well_as_withheld() -> None:
    """Belt and braces, on purpose.

    `evidence.select` already kept the banned fact out of the brief, so the
    model cannot cite it. It can still *recall* an employer name, which is
    what this line is for — and G1 checks the output regardless, because a
    prompt instruction is not a guarantee.
    """
    prompt = compose.user_prompt(
        _brief(_candidate(FACT_A, "backend engineer"), never_mention=("Zerodha",))
    )
    assert "Zerodha" in prompt
    assert "never_mention" in prompt


# ════════════════════════════════════════════════════════════════════════
# the offline composer
# ════════════════════════════════════════════════════════════════════════


def test_the_template_composer_is_deterministic() -> None:
    """Same brief, same bytes. Twice.

    Openers are chosen by the fact's predicate and not at random, because a
    composer whose output varies with a seed cannot be the baseline the golden
    set (§8.7) is diffed against.
    """
    brief = _brief(
        _candidate(FACT_A, "backend engineer"),
        _candidate(FACT_B, "platform engineer", predicate="uses_technology"),
    )
    first = TemplateComposer().compose(brief)
    second = TemplateComposer().compose(brief)
    assert first.as_dict() == second.as_dict()
    assert first.model == "template@1"


def test_the_template_composer_binds_every_claim_it_makes() -> None:
    """Which is the only reason an offline composer is worth having.

    A baseline that produced unbound prose would fail G1 on every draft and
    would tell us nothing about the gate stack. This one's output goes through
    the same `Composition` the model providers' goes through, and the spans it
    emits cover the text it took from the fact.
    """
    brief = _brief(_candidate(FACT_A, "backend engineer"))
    comp = TemplateComposer().compose(brief)

    assert comp.subject
    assert comp.words <= MAX_WORDS
    assert len(comp.sentences) <= MAX_SENTENCES
    bound = [s for s in comp.sentences if s.bindings]
    assert bound, "a composed letter cites something"
    for sentence in bound:
        for binding in sentence.bindings:
            start, end = binding.span
            assert 0 <= start < end <= len(sentence.text)
            assert sentence.text[start:end].strip()
            assert binding.fact_id in {FACT_A, FACT_B}


def test_the_template_composer_refuses_an_empty_brief() -> None:
    """No facts, no letter — raised rather than returned.

    `handlers.generation` records `Unusable` as a G1 rejection on a draft row,
    so the refusal is visible in the queue. What must not happen is a
    composition of pure scaffolding: a greeting, "Also:", and an ask, which
    would pass G1 (nothing unbound makes a claim) and reach a human.
    """
    with pytest.raises(Unusable):
        TemplateComposer().compose(_brief())


def test_an_unknown_provider_name_fails_at_startup_not_at_generation() -> None:
    """The same shape as `retrieval.embedder()`: name it, build it, or refuse.

    A typo in `COMPOSE_PROVIDER` that only surfaced when the first draft was
    generated would be an outage discovered by a user.
    """
    import os

    from margin import config

    compose.reset_composer()
    config.settings.cache_clear()
    os.environ["COMPOSE_PROVIDER"] = "gpt5-definitely"
    try:
        with pytest.raises(RuntimeError, match="unknown"):
            compose.composer()
    finally:
        os.environ.pop("COMPOSE_PROVIDER", None)
        config.settings.cache_clear()
        compose.reset_composer()

    assert compose.composer().name == "template@1", "the default needs no key"
