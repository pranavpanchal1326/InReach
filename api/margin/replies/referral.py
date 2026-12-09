"""Referral chaining — §11.4's "highest-value event in cold outreach".

> *"I'm not the right person — talk to Ananya, she runs platform."*
>
> This is the best outcome short of a yes, and the category does nothing with
> it. Here it becomes data: extract the name and role hint → resolve or create
> a `person` → create an `affiliation` to the same company → write an
> `outreach_event(type='referral')` edge → generate a draft **whose warrant is
> the referral itself**. *"Rohan suggested I write to you"* is not cold
> outreach at all, and it sits in a different reply-rate class entirely.

Six writes and one queue row, in `chain`. Every one of them is reversible by
deleting rows; none of them sends anything.

## The extraction is conservative, and the asymmetry says why

A missed referral costs one letter that would have been better than average. A
**wrong** one puts a person who does not exist, or a word that is not a name,
into the shared corpus (§11.1: "one copy, read by every user") with an
affiliation to a real company — and the next thing that happens to it is that
something tries to guess its email address. So `extract` requires all three of:

1. a trigger phrase that means *write to somebody else*,
2. a name shaped like a name — one to three capitalised tokens, no digits, and
   not in `_NOT_NAMES`,
3. the name not being the recipient we already wrote to, or the user.

and it returns `None` rather than a low-confidence guess. A `referral` that
extracts nothing is still classified `referral`, still marks the thread
`replied`, and is still visible in the thread view with the sentence that
triggered it — so a human can finish what the patterns could not, which is the
failure mode worth designing for.

## Why the referral is a `fact` and not only an edge

§11.4's chain ends at a draft "whose warrant is the referral itself", and
§7.9's gate stack refuses a sentence that is not bound to a row in `fact`
(G2's bindings, G5's re-check). An edge in `outreach_event` cannot be bound to
a sentence — it is not in the ledger, it has no `evidence_span`, and
`draft_binding.fact_id` has nowhere to point. So the referral is asserted as a
`was_referred_by` fact whose **source is the reply** and whose
`evidence_span` is the referrer's own sentence. The letter that results quotes
a human being, with the quote stored, hashed and retrievable — which is a
stronger provenance than anything else this system writes.

`facts.py` records the two consequences in the predicate's comment: it is the
first predicate whose source is not the public web, and `first_party` is
deliberately unmapped in `SOURCE_TIER` so it can never outrank a registry.

## What the chain does not do

It does not send (`config.referral_autosend` defaults false and the docstring
there argues it), it does not resolve the referred person against the rest of
the corpus (G7 — person-level ER is open, and a name-only match would merge
every Ananya in the register), and it does not guess an address. When the
referrer wrote an address down, that is recorded as a `confirmed` candidate
with the message as its artefact; when they did not, an `enrich` item is
enqueued and M2's waterfall does what it does for everybody else.
"""

from __future__ import annotations

import dataclasses
import json
import re
from datetime import date
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import facts as facts_mod
from margin import work
from margin.ops import erase
from margin.replies.classify import Label

#: `source.kind` for a reply. Deliberately **not** in `facts.SOURCE_TIER`:
#: `was_referred_by`'s survivorship rule is `most_recent`, which carries no
#: tier order, so the kind falls to `UNKNOWN_TIER` — last in every order. A
#: stranger's say-so must never outrank the register on a predicate they both
#: touch, and `UNKNOWN_TIER`'s documented failure mode is exactly that.
SOURCE_KIND: Final = "first_party"

#: The URN a referral fact cites. Not an HTTP URL, because the artefact is a
#: row in `message` and inventing a URL for it would be a link that 404s in
#: every forensics view (S6) that followed it. `fact.source_url` is text and
#: the content address is over this string, so a stable, honest identifier is
#: all it has to be.
def message_urn(message_id: str) -> str:
    return f"margin:message:{message_id}"


# ════════════════════════════════════════════════════════════════════════
# extraction
# ════════════════════════════════════════════════════════════════════════

