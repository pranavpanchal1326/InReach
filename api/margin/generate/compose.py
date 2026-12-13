"""③ Generation — §7.8's contract, and the three providers that satisfy it.

> The model receives facts and must produce sentences with explicit bindings.
> It is never asked to recall anything.

The contract is enforced on the way **out**, not requested on the way in.
Every provider returns `Composition`, and a sentence whose claim carries no
binding never reaches a gate — §7.8: "A sentence with a claim and no binding
is rejected before any gate runs." That check lives in `gates.G1`, so a
provider cannot opt out of it by being well-behaved.

## Three providers, and why the default is the offline one

`margin.retrieval.embed` set this precedent and its argument transfers exactly:
the specification names a hosted model, the default has to run on a clean
checkout, and the honest way to hold both is a provider protocol plus a
self-identifying name in the database.

| `COMPOSE_PROVIDER` | What it is | §7.8 |
|---|---|---|
| `template` | **default.** Deterministic, offline, no model | not specified |
| `groq` | `llama-3.3-70b-versatile`, JSON-schema constrained | primary |
| `ollama` | a local GGUF, `format: json` | the fallback |

**`template` is not a mock, and the distinction is the same one `hashing`
draws.** It composes real sentences from real facts with exact spans, so every
property downstream of generation is genuinely exercised: the binding chain,
G1's structural budget, G5's currency check, G6's entailment, G7's swap test,
the provenance map, the review routes. A `MagicMock` returning a fixed string
would make every draft identical, and G7 — whose entire job is to detect that
two drafts are the same letter with the names changed — would pass while being
wrong in the one way it exists to catch.

What `template` is honestly worse at is the thing a language model is for:
varying the prose. So it is the provider that **fails G8 by construction** —
a template is maximally predictable, which is precisely what G8 measures — and
that is stated here rather than worked around. §8.11 measured G8 at AUC 0.955
against a real generator with an independent scorer; run with
`COMPOSE_PROVIDER=template` and a scorer configured, G8 is supposed to reject,
and a test asserts it does. An offline default that quietly passed the gate
designed to catch it would make the gate meaningless in CI, which is where it
runs most often.

Its name lands in `draft.model` as `template@1`, so a draft composed by it is
self-identifying for as long as it exists — the same property
`company.embed_model` gives a vector.

## Structured output, and what "constrained" means for each provider

§7.8: "Structured output is enforced by JSON schema, not by asking politely."
Groq's API takes `response_format={"type": "json_object"}` and a schema in the
prompt; Ollama takes `format: "json"`. Neither is a grammar-constrained decode
of the kind docs/08 describes, and neither guarantees the *shape* inside the
JSON. So `parse()` is the real enforcement: it validates against
`REQUIRED_SHAPE`, it discards a sentence whose span does not lie inside its
own text, and it raises `Unusable` rather than returning something partially
right. A provider that cannot produce valid output twice is a gate failure,
not a crash, and `handlers.generation` records it as one.

## The token budget is the queue's size

§7.8: ~200k tokens/day, ~6.5k per draft, so ~30 drafts/day. `margin.quota`
already holds that (`WORST_CASE["generate"]`), `admits()` already refuses when
it is gone, and nothing in this module re-implements it. What this module
does is report `tokens` on every composition, so `quota.consume` charges what
was actually used rather than the worst case — which is the only way the
ledger's number becomes a measurement instead of a budget.
"""

from __future__ import annotations

import dataclasses
import functools
import json
import logging
import os
import re
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any, Final, Protocol, runtime_checkable

from margin.generate.evidence import Candidate

log = logging.getLogger("margin.generate.compose")

#: §7.8's structural budget, which docs/06 states as "≤ 5 sentences, ≤ 90
#: words total". §7.8's JSON says `max_sentences: 6`. The stricter of the two
#: is used and the difference is reconciled in favour of docs/06, because §8.5
#: lists "max_sentences 5 → 6" as a *worked illustration* of a threshold
#: change E2 might justify — i.e. 6 is an example of a calibration outcome,
#: not a specification. 5 until E2 says otherwise.
MAX_SENTENCES: Final = 5
MAX_WORDS: Final = 90

