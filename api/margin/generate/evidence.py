"""① Evidence selection, and ② the Don't-Send gate (docs/06).

> Retrieval quality decides writing quality. The generator cannot be more
> specific than the facts it is handed.

Four terms per candidate fact, each the one docs/06 names:

| Term | What it is here |
|---|---|
| **relevance** | the `Reason` §7.7 produced for this fact, if it produced one |
| **specificity** | `log(N / n)` over the corpus, by `(predicate, object)` |
| **recency** | `exp(-age_days / τ)`, τ by predicate |
| **non-obviousness** | a penalty by `source.kind` and by where in the page it came from |

And then the gate that matters more than the ranking:

> If fewer than two facts clear `strong` (relevance > 0.5 **and** specificity >
> median), the output is **not an email**. It is a refusal, with the empty
> evidence set shown.

## Why specificity is a database query and not a model call

docs/06's example is the whole argument: *"building AI for India"* is true of
4,000 companies, *"migrated billing off Stripe to Razorpay in March"* is true
of one. The first has IDF near zero and is never selected; the second has high
IDF and is. That is a count over the fact ledger, and a count is exact — no
model is asked whether a sentence is specific, because a model asked that
question answers from register rather than from rarity, and register is what
§8.10 just finished removing from the gate stack for inverting.

**The denominator is the live corpus and it is cached per call, not per
fact.** One `GROUP BY` over the candidate predicates, not one query per fact:
a draft offers up to forty candidate facts and forty round trips to compute a
logarithm is the shape of thing that makes a stage look expensive when it is
not.

## Why provenance is a penalty and not a filter

docs/06 down-weights facts from `/`, `<meta name=description>` and
`og:description`, and up-weights changelogs, commit history, job descriptions
and old posts. A *filter* would be wrong: for a company whose only public
surface is a landing page, a homepage fact is the only fact there is, and
refusing it means refusing the company — which the Don't-Send gate should
decide, on the evidence, rather than selection deciding it silently by having
nothing left.

The penalty is computed from `source.kind` and from the fact's own
`evidence_span`, because that is what the ledger stores. A `crawl` source
whose evidence span is the meta description is a homepage fact; one whose span
is a changelog entry is not; and §7.3 made `evidence_span` `NOT NULL` for
exactly this kind of use.

## Diversification

"At most two facts per predicate, so a draft cannot be three sentences about
funding." Applied after scoring and before the cap, so the two that survive
are the best two rather than the first two.
"""

from __future__ import annotations

import dataclasses
import math
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from statistics import median
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import rank

#: §7.8's contract: at most eight facts go to the model.
MAX_FACTS: Final = 8

#: docs/06's diversification rule, verbatim.
MAX_PER_PREDICATE: Final = 2

#: The ranker's axes whose reasons are about this sender, not the company:
#: "your résumé has them", "you built X", "you both worked at Y". Receptivity
#: ("they have 4 open roles") is true of everyone who writes to them.
SENDER_AXES: Final = frozenset({"fit", "warrant"})

#: docs/06 ②: "fewer than two facts clear `strong`" is a refusal.
MIN_STRONG_FACTS: Final = 2

#: Relevance given to a **warrant** — a fact named by the caller as the reason
#: this letter is being written at all. M9 has exactly one: §11.4's referral.
#:
#: A warrant is `strong` by construction, and it satisfies ② on its own. Both
#: halves of that are decisions, and the second one is the larger:
#:
#: **Why `strong`.** `relevance` is §7.7's estimate of whether the *sender's*
#: profile makes a fact worth mentioning — a model's guess. A referral is not a
#: guess: a person who knows the recipient has said, in writing, that this
#: contact should happen. Running that through the ranker would score it by how
#: well a reason sentence could be written about it, which is the wrong
#: question asked of the one fact in the ledger that was authored by a human
#: about this specific pairing.
#:
#: **Why it is enough on its own.** ② asks *is there anything to say that is
#: true of them and not of everyone?* §11.4 answers it directly: "*'Rohan
#: suggested I write to you'* is not cold outreach at all, and it sits in a
#: different reply-rate class entirely." The honest counter-argument is that a
#: letter whose only content is the referral says nothing about the recipient,
#: and that is true — it is a different letter, not a worse one, and G4's
#: generic-remainder test still measures it. What would be indefensible is the
#: reverse: refusing to write to somebody their colleague specifically pointed
#: us at, because the corpus happens to hold only one public fact about them.
#: That is the Don't-Send gate firing on the best lead in the system.
WARRANT_RELEVANCE: Final = 1.0

