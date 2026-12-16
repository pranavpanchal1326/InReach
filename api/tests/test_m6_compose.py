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

import dataclasses
import json

import pytest

from margin.generate import compose
from margin.generate.compose import (
    MAX_SENTENCES,
    MAX_WORDS,
    Binding,
    Brief,
    Sentence,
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
    # One fewer than the letter may have: `sign` appends the sign-off line.
    assert f"At most {MAX_SENTENCES - 1} sentences" in compose.SYSTEM_PROMPT

    a = compose.user_prompt(_brief(_candidate(FACT_A, "backend engineer")))
    b = compose.user_prompt(_brief(_candidate(FACT_A, "platform engineer")))
    assert a != b, "the fact block is the varying part"


def test_the_fact_block_carries_the_ref_the_model_must_cite() -> None:
    """A short ref, which `parse` maps back to the fact it stands for.

    The block used to carry the 64-character `fact_id`, and a model copies a
    hash with typos; a typo is a citation to a fact that does not exist, which
    `parse` refuses, so the letter was lost to a transcription error. `F1` is
    copied correctly, and the mapping back to the fact is `parse`'s.

    And the rarity, which is the one scoring term the model can act on: "say
    the specific thing" is an instruction a model can follow. The ranker's
    reason rides along as `why_it_matters`, because it names which of the
    sender's skills the fact is about.
    """
    block = json.loads(compose.fact_block([_candidate(FACT_A, "backend engineer")]))
    assert block[0]["ref"] == "F1"
    assert "fact_id" not in block[0]
    assert block[0]["source"] == "https://example.invalid/careers"
    assert "rarity" in block[0]
    assert block[0]["why_it_matters"] == "They are hiring for Go, which the sender writes."
    assert "relevance" not in block[0], "relevance is ours, not the model's"

    parsed = parse(
        json.dumps(
            {
                "subject": "the role",
                "sentences": [
                    {
                        "text": "Saw you are hiring a backend engineer.",
                        "cites": [{"ref": "F1", "quote": "hiring a backend engineer"}],
                    }
                ],
            }
        ),
        model="m@1",
        allowed_facts=[FACT_A],
    )
    (binding,) = parsed.sentences[0].bindings
    assert binding.fact_id == FACT_A
    assert parsed.sentences[0].text[slice(*binding.span)] == "hiring a backend engineer"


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


# ════════════════════════════════════════════════════════════════════════
# M11 — quoted citations, computed spans, and the local provider's contract
# ════════════════════════════════════════════════════════════════════════
#
# On 2026-12-16 llama3.1:8b was asked for character offsets and produced
# overlapping spans, `[0, 0]` and spans over the wrong words on most letters.
# A model can copy words; it cannot count characters. So a cite now carries a
# quote and `parse` computes the span, and these tests pin each step of that.


def _cited(text: str, *cites: dict, extra: list[dict] | None = None) -> str:
    sentences = [{"text": text, "cites": list(cites)}, *(extra or [])]
    return json.dumps({"subject": "the role", "sentences": sentences})


def test_a_quote_is_located_in_its_sentence_with_quotes_and_dashes_folded() -> None:
    """The model writes straight quotes where the sentence has curly ones, and
    a hyphen for an en dash; the span still lands on the sentence's own
    characters."""
    text = "Saw Paylark’s role – Senior Backend Engineer – today."
    found = compose.locate(text, "paylark's role - senior backend engineer")
    assert found is not None
    assert text[slice(*found)] == "Paylark’s role – Senior Backend Engineer"


def test_a_repeated_phrase_binds_the_first_free_occurrence() -> None:
    text = "Go at Jodo, and Go at scale."
    first = compose.locate(text, "Go")
    second = compose.locate(text, "Go", [first])
    assert first == (0, 2) and second == (16, 18)


def test_a_quote_of_the_facts_words_falls_back_to_the_words_both_share() -> None:
    """What llama3.1:8b actually wrote: it quoted the fact, not its sentence.
    The run the two share is what the fact supports."""
    text = "I noticed Adalat AI is hiring a Lead Product Designer."
    quote = "Adalat AI is hiring a Lead Product Designer (IN / Remote (IN)), listed on its job page"
    span = compose.common_run(text, quote)
    assert span is not None
    assert text[slice(*span)] == "Adalat AI is hiring a Lead Product Designer"


def test_a_shared_run_of_stopwords_or_one_word_binds_nothing() -> None:
    assert compose.common_run("It is in the plan.", "it is in the") is None
    assert compose.common_run("Saw Jodo today.", "Jodo raised") is None


def test_parse_refuses_a_quote_that_shares_nothing_with_its_sentence() -> None:
    with pytest.raises(Unusable, match="not in its own text"):
        parse(
            _cited("Saw the role.", {"ref": "F1", "quote": "Series B led by Accel"}),
            model="m@1",
            allowed_facts=[FACT_A],
        )


def test_parse_resolves_refs_case_insensitively_and_refuses_one_out_of_range() -> None:
    ok = parse(
        _cited("Saw the backend role.", {"ref": "f2", "quote": "backend role"}),
        model="m@1",
        allowed_facts=[FACT_A, FACT_B],
    )
    assert ok.sentences[0].bindings[0].fact_id == FACT_B
    with pytest.raises(Unusable, match="was not in the brief"):
        parse(
            _cited("Saw the backend role.", {"ref": "F3", "quote": "backend role"}),
            model="m@1",
            allowed_facts=[FACT_A, FACT_B],
        )


def test_two_cites_of_the_same_words_are_refused_as_overlapping() -> None:
    with pytest.raises(Unusable, match="overlapping"):
        parse(
            _cited(
                "Saw the backend role.",
                {"ref": "F1", "quote": "the backend role"},
                {"ref": "F2", "quote": "backend role"},
            ),
            model="m@1",
            allowed_facts=[FACT_A, FACT_B],
        )


def test_an_empty_uncited_line_is_dropped_but_an_all_empty_letter_is_refused() -> None:
    """A model told there is no sign-off wrote an empty one. Dropping it
    changes no claim; a letter that is nothing but empty lines is no letter."""
    parsed = parse(
        _cited("Saw the backend role.", extra=[{"text": "", "cites": []}]),
        model="m@1",
        allowed_facts=[FACT_A],
    )
    assert [s.text for s in parsed.sentences] == ["Saw the backend role."]
    with pytest.raises(Unusable, match="empty"):
        parse(
            json.dumps({"subject": "x", "sentences": [{"text": " ", "cites": []}]}),
            model="m@1",
            allowed_facts=[FACT_A],
        )
    with pytest.raises(Unusable, match="no text"):
        parse(
            json.dumps({"subject": "x", "sentences": [{"text": "", "cites": [{"ref": "F1", "quote": "x"}]}]}),
            model="m@1",
            allowed_facts=[FACT_A],
        )


def _one(text: str, span: tuple[int, int]) -> compose.Composition:
    return compose.Composition(
        subject="s",
        sentences=(compose.Sentence(text=text, bindings=(compose.Binding(fact_id=FACT_A, span=span),)),),
        model="m@1",
    )


def test_widen_extends_a_short_quote_over_the_facts_own_words() -> None:
    """G7 found "for Evals & Data in Bengaluru" outside every span: an uncited
    claim that the fact in fact supports."""
    text = "Saw you're hiring a Senior ML Engineer for Evals & Data in Bengaluru."
    start = text.index("Senior")
    fact = "Senior ML Engineer, Evals & Data (Bengaluru)"
    out = compose.widen(_one(text, (start, start + len("Senior ML Engineer"))), {FACT_A: fact})
    (b,) = out.sentences[0].bindings
    assert text[slice(*b.span)] == "Senior ML Engineer for Evals & Data in Bengaluru"


def test_widen_stops_at_a_word_the_fact_does_not_contain() -> None:
    """An embellishment stays outside the span, so G7 still sees it."""
    text = "Saw the Backend Engineer role at fast-growing Jodo."
    start = text.index("Backend")
    out = compose.widen(_one(text, (start, start + len("Backend Engineer"))), {FACT_A: "Backend Engineer at Jodo"})
    (b,) = out.sentences[0].bindings
    assert text[slice(*b.span)] == "Backend Engineer", "'role' is not in the fact"


def test_widen_never_crosses_a_full_stop() -> None:
    text = "Saw the Backend Engineer post. Jodo is growing."
    start = text.index("Backend")
    out = compose.widen(_one(text, (start, start + 7)), {FACT_A: "Backend Engineer post Jodo"})
    (b,) = out.sentences[0].bindings
    assert text[slice(*b.span)] == "Backend Engineer post"


def test_the_output_schema_makes_an_unoffered_ref_unwritable() -> None:
    schema = compose.output_schema(3)
    cite = schema["properties"]["sentences"]["items"]["properties"]["cites"]["items"]
    assert cite["properties"]["ref"]["enum"] == ["F1", "F2", "F3"]
    assert schema["properties"]["sentences"]["maxItems"] == MAX_SENTENCES


def test_the_ollama_payload_carries_the_schema_the_context_and_keep_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The measured settings: an 8 GB laptop GPU ran out of memory at the
    model's default context (a 3.7 GB KV cache), and a cold load took longer
    than the old 60 s timeout."""
    monkeypatch.delenv("OLLAMA_NUM_CTX", raising=False)
    monkeypatch.delenv("OLLAMA_KEEP_ALIVE", raising=False)
    monkeypatch.setenv("OLLAMA_MODEL", "llama3.1:8b")
    composer = compose.OllamaComposer()
    payload = composer._payload(_brief(_candidate(FACT_A, "backend engineer")))
    assert composer.name == "ollama/llama3.1:8b"
    assert payload["format"] == compose.output_schema(1)
    assert payload["stream"] is False
    assert payload["keep_alive"] == compose.OLLAMA_KEEP_ALIVE_DEFAULT
    assert payload["options"]["num_ctx"] == compose.OLLAMA_NUM_CTX_DEFAULT
    assert composer.timeout >= 180

    monkeypatch.setenv("OLLAMA_NUM_CTX", "lots")
    with pytest.raises(RuntimeError, match="OLLAMA_NUM_CTX"):
        compose.OllamaComposer()


def test_the_ollama_composer_widens_what_it_parses(monkeypatch: pytest.MonkeyPatch) -> None:
    """End to end through the HTTP path, with the network faked (§13)."""
    import io

    reply = {
        "message": {
            "content": _cited(
                "Saw Jodo is hiring a backend engineer in Pune.",
                {"ref": "F1", "quote": "backend engineer"},
            )
        },
        "prompt_eval_count": 400,
        "eval_count": 80,
    }
    monkeypatch.setattr(
        compose.urllib.request, "urlopen", lambda req, timeout: io.BytesIO(json.dumps(reply).encode())
    )
    out = compose.OllamaComposer().compose(_brief(_candidate(FACT_A, "backend engineer in Pune")))
    (b,) = out.sentences[0].bindings
    assert out.sentences[0].text[slice(*b.span)] == "backend engineer in Pune"
    assert out.tokens == 480


def test_the_brief_carries_no_sign_off_and_no_null_name() -> None:
    """The model no longer signs the letter; `sign` does. A `"sign_off": null`
    was copied into letters as "None", and a `"no_sign_off"` field was copied
    whole: "the sender has no name on file: end with the ask" was the last
    line of five real letters in seven."""
    from margin.generate.sender import Sender

    bare = compose.Brief(
        recipient_name="Aditi Rao", recipient_role="Founder", company_name="Jodo",
        facts=(_candidate(FACT_A, "x"),), sender_name="", sender=Sender(name=None),
    )  # fmt: skip
    prompt = compose.user_prompt(bare)
    head = json.loads(prompt.split("\n\n")[0])
    assert "sign_off" not in head and "no_sign_off" not in head
    assert "name" not in head["sender"]
    assert "no name on file" not in prompt
    # The budget leaves room for the line `sign` appends.
    assert head["constraints"]["max_sentences"] == compose.MAX_SENTENCES - 1
    assert head["constraints"]["max_words"] == compose.MAX_WORDS
    signed = compose.user_prompt(_brief(_candidate(FACT_A, "x"), signature="Aarti Shah"))
    assert json.loads(signed.split("\n\n")[0])["constraints"]["max_words"] == (
        compose.MAX_WORDS - 2
    )
    assert "sign_off" not in compose.SYSTEM_PROMPT.split("An example of the shape")[1]


def _letter(*lines: str | Sentence) -> compose.Composition:
    return compose.Composition(
        subject="the role",
        sentences=tuple(x if isinstance(x, Sentence) else Sentence(text=x) for x in lines),
        model="test",
    )


@pytest.mark.parametrize(
    "closing",
    [
        "Aarti",
        "aarti.",
        "Best, Aarti",
        "Best regards,\nAarti",
        "Thanks!",
        "Cheers",
        "\u2014 Aarti",
        "Best, Alex",
        "Aditi",
        "Aarti Shah",
    ],
)
def test_sign_drops_the_models_closing_and_appends_the_real_one(closing: str) -> None:
    """Whatever the model signed with, the sender's own, a closing word, an
    impostor or the recipient, the letter ends with the real sign-off once."""
    out = compose.sign(_letter("Hi Aditi,", "Could I show you?", closing), "Aarti")
    assert [s.text for s in out.sentences] == ["Hi Aditi,", "Could I show you?", "Aarti"]


def test_with_no_name_on_file_the_letter_ends_at_the_ask() -> None:
    out = compose.sign(_letter("Hi Aditi,", "Could I show you?", "Best,", "Aditi"), None)
    assert [s.text for s in out.sentences] == ["Hi Aditi,", "Could I show you?"]


def test_sign_never_drops_the_greeting_a_cited_line_or_a_line_of_the_letter() -> None:
    cited = Sentence(text="Jodo Pay", bindings=(Binding(fact_id=FACT_A, span=(0, 8)),))
    lines = ("Hi Aditi,", "Happy to share the code.", "Let me know.")
    out = compose.sign(_letter(*lines), None)
    assert [s.text for s in out.sentences] == list(lines)
    # Two capitalised words, but they cite a fact: a claim, not a sign-off.
    assert compose.sign(_letter("Hi Aditi,", cited), None).sentences[-1] == cited
    # The greeting is never taken for one, even alone.
    assert [s.text for s in compose.sign(_letter("Hi Aditi,"), "Aarti").sentences] == [
        "Hi Aditi,",
        "Aarti",
    ]


@pytest.mark.parametrize(
    ("line", "closing"),
    [
        ("Rohan Mehta", True),
        ("thanks!", True),
        ("Warm regards, Rohan", True),
        ("Could we talk this week?", False),
        ("Thanks for reading.", False),
        ("I built Ledger 2", False),
        ("Happy to share more.", False),
        ("", False),
    ],
)
def test_what_counts_as_a_closing(line: str, closing: bool) -> None:
    assert compose.is_closing(line) is closing


def test_a_letter_that_repeats_the_instructions_is_refused() -> None:
    """Defence in depth for the leak `sign` closes: the next field like
    `no_sign_off`, wherever it comes from, is refused before a founder reads
    it, and the retry is told why."""
    brief = _brief(_candidate(FACT_A, "x"), voice_lines=("sentences average 9 words",))
    told = compose.instructions(brief)
    leak = _letter("Hi Aditi,", "Stop after the ask. No closing line, no name.")
    with pytest.raises(Unusable, match="repeats the instructions"):
        compose.refuse_echoes(leak, told)
    header = _letter("Hi Aditi,", "The sender's own writing, measured from their samples.")
    with pytest.raises(Unusable, match="repeats the instructions"):
        compose.refuse_echoes(header, told)
    # Borrowing the example's ask, or five words of the rules, is style, not a leak.
    fine = _letter(
        "Hi Aditi,",
        "Could I walk you through it on a call?",
        "Could you take a look at a project I built?",
    )
    assert compose.refuse_echoes(fine, told) is fine


def test_a_retry_may_keep_the_words_its_feedback_quotes() -> None:
    """Feedback quotes the rejected sentence, and a retry told to "change
    nothing else" keeps most of it. That is the retry working, not an echo."""
    claim = "I built ledger-sync in Go and Postgres for payments."
    feedback = json.dumps({"sentence": 2, "claim": claim, "fix": "remove Postgres"})
    brief = _brief(_candidate(FACT_A, "x"), feedback=(feedback,))
    retry = _letter("Hi Aditi,", "I built ledger-sync in Go for payments work.")
    assert compose.refuse_echoes(retry, compose.instructions(brief)) is retry


def test_the_http_composer_signs_the_letter_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    """End to end: a model that signs with the recipient's name sends a letter
    signed with the sender's."""
    import io

    content = json.dumps(
        {
            "subject": "the role",
            "sentences": [
                {"text": "Hi Aditi,", "cites": []},
                {
                    "text": "Saw Jodo is hiring a backend engineer in Pune.",
                    "cites": [{"ref": "F1", "quote": "backend engineer in Pune"}],
                },
                {"text": "Could I show you what I built?", "cites": []},
                {"text": "Best, Aditi", "cites": []},
            ],
        }
    )
    reply = {"message": {"content": content}, "prompt_eval_count": 1, "eval_count": 1}
    monkeypatch.setattr(
        compose.urllib.request, "urlopen", lambda req, timeout: io.BytesIO(json.dumps(reply).encode())
    )
    out = compose.OllamaComposer().compose(_brief(_candidate(FACT_A, "backend engineer in Pune")))
    assert [s.text for s in out.sentences][-2:] == ["Could I show you what I built?", "Aarti"]


def test_widen_crosses_or_between_two_places_the_fact_names() -> None:
    """From a real letter: the fact lists "New Delhi, DL, IN / Gurugram", the
    model wrote "New Delhi or Gurugram", and the span stopped at "or"."""
    text = "Saw you're hiring a Founding Engineer in New Delhi or Gurugram."
    fact = (
        "Optifye.ai is hiring a Founding Engineer (New Delhi, DL, IN / Gurugram, "
        "HR, IN), listed on its Y Combinator job page."
    )
    start = text.index("Founding Engineer")
    letter = compose.Composition(
        subject="the role",
        sentences=(
            Sentence(
                text=text,
                bindings=(Binding(fact_id=FACT_A, span=(start, start + len("Founding Engineer"))),),
            ),
        ),
        model="test",
    )
    (sentence,) = compose.widen(letter, {FACT_A: fact}).sentences
    (b,) = sentence.bindings
    assert text[slice(*b.span)] == "hiring a Founding Engineer in New Delhi or Gurugram"
    # "or" before a word the fact does not have is still not crossed.
    other = text.replace("Gurugram", "Mumbai")
    letter = dataclasses.replace(
        letter, sentences=(Sentence(text=other, bindings=(Binding(fact_id=FACT_A, span=(start, start + 17)),)),)
    )
    (sentence,) = compose.widen(letter, {FACT_A: fact}).sentences
    assert other[slice(*sentence.bindings[0].span)] == "hiring a Founding Engineer in New Delhi"


def test_a_cite_that_binds_nothing_is_dropped_when_the_sentence_keeps_another() -> None:
    """From a real letter: the model cited the role it wrote about, and beside
    it the founder's own fact, quoting that fact's text, which is not in the
    sentence. Refusing the letter for it cost all three attempts."""
    text = "Saw you're hiring a backend engineer in Pune."
    raw = _cited(
        text,
        {"ref": "F1", "quote": "backend engineer in Pune"},
        {"ref": "F2", "quote": "Aditi Rao - Founder - named as a founder"},
        {"ref": "F2", "quote": ""},
    )
    out = parse(raw, model="test", allowed_facts=[FACT_A, FACT_B])
    (b,) = out.sentences[0].bindings
    assert b.fact_id == FACT_A and text[slice(*b.span)] == "backend engineer in Pune"


def test_a_sentence_whose_only_cite_binds_nothing_is_still_refused() -> None:
    raw = _cited(
        "Saw you're hiring a backend engineer in Pune.",
        {"ref": "F2", "quote": "Aditi Rao - Founder - named as a founder"},
    )
    with pytest.raises(Unusable, match="not in its own text"):
        parse(raw, model="test", allowed_facts=[FACT_A, FACT_B])
    # A ref that was never offered is an invented citation, and always refused.
    raw = _cited(
        "Saw you're hiring a backend engineer in Pune.",
        {"ref": "F1", "quote": "backend engineer"},
        {"ref": "F9", "quote": "Pune"},
    )
    with pytest.raises(Unusable, match="not in the brief"):
        parse(raw, model="test", allowed_facts=[FACT_A, FACT_B])


def _sender_with(*spelled: tuple[str, str]) -> compose.Sender:
    return compose.Sender(name="Meera Iyer", skills=tuple(c for c, _ in spelled), spellings=spelled)


def test_a_run_of_the_senders_skills_is_written_as_a_list() -> None:
    """llama3.1:8b, given "I work in Go and Postgres" as the shape, wrote
    "I work in Python and TypeScript and SQL and LLMs" in a real letter."""
    sender = _sender_with(("python", "Python"), ("typescript", "TypeScript"), ("sql", "SQL"), ("llm", "LLMs"))
    letter = _letter("Hi Aditi,", "I built ledger-sync, and I work in Python and TypeScript and SQL and LLMs.")
    out = compose.serial_lists(letter, sender)
    assert out.sentences[1].text == "I built ledger-sync, and I work in Python, TypeScript, SQL and LLMs."
    # Two is already a list, and an "and" between things that are not the
    # sender's skills is prose.
    for kept in ("I work in Python and SQL.", "I shipped ledger-sync and wrote docs and tests for Python."):
        same = _letter("Hi Aditi,", kept)
        assert compose.serial_lists(same, sender) is same


def test_a_sentence_that_cites_a_fact_is_never_rewritten() -> None:
    """A binding's span is an offset into its sentence; moving a comma in
    would point the citation at the wrong words."""
    sender = _sender_with(("python", "Python"), ("go", "Go"), ("sql", "SQL"))
    text = "Saw you use Python and Go and SQL."
    bound = compose.Sentence(text=text, bindings=(compose.Binding(fact_id="f1", span=(12, 33)),))
    letter = compose.Composition(sentences=(compose.Sentence(text="Hi Aditi,"), bound), subject="s", model="m")
    assert compose.serial_lists(letter, sender).sentences[1] == bound