#: A name-shaped token: a capitalised word, optionally hyphenated or
#: apostrophised, no digits. Indian names in Latin script are the target, and
#: the pattern is deliberately about *shape* rather than about a name list —
#: a gazetteer would reject every name it had not been given, which in this
#: market is most of them.
_NAME_TOKEN = r"[A-Z][\w'’\-]{1,24}"  # noqa: S105 - a name regex; "token" is lexical
_NAME = rf"{_NAME_TOKEN}(?:\s+{_NAME_TOKEN}){{0,2}}"

#: Words that pass `_NAME_TOKEN` and are not names. Sentence-initial articles
#: and pronouns are the common false positives ("Talk to The team"), weekdays
#: and months come from "reach out to Monday", and the company suffixes come
#: from "forwarding this to Acme Technologies Pvt Ltd" — a company is not a
#: person, and a referral to a company is a referral this system cannot act on.
_NOT_NAMES: Final[frozenset[str]] = frozenset(
    {
        "the", "a", "an", "our", "my", "his", "her", "their", "your", "this",
        "that", "them", "him", "us", "me", "we", "i", "you", "it", "they",
        "someone", "somebody", "anyone", "team", "teams", "sales", "support",
        "hr", "legal", "finance", "marketing", "ops", "operations", "admin",
        "info", "hello", "contact", "careers", "jobs", "recruiting", "people",
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
        "sunday", "january", "february", "march", "april", "may", "june",
        "july", "august", "september", "october", "november", "december",
        "pvt", "ltd", "limited", "inc", "llp", "llc", "technologies", "labs",
        "systems", "solutions", "ventures", "capital", "partners", "group",
        "company", "corp", "india", "please", "thanks", "thank", "regards",
        "best", "hi", "hey", "dear", "sorry", "unfortunately", "however",
        "but", "and", "or", "if", "when", "who", "whom", "which", "what",
    }
)

#: Trigger -> the group that holds the name. Ordered: the more explicit the
#: phrasing, the earlier it is tried, so "you should talk to X, X runs Y" is
#: attributed to the imperative and not to the description.
#:
#: **The trigger words are case-insensitive and the name is not**, which is why
#: every literal here sits inside an inline `(?i:...)` group instead of the
#: whole pattern being compiled with `re.IGNORECASE`. That shortcut was the
#: first version and it was wrong in a way a test caught: under `IGNORECASE`,
#: `[A-Z]` matches lower case too, so `_NAME`'s "up to three capitalised
#: tokens" became "up to three words" and "speak with Rohan Mehta about this"
#: captured `Rohan Mehta about` — which `_plausible_name` then rejected, losing
#: a referral that was plainly there. Capitalisation is the only signal this
#: extractor has that a token is a name rather than a noun, and a flag that
#: silently removes it removes the extractor.
#:
#: Each pattern also captures an optional role hint, because §11.4 asks for
#: "the name **and role hint**" and the hint is what makes the affiliation
#: worth writing. A hint is never written to `person.public_role`: Appendix B's
#: column comment is "nothing inferred", and a colleague's description of
#: somebody's job is testimony, not a published role.
_TRIGGERS: Final[tuple[tuple[str, str], ...]] = (
    (
        "imperative",
        r"(?i:(?:you\s+(?:should|could|might\s+want\s+to|may\s+want\s+to)\s+)?"
        r"(?:please\s+)?(?:talk|speak|reach\s+out|connect|chat)\s+(?:to|with)\s+)"
        rf"(?P<name>{_NAME})",
    ),
    (
        "contact",
        r"(?i:(?:please\s+)?(?:contact|email|write\s+to|ping|ask)\s+)"
        rf"(?P<name>{_NAME})",
    ),
    ("introduce", rf"(?i:introduc\w+\s+you\s+to\s+)(?P<name>{_NAME})"),
    (
        "forward",
        r"(?i:(?:forward(?:ing|ed)?|passing|sending)\s+(?:this|your\s+\w+|it)"
        rf"\s+(?:on\s+)?to\s+)(?P<name>{_NAME})",
    ),
    (
        "handover",
        rf"(?i:hand(?:ing|ed)?\s+(?:this|you|it)\s+(?:over\s+)?to\s+)(?P<name>{_NAME})",
    ),
    (
        "cc",
        rf"(?i:(?:cc'?(?:ing|d)?|copying|looping\s+in|adding)\s+)(?P<name>{_NAME})",
    ),
    (
        "best_person",
        rf"(?P<name>{_NAME})(?i:\s+(?:is|would\s+be)\s+(?:the\s+)?"
        r"(?:right|best|better)\s+person)",
    ),
    (
        "runs",
        rf"(?P<name>{_NAME})(?i:\s+(?:runs|leads|heads|owns|manages|looks\s+after)\b)",
    ),
)