#: `strong` = relevance > 0.5 **and** specificity at or above the candidate
#: median (docs/06 ②).
STRONG_RELEVANCE: Final = 0.5

#: Relevance for a fact §7.7 could write a reason about, and for one it could
#: not. These two numbers encode PLAN.md's second commitment as arithmetic:
#: *a fact that can produce a sentence a human would say out loud is relevant;
#: one that cannot is not.* So every fact with a reason clears
#: `STRONG_RELEVANCE` and every fact without it falls below, and the reason's
#: own weight only orders them within the band.
#:
#: The first version of this was `0.4 + 0.6 · w`, which was wrong in a way
#: worth recording: a reason's weight is a *share of an axis*, so it shrinks as
#: the axis finds more evidence. A company naming ten technologies gives each
#: fit reason w = 0.1, which mapped to 0.46 — below the bar. The effect was
#: that the better the match, the less relevant each part of it scored, which
#: inverts the term's purpose.
RELEVANCE_WITH_REASON: Final = 0.55
RELEVANCE_WITHOUT_REASON: Final = 0.25
RELEVANCE_REASON_RANGE: Final = 0.45

#: Recency half-life by predicate, in days. docs/06 gives the shape ("30 d for
#: funding, 365 d for domain facts") and these are the rest of the vocabulary
#: filled in on the same principle: how long is this still true *and still
#: worth mentioning*? A funding round is news for a month; a technology choice
#: is true for years; an incorporation date never decays and never ages into
#: irrelevance, because it was never news.
TAU_DAYS: Final[dict[str, float]] = {
    "raised_round": 30.0,
    "in_the_news": 21.0,
    "has_open_role": 45.0,
    "is_hiring": 45.0,
    "employs": 180.0,
    "commits_to": 120.0,
    "uses_technology": 365.0,
    "describes_itself_as": 365.0,
    "focus_sector": 365.0,
    "operates_in": 365.0,
    "team_size": 180.0,
    "has_website": 730.0,
    "has_github_org": 365.0,
    "yc_batch": 365.0,
    "public_email": 365.0,
    "declares_role": 180.0,
    "github_login": 365.0,
}

#: The τ for a predicate with no row. Long rather than short: an unmapped
#: predicate is more likely to be a slowly-changing registry attribute than
#: breaking news, and the failure mode of guessing short is that a true,
#: citable fact is scored as stale.
TAU_DEFAULT: Final = 365.0

#: Predicates that are *registry attributes*: true, dateless, and never a
#: reason to write. They are not excluded — a letter may need to know the
#: company is a private limited — but their recency is pinned at a floor so
#: that an incorporation date from 2019 does not outscore a funding round from
#: last week purely by having a long τ.
DATELESS: Final[frozenset[str]] = frozenset(
    {
        "registered_as",
        "incorporated_on",
        "registered_in_state",
        "registered_office",
        "registered_email_domain",
        "registered_email",
        "authorised_capital",
        "paidup_capital",
        "last_filed_annual_return",
        "principal_activity",
        "has_status",
        "dpiit_recognised",
    }
)
DATELESS_RECENCY: Final = 0.15

#: docs/06's provenance weighting, by `source.kind`. A multiplier on the final
#: score, not on one term, because provenance is a statement about the whole
#: fact rather than about its rarity or its age.
#:
#: `crawl` is 1.0 and is then adjusted by what the evidence span looks like —
#: see `_provenance`. An aggregator's JSON is below a registry's because the
#: aggregator is repeating what somebody told it, and `rss` is below both
#: because a press item is the company being written about rather than the
#: company speaking.
PROVENANCE: Final[dict[str, float]] = {
    "crawl": 1.00,
    "registry_api": 0.95,
    "operator_file": 0.95,
    "bulk_csv": 0.90,
    "bulk_zip": 0.90,
    "rest_api": 0.85,
    "json_api": 0.80,
    "rss": 0.75,
}
PROVENANCE_DEFAULT: Final = 0.70