#: docs/06's subject rules: "2–6 words, lowercase acceptable, no
#: colon-clickbait, no company name padding, no emoji."
SUBJECT_MIN_WORDS: Final = 2
SUBJECT_MAX_WORDS: Final = 6

#: The output shape every provider is validated against.
REQUIRED_SHAPE: Final = {
    "sentences": [{"text": "str", "bindings": [{"fact_id": "str", "span": [0, 0]}]}],
    "subject": "str",
}


class Unusable(RuntimeError):
    """The provider returned something that is not a composition.

    Distinct from a network failure on purpose: `handlers.generation` retries
    a network failure and records an `Unusable` as a G1 rejection, because a
    model that cannot follow the schema has produced a draft that fails
    structurally rather than one that did not arrive.
    """


@dataclasses.dataclass(frozen=True, slots=True)
class Binding:
    """One span of one sentence, bound to the fact that supports it.

    The span is into the **sentence**, half-open, exactly as
    `draft_binding.span_start/span_end` stores it (§11.8's correction path
    quotes it back).
    """

    fact_id: str
    span: tuple[int, int]

    def as_dict(self) -> dict[str, Any]:
        return {"fact_id": self.fact_id, "span": [self.span[0], self.span[1]]}


@dataclasses.dataclass(frozen=True, slots=True)
class Sentence:
    text: str
    bindings: tuple[Binding, ...] = ()

    def bound_text(self) -> str:
        return " ".join(self.text[a:b] for a, b in sorted(s.span for s in self.bindings))

    def as_dict(self) -> dict[str, Any]:
        return {"text": self.text, "bindings": [b.as_dict() for b in self.bindings]}


@dataclasses.dataclass(frozen=True, slots=True)
class Composition:
    """One draft, before any gate has run."""

    subject: str
    sentences: tuple[Sentence, ...]
    model: str
    tokens: int = 0
    raw: str | None = None

    @property
    def words(self) -> int:
        return sum(len(s.text.split()) for s in self.sentences)

    def body(self) -> str:
        return "\n\n".join(s.text for s in self.sentences)

    def as_dict(self) -> dict[str, Any]:
        return {
            "subject": self.subject,
            "sentences": [s.as_dict() for s in self.sentences],
            "model": self.model,
            "tokens": self.tokens,
            "words": self.words,
        }


@dataclasses.dataclass(frozen=True, slots=True)
class Brief:
    """What a composer is given. §7.8's `task: compose` payload, typed.

    `feedback` is docs/06's targeted regeneration input — "gate=nli
    sentence=2 entail=0.41" — and it is a list of strings rather than a
    structure because it goes into a prompt verbatim. The structured form
    lives in `gate_result.detail`, which is where a reader needs it.
    """

    recipient_name: str
    recipient_role: str | None
    company_name: str
    facts: tuple[Candidate, ...]
    sender_name: str | None = None
    voice_lines: tuple[str, ...] = ()
    never_mention: tuple[str, ...] = ()
    signature: str | None = None
    feedback: tuple[str, ...] = ()

    @property
    def first_name(self) -> str:
        return (self.recipient_name or "").strip().split(" ")[0] or "there"


@runtime_checkable
class Composer(Protocol):
    """What ③ needs. Narrow, like `retrieval.Embedder`."""

    #: Lands in `draft.model`. A draft cannot say which model wrote it unless
    #: the model says so, and two models' output is not comparable.
    name: str

    def compose(self, brief: Brief) -> Composition: ...


# ════════════════════════════════════════════════════════════════════════
# the prompt, shared by both model providers
# ════════════════════════════════════════════════════════════════════════