#: The role hint, read from the sentence the trigger matched. Separate from the
#: triggers so that any of them can carry one — "talk to Ananya, she runs
#: platform" and "Ananya runs platform" state the same thing.
#: The negative lookahead is the `best_person` trigger's own words.
#: Without it, "Deepak is the right person for this" yields the role hint
#: "right person for this" — which then becomes an `affiliation.role` and a
#: `role_hint` in the warrant fact, both asserting that somebody's job title
#: is a phrase from the sentence that referred them. A wrong hint is worse
#: than none: it reaches `affiliation`, which the ranker joins to.
_ROLE_HINT = re.compile(
    r"\b(?:is|was|runs|leads|heads|owns|manages|looks\s+after|handles)\s+"
    r"(?:the\s+|our\s+|a\s+|an\s+)?"
    r"(?!right\s+person|best\s+person|better\s+person|person\b)"
    r"(?P<role>[\w][\w \-/&]{2,48})",
    re.IGNORECASE,
)

_ADDRESS = re.compile(r"\b[\w.!#$%&'*+/=?^`{|}~-]+@[\w-]+(?:\.[\w-]+)+\b")

#: A local part token has to be this long to identify anybody. "a.iyer" gives
#: "iyer", which is enough; "a" is not, and neither is "dev" matching "Dev".
_MIN_LOCAL_TOKEN = 3
_LOCAL_SPLIT = re.compile(r"[^A-Za-z]+")


def _address_for(body: str, span: str, name: str) -> tuple[str | None, str | None]:
    """The referred person's address, and where it was found.

    **The sentence first, and unconditionally.** An address inside the referral
    sentence is the referrer pointing at it, and no further evidence is needed:
    "talk to Ananya — ananya@acme.example" admits of one reading.

    **Then the rest of the message, but only on a name match.** The common real
    phrasing splits the two across sentences — "you should talk to Ananya Iyer,
    she runs platform. Her address is ananya@acme.example" — and
    `_sentence_around` quite correctly ends the evidence span at the full stop,
    so the address was being dropped. Recovering it costs nothing and loses
    nothing *provided* the match is to the name: an address is accepted from
    outside the sentence only when a token of its local part, of at least
    `_MIN_LOCAL_TOKEN` letters, appears in the referred name, or vice versa.

    That guard is the whole safety of this function, so it is worth saying what
    it refuses. A signature block (`sent from my phone — rahul@acme.example`),
    the referrer's own address, a CC'd third party, a company inbox
    (`sales@…`), a URL's domain — none of them carry the referred person's name
    and none of them are returned. The failure mode a looser rule would have is
    not a missing address; it is a `confirmed` `email_candidate` that
    `assert_sendable` will happily send a letter to, addressed to one person
    and delivered to another. So when the guard does not hold, this returns
    `None` and M2's waterfall discovers the address the way it does for
    everybody else — which is the outcome the chain already handles, because
    `chain` enqueues an `enrich` item for exactly this case.
    """
    inside = _ADDRESS.search(span)
    if inside:
        return inside.group(0).lower(), "sentence"

    name_tokens = {
        tok.casefold()
        for tok in _LOCAL_SPLIT.split(name)
        if len(tok) >= _MIN_LOCAL_TOKEN
    }
    if not name_tokens:
        return None, None
    for candidate in _ADDRESS.finditer(body):
        address = candidate.group(0).lower()
        local = address.rsplit("@", 1)[0]
        local_tokens = {
            tok for tok in _LOCAL_SPLIT.split(local) if len(tok) >= _MIN_LOCAL_TOKEN
        }
        # Either direction: "ananya@" matches "Ananya Iyer", and "iyer@" does
        # too, as does an undelimited "ananyaiyer@".
        if local_tokens & name_tokens or any(
            tok in local for tok in name_tokens
        ):
            return address, "body"
    return None, None



