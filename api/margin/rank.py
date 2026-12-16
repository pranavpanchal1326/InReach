"""§7.7's three axes — and the rule that decides what may be an axis at all.

PLAN.md, the second of two load-bearing commitments:

> **The score's job is to write the email's first line.** If a ranking feature
> cannot produce a sentence a human would say out loud, it does not belong in
> the model. Ranking and messaging are one artifact.

So nothing here returns a bare float. Every contribution to every axis carries
a `Reason`: a sentence, the `fact_id` it came from, and the axis it scored on.
A contribution that cannot name a fact is not scored, which makes the rule
structural rather than aspirational — there is no code path that adds to a
score without producing the sentence.

That is also what makes M6's `relevance` term computable. docs/06's evidence
selection scores a fact on four terms and the first is "does it connect to
something in the user's profile? (feature-derived, from 05)". The reasons are
that connection, already computed, already bound to the fact. Evidence
selection reads them rather than re-deriving them, so a fact can only be
*relevant* here if it was *scoreable* there.

## The three axes, and what each is allowed to see

- **Capability fit** reads the profile's skills against the company's declared
  technology and open roles. Both sides are normalised through
  `profile.skills`, which is the only reason an intersection between a résumé
  and a YC tag means anything.
- **Warrant** reads the overlap between the two people: a shared employer with
  overlapping dates, a commit in the company's own repository, a shared
  batch. It is the axis the category ignores (PLAN.md) and it is the only one
  whose evidence is about the *sender*.
- **Receptivity** reads dated events and decays. It is the only axis that goes
  stale on its own, which is why §7.2's control plane is load-bearing rather
  than a convenience.

## Abstention and renormalised fusion

An axis with no evidence **abstains**: it returns `None`, not 0.0. The
difference is the whole of it. A company whose technology this corpus does not
know is not a company the sender cannot help; scoring it zero would sort it
below a company that is genuinely a poor fit, and the sender would never see
it. So the tier blend renormalises over the axes that *did* score, and reports
which abstained — `fuse()` returns both.

`candidate_score`'s three columns are `NOT NULL` and range-checked 0–1, so an
abstention is stored as 0.0 and the fact of it is carried in the reasons: a
row with no `fit` reason is a row whose `fit` is an abstention rather than a
measurement. That is a schema constraint this module works within rather than
one worth a migration, and the one place it matters — the tier a user sees —
reads `fuse()` and not the column.

## The weights are equal, and the product says so

§7.7: "weights fitted by logistic regression against reply outcomes once ≥ 200
sent letters exist. Before that threshold the weights are equal and the product
says so in S2's tooltip. Pretending to a fitted model with 12 data points is
the kind of false precision this document exists to prevent."

`WEIGHTS` is therefore equal thirds, `fuse()` returns `fitted: false`, and
`sent_letters_for_fitting()` is the count that would change it. Nothing in
this module reads a fitted weight from anywhere, because there is nowhere for
one to come from yet.
"""

from __future__ import annotations

import dataclasses
import json
import math
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin.profile import skills as skills_mod
from margin.profile import store as profile_store

#: §7.7, verbatim: equal until fitted, and fitting needs 200 sent letters.
WEIGHTS: Final[dict[str, float]] = {"fit": 1 / 3, "warrant": 1 / 3, "receptivity": 1 / 3}

#: §7.7's calibration threshold. Below it, `fuse()` reports `fitted: false`.
LETTERS_BEFORE_FITTING: Final = 200

#: §7.7's receptivity table: `predicate -> (weight, tau_days, event)`.
#:
#: Four of §7.7's six events have **no predicate in this corpus** and are
#: absent rather than approximated: engineering leadership change, product
#: launch, changelog activity spike and conference talk. `facts.PREDICATES` is
#: the closed vocabulary M1's four adapters produce, and none of them emits a
#: dated leadership change or a changelog diff — ADR-0004 leaves careers-page
#: and changelog extraction demand-driven behind ranking, which is this
#: module, so the dependency runs the wrong way for them to be here yet.
#: Scoring them as zero would be the same error as scoring an abstention as
#: zero, so they are simply not in the table and `receptivity()` reports which
#: of §7.7's events it could not look for.
#:
#: Two rows are additions to §7.7's table, each for a stated reason:
#:
#: - `in_the_news` at 0.45/21 — the predicate M1's three RSS adapters actually
#:   produce, and the nearest thing this corpus has to §7.7's "product launch".
#:   Weighted below a job posting because a press mention is somebody else
#:   writing about the company, not the company stating a need. Excluding it
#:   would make receptivity exactly zero for most of the corpus, which would
#:   not be caution — it would be a third axis that never fires.
#: - `is_hiring` at 0.55/30 — distinct from `has_open_role` and below it
#:   on purpose. A directory's boolean "hiring" flag is undated and
#:   unspecific; the `valid_from` on it is the day the directory was read, not
#:   the day the need arose, so its decay measures our crawl and not their
#:   urgency. It earns a place because for a YC company it is often the only
#:   hiring signal there is, and it earns a discount for the same reason.
RECEPTIVITY: Final[dict[str, tuple[float, float, str]]] = {
    "raised_round": (1.00, 45.0, "funding round announced"),
    "has_open_role": (0.80, 30.0, "job posted"),
    "is_hiring": (0.55, 30.0, "stated to be hiring"),
    "in_the_news": (0.45, 21.0, "press mention"),
}


def affirms(predicate: str, obj: Any) -> bool:
    """False for a fact that records the *absence* of what its predicate names.

    `is_hiring` is written for every YC company, hiring or not, as
    `{"hiring": false}` when the directory says it is not. Read by predicate
    alone it was a hiring signal: it scored receptivity as if the company
    were hiring, it appeared as a reason ("…shows Kosh as not currently
    hiring.") on a row S2 marked hiring, and the template composer opened a
    letter with "Saw you are hiring:" in front of it.
    """
    if predicate == "is_hiring":
        return isinstance(obj, dict) and obj.get("hiring") is True
    return True


def _and(items: Sequence[str]) -> str:
    """`a`, `a and b`, `a, b and c`."""
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} and {items[-1]}"


#: Initial letters an acronym is read with a vowel sound: "an SDE", "an ML
#: Engineer", "an HR Lead".
_VOWEL_SOUNDING_LETTERS: Final = frozenset("AEFHILMNORSX")