#: The homepage penalty. An evidence span that reads like a tagline is one a
#: bot could have read, and docs/06's whole premise is "a bot reads the
#: homepage, a human reads the changelog".
HOMEPAGE_PENALTY: Final = 0.45

#: The changelog bonus. Capped at 1.0 by `min` downstream, so this raises a
#: mid-tier source and cannot lift one above a crawl of the company's own site.
DEEP_PROVENANCE_BONUS: Final = 1.25

_HOMEPAGE_HINTS = re.compile(
    r"\b(?:meta\s*description|og:description|homepage|hero|tagline|landing page|"
    r"title tag|describes itself as|is tagged)\b",
    re.IGNORECASE,
)
_DEEP_HINTS = re.compile(
    r"\b(?:changelog|release notes|commit|pull request|job description|"
    r"careers page|engineering blog|post-?mortem|migration|wayback)\b",
    re.IGNORECASE,
)


@dataclasses.dataclass(frozen=True, slots=True)
class Candidate:
    """One fact, scored on docs/06's four terms.

    `score` is the product of the four, not their sum. A sum lets a fact with
    zero relevance ride in on rarity alone, which is how a draft ends up
    quoting a company's authorised share capital: genuinely rare, genuinely
    useless. A product means every term has a veto, which is the behaviour the
    four terms were chosen for.
    """

    fact_id: str
    predicate: str
    object_text: str
    source_url: str | None
    source_kind: str | None
    evidence_span: str
    valid_from: date | None
    relevance: float
    specificity: float
    recency: float
    provenance: float
    reason: str | None
    strong: bool = False
    selected: bool = False
    dropped_for: str | None = None
    #: The ranker found something in this fact about *this* sender: a fit or
    #: warrant reason, or an open role whose need the résumé meets. Shown to
    #: the model as `fits_sender`, so it writes about the role that fits.
    fits: bool = False
    #: For choosing between facts of equal score, and nothing else: how well
    #: this one fits the sender (`rank.RoleFit.order`, or above it for a fact
    #: the ranker wrote a reason about). 0.0 says nothing either way.
    fit: float = 0.0

    @property
    def score(self) -> float:
        return self.relevance * self.specificity * self.recency * self.provenance

    @property
    def age_days(self) -> int | None:
        if self.valid_from is None:
            return None
        return (datetime.now(UTC).date() - self.valid_from).days

    def as_dict(self) -> dict[str, Any]:
        return {
            "fact_id": self.fact_id,
            "predicate": self.predicate,
            "text": self.object_text,
            "source": self.source_url,
            "source_kind": self.source_kind,
            "observed": self.valid_from.isoformat() if self.valid_from else None,
            "age_days": self.age_days,
            "relevance": round(self.relevance, 4),
            "specificity": round(self.specificity, 4),
            "recency": round(self.recency, 4),
            "provenance": round(self.provenance, 4),
            "score": round(self.score, 5),
            "strong": self.strong,
            "selected": self.selected,
            "dropped_for": self.dropped_for,
            "reason": self.reason,
            "fits_sender": self.fits,
        }


