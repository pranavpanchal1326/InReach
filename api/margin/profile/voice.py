"""Writing samples to ten numbers, then the samples are destroyed.

docs/06: "The only workable definition of *sounds human* is **sounds like this
specific human**" — and then, crucially, "**measure**, don't vibe". This module
is that table, implemented. Nothing here judges prose; it counts.

**The feature set is a conditioning vector, not a score.** There is no "good"
value for any of these. A person who writes long unhedged sentences with no
contractions gets exactly that profile, and §7.8's prompt is conditioned on it
— "contraction rate 0.8, mean sentence 11 tokens, no greeting, sign off with
first name only" is an instruction a model follows; "write casually" is not.
Four of the ten are also *enforceable* rather than merely suggestible, and
`generate.gates` checks those in G1 (docs/06: "enforce the enforceable ones in
gate 1").

**Why the samples do not survive.** The M5 exit criterion is "raw samples
discarded after feature extraction", and §9.7's retention table has no row for
a writing sample because there is no lawful basis for keeping one: the feature
vector is what the product needs, the prose is what a breach would leak, and a
WhatsApp message to a colleague is somebody else's correspondence as much as
the user's. So `measure_voice` takes text and returns numbers, and
`profile.voice` has nowhere to put a sample even if a caller tried. The only
trace is `samples` — how many were measured — and `characters`, which is what
makes a thin measurement visible as thin.

**The Indian-English row is register matching, not a stereotype.** docs/06
argues it and the argument is worth repeating where the list lives: an Indian
founder reading flat American business English from an Indian sender notices.
The markers are counted, not corrected, and the count conditions generation so
that the letter is unremarkable. A marker rate of zero is as informative as a
high one — plenty of people write without them — and nothing in this module or
downstream of it treats either direction as better.

**Confidence is a function of sample size, and it is reported.** Two WhatsApp
messages are 30 tokens, and a contraction rate computed over 30 tokens is
noise with three decimal places. `measure_voice` returns `confidence`, the
generator uses the features only above a floor, and below it the letter is
written in the neutral register rather than in a hallucinated personal one.
"""

from __future__ import annotations

import dataclasses
import re
from typing import Final

#: The ten features of docs/06's table, in its order. The names are the keys
#: in `profile.voice`, so they are API surface: renaming one invalidates every
#: stored profile, which is why they are stated once here and nowhere else.
VOICE_FEATURES: Final[tuple[str, ...]] = (
    "mean_sentence_tokens",
    "sentence_length_cv",
    "contraction_rate",
    "lowercase_sentence_starts",
    "hedging_per_100",
    "dash_paren_per_100",
    "indian_english_per_100",
    "greeting_forms",
    "emoji_per_message",
    "informal",
)

#: Below this, the features are measured and reported but **not** used to
#: condition generation. 150 tokens is roughly three paragraphs or a dozen
#: chat messages: enough for a rate to mean something, little enough that the
#: ask in S1 stays reasonable. A round number chosen for that trade, not a
#: fitted one, and labelled as such where it is read.
MIN_TOKENS_FOR_CONDITIONING: Final = 150

#: Features G1 can enforce on a generated draft. The other six condition the
#: prompt and are not gated, because a gate on a rate measured over 150 tokens
#: would reject drafts for being within noise of the target.
ENFORCEABLE: Final[tuple[str, ...]] = (
    "greeting_forms",
    "emoji_per_message",
    "lowercase_sentence_starts",
    "informal",
)

_SENTENCE_END = re.compile(r"[.!?…]+[\s\"')\]]*|\n{2,}")
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’\-.]*")