def with_article(noun: str) -> str:
    """`a Founding Engineer`, `an Intern`, `an AI Engineer`, `an SDE`, `a UX Lead`.

    By sound, as near as spelling allows: "a Intern" is the kind of slip that
    makes a reader stop trusting the rest of the sentence. An acronym is read
    letter by letter; a word is read as one, so a "u" that sounds like "you"
    takes "a" ("a User Researcher", "a Unity Developer").
    """
    word = noun.strip()
    if not word:
        return word
    head = re.split(r"[\s/,(-]", word, maxsplit=1)[0]
    if len(head) > 1 and head.isupper():
        vowel = head[0] in _VOWEL_SOUNDING_LETTERS
    elif head[:1].lower() == "u":
        vowel = not re.match(r"u(?:ni|s[aeu]|ti|r[aeio])", head, re.IGNORECASE)
    else:
        vowel = head[:1].lower() in "aeio" or head.lower().startswith(("hour", "honest", "heir"))
    return f"{'an' if vowel else 'a'} {word}"


def _age_text(days: int) -> str:
    """`today`, `yesterday`, `12 days ago`: how a reason says when."""
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    return f"{days} days ago"


#: §7.7's events this corpus cannot look for. Reported, not silently omitted.
RECEPTIVITY_UNAVAILABLE: Final[tuple[str, ...]] = (
    "engineering leadership change",
    "product launch",
    "changelog activity spike",
    "conference talk",
)


#: Receptivity saturates rather than summing without bound: four funding
#: rounds in a month is not four times as receptive as one, and an unbounded
#: sum would let a company with many small events outrank one that just
#: raised. `1 - exp(-x)` keeps the ordering of the weighted sum and bounds it
#: into the 0–1 the column requires.
def _saturate(x: float) -> float:
    return 1.0 - math.exp(-x)


@dataclasses.dataclass(frozen=True, slots=True)
class Reason:
    """One sentence a human would say out loud, bound to the fact behind it.

    `text` is written in the third person and in the past tense where the fact
    is dated, because it is read in two places that need different grammar —
    S2's row and §7.8's prompt — and a declarative clause survives being
    embedded in either. It is **not** the sentence that gets sent: the
    generator writes that, from the fact, and this one is what tells it the
    fact is worth using.
    """

    axis: str
    text: str
    fact_id: str
    weight: float
    #: Other facts this one sentence speaks for, each with its own weight: a
    #: company's open roles are one reason on S2, and each role is still a
    #: fact `generate.evidence` may cite. Not part of `as_dict`, because the
    #: list shows the sentence and not what it summarises.
    covers: tuple[tuple[str, float], ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "axis": self.axis,
            "text": self.text,
            "fact_id": self.fact_id,
            "weight": round(self.weight, 3),
        }


@dataclasses.dataclass(frozen=True, slots=True)
class AxisScore:
    """`None` is an abstention and 0.0 is a measurement. See the docstring."""

    value: float | None
    reasons: tuple[Reason, ...]
    note: str | None = None

    @property
    def abstained(self) -> bool:
        return self.value is None

    def as_dict(self) -> dict[str, object]:
        return {
            "value": None if self.value is None else round(self.value, 4),
            "abstained": self.abstained,
            "reasons": [r.as_dict() for r in self.reasons],
            "note": self.note,
        }


@dataclasses.dataclass(frozen=True, slots=True)
class Scored:
    """One (user, person) pair, scored on three axes and not collapsed."""

    person_id: str
    company_id: str | None
    fit: AxisScore
    warrant: AxisScore
    receptivity: AxisScore
    blended: float
    abstentions: tuple[str, ...]

    @property
    def reasons(self) -> tuple[Reason, ...]:
        return self.fit.reasons + self.warrant.reasons + self.receptivity.reasons

    def as_dict(self) -> dict[str, object]:
        return {
            "person_id": self.person_id,
            "company_id": self.company_id,
            "fit": self.fit.as_dict(),
            "warrant": self.warrant.as_dict(),
            "receptivity": self.receptivity.as_dict(),
            "blended": round(self.blended, 4),
            "abstentions": list(self.abstentions),
            "weights": {k: round(v, 4) for k, v in WEIGHTS.items()},
            "fitted": False,
        }


# ════════════════════════════════════════════════════════════════════════
# the facts each axis reads
# ════════════════════════════════════════════════════════════════════════

#: Live facts for one entity, with the source URL the reason will cite. The
#: `valid_to IS NULL AND retracted_at IS NULL` predicate is the one
#: `ix_fact_live` is partial on (migration 0001), so this is an index scan.
_LIVE_FACTS = text(
    """
    SELECT f.fact_id, f.subject_id, f.predicate, f.object_json, f.valid_from,
           f.confidence, f.evidence_span, s.url AS source_url, s.kind AS source_kind
      FROM fact f
      JOIN source s ON s.source_id = f.source_id
     WHERE f.subject_id = ANY(CAST(:entities AS uuid[]))
       AND f.valid_to IS NULL
       AND f.retracted_at IS NULL
     ORDER BY f.valid_from DESC, f.fact_id
    """
)

_PERSON_CONTEXT = text(
    """
    SELECT p.person_id, p.entity_id AS person_entity, p.name AS person_name,
           p.public_role,
           c.company_id, c.entity_id AS company_entity, c.name AS company_name,
           c.domain, c.tech_csv, c.sector::text AS sector, c.description,
           a.role AS affiliation_role, a.valid_from AS affiliation_from,
           a.valid_to AS affiliation_to
      FROM person p
      LEFT JOIN affiliation a ON a.person_id = p.person_id AND a.valid_to IS NULL
      LEFT JOIN company c ON c.company_id = a.company_id
     WHERE p.person_id = ANY(CAST(:people AS uuid[]))
    """
)


def live_facts(session: Session, entity_ids: Sequence[str]) -> list[dict[str, Any]]:
    """Every live fact about the given entities, newest first."""
    ids = [e for e in dict.fromkeys(entity_ids) if e]
    if not ids:
        return []
    rows = session.execute(_LIVE_FACTS, {"entities": ids}).mappings().all()
    return [dict(r) for r in rows]


def _object_text(predicate: str, obj: Any) -> str:
    """One readable clause for a fact's object, for a reason sentence.

    Deliberately not a template per predicate: the ledger's `evidence_span` is
    already a human sentence (§7.3 makes it `NOT NULL` for exactly this
    reason), so the reason prefers it and this is the fallback for the shapes
    that are lists or scalars.
    """
    if obj is None:
        return predicate.replace("_", " ")
    if isinstance(obj, str | int | float):
        return str(obj)
    if isinstance(obj, list):
        return ", ".join(str(x) for x in obj[:6])
    if isinstance(obj, dict):
        for key in ("value", "title", "name", "text", "headline", "role", "round"):
            if key in obj and isinstance(obj[key], str | int | float):
                return str(obj[key])
        for key in ("tags", "industries", "roles", "technologies"):
            if isinstance(obj.get(key), list):
                return ", ".join(str(x) for x in obj[key][:6])
        return json.dumps(obj, sort_keys=True)[:140]
    return str(obj)[:140]