#: §7.8: "Prompt prefixes (instructions, blocklist, style exemplars) are
#: stable and cached. Fact blocks are the only varying part." This constant is
#: that prefix — one string, never interpolated, so a provider that supports
#: prefix caching gets a cache hit by construction rather than by luck.
SYSTEM_PROMPT: Final = f"""\
You write one short cold email from facts you are given. You never recall \
anything. Every claim must come from a fact in the list and must name that \
fact's id.

Return JSON only, in exactly this shape:
{json.dumps(REQUIRED_SHAPE)}

Rules, all of them hard:
- At most {MAX_SENTENCES} sentences and {MAX_WORDS} words in total.
- Each sentence that makes a claim about the recipient or their company must \
carry at least one binding. A binding's span is [start, end) into that \
sentence's own text and must cover the words the fact supports.
- A greeting and the closing ask make no claims and carry no bindings.
- Exactly one ask. At most one link.
- Never write: "I hope this finds you well", "reaching out", "I came across", \
"quick question", "circle back", "excited about the opportunity", \
"touch base", "synergy", "leverage".
- No greeting cliche. "Hi <first name>," or nothing.
- No sign-off flourish. The sender's name only.
- The subject is {SUBJECT_MIN_WORDS}-{SUBJECT_MAX_WORDS} words, lowercase is \
fine, no colon, no company-name padding, no emoji.
- Say nothing a fact does not support. If the facts do not support a sentence \
you want to write, leave it out.
"""


def fact_block(facts: Sequence[Candidate]) -> str:
    """§7.8's `facts` array, as the prompt's only varying part."""
    return json.dumps(
        [
            {
                "fact_id": f.fact_id,
                "text": f.object_text,
                "source": f.source_url,
                "observed": f.valid_from.isoformat() if f.valid_from else None,
                "rarity": round(f.specificity, 4),
            }
            for f in facts
        ],
        ensure_ascii=False,
    )


def user_prompt(brief: Brief) -> str:
    parts = [
        json.dumps(
            {
                "task": "compose",
                "recipient": {
                    "name": brief.recipient_name,
                    "role": brief.recipient_role,
                    "company": brief.company_name,
                },
                "sender": {"name": brief.sender_name},
                "constraints": {
                    "max_words": MAX_WORDS,
                    "max_sentences": MAX_SENTENCES,
                    "must_bind_every_claim": True,
                    "never_mention": list(brief.never_mention),
                },
            },
            ensure_ascii=False,
        ),
        f"facts: {fact_block(brief.facts)}",
    ]
    if brief.voice_lines:
        # docs/06: condition on the *measurements*. "Write casually" is not an
        # instruction a model follows consistently.
        parts.append("the sender's own register: " + "; ".join(brief.voice_lines))
    if brief.feedback:
        parts.append(
            "the previous attempt was rejected. Fix exactly these and change "
            "nothing else:\n" + "\n".join(brief.feedback)
        )
    return "\n\n".join(parts)


# ════════════════════════════════════════════════════════════════════════
# parsing — the real enforcement of the contract
# ════════════════════════════════════════════════════════════════════════

_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)


