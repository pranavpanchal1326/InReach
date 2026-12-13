"""§11.4's seven classes — headers before prose, with an abstention.

| Class | Action (§11.4) |
|---|---|
| `interested` | top of the inbox view, suggest the next step |
| `not_now` | extract any stated timeframe → snooze and resurface |
| `referral` | **extract the referred person** → `replies.referral` |
| `wrong_person` | correct the `affiliation`, re-target within the company |
| `rejection` | close, suppress follow-up, record as a negative label |
| `auto_reply` | ignore entirely — **an out-of-office is not engagement** |
| `unsubscribe` | immediate `suppression` write, hard stop |

Plus `bounce` and `unclear`, which migration 0010 argues for.

## The one deviation from §11.4, stated plainly

§11.4 says classification is "a local model, few-shot, over the reply body".
**This module reads the headers first, and no configuration can turn that
off.** The reason is §11.4's own:

> Counting an out-of-office as a reply corrupts every downstream metric and
> every fitted prior in §7.13.

RFC 3834 exists precisely so that a program does not have to guess at this.
`Auto-Submitted: auto-replied` is a machine-readable assertion by the sending
system that no human composed the message; `Precedence: bulk`,
`X-Autoreply` and Microsoft's `X-Auto-Response-Suppress` say versions of the
same thing. A model reading the prose of an out-of-office in Hindi, or one
whose only content is a calendar date, is guessing at something it was told.
G7 — "non-English content" — is open, and the headers are the one part of this
classifier that does not care.

So: `from_headers` is evidence and runs first; the configured classifier reads
what is left; `classify` composes them. The ordering is asserted by a test,
because an ordering that exists only in a docstring is an ordering that a
later refactor reverses.

## The second deviation, and it points the other way

`unsubscribe` is checked **before** the confidence floor, and on a deliberately
generous pattern set. §11.4:

> `unsubscribe` detected in free text catches what `List-Unsubscribe` misses,
> because most people do not click a header — they reply *"please remove me"*,
> and a system that only honours the machine-readable path has effectively
> ignored them.

The two error directions are not symmetric. A false `unsubscribe` costs one
suppression row and one conversation that should have continued — recoverable,
visible, and the user can see exactly which row and why. A missed one is a
letter to somebody who asked, in writing, to be left alone. §9.6 does not
describe that as a metric.

## G23, which this module does not close

> **G23** Reply classification accuracy unknown. **Open.** §11.4's seven
> classes are specified with no eval set. `auto_reply` is the one that must not
> be wrong … Needs ~200 labelled replies, which do not exist until M9 has run.

They do not exist after M9 has run either. What M9 can do, and does, is make
the eval *possible*: every verdict is stored with the classifier that produced
it, its confidence and the rule that fired (`Label.why`), so a labelled set
drawn from real replies later can be scored against the decisions as they were
actually made. No accuracy figure is reported here, and `lexical`'s rule table
is not an accuracy claim — it is a list of the phrases somebody thought of.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import re
import urllib.error
import urllib.request
from typing import Any, Final, Protocol

from margin.replies.inbox import Inbound

log = logging.getLogger("margin.replies.classify")

#: Migration 0010's nine, in §11.4's order with the two abstentions last.
CLASSES: Final[tuple[str, ...]] = (
    "interested",
    "not_now",
    "referral",
    "wrong_person",
    "rejection",
    "auto_reply",
    "unsubscribe",
    "bounce",
    "unclear",
)

#: Classes that do **not** count as engagement. §11.9's reply rate, §7.13's
#: priors and the follow-up scheduler all read this one constant rather than
#: each spelling the list out — three copies of this list is three chances for
#: an out-of-office to be counted somewhere.
NOT_ENGAGEMENT: Final[frozenset[str]] = frozenset({"auto_reply", "bounce"})


@dataclasses.dataclass(frozen=True, slots=True)
class Label:
    """One verdict, with the evidence for it.

    `why` is stored nowhere and reported everywhere: it goes into the handler's
    summary, the drill's JSON and the thread view's detail. `classifier` and
    `confidence` are the two that reach `message`, because those are what a
    later eval needs (G23).
    """

    klass: str
    confidence: float
    classifier: str
    why: str
    #: Anything the class-specific action needs and the classifier happened to
    #: see — `not_now`'s stated timeframe, `referral`'s candidate name.
    extracted: dict[str, Any] = dataclasses.field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.klass not in CLASSES:
            raise ValueError(f"{self.klass!r} is not one of §11.4's classes: {CLASSES}")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence out of range: {self.confidence}")

    @property
    def engagement(self) -> bool:
        return self.klass not in NOT_ENGAGEMENT and self.klass != "unclear"

    def as_dict(self) -> dict[str, Any]:
        return {
            "class": self.klass,
            "confidence": round(self.confidence, 3),
            "classifier": self.classifier,
            "why": self.why,
            "extracted": self.extracted,
            "engagement": self.engagement,
        }


class Classifier(Protocol):
    name: str

    def label(self, *, body: str, subject: str | None) -> Label: ...


# ════════════════════════════════════════════════════════════════════════
# 1 — the headers. Evidence, not inference.
# ════════════════════════════════════════════════════════════════════════

#: `Auto-Submitted` values that are **not** an auto-reply. RFC 3834 §5:
#: `auto-submitted: no` is the explicit statement that a human wrote it, and a
#: message carrying it must not be treated as automatic merely for having the
#: header at all.
_AUTO_SUBMITTED_HUMAN: Final[frozenset[str]] = frozenset({"no"})

_DSN_CONTENT_TYPES: Final[tuple[str, ...]] = (
    "multipart/report",
    "message/delivery-status",
)


def from_headers(inbound: Inbound) -> Label | None:
    """A verdict the headers establish, or `None` to go on to the prose.

    Confidence is 0.99 and not 1.0 for a stateable reason: a sender *can* set
    `Auto-Submitted` wrongly, and a system that reports certainty it does not
    have teaches its reader to ignore the number. It is never 1.0 anywhere in
    this module.
    """
    headers = {k.lower(): v for k, v in (inbound.headers or {}).items()}

    # ── a delivery status notification ──────────────────────────────────
    # Checked before the auto-reply rules: a DSN is also machine-generated,
    # and `bounce` is the more specific and more actionable of the two. §7.10's
    # taxonomy is fed from here, so mislabelling one as `auto_reply` would lose
    # a pattern-table decrement.
    content_type = (headers.get("content-type") or "").lower()
    if any(kind in content_type for kind in _DSN_CONTENT_TYPES):
        return Label(
            klass="bounce",
            confidence=0.99,
            classifier="headers",
            why=f"Content-Type names a delivery report: {content_type[:120]}",
        )
    if headers.get("x-failed-recipients"):
        return Label(
            klass="bounce",
            confidence=0.95,
            classifier="headers",
            why="X-Failed-Recipients is present",
            extracted={"failed_recipients": headers["x-failed-recipients"][:200]},
        )

    # ── RFC 3834, then the pre-standard spellings ───────────────────────
    auto_submitted = (headers.get("auto-submitted") or "").strip().lower()
    if auto_submitted and auto_submitted.split(";")[0].strip() not in _AUTO_SUBMITTED_HUMAN:
        return Label(
            klass="auto_reply",
            confidence=0.99,
            classifier="headers",
            why=f"RFC 3834 Auto-Submitted: {auto_submitted[:80]}",
        )
    for name in ("x-autoreply", "x-autorespond"):
        if headers.get(name):
            return Label(
                klass="auto_reply",
                confidence=0.95,
                classifier="headers",
                why=f"{name} is present",
            )
    suppress = (headers.get("x-auto-response-suppress") or "").strip()
    if suppress:
        # Exchange sets this *on* an automatic reply to stop further ones.
        return Label(
            klass="auto_reply",
            confidence=0.90,
            classifier="headers",
            why=f"X-Auto-Response-Suppress: {suppress[:80]}",
        )
    precedence = (headers.get("precedence") or "").strip().lower()
    if precedence in ("bulk", "auto_reply", "junk", "list"):
        return Label(
            klass="auto_reply",
            confidence=0.85,
            classifier="headers",
            why=f"Precedence: {precedence}",
        )
    return None


# ════════════════════════════════════════════════════════════════════════
# 2 — the prose. The default is transparent and offline.
# ════════════════════════════════════════════════════════════════════════

#: How much of the body is read. A reply's content is at the top; below it is
#: the quoted letter we sent, whose own phrases would classify every reply as
#: whatever our letter asked for. `_strip_quotes` removes what it can and this
#: bounds what it cannot.
READ_CHARS: Final = 1_200

_QUOTE_MARKERS: Final[tuple[str, ...]] = (
    "\n>",
    "\n-----original message-----",
    "\n________________________________",
    "\nfrom:",
    "\non wrote:",
    "\n--\n",
    "\nsent from my",
)

_ON_WROTE = re.compile(r"\n\s*on .{0,120}\b(?:wrote|schrieb|a écrit)\s*:", re.IGNORECASE)


def strip_quotes(body: str) -> str:
    """What the person typed, as far as that can be told from plain text.

    Not reliable, and it does not have to be: every rule below is a positive
    pattern, so the cost of leaving quoted text in is a phrase from *our own
    letter* matching a rule. The cost of cutting too much is a lost reply, so
    this errs toward cutting little and `READ_CHARS` catches the rest.
    """
    text = (body or "").replace("\r\n", "\n")
    cut = len(text)
    match = _ON_WROTE.search(text)
    if match:
        cut = min(cut, match.start())
    lowered = text.lower()
    for marker in _QUOTE_MARKERS:
        found = lowered.find(marker)
        if found > 0:
            cut = min(cut, found)
    return text[:cut].strip()


#: The rule table: `(class, weight, patterns)`, checked **in this order**,
#: and the order is itself part of the design — see the two comments inside
#: it.
#:
#: Every entry is a phrase somebody thought of, which is the honest
#: description of a lexical classifier and the reason G23 stays open. They
#: are regular expressions over the de-quoted body, case-insensitive, and
#: word-bounded where a substring would be wrong — `\bnot interested\b` and
#: not `interested`, which would otherwise read a rejection as a yes.

_RULES: Final[list[tuple[str, float, tuple[str, ...]]]] = [
    # ── unsubscribe. First, and on a generous pattern set (see the module
    #    docstring). "Remove me", however it is phrased, is the one message
    #    this system must never miss.
    (
        "unsubscribe",
        0.95,
        (
            r"\bunsubscrib\w*",
            r"\b(?:please\s+)?(?:remove|delete|take)\s+(?:me|us|my\s+\w+|this\s+\w+)\s*(?:from|off)\b",
            r"\bremove\s+me\b",
            r"\bopt(?:ing)?\s*-?\s*out\b",
            r"\bstop\s+(?:emailing|contacting|messaging|mailing)\b",
            r"\bdo\s+not\s+(?:email|contact|write|message)\s+(?:me|us)\b",
            r"\bdon'?t\s+(?:email|contact|write|message)\s+(?:me|us)\b",
            r"\btake\s+me\s+off\b",
            r"\bno\s+(?:further|more)\s+(?:emails?|messages?|contact)\b",
        ),
    ),
    # ── referral. Before `wrong_person`, because "I'm not the right person —
    #    talk to Ananya" is both, and the referral is the actionable half:
    #    §11.4's chain re-targets within the company either way, and only the
    #    referral names who to.
    (
        "referral",
        0.85,
        (
            r"\b(?:talk|speak|reach\s+out|write|connect)\s+(?:to|with)\b",
            r"\byou\s+(?:should|could|might\s+want\s+to)\s+(?:talk|speak|contact|email|ask)\b",
            r"\b(?:cc|copying|looping|adding)\b.{0,30}\bin\b",
            r"\bintroduc\w+\s+you\s+to\b",
            r"\bbest\s+person\s+(?:to|for|would)\b",
            r"\bforward(?:ing|ed)?\s+(?:this|your\s+\w+)\s+to\b",
            r"\bhanding\s+(?:this|you)\s+(?:over\s+)?to\b",
            r"\bis\s+the\s+(?:right|better)\s+person\b",
        ),
    ),
    (
        "wrong_person",
        0.80,
        (
            r"\bi'?m\s+not\s+the\s+(?:right|best)\s+person\b",
            r"\bnot\s+(?:my|really\s+my)\s+(?:area|remit|team|department|call)\b",
            r"\bi\s+no\s+longer\s+(?:work|am)\s+(?:at|with|here)\b",
            r"\bi\s+(?:have\s+)?(?:left|moved\s+on\s+from)\b",
            r"\bwrong\s+(?:person|address|team|department)\b",
            r"\bthis\s+isn'?t\s+(?:my|for\s+me)\b",
        ),
    ),
    # ── interested. Deliberately narrow: a polite acknowledgement is not a
    #    yes, and §11.9's north star is "replies per user per week" — a metric
    #    that rewards optimism in this rule is a metric that reads better than
    #    the product performs.
    (
        "interested",
        0.80,
        (
            r"\b(?:happy|glad|keen)\s+to\s+(?:chat|talk|meet|connect|jump\s+on)\b",
            r"\b(?:let'?s|shall\s+we)\s+(?:set\s+up|schedule|find|book|do)\b",
            r"\b(?:send|share)\s+(?:over\s+)?(?:your|me)\s+(?:cv|resume|portfolio|deck|times?|availability)\b",
            r"\bwhat'?s\s+your\s+availability\b",
            r"\b(?:does|would)\s+\w+day\s+(?:work|suit)\b",
            r"\b(?:sounds|this\s+sounds)\s+(?:interesting|great|good)\b",
            r"\b(?:i'?d|we'?d)\s+(?:be\s+)?(?:like|love|interested)\b",
            r"\bcalendar\s+link\b",
            r"\bbook\s+(?:a|some)\s+time\b",
        ),
    ),
    (
        "not_now",
        0.75,
        (
            r"\b(?:not|nothing)\s+(?:right\s+now|at\s+the\s+moment|currently|for\s+now)\b",
            r"\bcircle\s+back\b",
            r"\b(?:check|ping|reach\s+out|follow\s+up|touch\s+base)\s+(?:back\s+)?(?:with\s+\w+\s+)?in\s+(?:a|\d+)\b",
            r"\b(?:revisit|reconsider)\s+(?:this\s+)?in\b",
            r"\bnot\s+hiring\s+(?:right\s+now|at\s+the\s+moment|currently)\b",
            r"\bkeep\s+(?:you|your\s+\w+)\s+on\s+file\b",
            r"\b(?:next|later\s+this)\s+(?:quarter|month|year)\b",
            r"\bafter\s+(?:the\s+)?(?:funding|round|launch|holidays)\b",
        ),
    ),
    (
        "rejection",
        0.75,
        (
            r"\bnot\s+interested\b",
            r"\bwe'?(?:re|ll)\s+(?:pass|passing)\b",
            r"\bno\s+thank\s*(?:s|you)\b",
            r"\b(?:we|i)\s+(?:are|am)\s+not\s+looking\b",
            r"\bno\s+(?:open|current)\s+(?:roles?|positions?|openings?)\b",
            r"\bdon'?t\s+(?:have|see)\s+(?:a|any)\s+(?:fit|need|role)\b",
            r"\bnot\s+a\s+(?:fit|match)\b",
            r"\bwe'?ve\s+(?:decided|gone)\s+(?:not\s+to|with|in)\b",
        ),
    ),
    # ── auto_reply, as prose. The headers are the real test (`from_headers`);
    #    this is for the senders that set none of them, which is most of the
    #    small-business mail servers in India.
    (
        "auto_reply",
        0.70,
        (
            r"\bout\s+of\s+(?:the\s+)?office\b",
            r"\bon\s+(?:annual\s+)?leave\b",
            r"\bon\s+(?:vacation|holiday|maternity|paternity|sabbatical)\b",
            r"\bauto(?:matic|mated)?[\s-]*(?:reply|response|responder)\b",
            r"\bi\s+am\s+currently\s+(?:away|travelling|traveling)\b",
            r"\bwill\s+(?:be\s+)?(?:back|return(?:ing)?)\s+(?:on|after|to\s+the\s+office)\b",
            r"\bthis\s+is\s+an\s+automated\b",
            r"\bduring\s+this\s+(?:time|period),?\s+please\s+contact\b",
        ),
    ),
]

#: §11.4's `not_now` action is "extract any stated timeframe". These are the
#: shapes a person actually writes, and an unmatched `not_now` snoozes for
#: `DEFAULT_SNOOZE_DAYS` rather than staying open — see `actions.snooze`.
_TIMEFRAME = re.compile(
    r"\b(?:in|after|for)\s+(?:(?P<n>\d{1,2})|(?P<word>a|an|one|two|three|four|six|twelve))\s+"
    r"(?P<unit>day|days|week|weeks|month|months|quarter|quarters|year|years)\b",
    re.IGNORECASE,
)

_WORD_NUMBERS: Final[dict[str, int]] = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "six": 6, "twelve": 12,
}

_UNIT_DAYS: Final[dict[str, int]] = {
    "day": 1, "week": 7, "month": 30, "quarter": 91, "year": 365,
}


def timeframe_days(body: str) -> int | None:
    """The stated timeframe in days, or `None`. §11.4's `not_now` extraction.

    Deliberately crude — "a month" is 30 days, not a calendar month — because
    the output is a snooze date, and a snooze that is three days out of place
    is a snooze. A date library here would be precision about the wrong thing.
    """
    match = _TIMEFRAME.search(body or "")
    if not match:
        return None
    count = (
        int(match.group("n"))
        if match.group("n")
        else _WORD_NUMBERS.get((match.group("word") or "").lower(), 1)
    )
    unit = (match.group("unit") or "").lower().rstrip("s")
    days = _UNIT_DAYS.get(unit)
    if days is None:  # pragma: no cover - the pattern cannot produce one
        return None
    # Capped: "check back in five years" is a rejection wearing a timeframe,
    # and a row that resurfaces in 2031 is a row nobody ever sees again.
    return min(count * days, 365)


class Lexical:
    """The shipped default: `_RULES`, in order, with an abstention.

    Not a mock. Every verdict names the rule that fired, the rules are data in
    one list, and a phrase it has no pattern for returns `unclear` rather than
    the nearest guess. The classifier it is standing in for is §11.4's few-shot
    local model, and the difference between them is measured by nothing,
    because G23 has no labelled set.

    **Scoring.** The first class whose patterns match wins, at its own weight,
    plus 0.05 per additional distinct pattern of that class up to 0.95 — so
    "not interested, and please remove me" is `unsubscribe` (checked first and
    weighted highest) and "happy to chat, happy to meet" is more confidently
    `interested` than one phrase alone. A single weak match stays near its
    weight, which is where the confidence floor can reach it.
    """

    name = "lexical"

    def label(self, *, body: str, subject: str | None) -> Label:
        text = strip_quotes(body)[:READ_CHARS]
        # The subject is read for `auto_reply` and nothing else. "Out of
        # Office: Re: your note" is the one case where the subject carries the
        # class and the body may be empty or a date — and §11.4's prohibition
        # is on *threading* by subject, which this is not.
        haystacks = [text]
        if subject:
            haystacks.append(subject)

        for klass, weight, patterns in _RULES:
            hits = [
                p
                for p in patterns
                if any(re.search(p, h, re.IGNORECASE) for h in (haystacks if klass == "auto_reply" else [text]))
            ]
            if not hits:
                continue
            confidence = min(0.95, weight + 0.05 * (len(hits) - 1))
            extracted: dict[str, Any] = {"rules": hits[:4]}
            if klass == "not_now":
                days = timeframe_days(text)
                if days is not None:
                    extracted["timeframe_days"] = days
            return Label(
                klass=klass,
                confidence=confidence,
                classifier=self.name,
                why=f"{len(hits)} lexical rule(s) for {klass}: {hits[0]}",
                extracted=extracted,
            )

        return Label(
            klass="unclear",
            confidence=0.0,
            classifier=self.name,
            why=(
                "no rule matched the first "
                f"{min(len(text), READ_CHARS)} characters of the de-quoted body"
            ),
            extracted={"read_chars": min(len(text), READ_CHARS)},
        )


# ════════════════════════════════════════════════════════════════════════
# 3 — §11.4's local model, behind the same protocol
# ════════════════════════════════════════════════════════════════════════

_SYSTEM = (
    "You classify one reply to a cold outreach email into exactly one class. "
    "Answer with JSON only: {\"class\": <one of " + ", ".join(CLASSES) + ">, "
    "\"confidence\": <0 to 1>, \"why\": <one short clause>}. "
    "Use `unclear` when the reply does not clearly belong to any class — that "
    "is a correct answer, not a failure. `auto_reply` is an out-of-office or "
    "any machine-generated acknowledgement. `referral` is a reply that names "
    "somebody else to contact. `unsubscribe` is any request to stop being "
    "emailed, however politely phrased."
)

#: Few-shot, as §11.4 asks. Four, one per class most likely to be confused
#: with another, and each is written the way a person writes rather than the
#: way a prompt engineer does.
_SHOTS: Final[tuple[tuple[str, str], ...]] = (
    (
        "Thanks for reaching out. I'm not the right person for this — Ananya "
        "runs platform, you should talk to her.",
        "referral",
    ),
    (
        "I am out of the office until 14 January with limited access to email. "
        "For urgent matters please contact ops@example.com.",
        "auto_reply",
    ),
    ("Not hiring right now, but check back in a couple of months.", "not_now"),
    ("Please remove me from your list.", "unsubscribe"),
)


class _HttpClassifier:
    """Shared body of the two hosted classifiers, mirroring `compose._HttpComposer`.

    A JSON object is asked for and the answer is *validated*, not trusted: a
    class outside `CLASSES`, a confidence outside 0–1 or an unparseable body
    all become `unclear` with the provider's answer in `why`. A classifier that
    crashed the tick on a malformed completion would make the reply loop as
    reliable as the model's worst day.
    """

    name = "http"
    url = ""
    model = ""
    timeout = 20.0

    def _headers(self) -> dict[str, str]:
        return {"Content-Type": "application/json"}

    def _payload(self, body: str, subject: str | None) -> dict[str, Any]:
        raise NotImplementedError

    def _extract(self, payload: dict[str, Any]) -> str:
        raise NotImplementedError

    def label(self, *, body: str, subject: str | None) -> Label:
        text = strip_quotes(body)[:READ_CHARS]
        request = urllib.request.Request(  # noqa: S310 - configured https URL
            self.url,
            data=json.dumps(self._payload(text, subject)).encode(),
            headers=self._headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310
                payload = json.loads(response.read().decode() or "{}")
            raw = self._extract(payload)
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as exc:
            # Not raised: a provider outage must not fail the work item, or a
            # morning of replies lands in `failed` and nobody reads them. The
            # message stays `unclear`, which is the state a person triages.
            log.warning("reply classifier unavailable", extra={"error": str(exc)})
            return Label(
                klass="unclear",
                confidence=0.0,
                classifier=self.name,
                why=f"the classifier could not be reached: {exc}",
            )
        return _parse(raw, classifier=self.name)


def _parse(raw: str, *, classifier: str) -> Label:
    """A model's answer -> a `Label`, or `unclear` with the answer kept."""
    start, end = raw.find("{"), raw.rfind("}")
    if start >= 0 and end > start:
        try:
            payload = json.loads(raw[start : end + 1])
        except json.JSONDecodeError:
            payload = {}
    else:
        payload = {}
    klass = str(payload.get("class") or "").strip().lower()
    if klass not in CLASSES:
        return Label(
            klass="unclear",
            confidence=0.0,
            classifier=classifier,
            why=f"the model answered with {klass or 'nothing'!r}, which is not a class",
            extracted={"raw": raw[:300]},
        )
    try:
        confidence = float(payload.get("confidence", 0.5))
    except (TypeError, ValueError):
        confidence = 0.5
    return Label(
        klass=klass,
        confidence=min(1.0, max(0.0, confidence)),
        classifier=classifier,
        why=str(payload.get("why") or "")[:200] or "the model gave no reason",
        extracted=(
            {"timeframe_days": timeframe_days(raw)} if klass == "not_now" and timeframe_days(raw) else {}
        ),
    )