# ════════════════════════════════════════════════════════════════════════
# axis 1 — capability fit
# ════════════════════════════════════════════════════════════════════════


def capability_fit(
    profile: dict[str, Any] | None,
    company: dict[str, Any] | None,
    facts: Sequence[dict[str, Any]],
) -> AxisScore:
    """Does the sender's demonstrated skill match a stated need? (§7.7 axis 1)

    Scored as the share of the *company's* named technology the sender can
    claim, not the share of the sender's skills the company uses. The
    asymmetry is the point: a sender who knows forty things and matches two of
    a company's three is a good fit, and a denominator of forty would say
    otherwise.

    Abstains when either side names no technology. A company with no
    `tech_csv`, no `uses_technology` fact and no open role has not stated a
    need, and the honest answer to "does this match" is "there is nothing to
    match against".

    **A role is scored as a role.** The company's stack is one need and each
    open role is another, and the axis is the best of them. Pooling eleven
    roles into one denominator would score a backend engineer against the
    union of a designer's, an analyst's and an ML engineer's needs — so the
    more a company hired, the worse every applicant would fit it.
    """
    mine = _sender_skills(profile)
    if not mine:
        return AxisScore(None, (), note="the profile names no skills")

    theirs: dict[str, list[dict[str, Any]]] = {}
    # How the company wrote each skill ("Go", "Postgres"), for the sentence.
    # The canonical form is for matching; it is lower-case and reads as such.
    shown: dict[str, str] = {}

    def add(skill: str, fact: dict[str, Any] | None, as_written: str = "") -> None:
        if not skill:
            return
        theirs.setdefault(skill, [])
        if as_written and skill not in shown:
            shown[skill] = as_written.strip()
        if fact is not None:
            theirs[skill].append(fact)

    for skill in skills_mod.skill_set((company or {}).get("tech_csv")):
        add(skill, None)
    wanted = _sender_lines(profile)
    roles: list[tuple[dict[str, Any], frozenset[str]]] = []
    elsewhere = 0
    for fact in facts:
        if fact["predicate"] == "has_open_role":
            obj = _as_object(fact.get("object_json"))
            title = str(obj.get("title") or "")
            if not is_a_role(title):
                continue
            family = role_family(title)
            if wanted and family and family not in wanted:
                # A sales role whose description mentions LLMs is not a match
                # for an engineer who knows LLMs. Counted, so that a company
                # hiring only in other lines of work scores zero, not "unknown".
                elsewhere += 1
                continue
            need = _role_need(obj)
            if need:
                roles.append((fact, need))
            continue
        if fact["predicate"] != "uses_technology":
            continue
        for token in _object_tokens(fact.get("object_json")):
            parts = skills_mod.skill_set(token)
            for skill in parts:
                add(skill, fact, token if len(parts) == 1 else "")

    if not theirs and not roles:
        if elsewhere:
            return AxisScore(
                0.0, (), note=f"{elsewhere} open role(s), none in the résumé's line of work"
            )
        return AxisScore(None, (), note="the company names no technology or role")

    reasons: list[Reason] = []
    stack_value = 0.0
    note = None
    stack_overlap = sorted(set(theirs) & mine)
    if stack_overlap:
        stack_value = len(stack_overlap) / len(theirs)
        # One reason per *fact*, naming every skill it shares with the résumé.
        # One per skill read badly ("They name go in Go, Postgres, Rust… ·
        # They name postgres in Go, Postgres, Rust…") and, worse, let a single
        # tag list count as three of the reasons `MIN_REASONS_TO_RECOMMEND`
        # asks for.
        grouped: dict[str, tuple[dict[str, Any], list[str]]] = {}
        for skill in stack_overlap:
            for fact in theirs[skill][:1]:
                grouped.setdefault(fact["fact_id"], (fact, []))[1].append(shown.get(skill, skill))
        for fact, names in grouped.values():
            reasons.append(
                Reason(
                    axis="fit",
                    text=(
                        f"They list {_and(names)}, and your résumé has "
                        f"{'it' if len(names) == 1 else 'them'} too."
                    )[:300],
                    fact_id=fact["fact_id"],
                    weight=round(len(names) / len(theirs), 4),
                )
            )
        if not reasons:
            # The overlap came entirely from `company.tech_csv`, which is a
            # column and not a fact, so there is no `fact_id` to bind a reason
            # to. The score stands — the overlap is real — and the note says
            # why no sentence came with it, because a sentence that cites a
            # column cannot be defended if the founder asks where it came from.
            note = (
                "the overlap is from company.tech_csv, which carries no fact_id; "
                "no citable sentence"
            )

    # The role the résumé covers best. Ties go to the role that asks more of
    # it, because "4 of 5" says more about a match than "1 of 1".
    best: tuple[float, int, dict[str, Any], list[str]] | None = None
    for fact, need in roles:
        shared = sorted(need & mine)
        if not shared:
            continue
        share = len(shared) / len(need)
        if best is None or (share, len(shared)) > (best[0], best[1]):
            best = (share, len(shared), fact, shared)
    role_value = 0.0
    if best is not None:
        role_value, _, fact, shared = best
        title = _object_text(fact["predicate"], fact.get("object_json"))
        reasons.append(
            Reason(
                axis="fit",
                text=_fit_sentence(title, shared),
                fact_id=fact["fact_id"],
                weight=round(role_value, 4),
            )
        )

    value = max(stack_value, role_value)
    if value == 0.0:
        return AxisScore(0.0, (), note="no shared technology")
    return AxisScore(min(1.0, value), tuple(reasons), note=note)


def _sender_skills(profile: dict[str, Any] | None) -> set[str]:
    """The résumé's skills, canonical, without the ones S1 marked unsure."""
    raw = {
        f["value"]
        for f in profile_store.live_fields(profile, kind="skill")
        if f.get("status") != "unsure"
    }
    return {s for s in (skills_mod.normalise_skill(x) for x in raw) if s}


def _sender_lines(profile: dict[str, Any] | None) -> set[str]:
    """The lines of work the résumé's own titles are in. Empty when it names
    none we can classify, and then no role is excluded for its family."""
    return {
        fam
        for f in profile_store.live_fields(profile, kind="role")
        if (fam := role_family(str(f.get("value") or "")))
    }


def _fit_sentence(title: str, shared: Sequence[str]) -> str:
    return (
        f"They are hiring {hiring_phrase(title)}, and {_and(list(shared))} "
        f"{'is' if len(shared) == 1 else 'are'} on your résumé."
    )[:300]