@dataclasses.dataclass(frozen=True, slots=True)
class Referred:
    """One extracted referral, before anything has been written."""

    name: str
    role_hint: str | None
    address: str | None
    #: The referrer's own sentence. This becomes `fact.evidence_span`, so §7.3
    #: is satisfied by a human's words rather than by a crawl's excerpt.
    evidence_span: str
    trigger: str
    confidence: float
    #: Where the address was found: `"sentence"` if it sits inside the
    #: evidence span, `"body"` if it was matched to the name elsewhere in the
    #: message (see `_address_for`), `None` if there was none. Reported rather
    #: than flattened, because `_record_address` writes a `confirmed`
    #: candidate and the strength of "the referrer wrote it down" is not
    #: identical in the two cases.
    address_from: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "role_hint": self.role_hint,
            "address": self.address,
            "address_from": self.address_from,
            "evidence_span": self.evidence_span,
            "trigger": self.trigger,
            "confidence": round(self.confidence, 3),
        }


def _plausible_name(candidate: str) -> str | None:
    """A name-shaped string, trimmed, or `None`.

    Rejects on the token list, on digits, and on a single token that is also a
    common English word — "Talk to Support" is not a person, and the cost of
    being wrong here is a row in the shared corpus.
    """
    cleaned = " ".join(candidate.split()).strip(" ,.;:!?-'\"")
    if not cleaned or any(ch.isdigit() for ch in cleaned):
        return None
    tokens = cleaned.split()
    if not 1 <= len(tokens) <= 3:
        return None
    for token in tokens:
        bare = token.strip("'’-").casefold()
        if not bare or bare in _NOT_NAMES:
            return None
        if not token[:1].isupper():
            return None
    return cleaned[:120]


#: What ends a sentence, for `_sentence_around`. A terminator **followed by a
#: space**, plus a newline — never a bare full stop, for the reason that
#: function's docstring gives at length.
_BREAKS: Final[tuple[str, ...]] = (". ", "! ", "? ", "\n")


#: Role hints that are not roles. Checked **after** the regex rather than as
#: more lookahead, and that is a decision about where this stays readable: the
#: lookahead inside `_ROLE_HINT` cannot be made to hold, because the article
#: group before it is optional and the engine simply backtracks around it —
#: "Deepak is the right person for this" matched with the group empty and
#: yielded "the right person for this". A list of phrases that are never a job
#: title is both correct and legible, and the regex goes back to doing one job.
_NOT_ROLES: Final[tuple[str, ...]] = (
    "person",
    "right",
    "best",
    "better",
    "sure",
    "not",
    "the one",
    "available",
    "away",
    "out of",
    "on leave",
)


def _role_hint(span: str) -> str | None:
    """The role the referrer described, or `None` when they described nothing.

    `None` rather than a doubtful string, because a hint becomes
    `affiliation.role` — a column the ranker joins to — and a wrong title is
    worse than a missing one. `chain` writes `'unknown'` when this returns
    `None`, which is a statement about our knowledge and not about their job.
    """
    match = _ROLE_HINT.search(span)
    if match is None:
        return None
    hint = " ".join((match.group("role") or "").split())[:60]
    # A leading article is stripped before the check *and* before returning.
    # `_ROLE_HINT` consumes one optionally, but the engine backtracks around an
    # optional group whenever doing so lets the rest of the pattern match — so
    # "is the right person" can arrive here with the article still attached,
    # and a check that only looked at the first word would miss it. "the
    # platform team" is also not a better role than "platform team".
    for article in ("the ", "our ", "a ", "an "):
        if hint.casefold().startswith(article):
            hint = hint[len(article) :]
            break
    hint = hint.strip()
    if not hint:
        return None
    lowered = hint.casefold()
    if any(lowered.startswith(bad) for bad in _NOT_ROLES):
        return None
    return hint