#: Contractions, and the expanded forms they are measured against. The rate is
#: contractions ÷ (contractions + expansions), so a writer who uses neither
#: scores `None` rather than 0 — "never contracts" and "wrote nothing
#: contractible" are different facts and a zero would merge them.
_CONTRACTIONS = re.compile(
    r"\b(?:i'm|i’m|it'?s|don'?t|doesn'?t|didn'?t|can'?t|won'?t|wouldn'?t|couldn'?t|"
    r"shouldn'?t|isn'?t|aren'?t|wasn'?t|weren'?t|haven'?t|hasn'?t|hadn'?t|"
    r"i'?ve|i'?ll|i'?d|we'?re|we'?ve|we'?ll|you'?re|you'?ve|they'?re|that'?s|"
    r"there'?s|here'?s|let'?s|what'?s|who'?s|he'?s|she'?s)\b",
    re.IGNORECASE,
)
_EXPANSIONS = re.compile(
    r"\b(?:i am|it is|do not|does not|did not|cannot|can not|will not|would not|"
    r"could not|should not|is not|are not|was not|were not|have not|has not|"
    r"had not|i have|i will|i would|we are|we have|we will|you are|you have|"
    r"they are|that is|there is|here is|let us|what is|who is|he is|she is)\b",
    re.IGNORECASE,
)

_HEDGES = re.compile(
    r"\b(?:maybe|perhaps|probably|possibly|i think|i guess|i feel|sort of|kind of|"
    r"somewhat|a bit|fairly|rather|seems|seemed|apparently|arguably|"
    r"might|could be|not sure|if that'?s ok|if you'?d like)\b",
    re.IGNORECASE,
)

#: docs/06's row, and nothing beyond it. Each entry is a documented marker of
#: Indian English as a register, not a judgement about it.
_INDIAN_ENGLISH = re.compile(
    r"\b(?:do the needful|revert back|revert on this|out of station|"
    r"kindly|prepone|intimate(?:d)? you|same same|"
    r"(?:today|tomorrow|yesterday|now|then|that|this|here|there|he|she|it|they|we)\s+only|"
    r"itself\b|(?:what|where|when|how|why)\s+(?:all|else)\b|"
    r"please do|please find|passed out (?:of|from)|"
    r"my self|good name|years? back|discuss about|order for)\b",
    re.IGNORECASE,
)

_DASH_PAREN = re.compile(r"[—–]|\s-\s|\(|\)")

#: The emoji and dingbat blocks, as ranges rather than as a list. Counted per
#: *message* and not per 100 words, because an emoji is a per-utterance habit:
#: one 🙏 in a 200-word paragraph and one in a six-word chat message are the
#: same habit, and a per-word rate would say they differ by thirty times.
_EMOJI = re.compile(
    "["
    "\U0001f300-\U0001faff"
    "\U00002600-\U000027bf"
    "\U0001f000-\U0001f0ff"
    "\U0000fe0f"
    "\U00002b00-\U00002bff"
    "]"
)

_PROFANITY = re.compile(
    r"\b(?:damn|hell|crap|shit|fuck(?:ing|ed)?|bloody|arse|ass|wtf|lol|lmao|haha+)\b",
    re.IGNORECASE,
)