def parse(raw: str, *, model: str, allowed_facts: Sequence[str], tokens: int = 0) -> Composition:
    """Validate a provider's output into a `Composition`, or raise `Unusable`.

    Four checks, each for a failure that has a name:

    1. **It is JSON of the required shape.** A model that wrapped it in prose
       is tolerated — the first `{...}` block is taken — because that is a
       formatting lapse and not a content failure. Anything else raises.
    2. **Every bound `fact_id` is one that was offered.** A model citing a
       fact it was not handed has invented a citation, which is the most
       dangerous output this system can produce: it looks grounded. §11.14's
       rule is that the binding chain is the product, and a binding to a fact
       outside the brief is a broken link that *reads* as a working one.
    3. **Every span lies inside its own sentence.** An out-of-range span would
       make §5.1-style hover show the wrong words, or crash the renderer.
    4. **Spans within one sentence do not overlap.** Two facts supporting the
       same words is a redundancy the swap test would then double-count as
       specificity.
    """
    text = (raw or "").strip()
    if not text:
        raise Unusable("the provider returned nothing")
    if not text.startswith("{"):
        m = _JSON_BLOCK.search(text)
        if m is None:
            raise Unusable("no JSON object in the provider's output")
        text = m.group(0)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise Unusable(f"the provider's output is not JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise Unusable("the provider returned a JSON value that is not an object")

    raw_sentences = payload.get("sentences")
    if not isinstance(raw_sentences, list) or not raw_sentences:
        raise Unusable("no sentences in the provider's output")

    offered = set(allowed_facts)
    sentences: list[Sentence] = []
    for i, item in enumerate(raw_sentences):
        if not isinstance(item, dict):
            raise Unusable(f"sentence {i} is not an object")
        body = item.get("text")
        if not isinstance(body, str) or not body.strip():
            raise Unusable(f"sentence {i} has no text")
        body = re.sub(r"\s+", " ", body).strip()
        bindings: list[Binding] = []
        for b in item.get("bindings") or []:
            if not isinstance(b, dict):
                raise Unusable(f"sentence {i} has a binding that is not an object")
            fact_id = b.get("fact_id")
            span = b.get("span")
            if not isinstance(fact_id, str) or fact_id not in offered:
                raise Unusable(
                    f"sentence {i} binds {fact_id!r}, which was not in the brief"
                )
            if (
                not isinstance(span, list)
                or len(span) != 2
                or not all(isinstance(x, int) for x in span)
            ):
                raise Unusable(f"sentence {i} has a malformed span for {fact_id}")
            start, end = int(span[0]), int(span[1])
            if not 0 <= start < end <= len(body):
                raise Unusable(
                    f"sentence {i}'s span {span} does not lie inside its own text"
                )
            bindings.append(Binding(fact_id=fact_id, span=(start, end)))
        ordered = sorted(bindings, key=lambda b: b.span)
        for a, b in zip(ordered, ordered[1:], strict=False):
            if a.span[1] > b.span[0]:
                raise Unusable(f"sentence {i} has overlapping spans")
        sentences.append(Sentence(text=body, bindings=tuple(ordered)))

    subject = payload.get("subject")
    if not isinstance(subject, str):
        subject = ""
    subject = re.sub(r"\s+", " ", subject).strip().strip(":").strip()

    return Composition(
        subject=subject,
        sentences=tuple(sentences),
        model=model,
        tokens=tokens,
        raw=raw,
    )


# ════════════════════════════════════════════════════════════════════════
# the offline provider
# ════════════════════════════════════════════════════════════════════════

#: Openers for the first bound sentence, chosen by the fact's predicate rather
#: than at random: a deterministic composer whose output varies with the input
#: is testable, and one whose output varies with a seed is not.
_OPENERS: Final[dict[str, str]] = {
    "raised_round": "Saw the round",
    "has_open_role": "Saw the role",
    "is_hiring": "Saw you are hiring",
    "in_the_news": "Saw the news",
    "uses_technology": "Saw the stack",
    "commits_to": "Saw the commits",
    "yc_batch": "Saw the batch",
}
_OPENER_DEFAULT: Final = "Saw this"

#: Words that carry no information in a subject line.
_SUBJECT_STOPWORDS: Final[frozenset[str]] = frozenset(
    ["a", "an", "the", "and", "or", "but", "of", "for", "to", "in", "on", "at", "by", "with", "from", "is", "are", "was", "were", "be", "been", "has", "have", "had", "its", "their", "our", "your", "this", "that", "these", "those", "it", "they", "we", "you", "as", "about", "into", "over", "under", "more", "most", "new", "now", "just", "only", "also", "than", "then", "which", "who", "whom", "whose", "saw", "seen", "says", "said"]
)


class TemplateComposer:
    """Deterministic, offline, and honest about what it is.

    One sentence per chosen fact, built around the fact's own evidence span,
    with the span computed as the clause is assembled rather than searched for
    afterwards. The bindings are therefore exact by construction, which is the
    property the whole pipeline downstream is tested against.

    It does **not** try to sound human. §8.11's G8 exists to catch text that is
    more predictable than a person's, this text is, and pretending otherwise
    would be the one thing this repository keeps refusing to do.
    """

    name = "template@1"

    def compose(self, brief: Brief) -> Composition:
        facts = list(brief.facts)[: MAX_SENTENCES - 2]
        if not facts:
            raise Unusable("nothing to compose from: the brief carries no facts")

        sentences: list[Sentence] = []

        # 1 — the greeting. No claim, no binding (§7.8).
        sentences.append(Sentence(text=f"Hi {brief.first_name} —"))

        # 2 — one sentence per fact, each bound to its own clause.
        for i, fact in enumerate(facts):
            clause = self._clause(fact)
            if i == 0:
                opener = _OPENERS.get(fact.predicate, _OPENER_DEFAULT)
                prefix = f"{opener}: "
            else:
                prefix = "Also: "
            text = f"{prefix}{clause}"
            if not text.endswith((".", "?", "!")):
                text += "."
            sentences.append(
                Sentence(
                    text=text,
                    bindings=(
                        Binding(
                            fact_id=fact.fact_id,
                            span=(len(prefix), len(prefix) + len(clause)),
                        ),
                    ),
                )
            )

        # 3 — the ask. One, and no binding.
        sentences.append(Sentence(text="Worth fifteen minutes this week?"))

        # 4 — the signature, if the user set one. docs/06: "no sign-off
        # flourish — name only", so an unset signature means the first name.
        if brief.signature:
            sentences.append(Sentence(text=brief.signature.strip()[:120]))
        elif brief.sender_name:
            sentences.append(Sentence(text=brief.sender_name.split(" ")[0]))

        return Composition(
            subject=self._subject(facts[0]),
            sentences=tuple(sentences[:MAX_SENTENCES]),
            model=self.name,
            tokens=0,
        )

    @staticmethod
    def _clause(fact: Candidate) -> str:
        """The fact as a clause, trimmed to fit the word budget.

        The evidence span is already a human sentence (§7.3 requires it), so
        the work here is punctuation and length rather than phrasing — which
        is exactly as much as a template should be doing.
        """
        clause = (fact.object_text or "").strip().rstrip(".")
        clause = re.sub(r"\s+", " ", clause)
        words = clause.split()
        budget = max(6, (MAX_WORDS - 14) // max(1, MAX_SENTENCES - 2))
        if len(words) > budget:
            clause = " ".join(words[:budget])
        return clause

    @staticmethod
    def _subject(fact: Candidate) -> str:
        """docs/06's subject rules, applied to the strongest fact.

        Content words from the fact, lowercased, two to six of them, no colon.
        It reads like something a person typed in a hurry because it is the
        shortest true thing about why the letter exists.
        """
        tokens = [
            t
            for t in re.findall(r"[A-Za-z][A-Za-z0-9.+#-]*", (fact.object_text or "").lower())
            if t not in _SUBJECT_STOPWORDS and len(t) > 2
        ]
        if len(tokens) < SUBJECT_MIN_WORDS:
            tokens = (tokens + fact.predicate.split("_"))[:SUBJECT_MAX_WORDS]
        return " ".join(tokens[:SUBJECT_MAX_WORDS])


# ════════════════════════════════════════════════════════════════════════
# the two model providers
# ════════════════════════════════════════════════════════════════════════

#: Read from the environment and nowhere else (§0.4). Absent means the
#: provider refuses to be constructed, in the shape `DATA_GOV_API_KEY` and
#: `GITHUB_TOKEN` established: a missing key is a disabled route, never a
#: silent fallback to something that happens to work.
GROQ_KEY_ENV: Final = "GROQ_API_KEY"
GROQ_URL: Final = "https://api.groq.com/openai/v1/chat/completions"
OLLAMA_URL_ENV: Final = "OLLAMA_URL"
OLLAMA_URL_DEFAULT: Final = "http://127.0.0.1:11434/api/chat"
#: The model both Ollama clients ask for. An environment variable rather than a
#: setting for the reason `OLLAMA_URL` is one: it names a local resource, and
#: the compose `local-model` profile pulls exactly this tag before the API
#: asks for it. 7B instruct at Q4 is about 4.7 GB and the smallest model that
#: kept `parse()`'s JSON contract in the M6 runs.
OLLAMA_MODEL_ENV: Final = "OLLAMA_MODEL"
OLLAMA_MODEL_DEFAULT: Final = "qwen2.5:7b-instruct"


class _HttpComposer:
    """Shared plumbing for the two providers that talk to a model.

    `urllib` rather than `httpx`: this is one POST with a JSON body, the
    repository's only HTTP client dependency is in the dev extras (§13's
    discipline is to fake the network), and a production dependency added for
    one request is a dependency that has to be justified at install time on
    every deployment that never generates anything.
    """

    name = "http"
    url = ""
    timeout = 60.0

    def _headers(self) -> dict[str, str]:
        return {"content-type": "application/json"}

    def _payload(self, brief: Brief) -> dict[str, Any]:
        raise NotImplementedError

    def _extract(self, body: dict[str, Any]) -> tuple[str, int]:
        raise NotImplementedError

    def compose(self, brief: Brief) -> Composition:
        request = urllib.request.Request(  # noqa: S310 - the URL is configuration
            self.url,
            data=json.dumps(self._payload(brief)).encode(),
            headers=self._headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310
                body = json.loads(response.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            # A network or quota failure, not a schema failure: it must retry
            # rather than count as a gate rejection. `RuntimeError` is what
            # `work.fail` backs off on.
            raise RuntimeError(f"{self.name} answered {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise RuntimeError(f"{self.name} is unreachable: {exc}") from exc
        raw, tokens = self._extract(body)
        return parse(
            raw,
            model=self.name,
            allowed_facts=[f.fact_id for f in brief.facts],
            tokens=tokens,
        )


class GroqComposer(_HttpComposer):
    """§7.8's primary: `llama-3.3-70b-versatile` on the free tier."""

    url = GROQ_URL

    def __init__(self, model: str = "llama-3.3-70b-versatile") -> None:
        key = os.environ.get(GROQ_KEY_ENV, "").strip()
        if not key:
            raise RuntimeError(
                f"{GROQ_KEY_ENV} is not set. §7.8 specifies Groq as the primary "
                "generator; set the key, or run with COMPOSE_PROVIDER=template "
                "or COMPOSE_PROVIDER=ollama."
            )
        self._key = key
        self.name = f"groq/{model}"
        self._model = model

    def _headers(self) -> dict[str, str]:
        return {
            "content-type": "application/json",
            "authorization": f"Bearer {self._key}",
        }

    def _payload(self, brief: Brief) -> dict[str, Any]:
        return {
            "model": self._model,
            # §7.8: "Structured output is enforced by JSON schema, not by
            # asking politely." This is the strongest form the API offers;
            # `parse()` is the rest of the enforcement.
            "response_format": {"type": "json_object"},
            "temperature": 0.4,
            "max_tokens": 900,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt(brief)},
            ],
        }

    def _extract(self, body: dict[str, Any]) -> tuple[str, int]:
        choices = body.get("choices") or []
        if not choices:
            raise Unusable("Groq returned no choices")
        content = (choices[0].get("message") or {}).get("content") or ""
        usage = body.get("usage") or {}
        return content, int(usage.get("total_tokens") or 0)


class OllamaComposer(_HttpComposer):
    """§7.8's fallback: a local GGUF, so the system degrades rather than stops."""

    def __init__(self, model: str | None = None) -> None:
        self.url = os.environ.get(OLLAMA_URL_ENV, "").strip() or OLLAMA_URL_DEFAULT
        model = model or os.environ.get(OLLAMA_MODEL_ENV, "").strip() or OLLAMA_MODEL_DEFAULT
        self.name = f"ollama/{model}"
        self._model = model

    def _payload(self, brief: Brief) -> dict[str, Any]:
        return {
            "model": self._model,
            "format": "json",
            "stream": False,
            "options": {"temperature": 0.4, "num_predict": 900},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt(brief)},
            ],
        }

    def _extract(self, body: dict[str, Any]) -> tuple[str, int]:
        content = (body.get("message") or {}).get("content") or ""
        tokens = int(body.get("prompt_eval_count") or 0) + int(body.get("eval_count") or 0)
        return content, tokens


PROVIDERS: Final[dict[str, Any]] = {
    "template": TemplateComposer,
    "groq": GroqComposer,
    "ollama": OllamaComposer,
}


@functools.lru_cache(maxsize=1)
def composer() -> Composer:
    """The configured composer, built once.

    Cached like `retrieval.embedder()` and reset the same way, because a
    provider that holds a key or a URL should be constructed once per process
    and because a test that switches providers needs a door.
    """
    from margin.config import settings

    name = (settings().compose_provider or "template").strip().lower()
    try:
        factory = PROVIDERS[name]
    except KeyError:
        raise RuntimeError(
            f"COMPOSE_PROVIDER={name!r} is unknown; have {sorted(PROVIDERS)}"
        ) from None
    built = factory()
    log.info("composer ready", extra={"provider": built.name})
    return built


def reset_composer() -> None:
    composer.cache_clear()