def _sentence_around(body: str, index: int) -> str:
    """The sentence a match sits in — the span the fact will cite.

    Bounded at 300 characters, which is about two sentences of ordinary prose
    and well inside `Claim.as_row`'s 600-character cap. A span that was the
    whole email would make every referral's evidence identical and the binding
    meaningless.

    **A full stop only ends a sentence when what follows it is a space or the
    end of the text**, and that qualification is not pedantry — it was a bug.
    "Please contact Ananya (ananya@acme.invalid), she runs platform." has four
    full stops, three of them inside the address, and the first version cut the
    span at `acme.` — which lost the address, lost the role hint, and stored an
    `evidence_span` that stops mid-word as the sentence a human supposedly
    wrote. Initials and "Pvt. Ltd." fail the same way.
    """
    start = max(body.rfind(mark, 0, index) for mark in _BREAKS)
    start = 0 if start < 0 else start + 1

    end = len(body)
    for mark in _BREAKS:
        found = body.find(mark, index)
        if found != -1:
            end = min(end, found + 1)
    # A terminator at the very end of the text has no space after it.
    if body[-1:] in (".", "!", "?") and end >= len(body) - 1:
        end = len(body)
    return " ".join(body[start:end].split())[:300]


def extract(
    body: str,
    *,
    exclude: tuple[str, ...] = (),
) -> Referred | None:
    """The referred person, or `None`. Conservative by design — see the module
    docstring for the asymmetry that sets the threshold.

    `exclude` is the names this cannot be: the person we wrote to (who is
    answering, not referring themselves) and the sender. Without it, "I'm not
    the right person, talk to me next quarter" extracts the recipient and the
    chain writes a duplicate of somebody we already have.
    """
    from margin.replies.classify import READ_CHARS, strip_quotes

    text_body = strip_quotes(body)[:READ_CHARS]
    if not text_body:
        return None
    banned = {e.strip().casefold() for e in exclude if e and e.strip()}

    for trigger, pattern in _TRIGGERS:
        # No `re.IGNORECASE`: the flag is inside each pattern, on the trigger
        # words only. `_TRIGGERS`' comment says what happened when it was here.
        for match in re.finditer(pattern, text_body):
            name = _plausible_name(match.group("name") or "")
            if not name:
                continue
            if name.casefold() in banned or any(
                name.casefold() in b or b in name.casefold() for b in banned if len(b) > 3
            ):
                continue
            span = _sentence_around(text_body, match.start())
            role_hint = _role_hint(span)
            address, address_from = _address_for(text_body, span, name)
            return Referred(
                name=name,
                role_hint=role_hint,
                address=address,
                address_from=address_from,
                evidence_span=span,
                trigger=trigger,
                # An explicit imperative is stronger evidence than a
                # description of somebody's job, and an address written out is
                # stronger than either. The numbers order the triggers; they
                # are not probabilities and nothing thresholds on them except
                # the chain's own record of what it believed.
                confidence=min(
                    0.95,
                    (0.80 if trigger in ("imperative", "contact", "introduce") else 0.70)
                    # An address inside the referral sentence is unambiguous;
                    # one matched to the name elsewhere in the message is
                    # strong but inferred, and is scored as such.
                    + {"sentence": 0.10, "body": 0.05}.get(address_from or "", 0.0)
                    + (0.05 if role_hint else 0.0),
                ),
            )
    return None


# ════════════════════════════════════════════════════════════════════════
# the chain
# ════════════════════════════════════════════════════════════════════════