#: Greeting and sign-off forms, matched as the **literal** the writer used
#: (docs/06: "observed literal forms"). The point is to reuse their own
#: opening, not to classify it: a person who writes "hey" gets "hey".
#: The **opener itself**, not the line it opens. An earlier version captured 24
#: characters after the match and stored "hey — quick one, can you ta" as a
#: greeting form, which `conditioning_lines` would then have put in the prompt
#: as the literal to open with. The form is the word; the rest of the line is
#: the message.
_GREETING = re.compile(
    r"^[ \t]*(hi there|good morning|good afternoon|good evening|"
    r"hi|hey|heya|hello|dear|namaste|yo)\b",
    re.IGNORECASE | re.MULTILINE,
)
_SIGNOFF = re.compile(
    r"^[ \t]*(thank you|warm regards|best regards|talk soon|take care|"
    r"thanks|cheers|regards|sincerely|yours|best|rgds)\b[ \t]*[,.!–—-]?[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)


@dataclasses.dataclass(frozen=True, slots=True)
class Voice:
    """The ten features, plus what they were measured over.

    `features` keys are exactly `VOICE_FEATURES`. A feature the samples could
    not support is `None` rather than a default — the distinction between "this
    person does not contract" and "nothing contractible was written" is the
    difference between conditioning on a fact and conditioning on an artefact
    of the sample.
    """

    features: dict[str, object]
    samples: int
    tokens: int
    characters: int

    @property
    def confidence(self) -> float:
        """0 to 1, linear in tokens up to the conditioning floor.

        Not a probability and not calibrated against anything. It is the
        honest shape of the only thing known about these numbers: that they
        get less noisy with more text, and that below `MIN_TOKENS_FOR_
        CONDITIONING` they should not steer a letter.
        """
        if self.tokens <= 0:
            return 0.0
        return round(min(1.0, self.tokens / MIN_TOKENS_FOR_CONDITIONING), 3)

    @property
    def conditions_generation(self) -> bool:
        return self.tokens >= MIN_TOKENS_FOR_CONDITIONING

    def as_dict(self) -> dict[str, object]:
        return {
            **self.features,
            "samples": self.samples,
            "tokens": self.tokens,
            "characters": self.characters,
            "confidence": self.confidence,
            "conditions_generation": self.conditions_generation,
            "min_tokens_for_conditioning": MIN_TOKENS_FOR_CONDITIONING,
        }


def _sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _SENTENCE_END.split(text)]
    return [p for p in parts if p]


def _per_100(count: int, tokens: int) -> float | None:
    if tokens <= 0:
        return None
    return round(100.0 * count / tokens, 3)


def measure_voice(samples: list[str] | tuple[str, ...]) -> Voice:
    """Measure docs/06's ten features over the given writing samples.

    The samples are read and not retained. The caller is responsible for the
    other half of that sentence — see `store.intake`, which never passes them
    anywhere else — and `tests/test_m5_voice.py` asserts the profile row holds
    no substring of any sample.
    """
    texts = [s for s in (samples or []) if s and s.strip()]
    blob = "\n\n".join(texts)
    tokens = _TOKEN.findall(blob)
    n_tokens = len(tokens)
    sentences = _sentences(blob)

    lengths = [len(_TOKEN.findall(s)) for s in sentences]
    lengths = [n for n in lengths if n]
    mean = (sum(lengths) / len(lengths)) if lengths else None

    # The coefficient of variation — the same statistic as the removed G3
    # (§8.10), used here for what it is actually good for. §8.10's finding was
    # that CV does not separate human prose from machine prose; it says nothing
    # against CV describing *one writer*, which is all it is asked to do here.
    # It is also why this number conditions the prompt and gates nothing.
    cv: float | None = None
    if mean and len(lengths) >= 2:
        variance = sum((n - mean) ** 2 for n in lengths) / (len(lengths) - 1)
        cv = round((variance**0.5) / mean, 3)

    contractions = len(_CONTRACTIONS.findall(blob))
    expansions = len(_EXPANSIONS.findall(blob))
    contraction_rate: float | None = None
    if contractions + expansions > 0:
        contraction_rate = round(contractions / (contractions + expansions), 3)

    lowered = [s for s in sentences if s[:1].islower()]
    lowercase_starts = round(len(lowered) / len(sentences), 3) if sentences else None

    greetings = sorted({m.group(1).strip() for m in _GREETING.finditer(blob)})
    signoffs = sorted({m.group(1).strip() for m in _SIGNOFF.finditer(blob)})

    features: dict[str, object] = {
        "mean_sentence_tokens": round(mean, 2) if mean else None,
        "sentence_length_cv": cv,
        "contraction_rate": contraction_rate,
        "lowercase_sentence_starts": lowercase_starts,
        "hedging_per_100": _per_100(len(_HEDGES.findall(blob)), n_tokens),
        "dash_paren_per_100": _per_100(len(_DASH_PAREN.findall(blob)), n_tokens),
        "indian_english_per_100": _per_100(len(_INDIAN_ENGLISH.findall(blob)), n_tokens),
        # Both halves of docs/06's "greeting + sign-off form" row, as the
        # literals they were written as — and `None`, not a pair of empty
        # lists, when there was nothing to read. An empty list is a finding
        # ("this person opens with no greeting"); no samples is not.
        "greeting_forms": (
            {"greetings": greetings, "signoffs": signoffs} if texts else None
        ),
        "emoji_per_message": (
            round(len(_EMOJI.findall(blob)) / len(texts), 3) if texts else None
        ),
        # docs/06's last row is binary, and binary is the right shape: a writer
        # who swears once tolerates it, and a rate over three samples would be
        # a precision claim about a single occurrence.
        "informal": bool(_PROFANITY.search(blob)) if texts else None,
    }
    # An invariant about this function, not a check on input: the two
    # literals above must stay in step with `VOICE_FEATURES`, and a
    # mismatch is a programming error rather than a bad profile.
    assert set(features) == set(VOICE_FEATURES), "the feature set is VOICE_FEATURES"  # noqa: S101

    return Voice(
        features=features,
        samples=len(texts),
        tokens=n_tokens,
        characters=len(blob),
    )