class GroqClassifier(_HttpClassifier):
    """The same endpoint `compose.GroqComposer` uses, and the same key.

    The URL and the environment variable are imported from `generate.compose`
    rather than restated: two spellings of one provider's endpoint is how one
    of them ends up stale. §7.8's token budget is shared with it too — a
    classification is ~200 tokens against the same 200k/day ceiling, which is
    why `lexical` and not this is the default (`config.reply_classifier`).
    """

    def __init__(self, model: str = "llama-3.3-70b-versatile") -> None:
        import os

        from margin.generate.compose import GROQ_KEY_ENV, GROQ_URL

        key = os.environ.get(GROQ_KEY_ENV, "").strip()
        if not key:
            raise RuntimeError(
                f"{GROQ_KEY_ENV} is not set. §11.4 specifies a local model; set "
                "REPLY_CLASSIFIER=lexical or REPLY_CLASSIFIER=ollama."
            )
        self.url = GROQ_URL
        self._key = key
        self.model = model
        self.name = f"groq/{model}"

    def _headers(self) -> dict[str, str]:
        return {"Content-Type": "application/json", "Authorization": f"Bearer {self._key}"}

    def _payload(self, body: str, subject: str | None) -> dict[str, Any]:
        messages: list[dict[str, str]] = [{"role": "system", "content": _SYSTEM}]
        for shot, answer in _SHOTS:
            messages.append({"role": "user", "content": shot})
            messages.append({"role": "assistant", "content": json.dumps({"class": answer, "confidence": 0.9, "why": "example"})})
        messages.append({"role": "user", "content": f"Subject: {subject or '(none)'}\n\n{body}"})
        return {
            "model": self.model,
            "messages": messages,
            "temperature": 0.0,
            "max_tokens": 120,
            "response_format": {"type": "json_object"},
        }

    def _extract(self, payload: dict[str, Any]) -> str:
        return str(payload["choices"][0]["message"]["content"])