@dataclasses.dataclass(frozen=True, slots=True)
class Chained:
    """What `chain` wrote. Every field is an id or a count a test can assert."""

    extracted: Referred | None = None
    person_id: str | None = None
    person_created: bool = False
    company_id: str | None = None
    fact_id: str | None = None
    address_recorded: bool = False
    work_id: int | None = None
    enqueued: str | None = None
    refused: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "extracted": self.extracted.as_dict() if self.extracted else None,
            "person_id": self.person_id,
            "person_created": self.person_created,
            "company_id": self.company_id,
            "warrant_fact_id": self.fact_id,
            "address_recorded": self.address_recorded,
            "work_id": self.work_id,
            "enqueued": self.enqueued,
            "refused": self.refused,
        }


_COMPANY_OF_PERSON = text(
    """
    SELECT c.company_id, c.entity_id, c.name, c.domain, p.name AS person_name
      FROM person p
      JOIN affiliation a ON a.person_id = p.person_id
      JOIN company c ON c.company_id = a.company_id
     WHERE p.person_id = CAST(:p AS uuid)
     ORDER BY (a.valid_to IS NULL) DESC, a.valid_from DESC
     LIMIT 1
    """
)

_FIND_PERSON_AT_COMPANY = text(
    """
    SELECT p.person_id, p.entity_id
      FROM person p
      JOIN affiliation a ON a.person_id = p.person_id
     WHERE a.company_id = CAST(:cid AS uuid) AND lower(p.name) = lower(:name)
     LIMIT 1
    """
)