@dataclasses.dataclass(frozen=True, slots=True)
class Selection:
    """What was chosen, what was not, and whether this is a letter at all.

    `sendable` is ② of docs/06's pipeline. When it is false the caller writes
    a `draft` row with no sentences and a `G0` gate result, because §7.9 says
    a rejection is stored with the gate that failed and its inputs — and a
    refusal nobody can see is indistinguishable from a company that was never
    considered.
    """

    chosen: tuple[Candidate, ...]
    considered: tuple[Candidate, ...]
    sendable: bool
    refusal: str | None
    specificity_median: float
    strong_count: int
    corpus_size: int = 0
    #: Whether ② was satisfied by a warrant rather than by the strong-fact
    #: count (`WARRANT_RELEVANCE`). Stored on the draft, because "this letter
    #: was written because somebody referred them" is the single most
    #: important thing a reviewer can know about it, and inferring it from a
    #: predicate in the binding list is not the same as being told.
    warranted: bool = False

    @property
    def specificity_measurable(self) -> bool:
        """Whether the corpus is large enough for rarity to mean anything.

        False does not invalidate the selection — see `_idf` — but it does
        change what `strong` was decided on, and a stored draft should say so
        rather than leaving a reader to infer it from a corpus count they do
        not have.
        """
        return self.corpus_size >= IDF_MIN_CORPUS

    def as_dict(self) -> dict[str, Any]:
        return {
            "chosen": [c.as_dict() for c in self.chosen],
            "considered": [c.as_dict() for c in self.considered if not c.selected],
            "sendable": self.sendable,
            "refusal": self.refusal,
            "specificity_median": round(self.specificity_median, 4),
            "strong_count": self.strong_count,
            "warranted": self.warranted,
            "corpus_size": self.corpus_size,
            "specificity_measurable": self.specificity_measurable,
            "thresholds": {
                "min_strong_facts": MIN_STRONG_FACTS,
                "strong_relevance": STRONG_RELEVANCE,
                "max_facts": MAX_FACTS,
                "max_per_predicate": MAX_PER_PREDICATE,
                "idf_min_corpus": IDF_MIN_CORPUS,
                "warrant_relevance": WARRANT_RELEVANCE,
            },
        }


# ════════════════════════════════════════════════════════════════════════
# specificity — the corpus count behind the logarithm
# ════════════════════════════════════════════════════════════════════════

_LIVE_COMPANIES = text("SELECT count(*) FROM company")

#: How many *companies* a `(predicate, object)` pair is live for.
#:
#: Companies and not facts: docs/06's definition is
#: `log(N_companies / N_companies_with_this_predicate_object)`, and two
#: sources asserting the same thing about one company is corroboration, not
#: commonness. Counting facts would make a well-covered company look generic.
#:
#: The object is compared on `object_json` as a whole rather than on a
#: canonical text, because `facts.fact_id` already hashes the canonical form
#: and jsonb equality is the same comparison without a second definition of
#: it.
_PREDICATE_OBJECT_COUNTS = text(
    """
    SELECT f.predicate,
           f.object_json,
           count(DISTINCT c.company_id) AS n
      FROM fact f
      JOIN company c ON c.entity_id = f.subject_id
     WHERE f.predicate = ANY(:predicates)
       AND f.valid_to IS NULL
       AND f.retracted_at IS NULL
     GROUP BY f.predicate, f.object_json
    """
)


def _canonical(obj: Any) -> str:
    from margin.facts import canonical_object

    return canonical_object(obj)


def specificity_index(
    session: Session, facts: Sequence[dict[str, Any]]
) -> tuple[dict[tuple[str, str], int], int]:
    """`(predicate, canonical_object) -> company count`, plus the corpus size.

    One query for every candidate predicate. See the module docstring on why
    this is not per fact.
    """
    predicates = sorted({f["predicate"] for f in facts})
    total = int(session.execute(_LIVE_COMPANIES).scalar_one() or 0)
    if not predicates:
        return {}, total
    rows = session.execute(_PREDICATE_OBJECT_COUNTS, {"predicates": predicates}).all()
    index: dict[tuple[str, str], int] = {}
    for row in rows:
        index[(row.predicate, _canonical(row.object_json))] = int(row.n)
    return index, total


#: Below this many companies, rarity is not a measurable property of the
#: corpus and `specificity` carries no information. It is not an error — a new
#: deployment genuinely has no basis for calling a fact rare — but it changes
#: what the Don't-Send gate is deciding on, so `Selection` reports it rather
#: than letting the term quietly contribute nothing.
#:
#: 25 is a round number and is labelled as one. What it is chosen against is
#: the smallest corpus on which `log(N/n)` separates anything usefully: at
#: N = 25 a unique fact scores 1.0 and one shared with nine others scores 0.29,
#: which is a real spread; at N = 3 the whole range is three values.
IDF_MIN_CORPUS: Final = 25