def conditioning_lines(voice: dict[str, object] | None) -> list[str]:
    """The voice features as instructions, for §7.8's prompt.

    Returns nothing when the measurement is too thin to steer with: a prompt
    that asserts "contraction rate 1.0" from one sample makes the letter sound
    like whoever wrote that one sample, which is a worse failure than the
    neutral register because it is confidently wrong about the person.

    Only the features that can be *stated as an instruction* appear. A
    coefficient of variation is not something a model can act on, so it is
    measured, stored, and left out of the prompt.
    """
    if not voice or not voice.get("conditions_generation"):
        return []
    out: list[str] = []
    mean = voice.get("mean_sentence_tokens")
    if isinstance(mean, int | float):
        # Words, not tokens: `_TOKEN` counts words, and "tokens" in a prompt
        # reads to a model as its own sub-word unit.
        out.append(f"mean sentence length about {round(float(mean))} words")
    rate = voice.get("contraction_rate")
    if isinstance(rate, int | float):
        out.append(
            "use contractions" if float(rate) >= 0.5 else "do not use contractions"
        )
    hedging = voice.get("hedging_per_100")
    if isinstance(hedging, int | float):
        if float(hedging) < 0.5:
            out.append("no hedging")
        elif float(hedging) >= 2.0:
            # A writer who hedges reads as evasive when the letter does not:
            # the register a founder recognises is the one this person uses.
            out.append("hedge lightly where the sender would ('I think', 'probably')")
    lower = voice.get("lowercase_sentence_starts")
    if isinstance(lower, int | float) and float(lower) >= 0.3:
        out.append("lowercase starts are fine, as the sender uses them")
    asides = voice.get("dash_paren_per_100")
    if isinstance(asides, int | float):
        if float(asides) >= 1.0:
            out.append("dashes and brackets for asides are fine")
        elif float(asides) <= 0:
            out.append("no dashes or brackets")
    if voice.get("informal") is True:
        out.append("a casual register is fine")
    forms = voice.get("greeting_forms")
    if isinstance(forms, dict):
        greetings = forms.get("greetings") or []
        if isinstance(greetings, list) and greetings:
            out.append(f"open with {greetings[0]!r} or nothing")
        signoffs = forms.get("signoffs") or []
        if isinstance(signoffs, list) and signoffs:
            out.append(f"sign off {signoffs[0]!r}")
        else:
            out.append("sign off with the first name only")
    markers = voice.get("indian_english_per_100")
    if isinstance(markers, int | float) and float(markers) > 0:
        out.append("the sender's own register, Indian English included")
    emoji = voice.get("emoji_per_message")
    if isinstance(emoji, int | float) and float(emoji) <= 0:
        out.append("no emoji")
    return out