def chain(session: Session, *, ctx: dict[str, Any], label: Label) -> Chained:
    """§11.4's chain, end to end. Returns what it wrote, including nothing.

    Deliberately does **not** raise when the extraction finds no name or the
    referrer's company is unknown: a referral we cannot act on is still a
    reply, and failing the work item would retry the same unparseable sentence
    five times and then leave a `failed` row that reads like a bug. The reason
    goes in `Chained.refused`, into the handler's summary, and onto the thread
    view beside the sentence itself.
    """
    body = str(ctx.get("body_text") or "")
    referrer = session.execute(_COMPANY_OF_PERSON, {"p": ctx["person_id"]}).mappings().first()
    if referrer is None:
        return Chained(refused="the referrer has no company affiliation to chain within")

    found = extract(body, exclude=(str(referrer["person_name"] or ""), str(ctx.get("user_name") or "")))
    if found is None:
        return Chained(refused="no name passed `extract`'s three tests")

    company_id = str(referrer["company_id"])

    # ── 0. M10 — §9.6's tombstone ───────────────────────────────────────
    # The other door into the `person` table, and it has to be guarded too.
    # `corpus.land_many`'s guard stops an *ingest* resurrecting an erased
    # person; this stops a *colleague* doing it. The second is the more
    # pointed case: an erasure says this person does not want to be in this
    # corpus, and a third party naming them in an email is not consent they
    # gave. §4's whole argument for the warrant — "a colleague who knows both
    # parties has stated in writing that this contact should happen" — is an
    # argument about evidence, not about authority over somebody else's
    # erasure.
    #
    # It is a refusal with a reason rather than a silent skip, for the same
    # reason the other two refusals in this function are: `Chained.refused` is
    # what the action table reports and what a test can assert.
    if erase.is_tombstoned(session, company_id, found.name):
        return Chained(
            extracted=found,
            company_id=company_id,
            refused="the referred person has been erased (§9.6 tombstone)",
        )

    # ── 1. the person, scoped to the company (G7: no person-level ER) ───
    existing = session.execute(
        _FIND_PERSON_AT_COMPANY, {"cid": company_id, "name": found.name}
    ).first()
    if existing is None:
        entity_id = str(
            session.execute(
                text("INSERT INTO entity (kind, canonical_name) VALUES ('person', :n) RETURNING entity_id"),
                {"n": found.name},
            ).scalar_one()
        )
        person_id = str(
            session.execute(
                text(
                    "INSERT INTO person (entity_id, name, public_role) "
                    "VALUES (CAST(:e AS uuid), :n, NULL) RETURNING person_id"
                ),
                {"e": entity_id, "n": found.name},
            ).scalar_one()
        )
        created = True
    else:
        person_id, entity_id = str(existing.person_id), str(existing.entity_id)
        created = False

    # ── 2. the blocking keys, so ER can find this person later ──────────
    # The same two keys `corpus._land_person` writes. Omitting them would make
    # a referred person invisible to §7.5's blocking — resolvable by nothing,
    # forever — which is a worse outcome than the duplicate G7 accepts.
    from margin import normalize

    for key in (f"ph:{normalize.phonetic_key(found.name)}", f"tok:{normalize.first_token(found.name)}"):
        if len(key) > 4:
            session.execute(
                text(
                    "INSERT INTO entity_block (block_key, entity_id) "
                    "VALUES (:k, CAST(:e AS uuid)) ON CONFLICT DO NOTHING"
                ),
                {"k": key, "e": entity_id},
            )

    # ── 3. the affiliation to the same company ──────────────────────────
    # `role` is part of the primary key and NOT NULL, so it must say
    # something. The hint if there is one, and `'unknown'` if not — not
    # `'founder'`, which is what `corpus._land_person` defaults to for a
    # person named on a company's own page. Here nobody has published
    # anything: a colleague described a job in an email, and writing a guess
    # into a column that joins to the ranker would be inventing evidence.
    session.execute(
        text(
            "INSERT INTO affiliation (person_id, company_id, role, valid_from) "
            "VALUES (CAST(:p AS uuid), CAST(:c AS uuid), :role, :from) "
            "ON CONFLICT (person_id, company_id, role) DO NOTHING"
        ),
        {
            "p": person_id,
            "c": company_id,
            "role": (found.role_hint or "unknown")[:120],
            "from": date.today(),
        },
    )

    # ── 4. the reply as a source, and the referral as a fact ────────────
    # `robots_ok = True` and it is not a formality: §0.4's rule is about
    # fetching somebody's site against their terms, and this artefact was
    # *sent to us*. The one place in this system where the lawful basis for
    # holding the bytes is that the subject posted them to our mailbox.
    source_id, evidence_hash = facts_mod.record_source(
        session,
        kind=SOURCE_KIND,
        url=message_urn(str(ctx["message_id"])),
        robots_ok=True,
        body=found.evidence_span,
    )
    claim = facts_mod.Claim(
        subject_id=entity_id,
        predicate="was_referred_by",
        object_json={
            "name": str(referrer["person_name"] or ""),
            "person_id": str(ctx["person_id"]),
            "company": str(referrer["name"] or ""),
            "role_hint": found.role_hint,
            "trigger": found.trigger,
        },
        valid_from=date.today(),
        source_id=source_id,
        source_url=message_urn(str(ctx["message_id"])),
        extractor=f"replies.referral/{found.trigger}",
        confidence=found.confidence,
        evidence_span=found.evidence_span,
        evidence_hash=evidence_hash,
    )
    facts_mod.assert_one(session, claim)
    fact_id = claim.id

    # ── 5. the address, when the referrer wrote one down ────────────────
    address_recorded = False
    if found.address:
        address_recorded = _record_address(
            session,
            person_id=person_id,
            address=found.address,
            message_id=str(ctx["message_id"]),
            found_in=found.address_from or "sentence",
        )

    # ── 6. the edge §11.4 names, and the audit row ──────────────────────
    session.execute(
        text(
            "INSERT INTO outreach_event (user_id, person_id, type, payload) "
            "VALUES (CAST(:u AS uuid), CAST(:p AS uuid), 'referral', CAST(:payload AS jsonb))"
        ),
        {
            "u": ctx["user_id"],
            "p": person_id,
            "payload": json.dumps(
                {
                    "referred_by_person_id": str(ctx["person_id"]),
                    "referred_by_name": str(referrer["person_name"] or ""),
                    "company_id": company_id,
                    "message_id": str(ctx["message_id"]),
                    "warrant_fact_id": fact_id,
                    "trigger": found.trigger,
                    "confidence": round(found.confidence, 3),
                    "person_created": created,
                }
            ),
        },
    )
    # §9.10's new verb (migration 0010). This is the only path by which a
    # person enters the shared corpus on the strength of one sentence in one
    # email, so it is an act a complaint could be about.
    session.execute(
        text(
            "INSERT INTO audit_log (user_id, actor, action, subject, trace_id) "
            "VALUES (CAST(:u AS uuid), :actor, 'referral_recorded', :subject, :trace)"
        ),
        {
            "u": ctx["user_id"],
            "actor": "reply",
            "subject": f"person:{person_id}",
            "trace": ctx.get("trace_id"),
        },
    )

    # ── 7. the warranted draft ──────────────────────────────────────────
    # §7.1: nothing calls the next stage directly. The warrant travels in the
    # payload, and `handlers.generation` passes it to `evidence.select` as
    # `warrant_fact_ids` — which is where `WARRANT_RELEVANCE` argues for what
    # it does.
    #
    # Deduped on the fact rather than on the person: a second referral of the
    # same person by somebody else is a *new* warrant and deserves its own
    # draft, and the same referral re-delivered by the poll is not.
    work_id = work.enqueue(
        session,
        "generate",
        subject_id=person_id,
        user_id=str(ctx["user_id"]),
        payload=json.dumps(
            {
                "person_id": person_id,
                "warrant_fact_id": fact_id,
                "warrant": "referral",
                "referred_by_person_id": str(ctx["person_id"]),
                "source_message_id": str(ctx["message_id"]),
            }
        ),
        dedupe_key=f"generate:referral:{fact_id}",
    )
    if not found.address and not address_recorded:
        # No address, so the draft will have nowhere to go until M2's
        # waterfall has run for this person. Enqueued here rather than left to
        # a sweep, because a referred founder is the highest-value address in
        # the queue and waiting for a corpus-wide pass would bury it.
        work.enqueue(
            session,
            "enrich",
            subject_id=person_id,
            payload=json.dumps({"person_id": person_id, "reason": "referral"}),
            dedupe_key=f"enrich:referral:{person_id}",
        )

    return Chained(
        extracted=found,
        person_id=person_id,
        person_created=created,
        company_id=company_id,
        fact_id=fact_id,
        address_recorded=address_recorded,
        work_id=work_id,
        enqueued="generate" if work_id else None,
    )