class OllamaClassifier(_HttpClassifier):
    """§11.4's "local model", and the one `docs/22` F17 recommends as default.

    Same endpoint as `compose.OllamaComposer`, for the same reason the Groq one
    shares its URL. Costs latency rather than correctness, which is F17's whole
    argument, and costs no token budget at all — so this, not `groq`, is what
    §11.4's sentence actually asks for.
    """

    def __init__(self, model: str | None = None) -> None:
        import os

        from margin.generate.compose import (
            OLLAMA_MODEL_DEFAULT,
            OLLAMA_MODEL_ENV,
            OLLAMA_URL_DEFAULT,
            OLLAMA_URL_ENV,
        )

        self.url = os.environ.get(OLLAMA_URL_ENV, "").strip() or OLLAMA_URL_DEFAULT
        model = model or os.environ.get(OLLAMA_MODEL_ENV, "").strip() or OLLAMA_MODEL_DEFAULT
        self.model = model
        self.name = f"ollama/{model}"

    def _payload(self, body: str, subject: str | None) -> dict[str, Any]:
        messages: list[dict[str, str]] = [{"role": "system", "content": _SYSTEM}]
        for shot, answer in _SHOTS:
            messages.append({"role": "user", "content": shot})
            messages.append({"role": "assistant", "content": json.dumps({"class": answer, "confidence": 0.9, "why": "example"})})
        messages.append({"role": "user", "content": f"Subject: {subject or '(none)'}\n\n{body}"})
        return {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.0},
        }

    def _extract(self, payload: dict[str, Any]) -> str:
        return str((payload.get("message") or {}).get("content") or "")