@dataclasses.dataclass(frozen=True, slots=True)
class RoleFit:
    """How one open role fits the sender, read the way `capability_fit` reads
    every role, and kept per role rather than reduced to the best one."""

    fact_id: str
    title: str
    #: The résumé's skills the role asks for, sorted.
    shared: tuple[str, ...]
    #: `len(shared) / len(need)`: 0.0 when they share nothing.
    share: float
    #: False for a role in another line of work than the résumé's titles.
    in_line: bool

    @property
    def fits(self) -> bool:
        return self.in_line and bool(self.shared)

    @property
    def order(self) -> float:
        """For choosing between roles: fitting ones by share (ties to the role
        that asks more of the résumé, as `capability_fit` breaks them), then
        the ones in the sender's line of work, then the rest."""
        if self.fits:
            return 1.0 + self.share + 0.001 * len(self.shared)
        return 0.0 if self.in_line else -1.0

    @property
    def sentence(self) -> str | None:
        return _fit_sentence(self.title, self.shared) if self.fits else None


def role_fits(
    profile: dict[str, Any] | None, facts: Sequence[dict[str, Any]]
) -> dict[str, RoleFit]:
    """Each open role's fit to the sender, by `fact_id`, for `evidence.select`.

    `capability_fit` scores a company by its best role, which is right for
    ranking and loses what a letter needs: *which* of a company's roles to
    write about. A letter has room for two, every role scores the same in
    evidence selection, and on the first real letters the two that survived
    were whichever came first: "UPSC Educator" and an internship at a company
    also hiring a Senior Backend Engineer (Fullstack), and "Lead Product
    Designer" at one also hiring a Lead AI Engineer, both for an ML engineer.
    Roles the ranker would not read as roles are left out.
    """
    mine = _sender_skills(profile)
    wanted = _sender_lines(profile)
    out: dict[str, RoleFit] = {}
    for fact in facts:
        if fact["predicate"] != "has_open_role":
            continue
        obj = _as_object(fact.get("object_json"))
        title = str(obj.get("title") or "")
        if not is_a_role(title):
            continue
        family = role_family(title)
        in_line = not (wanted and family and family not in wanted)
        need = _role_need(obj)
        shared = tuple(sorted(need & mine)) if in_line else ()
        out[fact["fact_id"]] = RoleFit(
            fact_id=fact["fact_id"],
            title=_object_text(fact["predicate"], fact.get("object_json")),
            shared=shared,
            share=len(shared) / len(need) if shared else 0.0,
            in_line=bool(in_line),
        )
    return out


def _object_tokens(obj: Any) -> list[str]:
    """The skill-bearing strings of a fact's object, in the shapes sources use."""
    raw: list[str] = []
    if isinstance(obj, dict):
        for key in ("tags", "technologies", "stack", "skills", "roles"):
            value = obj.get(key)
            if isinstance(value, list):
                raw.extend(str(x) for x in value)
            elif isinstance(value, str):
                raw.append(value)
        for key in ("role", "value"):
            if isinstance(obj.get(key), str):
                raw.append(obj[key])
    elif isinstance(obj, list):
        raw.extend(str(x) for x in obj)
    elif isinstance(obj, str):
        raw.append(obj)
    return raw


def _role_need(obj: Any) -> frozenset[str]:
    """What one open role asks for: its tags, and the skills its title names.

    The title is mined, not split. "Senior Full Stack Engineer" names
    `fullstack` and nothing else; split as a skills line it would be one
    skill nobody's résumé has, and it would sit in every role's denominator.
    """
    need: set[str] = set()
    for token in _object_tokens(obj):
        need |= skills_mod.skill_set(token)
    if isinstance(obj, dict) and isinstance(obj.get("title"), str):
        need |= skills_mod.mine(obj["title"])
    return frozenset(need)


#: Lines of work, by the words a job title uses for them, checked in order:
#: "Product Engineer" is engineering and "Product Manager" is product, so
#: product's narrow pattern goes first and engineering's broad one second.
_FAMILIES: Final[tuple[tuple[str, re.Pattern[str]], ...]] = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        ("product", r"\bproduct (?:manager|owner|lead|head)\b|\bprogram manager\b|\bpm\b"),
        (
            "engineering",
            r"engineer|developer|\bsde\b|\bsdet\b|programmer|devops|\bsre\b|architect"
            r"|full[- ]?stack|back[- ]?end|front[- ]?end|\bml\b|machine learning|\bai\b"
            r"|data scien|scientist|technical staff|tech lead|software|firmware|embedded"
            r"|\bqa\b|android|\bios\b|python|\bjava\b|research",
        ),
        ("design", r"design|\bux\b|\bui\b"),
        (
            "gtm",
            r"sales|account (?:executive|manager)|business development|\bbdr\b|\bsdr\b"
            r"|\bgtm\b|go[- ]to[- ]market|partnership|customer success|growth|marketing"
            r"|brand|community",
        ),
        (
            "operations",
            r"operations|\bops\b|admin|\bhr\b|human resources|recruit|talent|finance"
            r"|accountant|accounting|legal|compliance|customer care|support|executive"
            r"|advisor|relationship manager|valuation|chief of staff|founders? office",
        ),
    )
)

#: Postings that are a door rather than a role: they name no work to match.
_NOT_A_ROLE: Final = re.compile(
    r"^\s*(?:open|general|spontaneous)\s+application\b|^\s*don'?t see", re.IGNORECASE
)


def role_family(title: str) -> str | None:
    """The line of work a job title is in, or None when it does not say.

    Used so that a developer's fit is not scored against a sales role whose
    description mentions LLMs. None is "unknown", not "no family": an unknown
    title is still scored, because excluding what we cannot classify would
    hide real matches to save us from a few wrong ones.
    """
    for name, pattern in _FAMILIES:
        if pattern.search(title or ""):
            return name
    return None


def is_a_role(title: str) -> bool:
    """False for "Open Application" and the like."""
    return bool((title or "").strip()) and not _NOT_A_ROLE.search(title)


#: Words that make a title name a person, so it takes an article ("an
#: Intern"). A title without one names a team ("IT & Compliance Operations"),
#: and "hiring an IT & Compliance Operations" is not English.
_PERSON_NOUNS: Final = frozenset(
    [
        "engineer",
        "engineers",
        "developer",
        "developers",
        "manager",
        "lead",
        "intern",
        "interns",
        "designer",
        "scientist",
        "analyst",
        "associate",
        "executive",
        "head",
        "director",
        "officer",
        "architect",
        "specialist",
        "consultant",
        "advisor",
        "representative",
        "coordinator",
        "administrator",
        "recruiter",
        "partner",
        "writer",
        "researcher",
        "owner",
        "sdet",
        "sde",
        "vp",
        "president",
        "accountant",
        "operator",
        "technician",
        "staff",
        "member",
        "programmer",
        "strategist",
        "marketer",
        "editor",
        "agent",
        "counsel",
        "expert",
        "generalist",
        "trainee",
        "apprentice",
        "fellow",
        "principal",
        "founding",
        "cto",
        "ceo",
        "coo",
        "cfo",
        "hacker",
        "tester",
    ]
)