def _record_address(
    session: Session,
    *,
    person_id: str,
    address: str,
    message_id: str,
    found_in: str = "sentence",
) -> bool:
    """A referred address, as a `confirmed` candidate with the reply as its artefact.

    **`confirmed` and not `inferred`, and the choice is arguable.** M2's
    statuses mean: `confirmed` is traced to an artefact, `inferred` is a
    positive signal from a mail server. A referred address is the first and not
    the second — a colleague wrote it down, and the artefact is a message we
    hold, hashed, under §9.7's retention, citable by the same URN the warrant
    fact cites. `email_candidate`'s own CHECK requires a `confirmed` row to name
    its evidence, and this one can.

    The counter-argument, stated because it is real: a colleague can mistype an
    address, and `confirmed` is `SENDABLE` without a probe. Two things bound
    that. `assert_sendable` is still the control (M2's own comment says this
    constant is "authoritative nowhere"), and a bounce demotes this row exactly
    as it demotes any other — `_UPSERT`'s `ON CONFLICT` makes `bounced` the one
    status that overwrites `confirmed`.
    """
    from margin.emails import providers, waterfall

    verdict = waterfall.Verdict(
        name="",
        domain=address.rsplit("@", 1)[-1],
        stage="referral",
        provider=providers.UNKNOWN,
        candidates=(
            waterfall.CandidateVerdict(
                address=address,
                status=waterfall.CONFIRMED,
                pattern=None,
                confidence=waterfall.CONFIDENCE[waterfall.CONFIRMED],
                found_via="referral",
                evidence_url=message_urn(message_id),
                note=(
                    "written out by the person who referred them (§11.4), in "
                    + (
                        "the referral sentence itself"
                        if found_in == "sentence"
                        else "the same message, matched to the referred name"
                    )
                ),
            ),
        ),
        note="from a reply, not from the web",
    )
    written = waterfall.persist(session, person_id, verdict)
    return bool(written)
