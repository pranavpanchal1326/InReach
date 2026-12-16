"""M5 — the voice measurement, and the floor that keeps it from lying.

docs/06 lists ten features. The interesting engineering is not in measuring
them, it is in the two places where the module refuses to answer:

- a feature the samples cannot support is `None`, not a default. "This person
  does not use contractions" and "nothing contractible was written" are
  different facts, and only the first one should reach a prompt.
- below `MIN_TOKENS_FOR_CONDITIONING` nothing conditions generation at all,
  however confidently the numbers came out. One sample gives a contraction
  rate of exactly 1.0, and a prompt built on it writes a letter in the voice
  of that one message rather than the person's.

§8.10's finding sits behind the second one. The coefficient of variation here
is the same statistic as the removed G3, and it is measured for description
and gates nothing — which `test_the_cv_is_measured_and_gates_nothing` states
so that a later reader does not promote it.
"""

from __future__ import annotations

from margin.profile.voice import (
    ENFORCEABLE,
    MIN_TOKENS_FOR_CONDITIONING,
    VOICE_FEATURES,
    conditioning_lines,
    measure_voice,
)
from tests.world import THICK_SAMPLES, THIN_SAMPLES


def test_the_feature_set_is_exactly_docs_06s_ten() -> None:
    v = measure_voice(THICK_SAMPLES)
    assert set(v.features) == set(VOICE_FEATURES)
    assert len(VOICE_FEATURES) == 10
    assert set(ENFORCEABLE) <= set(VOICE_FEATURES)


def test_no_samples_measures_nothing_rather_than_zero() -> None:
    """Every feature `None`, confidence 0, and no conditioning.

    Zero is a measurement. A profile with no writing samples has not measured
    a hedging rate of zero — it has not measured a hedging rate.
    """
    v = measure_voice([])
    assert v.samples == 0
    assert v.tokens == 0
    assert all(value is None for value in v.features.values())
    assert v.confidence == 0.0
    assert v.conditions_generation is False
    assert conditioning_lines(v.as_dict()) == []


def test_thin_samples_are_measured_but_steer_nothing() -> None:
    """The floor, asserted at both ends.

    The thin pair is real writing and it measures cleanly — this is not a
    degenerate input. It is simply too little text for a rate to mean
    anything, so the features are stored (S1 can show them, and a later
    sample can push the profile over the floor) and `conditioning_lines`
    returns nothing.
    """
    v = measure_voice(THIN_SAMPLES)
    assert 0 < v.tokens < MIN_TOKENS_FOR_CONDITIONING
    assert v.features["mean_sentence_tokens"] is not None
    assert 0.0 < v.confidence < 1.0
    assert v.conditions_generation is False
    assert conditioning_lines(v.as_dict()) == []


def test_thick_samples_condition_the_prompt_as_instructions() -> None:
    """Over the floor, the features become lines a model can act on.

    Each line is an instruction, not a number: "use contractions", not
    "contraction_rate 0.71". The coefficient of variation is absent by design
    — see `test_the_cv_is_measured_and_gates_nothing`.
    """
    v = measure_voice(THICK_SAMPLES)
    assert v.tokens >= MIN_TOKENS_FOR_CONDITIONING
    assert v.confidence == 1.0
    assert v.conditions_generation is True

    lines = conditioning_lines(v.as_dict())
    assert lines
    joined = " | ".join(lines)
    assert "mean sentence length" in joined
    assert "contractions" in joined
    assert "sign off" in joined
    assert "cv" not in joined.lower()
    assert "sentence_length_cv" not in joined