def hiring_phrase(title: str) -> str:
    """What follows "hiring": `an Intern`, or `for IT & Compliance Operations`."""
    words = {w.casefold() for w in re.findall(r"[A-Za-z]+", title)}
    return with_article(title) if words & _PERSON_NOUNS else f"for {title.strip()}"


def _named_role(title: str) -> str:
    """A title in a list: `a Valuation Lead`, or `IT & Compliance Operations`."""
    words = {w.casefold() for w in re.findall(r"[A-Za-z]+", title)}
    return with_article(title) if words & _PERSON_NOUNS else title.strip()


# ════════════════════════════════════════════════════════════════════════
# axis 2 — warrant
# ════════════════════════════════════════════════════════════════════════


#: Skills too broad for a project to be "about" what a company needs: every
#: AI project shares "ai" with every AI role, which says nothing.
_TOO_BROAD_TO_WARRANT: Final = frozenset(
    {"ai", "backend", "frontend", "fullstack", "web", "mobile", "cloud", "api"}
)


# The shortest string allowed to establish a shared repository in `warrant`'s
# second signal. Four characters, because the two sides are free text written
# by different hands and matched by containment: "api", "app" or "web" as a
# profile artefact would match a large share of the corpus and award a quarter
# of the warrant axis for nothing. Raising it loses real overlaps; lowering it
# manufactures them, and a manufactured warrant is a letter that should not
# have been sent.
_MIN_ARTEFACT_OVERLAP: Final = 4


def _overlapping(a_from: Any, a_to: Any, b_from: Any, b_to: Any) -> bool:
    """Do two half-open date ranges intersect? `None` means open-ended.

    An affiliation overlap with no date check is the single most common way a
    "we worked together" claim is wrong: two people at a 400-person company
    four years apart did not work together, and a letter that says they did is
    unrecoverable.
    """
    lo_a = a_from or date.min
    hi_a = a_to or date.max
    lo_b = b_from or date.min
    hi_b = b_to or date.max
    return lo_a <= hi_b and lo_b <= hi_a


def _parse_year_range(period: str) -> tuple[date | None, date | None]:
    """A résumé period string to two dates, year precision.

    Year precision is all a résumé period supports and all the overlap test
    needs: an employment overlap decided by a month is inside the error of the
    document it came from.
    """
    import re

    years = [int(y) for y in re.findall(r"(?:19|20)\d{2}", period or "")]
    if not years:
        return None, None
    start = date(years[0], 1, 1)
    if len(years) > 1:
        return start, date(years[-1], 12, 31)
    if re.search(r"present|current|now|date", period or "", re.IGNORECASE):
        return start, None
    return start, date(years[0], 12, 31)