def _idf(count: int, total: int) -> float:
    """`log(N / n)`, normalised into 0–1 by the corpus's own maximum.

    The maximum possible IDF on a corpus of `N` is `log(N)` — a fact true of
    exactly one company — so dividing by it makes the term comparable across
    corpus sizes. Without that, the same fact scores 0.6 on a 10,000-company
    corpus and 0.8 on a 150,000-company one, and `STRONG_RELEVANCE`-style
    absolute thresholds would silently drift as M1 ingests.

    On a corpus of one, `log(N)` is zero and the expression is undefined.
    Every fact scores 1.0 there rather than 0.0, and the difference matters:
    0.0 would make the specificity term *veto* every fact on a fresh
    deployment (the score is a product), so the Don't-Send gate would refuse
    every company until the corpus was large enough — a cold-start failure
    that looks exactly like a broken gate. 1.0 makes the term inert instead,
    the other three terms decide, and `Selection.specificity_measurable` says
    that is what happened.
    """
    if total < IDF_MIN_CORPUS:
        return 1.0
    n = max(1, min(count or 1, total))
    return min(1.0, math.log(total / n) / math.log(total))


def _recency(predicate: str, valid_from: Any, today: date) -> float:
    if predicate in DATELESS:
        return DATELESS_RECENCY
    if isinstance(valid_from, datetime):
        valid_from = valid_from.date()
    if not isinstance(valid_from, date):
        return DATELESS_RECENCY
    tau = TAU_DAYS.get(predicate, TAU_DEFAULT)
    age = max(0.0, float((today - valid_from).days))
    return math.exp(-age / tau)


def _provenance(source_kind: str | None, evidence_span: str) -> float:
    base = PROVENANCE.get(source_kind or "", PROVENANCE_DEFAULT)
    span = evidence_span or ""
    if _HOMEPAGE_HINTS.search(span):
        return base * HOMEPAGE_PENALTY
    if _DEEP_HINTS.search(span):
        return min(1.0, base * DEEP_PROVENANCE_BONUS)
    return base


#: Predicates whose `evidence_span` is a fixed-width window rather than a
#: sentence. `classify.classify` cuts sector evidence at forty characters
#: either side of the match, so the span starts and ends mid-word —
#: "rward-deployed engineers. Lab0 builds agentic systems that automate this
#: layer, compr" — and a composer handed that copies it.
WINDOWED: Final[frozenset[str]] = frozenset({"focus_sector"})

_SENTENCE_BREAK = re.compile(r"[.!?][\"”’)]*\s+")
_CLAUSE_BREAK = re.compile(r"[\"”’]?[,;:]\s+|[\"”’]\s+")


#: `classify.classify` cuts `blob[m.start() - 40 : m.end() + 40].strip()`
#: around the rule match. So a side with exactly 40 characters beyond the
#: match was cut mid-word or at a word's edge; 39 means the cut landed on a
#: space that `.strip()` removed, so it is mid-sentence but between words;
#: fewer means the window reached the end of the text and that side is whole.
_WINDOW: Final = 40

#: How a side of a window ends.
WHOLE, BETWEEN_WORDS, MID_WORD = 0, 1, 2


def _cut_sides(text: str) -> tuple[int, int]:
    """How `classify`'s window cut this span, on the left and on the right.

    Found by matching the classifier's own rules again: the first rule that
    matches the span is the one that placed the company (an earlier rule
    matching inside the span would have matched the whole text first). A span
    no rule matches came from somewhere else — a registry's sector column, a
    tag list — and is whole.
    """
    from margin.classify import RULES

    def side(extra: int) -> int:
        return MID_WORD if extra == _WINDOW else BETWEEN_WORDS if extra == _WINDOW - 1 else WHOLE

    for _path, pattern in RULES:
        m = pattern.search(text)
        if m is not None:
            return side(m.start()), side(len(text) - m.end())
    return WHOLE, WHOLE


_CONJUNCTION = re.compile(r"^(?:and|but|so|or|while|which)\s+")
_DANGLING = re.compile(
    r"(?:[\s,;:]+(?:and|or|for|of|to|in|on|at|with|by|from|the|a|an|&|such as))+\s*$",
    re.IGNORECASE,
)