_classifier: Classifier | None = None


def classifier() -> Classifier:
    """The configured prose classifier. Cached, and it holds no credential
    beyond what `settings()` already holds."""
    global _classifier
    if _classifier is not None:
        return _classifier
    from margin.config import settings

    choice = settings().reply_classifier.strip().lower()
    if choice == "lexical":
        _classifier = Lexical()
    elif choice == "groq":
        _classifier = GroqClassifier()
    elif choice == "ollama":
        _classifier = OllamaClassifier()
    else:
        raise RuntimeError(
            f"REPLY_CLASSIFIER={choice!r} is not a classifier; "
            "'lexical', 'groq' or 'ollama'."
        )
    return _classifier


def reset_classifier() -> None:
    """Drop the cached classifier. For tests that change the setting."""
    global _classifier
    _classifier = None


# ════════════════════════════════════════════════════════════════════════
# the composition — the ordering this module is about
# ════════════════════════════════════════════════════════════════════════


def classify(inbound: Inbound, *, floor: float | None = None) -> Label:
    """§11.4's classification: headers, then prose, then the floor.

    1. `from_headers` — if the headers establish it, that is the answer. No
       model is consulted, and no configuration can skip this step.
    2. the configured classifier reads the de-quoted body.
    3. the confidence floor turns a weak verdict into `unclear`, **except**
       `unsubscribe`, which §11.5 requires be honoured on a weaker signal than
       anything else would act on.
    """
    from_header = from_headers(inbound)
    if from_header is not None:
        return from_header

    label = classifier().label(body=inbound.body_text, subject=inbound.subject)
    if label.klass in ("unclear", "unsubscribe"):
        return label

    if floor is None:
        from margin.config import settings

        floor = settings().reply_confidence_floor
    if label.confidence < floor:
        return Label(
            klass="unclear",
            confidence=label.confidence,
            classifier=label.classifier,
            why=(
                f"{label.klass} at {label.confidence:.2f} is below the floor of "
                f"{floor:.2f}; a person decides. ({label.why})"
            ),
            extracted={"withheld_class": label.klass, **label.extracted},
        )
    return label