def employment(profile: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The sender's dated employment, paired exactly as `warrant` pairs it.

    The *i*-th `employer` with the *i*-th `employment_period`, in extraction
    order. Public because S3 draws these bars beside the recipient's, and a
    screen that paired them differently from the scorer would draw an overlap
    the warrant axis never counted, or hide one it did. `from`/`to` are year
    precision for `_parse_year_range`'s reason; `to` is `None` for "present".
    """
    fields = profile_store.live_fields(profile)
    employers = [f for f in fields if f.get("kind") == "employer"]
    periods = [f for f in fields if f.get("kind") == "employment_period"]
    out: list[dict[str, Any]] = []
    for i, employer in enumerate(employers):
        period = periods[i] if i < len(periods) else None
        start, end = _parse_year_range(str((period or {}).get("value", "")))
        out.append(
            {
                "employer": str(employer.get("value", "")),
                "period": (period or {}).get("value"),
                "from": start.isoformat() if start else None,
                "to": end.isoformat() if end else None,
            }
        )
    return out


def overlap_months(a_from: Any, a_to: Any, b_from: Any, b_to: Any) -> int:
    """Whole months two ranges share, or 0. `None` at either end is open.

    An open start is not "since the beginning of time" here: a range with no
    start cannot be measured, so it yields 0 rather than an overlap of decades.
    """
    if a_from is None or b_from is None:
        return 0
    today = date.today()
    lo = max(a_from, b_from)
    hi = min(a_to or today, b_to or today)
    if hi < lo:
        return 0
    return (hi.year - lo.year) * 12 + (hi.month - lo.month) + (1 if hi.day >= lo.day else 0)


def warrant(
    profile: dict[str, Any] | None,
    context: dict[str, Any] | None,
    facts: Sequence[dict[str, Any]],
) -> AxisScore:
    """Why is *this sender* credible to *this recipient*? (§7.7 axis 2)

    Four signals, each worth a quarter and each with its own evidence:

    1. a shared employer **with overlapping dates**;
    2. a repository they have commits in (`commits_to`) that the sender's own
       profile also names as their work — the overlap is the warrant, not the
       fact by itself;
    3. a shared cohort (`yc_batch`) the sender's own history names;
    4. a piece of the sender's work the company's stated need is about.

    Abstains when the profile is empty rather than when no signal fires. "No
    warrant" is a real and common finding — most pairs have none, which is why
    the Don't-Send gate exists — and it must be distinguishable from "nothing
    was known about the sender".
    """
    fields = profile_store.live_fields(profile)
    if not fields:
        return AxisScore(None, (), note="no profile")

    employers = [f for f in fields if f.get("kind") == "employer"]
    periods = [f for f in fields if f.get("kind") == "employment_period"]
    artefacts = [f for f in fields if f.get("kind") == "artefact"]
    institutions = [f for f in fields if f.get("kind") == "institution"]

    reasons: list[Reason] = []
    hits = 0.0

    company_name = ((context or {}).get("company_name") or "").casefold()
    affiliation_role = (context or {}).get("affiliation_role")
    aff_from = (context or {}).get("affiliation_from")
    aff_to = (context or {}).get("affiliation_to")

    # 1 — a shared employer with overlapping dates.
    if company_name:
        for i, employer in enumerate(employers):
            if str(employer.get("value", "")).casefold() != company_name:
                continue
            period = periods[i] if i < len(periods) else None
            mine_from, mine_to = _parse_year_range(str((period or {}).get("value", "")))
            if affiliation_role and not _overlapping(mine_from, mine_to, aff_from, aff_to):
                continue
            # The evidence is the *profile's* span, not a fact, so there is no
            # fact_id: this is a claim about the sender and the ledger holds
            # claims about the world. It is still scored, and the reason names
            # the quote it came from so S2 can show it — but it is marked
            # `profile:` rather than given a fact id it does not have, because
            # a binding to a fact that does not exist is the one thing
            # §11.14 says must never be fabricated.
            reasons.append(
                Reason(
                    axis="warrant",
                    text=(
                        f"You were at {employer['value']} "
                        f"({(period or {}).get('value', 'dates unstated')}), "
                        f"and so is {(context or {}).get('person_name') or 'they'}."
                    )[:300],
                    fact_id=f"profile:{employer.get('span', [0])[0]}",
                    weight=0.25,
                )
            )
            hits += 0.25
            break

    # 2 — a repository they have commits in that the sender has worked in too.
    #
    # `commits_to` is, per `facts.py`, "`person` -> the company whose
    # repository they have commits in". It is therefore a fact about the
    # **recipient**, and on its own it is not a warrant at all: this axis asks
    # why *the sender* is credible to *this recipient*, and "they contribute
    # to their own company's repository" says nothing about the sender.
    #
    # It became one only when matched against the sender's own artefacts, and
    # that match was written and then not used — `my_hosts` was built here and
    # never read, which `ruff`'s F841 found. The consequence was not cosmetic.
    # Every `commits_to` fact scored a quarter of the warrant axis, with a
    # reason sentence ("They have commits from X") that never mentioned the
    # sender, so a pair with no shared ground whatsoever could clear §7.9's
    # Don't-Send gate on a warrant that did not exist. Requiring the match
    # makes the axis stricter, which is the only safe direction for a gate
    # whose purpose is to withhold letters.
    #
    # Containment in either direction, because the two sides are written by
    # different hands: an artefact is whatever the sender typed into their
    # profile ("github.com/acme/thing", "Acme") and the object is whatever the
    # ledger holds for the company. Both sides must be at least
    # `_MIN_ARTEFACT_OVERLAP` characters, or a three-letter artefact would
    # match half the corpus and manufacture exactly the warrant this is
    # closing.
    my_hosts = {
        value
        for a in artefacts
        if len(value := str(a.get("value", "")).casefold().strip()) >= _MIN_ARTEFACT_OVERLAP
    }
    for fact in facts:
        if fact["predicate"] != "commits_to":
            continue
        target = _object_text("commits_to", fact.get("object_json")).casefold().strip()
        if len(target) < _MIN_ARTEFACT_OVERLAP:
            continue
        shared = next((h for h in sorted(my_hosts) if target in h or h in target), None)
        if shared is None:
            continue
        # The sentence has to name both halves, because the warrant *is* the
        # overlap. It binds to the real `fact_id` — the external claim is the
        # one about the recipient, and §11.14 forbids inventing a binding for
        # the other half, which came from the sender's own profile.
        reasons.append(
            Reason(
                axis="warrant",
                text=(f"They have commits in {target}, which is also in your own work ({shared}).")[
                    :300
                ],
                fact_id=fact["fact_id"],
                weight=0.25,
            )
        )
        hits += 0.25
        break

    # 3 — a shared cohort.
    for fact in facts:
        if fact["predicate"] != "yc_batch":
            continue
        batch = _object_text("yc_batch", fact.get("object_json"))
        if not any(batch.casefold() in str(f.get("value", "")).casefold() for f in fields):
            continue
        reasons.append(
            Reason(
                axis="warrant",
                text=f"You and they are both {batch}.",
                fact_id=fact["fact_id"],
                weight=0.25,
            )
        )
        hits += 0.25
        break

    # 4 — a piece of the sender's work their stated need is about.
    if artefacts:
        for fact in facts:
            if fact["predicate"] not in {"has_open_role", "uses_technology"}:
                continue
            obj = _as_object(fact.get("object_json"))
            if fact["predicate"] == "has_open_role":
                title = str(obj.get("title") or "")
                if not is_a_role(title):
                    continue
                need = _role_need(obj) - _TOO_BROAD_TO_WARRANT
            else:
                title = ""
                need = (
                    frozenset(s for t in _object_tokens(obj) for s in skills_mod.skill_set(t))
                    - _TOO_BROAD_TO_WARRANT
                )
            if not need:
                continue
            for artefact in artefacts:
                name = str(artefact.get("value", "")).strip()
                # Whole words of the artefact's name, not letters inside it:
                # containment found "ai" in "Companion" and "go" in "Google".
                overlap = sorted(skills_mod.mine(name.replace("-", " ").replace("_", " ")) & need)
                if not overlap:
                    continue
                said = _and(overlap)
                text_ = (
                    f"You built {name}, which uses {said}, and their "
                    f"{title} role asks for {'it' if len(overlap) == 1 else 'them'}."
                    if title
                    else f"You built {name}, which uses {said}, and so do they."
                )
                reasons.append(
                    Reason(axis="warrant", text=text_[:300], fact_id=fact["fact_id"], weight=0.25)
                )
                hits += 0.25
                break
            if hits >= 1.0:
                break

    note = None
    if not reasons:
        note = "no shared affiliation, commit, cohort or cited work"
        if not (employers or artefacts or institutions):
            return AxisScore(
                None,
                (),
                note="the profile names no employer, artefact or institution to warrant from",
            )
    return AxisScore(min(1.0, hits), tuple(reasons), note=note)


# ════════════════════════════════════════════════════════════════════════
# axis 3 — receptivity
# ════════════════════════════════════════════════════════════════════════


def receptivity(
    facts: Sequence[dict[str, Any]],
    *,
    today: date | None = None,
    company: str | None = None,
) -> AxisScore:
    """Is now the moment? §7.7's decaying sum, saturated into 0–1.

    `receptivity = Σ w_e · exp(-Δt_e / τ_e)`, over the predicates
    `RECEPTIVITY` maps. Δt is measured from the fact's `valid_from` — the date
    the event happened — and not from `asserted_at`, which is the date we read
    about it. The difference is a month for an RSS item and is the difference
    between "they raised last week" and "we noticed last week".
    """
    today = today or datetime.now(UTC).date()
    reasons: list[Reason] = []
    total = 0.0
    looked_for = 0

    # A company's open roles are one event — "they are hiring" — and not one
    # per listing. Summed, a company with nine listings outscored one that
    # had just raised, and S2 printed nine reasons that said the same thing.
    # The freshest role carries the weight; the rest are named in its reason.
    # Known roles also make a directory's "hiring" flag redundant.
    roles = sorted(
        (f for f in facts if f["predicate"] == "has_open_role" and _dated(f) is not None),
        key=lambda f: _dated(f) or today,
        reverse=True,
    )
    lead_role = roles[0]["fact_id"] if roles else None

    for fact in facts:
        row = RECEPTIVITY.get(fact["predicate"])
        if row is None:
            continue
        looked_for += 1
        if fact["predicate"] == "has_open_role" and fact["fact_id"] != lead_role:
            continue
        if fact["predicate"] == "is_hiring" and roles:
            continue
        if not affirms(fact["predicate"], fact.get("object_json")):
            # Looked for and found absent: the axis measured it, so it is not
            # an abstention, and it adds nothing.
            continue
        weight, tau, event = row
        valid_from = fact.get("valid_from")
        if isinstance(valid_from, datetime):
            valid_from = valid_from.date()
        if not isinstance(valid_from, date):
            continue
        age = max(0.0, float((today - valid_from).days))
        decayed = weight * math.exp(-age / tau)
        if decayed < 0.01:
            # Below one percent of its own weight the event is not news. Kept
            # out of the reasons rather than out of the sum, because a reason
            # that says "they raised, 14 months ago" is a sentence that makes
            # a letter worse.
            total += decayed
            continue
        total += decayed
        said = (
            _hiring_text(roles, company)
            if fact["fact_id"] == lead_role
            else fact.get("evidence_span")
            or f"{event.capitalize()}: {_object_text(fact['predicate'], fact.get('object_json'))}."
        )
        covers: tuple[tuple[str, float], ...] = ()
        if fact["fact_id"] == lead_role:
            covers = tuple(
                (str(r["fact_id"]), round(weight * math.exp(-_days_old(r, today) / tau), 4))
                for r in roles[1:]
            )
        reasons.append(
            Reason(
                axis="receptivity",
                text=said[:300] + f" ({_age_text(int(age))})",
                covers=covers,
                fact_id=fact["fact_id"],
                weight=round(decayed, 4),
            )
        )

    if looked_for == 0:
        return AxisScore(
            None,
            (),
            note=(
                "no dated event of any kind this corpus records; "
                f"not tracked yet: {', '.join(RECEPTIVITY_UNAVAILABLE)}"
            ),
        )
    return AxisScore(_saturate(total), tuple(reasons))


def _as_object(value: Any) -> dict[str, Any]:
    """A fact's object as a dict, or an empty one for any other shape."""
    return value if isinstance(value, dict) else {}


def _days_old(fact: dict[str, Any], today: date) -> float:
    when = _dated(fact)
    return max(0.0, float((today - when).days)) if when else 0.0


def _dated(fact: dict[str, Any]) -> date | None:
    valid_from = fact.get("valid_from")
    if isinstance(valid_from, datetime):
        return valid_from.date()
    return valid_from if isinstance(valid_from, date) else None


#: Where a role was listed, as a reason says it. The keys are `openings`'s
#: board names; rank does not import an ingest source to read them.
_BOARD_WORDS: Final[dict[str, str]] = {
    "yc": "its Y Combinator job page",
    "ashby": "its Ashby job board",
    "lever": "its Lever job board",
    "greenhouse": "its Greenhouse job board",
}


def _hiring_text(roles: Sequence[dict[str, Any]], company: str | None) -> str:
    """One sentence for all of a company's open roles, newest first.

    "Coulomb AI is hiring a Senior Backend Engineer (Bangalore), listed on its
    Y Combinator job page." for one; for more, the count and two titles:
    "Landeed has 9 open roles on its Y Combinator job page, among them a
    Valuation Lead and a Property Advisor."
    """
    objs = [_as_object(r.get("object_json")) for r in roles]
    titles = [str(o.get("title") or "").strip() for o in objs]
    titles = [t for t in dict.fromkeys(titles) if is_a_role(t)]
    who = company or "They"
    boards = {str(o.get("board") or "") for o in objs}
    where = _BOARD_WORDS.get(next(iter(boards)), "") if len(boards) == 1 else ""
    if len(titles) <= 1:
        if not titles:
            return str(roles[0].get("evidence_span") or f"{who} is hiring.")
        loc = str(objs[0].get("location") or "").strip()
        return (
            f"{who} is hiring {hiring_phrase(titles[0])}"
            + (f" ({loc})" if loc else "")
            + (f", listed on {where}." if where else ".")
        )
    named = _and([_named_role(t) for t in titles[:2]])
    on = f" on {where}" if where else ""
    return f"{who} has {len(titles)} open roles{on}, among them {named}."


# ════════════════════════════════════════════════════════════════════════
# fusion and persistence
# ════════════════════════════════════════════════════════════════════════


def fuse(fit: AxisScore, warr: AxisScore, recv: AxisScore) -> tuple[float, tuple[str, ...]]:
    """Blend for tiering only, renormalised over the axes that scored.

    §7.7: "Three axes, computed and stored separately, **never collapsed into
    one number for display**". This number is not for display — it is the sort
    key behind S2's tiers — and the three axes are what S2 shows. Returning
    the abstentions alongside it is what lets S2 say *why* a row is where it
    is rather than only where it is.
    """
    parts = {"fit": fit, "warrant": warr, "receptivity": recv}
    scored = {k: v for k, v in parts.items() if v.value is not None}
    abstentions = tuple(sorted(k for k, v in parts.items() if v.value is None))
    if not scored:
        return 0.0, abstentions
    weight_total = sum(WEIGHTS[k] for k in scored)
    blended = sum(WEIGHTS[k] * float(scored[k].value or 0.0) for k in scored) / weight_total
    return min(1.0, max(0.0, blended)), abstentions


def score_person(
    session: Session,
    *,
    profile: dict[str, Any] | None,
    person_id: str,
    today: date | None = None,
) -> Scored:
    """Score one (profile, person) pair on all three axes."""
    context = session.execute(_PERSON_CONTEXT, {"people": [person_id]}).mappings().first()
    ctx = dict(context) if context else {}
    entities = [e for e in (ctx.get("person_entity"), ctx.get("company_entity")) if e]
    facts = live_facts(session, [str(e) for e in entities])

    axis_fit = capability_fit(profile, ctx, facts)
    axis_warrant = warrant(profile, ctx, facts)
    axis_receptivity = receptivity(facts, today=today, company=ctx.get("company_name"))
    blended, abstentions = fuse(axis_fit, axis_warrant, axis_receptivity)

    return Scored(
        person_id=str(person_id),
        company_id=str(ctx["company_id"]) if ctx.get("company_id") else None,
        fit=axis_fit,
        warrant=axis_warrant,
        receptivity=axis_receptivity,
        blended=blended,
        abstentions=abstentions,
    )


def score_many(
    session: Session,
    *,
    profile: dict[str, Any] | None,
    person_ids: Sequence[str],
    today: date | None = None,
) -> list[Scored]:
    """Score a page of people in two queries rather than two per person.

    M7's list needs the **reasons**, not just the three numbers:
    `candidate_score` stores the axes and §7.7's whole argument is that "the
    score's job is to write the email's first line", so a row with no reason
    is a row that cannot say why it is where it is. The reasons are not stored
    — they are a function of the profile and the ledger, both of which move —
    so the list recomputes them for the page it is about to render.

    Two queries for fifty rows rather than a hundred. That is the only reason
    this function exists beside `score_person`, and it is enough of one: the
    per-person form issues `_PERSON_CONTEXT` and `_LIVE_FACTS` each time, and a
    fifty-row page of S2 would be a hundred round trips to a database that is
    one network hop away on the free tier.

    Order follows `person_ids`, so a caller that has already ranked by the
    stored axes keeps its order and does not re-sort on a recomputed blend —
    which would be the one way this function could change what the user sees.
    """
    ids = [str(p) for p in dict.fromkeys(person_ids) if p]
    if not ids:
        return []
    contexts = {
        str(r["person_id"]): dict(r)
        for r in session.execute(_PERSON_CONTEXT, {"people": ids}).mappings()
    }
    entities: list[str] = []
    for ctx in contexts.values():
        entities.extend(str(e) for e in (ctx.get("person_entity"), ctx.get("company_entity")) if e)
    rows = live_facts(session, entities)
    by_entity: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_entity.setdefault(str(row["subject_id"]), []).append(row)

    out: list[Scored] = []
    for person_id in ids:
        ctx = contexts.get(person_id, {})
        facts: list[dict[str, Any]] = []
        for entity in (ctx.get("person_entity"), ctx.get("company_entity")):
            if entity:
                facts.extend(by_entity.get(str(entity), ()))
        axis_fit = capability_fit(profile, ctx, facts)
        axis_warrant = warrant(profile, ctx, facts)
        axis_receptivity = receptivity(facts, today=today, company=ctx.get("company_name"))
        blended, abstentions = fuse(axis_fit, axis_warrant, axis_receptivity)
        out.append(
            Scored(
                person_id=person_id,
                company_id=str(ctx["company_id"]) if ctx.get("company_id") else None,
                fit=axis_fit,
                warrant=axis_warrant,
                receptivity=axis_receptivity,
                blended=blended,
                abstentions=abstentions,
            )
        )
    return out


# ════════════════════════════════════════════════════════════════════════
# tiers — §5.2's product decision, with §8.4's measurement behind it
# ════════════════════════════════════════════════════════════════════════

#: §5.2: "Tiers, not ranks. A numeric rank implies a precision the model does
#: not have." The bands are 0.25 wide, which is **four times** §8.4's 0.058
#: 95th-percentile score delta between runs — so a row's tier is stable under
#: the non-determinism that makes its rank meaningless. That ratio is the
#: whole justification for these two numbers; they are not tuned to produce a
#: pleasant distribution, and nothing has measured what distribution they
#: produce on a real corpus.
TIER_STRONG_FLOOR: Final = 0.55
TIER_WORTH_FLOOR: Final = 0.30

#: docs/16's third tier is "THIN EVIDENCE · 23 — we don't recommend writing",
#: and it is the Don't-Send gate (docs/06 ②) made legible at list level.
#:
#: **It is an approximation of that gate and not the gate**, which is worth
#: being exact about because the two can disagree. The gate runs
#: `generate.evidence.select` — four term scores, a specificity cut, an IDF
#: lookup — and needs `MIN_STRONG_FACTS` facts to survive it. Running that for
#: every row of a 220,000-row list is not affordable, so the list asks the
#: cheap question that correlates with it: did the three axes produce at least
#: two reasons? A row in `worth` can still be refused when it is drafted, and
#: §5.4's refusal state is where the user finds out. The honest consequence is
#: that this tier under-counts rather than over-counts refusals, which is the
#: safe direction: a list that promised a letter and then declined is worse
#: than one that warned and then delivered.
MIN_REASONS_TO_RECOMMEND: Final = 2


def tier(scored: Scored, *, has_address: bool = True) -> str:
    """`'strong'`, `'worth'` or `'thin'` for one scored row.

    `has_address` is a hard gate on the top two tiers rather than a column in
    the list, because §5.2's question is "decide who is worth a letter" and
    there is no letter to a person this corpus has no address for. M2's
    waterfall is what fills that in, and a candidate it could not resolve
    belongs with the ones there is nothing to say to.
    """
    if not has_address or len(scored.reasons) < MIN_REASONS_TO_RECOMMEND:
        return "thin"
    if scored.blended < TIER_WORTH_FLOOR:
        return "thin"
    if scored.blended >= TIER_STRONG_FLOOR:
        return "strong"
    return "worth"


_UPSERT_SCORE = text(
    """
    INSERT INTO candidate_score (user_id, person_id, profile_version,
                                 fit, warrant, receptivity)
    VALUES (CAST(:user_id AS uuid), CAST(:person_id AS uuid), :version,
            :fit, :warrant, :receptivity)
    ON CONFLICT (user_id, person_id, profile_version) DO UPDATE
       SET fit = EXCLUDED.fit,
           warrant = EXCLUDED.warrant,
           receptivity = EXCLUDED.receptivity,
           computed_at = now()
    """
)


def persist(session: Session, user_id: str, version: int, scored: Scored) -> None:
    """Write one row. An abstention lands as 0.0 — see the module docstring.

    Idempotent on the key, so a re-score after an ingest overwrites rather
    than accumulating: `candidate_score` is a cache of a computation over the
    corpus and the profile, and the key names both.
    """
    session.execute(
        _UPSERT_SCORE,
        {
            "user_id": user_id,
            "person_id": scored.person_id,
            "version": version,
            "fit": float(scored.fit.value or 0.0),
            "warrant": float(scored.warrant.value or 0.0),
            "receptivity": float(scored.receptivity.value or 0.0),
        },
    )


def sent_letters_for_fitting(session: Session) -> dict[str, int]:
    """How far off §7.7's fitting threshold the product is.

    Read by `/health` so the claim "the weights are equal and the product says
    so" is checkable from outside rather than being a comment in this file.
    """
    sent = int(
        session.execute(text("SELECT count(*) FROM draft WHERE state = 'sent'")).scalar_one() or 0
    )
    return {
        "sent_letters": sent,
        "letters_before_fitting": LETTERS_BEFORE_FITTING,
        "fitted": False,
    }