def readable_window(span: str) -> str:
    """A window cut mid-word, trimmed to the whole words and sentences inside it.

    The ledger keeps the window as it was observed (it is the evidence, and
    G6 entails against it); this is only the text a letter is offered, and
    every word of it is still a substring of the evidence, so a sentence
    quoting it is entailed exactly as before. Only a side the window actually
    cut is trimmed (`_cut_sides`): a whole tagline with no full stop, "Battery
    Observability Platform for Electric Vehicles", keeps its last word, and a
    side cut between words loses no word. Measured on the dev database's 138
    sector spans: every output is a substring of its span. Falls back to the
    window itself when trimming would leave fewer than four words.
    """
    text = re.sub(r"\s+", " ", span or "").strip()
    if len(text.split(" ")) < 5:
        return text
    left, right = _cut_sides(text)
    out = text
    if left != WHOLE and out[:1].islower():
        # Starts mid-sentence: begin at the next sentence if there is one,
        # else after the partial first word.
        m = _SENTENCE_BREAK.search(out)
        rest = out[m.end() :] if m else ""
        if len(rest.split()) >= 4:
            out = rest
        elif left == MID_WORD:
            out = " ".join(out.split(" ")[1:])
        # "inute, and Cardboard's AI agent…": the conjunction that joined the
        # cut clause is not part of the next one.
        out = _CONJUNCTION.sub("", out)
        # Still mid-sentence: start after the first clause break, if it is
        # near the start, and without the conjunction that joined it.
        if out[:1].islower():
            m = _CLAUSE_BREAK.search(" ".join(out.split(" ")[:6]))
            if m:
                rest = _CONJUNCTION.sub("", out[m.end() :])
                if len(rest.split()) >= 4:
                    out = rest
    if right == MID_WORD and out[-1:] not in {".", "!", "?", '"', "”", "’", ")"}:
        # Ends mid-word: end at the last full sentence, else drop the partial
        # last word.
        ends = list(_SENTENCE_BREAK.finditer(out + " "))
        head = out[: ends[-1].start() + 1] if ends else ""
        out = head if len(head.split()) >= 4 else " ".join(out.split(" ")[:-1])
    # "…stablecoin platform for": a connector left dangling by a cut promises
    # a noun the window no longer has. Not only on a side `_cut_sides` saw
    # cut: no whole tagline ends in "with", and one span in the dev database
    # does, from a window whose rule matched twice.
    out = _DANGLING.sub("", out)
    out = out.strip(" ,;:-–—")
    return out if len(out.split()) >= 4 else text


def _same_words(text: str) -> str:
    """A fact's text reduced to its words, for spotting two that say one thing."""
    return " ".join(re.findall(r"[\w']+", text.casefold()))