def test_the_greeting_form_is_the_opener_and_not_the_message() -> None:
    """`greeting_forms` holds `'hey'`, not the sentence that followed it.

    This is a bug this module had. The greeting pattern captured the match
    plus the rest of the clause, so the stored form was
    `'hey — quick one, can you ta'` — and `conditioning_lines` renders that
    form into the prompt as the literal to open with. A profile would have
    instructed the generator to begin every letter with a fragment of the
    person's own Slack message to a colleague.
    """
    v = measure_voice(THICK_SAMPLES)
    forms = v.features["greeting_forms"]
    assert isinstance(forms, dict)
    greetings = forms["greetings"]
    assert greetings == ["hey"], greetings
    for form in greetings:
        assert len(form) <= 12, f"a greeting form should be an opener: {form!r}"

    opener = next(line for line in conditioning_lines(v.as_dict()) if "open with" in line)
    assert opener == "open with 'hey' or nothing"


def test_the_cv_is_measured_and_gates_nothing() -> None:
    """§8.10's G3 statistic, kept for description only.

    §8.10 measured the coefficient of variation of sentence length as a
    machine-text detector and found it anti-correlated (AUC 0.393). That
    finding is about CV as a *classifier between writers*. It says nothing
    against CV describing one writer's rhythm, which is all this is asked to
    do — and the way to keep those two uses from being confused later is for
    the number never to reach a threshold.
    """
    v = measure_voice(THICK_SAMPLES)
    cv = v.features["sentence_length_cv"]
    assert isinstance(cv, float) and cv > 0
    assert "sentence_length_cv" not in ENFORCEABLE
    assert all("sentence" not in line or "length" in line for line in conditioning_lines(v.as_dict()))


def test_a_single_sentence_has_no_cv_at_all() -> None:
    """One sample point has no variance, so the feature abstains.

    The same degenerate case §7.9 records G3 failing on: "silently rejected
    every one-sentence draft" by computing a coefficient of variation over a
    single sample. Here it is `None`, which is the shape that cannot be
    silently compared against a threshold.
    """
    v = measure_voice(["Shipped the migration."])
    assert v.features["sentence_length_cv"] is None
    assert v.features["mean_sentence_tokens"] is not None


def test_the_samples_do_not_survive_the_measurement() -> None:
    """Ten numbers and four counts, and no substring of the input.

    `store.intake` writes `as_dict()` into `profile.voice`, so this is the
    assertion that makes the S1 promise — we read your writing and keep the
    measurements — literally true of the row.
    """
    v = measure_voice(THICK_SAMPLES)
    payload = repr(v.as_dict())
    for sample in THICK_SAMPLES:
        for word_run in (sample[:40], sample[-40:]):
            if len(word_run.strip()) < 10:
                continue
            assert word_run not in payload
    # The one word that legitimately survives is the greeting form, because it
    # is a measurement of the opener. Anything longer than that is the text.
    assert "webhook" not in payload
    assert "Razorpay" not in payload


def test_the_new_conditioning_lines_follow_the_measurements() -> None:
    """M11. Words not tokens, and each register feature in both directions:
    a hedger is told to hedge, a lowercase writer that lowercase is fine."""
    from margin.profile.voice import conditioning_lines

    base = {"conditions_generation": True, "mean_sentence_tokens": 11.6}
    assert "mean sentence length about 12 words" in conditioning_lines(base)

    hedger = conditioning_lines(
        {**base, "hedging_per_100": 2.5, "lowercase_sentence_starts": 0.4, "dash_paren_per_100": 1.5, "informal": True}
    )
    assert any(line.startswith("hedge lightly") for line in hedger)
    assert "lowercase starts are fine, as the sender uses them" in hedger
    assert "dashes and brackets for asides are fine" in hedger
    assert "a casual register is fine" in hedger

    plain = conditioning_lines({**base, "hedging_per_100": 0.0, "lowercase_sentence_starts": 0.0, "dash_paren_per_100": 0.0})
    assert "no hedging" in plain and "no dashes or brackets" in plain
    assert not any("lowercase" in line for line in plain)

    middling = conditioning_lines({**base, "hedging_per_100": 1.0, "dash_paren_per_100": 0.5})
    assert not any("hedg" in line or "dash" in line for line in middling), "no instruction is the neutral one"