def select(
    session: Session,
    *,
    facts: Sequence[dict[str, Any]],
    reasons: Sequence[rank.Reason] = (),
    never_mention: Sequence[str] = (),
    today: date | None = None,
    warrant_fact_ids: Sequence[str] = (),
    role_fit: Mapping[str, rank.RoleFit] | None = None,
) -> Selection:
    """Score every candidate fact, diversify, cap, and decide ② (docs/06).

    `reasons` are §7.7's, and they are where `relevance` comes from: a fact
    the ranker could write a sentence about is relevant to *this* sender, and
    a fact it could not is not. That is the load-bearing join between ranking
    and messaging that PLAN.md's second commitment asserts, made mechanical.

    `warrant_fact_ids` names facts the caller is writing *because of* —
    M9's referral is the only one — and `WARRANT_RELEVANCE` says what that
    does and why. A warrant that is in `never_mention` is still dropped: the
    user's blocklist outranks the reason for the letter, because a letter the
    sender would not have written is not improved by being warranted.

    `role_fit` is `rank.role_fits`: how each open role fits the sender. It
    changes no score, so no Don't-Send decision. It decides which of two facts
    of equal score is kept, which for a company's open roles, that all score
    alike, is which two roles the letter can be about.

    `never_mention` is `profile.constraints.never_mention`, applied **here**
    as well as in G1. docs/06 says it is "a hard blocklist checked in gate 1,
    not a prompt suggestion"; checking it at selection too means the forbidden
    fact is never in the prompt at all, which is a stronger guarantee than
    catching its output. G1 keeps its check, because a model can name an
    employer it was never handed.
    """
    today = today or datetime.now(UTC).date()
    index, total = specificity_index(session, facts)

    # `relevance` by fact: the best reason weight the ranker produced, floored
    # so that a fact with no reason is not multiplied to zero. A fact nobody
    # could write a sentence about is weak, not forbidden — the founder's own
    # open role is relevant whether or not the sender's résumé matches it.
    by_fact: dict[str, rank.Reason] = {}
    # The best reason about *this sender* (fit, warrant) for each fact, kept
    # apart from the best of all. Relevance is the best of all, as it was. But
    # a company's open roles share one receptivity reason that outweighs any
    # one role's fit, so keeping only the heaviest told the model, on the one
    # role that fit, "they have 4 open roles, among them a Lead Product
    # Designer and a Senior Product Manager", and never which role fit.
    own: dict[str, rank.Reason] = {}
    for reason in reasons:
        # One sentence can speak for several facts — a company's open roles
        # are one reason — and each of them is as relevant as it was alone.
        spoken = [(reason.fact_id, reason.weight), *reason.covers]
        for fact_id, weight in spoken:
            prior = by_fact.get(fact_id)
            if prior is None or weight > prior.weight:
                by_fact[fact_id] = dataclasses.replace(
                    reason, fact_id=fact_id, weight=weight, covers=()
                )
            if reason.axis in SENDER_AXES:
                mine = own.get(fact_id)
                if mine is None or weight > mine.weight:
                    own[fact_id] = dataclasses.replace(
                        reason, fact_id=fact_id, weight=weight, covers=()
                    )
    fits_by_role = dict(role_fit or {})

    banned = [b.strip().casefold() for b in never_mention if b and b.strip()]
    warrants = {w for w in warrant_fact_ids if w}

    scored: list[Candidate] = []
    for fact in facts:
        # "Not currently hiring" is true and citable, and still not a reason
        # to write: put in a letter it reads as the opposite. See `rank.affirms`.
        if not rank.affirms(fact["predicate"], fact.get("object_json")):
            continue
        object_text = (fact.get("evidence_span") or "").strip() or rank._object_text(
            fact["predicate"], fact.get("object_json")
        )
        if fact["predicate"] in WINDOWED:
            object_text = readable_window(object_text)
        haystack = f"{object_text} {rank._object_text(fact['predicate'], fact.get('object_json'))}".casefold()
        hit = next((b for b in banned if b in haystack), None)
        # Not `reason`: that name is the loop variable above, typed
        # `rank.Reason`, and reusing it here for an optional made the two
        # meanings share one declaration.
        best_reason = by_fact.get(fact["fact_id"])
        own_reason = own.get(fact["fact_id"])
        role = fits_by_role.get(fact["fact_id"])
        # What the model reads as `why_it_matters`: the sentence about this
        # sender when there is one, else the strongest reason of any kind.
        said_why = (
            own_reason.text
            if own_reason
            else (role.sentence if role is not None and role.fits else None)
            or (best_reason.text if best_reason else None)
        )
        candidate = Candidate(
            fact_id=fact["fact_id"],
            predicate=fact["predicate"],
            object_text=object_text[:400],
            source_url=fact.get("source_url"),
            source_kind=fact.get("source_kind"),
            evidence_span=fact.get("evidence_span") or "",
            valid_from=(
                fact["valid_from"].date()
                if isinstance(fact.get("valid_from"), datetime)
                else fact.get("valid_from")
            ),
            relevance=(
                WARRANT_RELEVANCE
                if fact["fact_id"] in warrants
                else round(
                    RELEVANCE_WITH_REASON + RELEVANCE_REASON_RANGE * min(1.0, best_reason.weight),
                    4,
                )
                if best_reason
                else RELEVANCE_WITHOUT_REASON
            ),
            specificity=_idf(
                index.get((fact["predicate"], _canonical(fact.get("object_json"))), 1), total
            ),
            recency=_recency(fact["predicate"], fact.get("valid_from"), today),
            provenance=_provenance(fact.get("source_kind"), fact.get("evidence_span") or ""),
            reason=said_why,
            dropped_for=f"never_mention:{hit}" if hit else None,
            fits=own_reason is not None or (role is not None and role.fits),
            fit=(
                2.0 + own_reason.weight
                if own_reason is not None
                else (role.order if role is not None else 0.0)
            ),
        )
        scored.append(candidate)

    usable = [c for c in scored if c.dropped_for is None]
    specificities = [c.specificity for c in usable]
    cut = median(specificities) if specificities else 0.0

    # `strong` is docs/06's definition with one correction: relevance > 0.5
    # and specificity **at or above** the median rather than above it. The
    # median is of the *candidate* set, so it is a within-company comparison —
    # "this is one of the more specific things known about them" — which is the
    # question that matters when deciding whether there is anything to say.
    #
    # **Why `>=` and not docs/06's `>`.** A strict comparison breaks on the
    # case this product is built for. When most of what is known about a
    # company is unique to it — a changelog entry, two job titles, nobody
    # else's — every candidate's IDF saturates at the corpus maximum, the
    # median *is* the maximum, and `specificity > median` is true of nothing.
    # The Don't-Send gate would then refuse the companies with the most
    # specific evidence in the corpus, which is the exact inverse of its
    # purpose. This is the same class of defect §7.9 records twice — G3's
    # coefficient of variation over a single sentence, G4's "per 100 words,
    # below 0.12" — a threshold written for a distribution that the real data
    # does not always have.
    marked: list[Candidate] = []
    for c in scored:
        marked.append(
            dataclasses.replace(
                c,
                strong=(
                    c.dropped_for is None
                    and (
                        # A warrant is strong by construction. It is also
                        # exempt from the specificity median, and that is not
                        # a convenience: a referral is unique to one pairing
                        # by definition, so its IDF is the corpus maximum and
                        # comparing it against the median of facts about a
                        # *company* is comparing two different populations.
                        c.fact_id in warrants
                        or (c.relevance > STRONG_RELEVANCE and c.specificity >= cut)
                    )
                ),
            )
        )

    # Ties go to the fact that fits the sender (`fit`), and only then to the
    # stable order. Without `fit`, ties went to `fact_id`, a hash: which two of
    # a company's roles a letter could be about was a coin toss.
    ranked = sorted(
        (c for c in marked if c.dropped_for is None),
        key=lambda c: (-c.score, -c.fit, c.predicate, c.fact_id),
    )
    per_predicate: dict[str, int] = {}
    chosen: list[Candidate] = []
    rejected: list[Candidate] = []
    said: set[str] = set()
    for c in ranked:
        # Two facts that read the same say one thing. A source that files its
        # tagline under two predicates (YC's one-liner is both what the company
        # "describes itself as" and the span its sector was classified from)
        # would otherwise spend two of the letter's few slots, and count twice
        # toward the strong-fact floor, on one sentence.
        words = _same_words(c.object_text)
        if words and words in said:
            rejected.append(dataclasses.replace(c, dropped_for="same_text"))
            continue
        if len(chosen) >= MAX_FACTS:
            rejected.append(dataclasses.replace(c, dropped_for="max_facts"))
            continue
        used = per_predicate.get(c.predicate, 0)
        if used >= MAX_PER_PREDICATE:
            rejected.append(dataclasses.replace(c, dropped_for="max_per_predicate"))
            continue
        per_predicate[c.predicate] = used + 1
        if words:
            said.add(words)
        chosen.append(dataclasses.replace(c, selected=True))

    banned_out = [c for c in marked if c.dropped_for is not None]
    strong = sum(1 for c in chosen if c.strong)

    warranted = any(c.fact_id in warrants for c in chosen)

    refusal: str | None = None
    if strong < MIN_STRONG_FACTS and not warranted:
        refusal = (
            f"{strong} fact(s) clear the strong bar (relevance > {STRONG_RELEVANCE} "
            f"and specificity >= {cut:.3f}); {MIN_STRONG_FACTS} are needed. "
            "Nothing here is worth a letter yet."
        )

    considered = tuple(
        sorted(
            [*chosen, *rejected, *banned_out],
            key=lambda c: (not c.selected, -c.score, c.fact_id),
        )
    )
    return Selection(
        chosen=tuple(chosen),
        considered=considered,
        sendable=refusal is None,
        refusal=refusal,
        specificity_median=cut,
        strong_count=strong,
        corpus_size=total,
        warranted=warranted,
    )
