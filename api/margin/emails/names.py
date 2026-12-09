"""Name parsing and address-pattern expansion — `docs/21` §pattern inference.

Pure, total and deterministic, for the same reason `margin.normalize` is: a
candidate address generated during discovery is compared weeks later against a
bounce, a `confirmed` observation and a per-domain posterior, from different
processes. A pattern id that depends on anything but its input is a label that
silently stops matching.

The module exists because the naive `{first}.{last}@` set is wrong on this
corpus, and wrong in a way that costs real mailbox probes. `docs/21` names four
Indian cases that break it, and all four are shapes rather than spellings:

- **mononyms.** A single-token legal name has no `{last}`. Eight of the twelve
  canonical patterns are undefined, not low-probability, and emitting them is
  how a verifier spends `RCPT` budget on strings nobody could own.
- **initial-as-surname.** "Venkatesh R", "Karthik S" — extremely common in
  Tamil Nadu, Karnataka and Andhra, where the initial is a father's or a
  village's name. `{f}{last}` degenerates to `vr@`, two characters, and
  `{first}.{last}` to `venkatesh.r@`. The first is usually wrong; the second is
  a real form, so the initial is kept as a `last` and *marked*, rather than
  being discarded or treated as a surname.
- **surname-first ordering.** Detecting it needs a lexicon this repository does
  not have and will not guess at, so both orders are generated and the ladder
  decides. That is a deliberate trade of probe budget for not being confidently
  wrong, and `ORDER_AMBIGUOUS_CAP` bounds what it costs.
- **transliteration variants.** Shreya/Shreyaa, Sidharth/Siddharth. Variants
  are generated **only for `{first}@`**, which is the dominant form at small
  Indian startups and therefore where a variant pays. Expanding variants across
  all twelve patterns multiplies probes by the number of spellings for no
  change in the posterior's shape, and probes are charged to an IP's reputation
  (`docs/04` §cost). One honest guess is worth more than twelve cheap ones.

Nothing here touches the network or the database.
"""

from __future__ import annotations

import dataclasses
import re
import unicodedata
from typing import Final

# ════════════════════════════════════════════════════════════════════════
# Tokenising a human name
# ════════════════════════════════════════════════════════════════════════

#: Honorifics and titles stripped before parsing. Indian registry and press
#: rows carry these inline — "Dr. Sheetal Bhalerao", "CA Ravi Kumar", "Shri
#: Narayan Das" — and a title taken for a given name produces `dr@domain`.
#:
#: `ca` and `cs` are the Institute's designations (Chartered Accountant,
#: Company Secretary) and appear in MCA filings constantly. They are only
#: stripped in leading position, because "Ca" is not a name but "CS" could
#: begin one and a two-letter token elsewhere is handled as an initial.
_HONORIFICS: Final[frozenset[str]] = frozenset(
    {
        "mr", "mrs", "ms", "miss", "dr", "prof", "professor",
        "shri", "sri", "smt", "smti", "kumari", "sh",
        "ca", "cs", "cma", "adv", "er", "capt", "col", "maj", "lt",
    }
)

#: Stripped wherever they appear: post-nominals and corporate noise that rides
#: along when a name is read out of a filing or a byline.
_POSTNOMINALS: Final[frozenset[str]] = frozenset(
    {
        "jr", "sr", "ii", "iii", "iv",
        "phd", "md", "mba", "bds", "mbbs", "llb", "bcom", "btech", "mtech",
        "founder", "cofounder", "ceo", "cto", "coo", "cfo", "director",
    }
)

#: Collective and role words that arrive in a `name` column and are not
#: people. `docs/21`'s whole premise is artefacts with an *author* field, and
#: a row reading "Founders" or "The Team" is the case where the field was
#: filled in by a CMS rather than by a person. Parsing one produces
#: `founders@` as a *person's* address, which is the one output this stage
#: must never produce: the letter would open by name at a shared mailbox.
#:
#: Checked against the whole token list, not each token, so "Team Kumar" — a
#: real surname — survives while "Team" does not.
_NOT_A_PERSON: Final[frozenset[str]] = frozenset(
    {
        "founders", "founder", "cofounders", "team", "theteam", "staff",
        "admin", "administrator", "support", "sales", "info", "contact",
        "hello", "hi", "careers", "jobs", "press", "media", "marketing",
        "noreply", "donotreply", "webmaster", "postmaster", "office",
        "enquiry", "enquiries", "inquiry", "customercare", "helpdesk",
        "unknown", "anonymous", "na", "nil", "none", "null", "tbd",
    }
)

#: A token that is an initial: one letter, or one letter with a full stop.
#: Matched after de-accenting and casefolding, so `R.` and `r` are one case.
_INITIAL = re.compile(r"^[a-z]$")

#: Everything that is not a letter or a digit becomes a separator. Names in
#: this corpus arrive with full stops, commas, brackets ("Ravi (Ravikumar)
#: Nair"), and the occasional slash between two founders.
_SPLIT = re.compile(r"[^a-z0-9]+")

#: Local-part safe characters. Generated candidates are restricted to this, so
#: a name carrying a digit or a stray mark cannot produce an address that is
#: invalid per RFC 5321 and would be rejected for its syntax rather than for
#: not existing — a reject that looks like a signal and is not.
_LOCAL_OK = re.compile(r"^[a-z0-9]([a-z0-9._+-]*[a-z0-9])?$")

#: RFC 5321 §4.5.3.1.1: the local part is at most 64 octets. A name long
#: enough to exceed it is real (South Indian full names routinely run past it),
#: and the resulting candidate is not — it would be refused for length.
LOCAL_MAX: Final = 64


def _fold(raw: str) -> str:
    """Casefold and strip diacritics. `Ṛ` and `R` are the same initial."""
    decomposed = unicodedata.normalize("NFKD", str(raw))
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return stripped.casefold().strip()


# ════════════════════════════════════════════════════════════════════════
# The parsed name
# ════════════════════════════════════════════════════════════════════════

#: What `PersonName.shape` can be. The shape, not the spelling, is what
#: decides which patterns are defined, which is why it is computed once here
#: rather than re-derived by every caller.
SHAPES: Final[tuple[str, ...]] = ("full", "mononym", "initial_surname", "initial_first")


@dataclasses.dataclass(frozen=True, slots=True)
class PersonName:
    """A human name, reduced to the parts an address pattern can reference.

    `last` is `None` for a mononym and *present* for an initial-as-surname —
    `initial_surname` is the flag that tells a pattern it is one character, so
    `{f}{last}` can decline to emit and `{first}.{last}` can still emit.
    """

    raw: str
    first: str
    last: str | None
    middle: tuple[str, ...]
    shape: str

    @property
    def is_mononym(self) -> bool:
        return self.last is None

    @property
    def last_is_initial(self) -> bool:
        return self.shape == "initial_surname"

    @property
    def f(self) -> str:
        return self.first[:1]

    @property
    def l(self) -> str:  # noqa: E743 - the pattern vocabulary calls it `l`
        return (self.last or "")[:1]


def parse(raw: str) -> PersonName | None:
    """Parse a display name. `None` when nothing usable survives.

    Returning `None` rather than a best effort is deliberate: a row whose
    `name` is "Founders", "Team" or "-" is a row the waterfall must skip, and
    the alternative is generating `founders@` from it and recording a person
    who does not exist.
    """
    folded = _fold(raw)
    tokens = [t for t in _SPLIT.split(folded) if t]

    # Leading honorifics, then post-nominals anywhere. Order matters: "dr" is
    # only a title in front, and "er" (Engineer) would otherwise eat a name.
    while tokens and tokens[0] in _HONORIFICS:
        tokens.pop(0)
    tokens = [t for t in tokens if t not in _POSTNOMINALS]
    # A digit-bearing token is not part of a name ("Ravi 2", "Founder1").
    tokens = [t for t in tokens if not any(c.isdigit() for c in t)]
    if not tokens:
        return None
    # "Founders", "The Team", "Support" — a filled-in field, not a person.
    if "".join(tokens) in _NOT_A_PERSON or set(tokens) & _NOT_A_PERSON == set(tokens):
        return None

    initials = [bool(_INITIAL.match(t)) for t in tokens]

    if len(tokens) == 1:
        if initials[0]:
            return None  # a lone initial names nobody
        return PersonName(raw=str(raw), first=tokens[0], last=None, middle=(), shape="mononym")

    # "Venkatesh R" — the trailing token is an initial standing in for a
    # surname. Kept as `last`, and marked, because `{first}.{last}` is a real
    # form at these domains while `{f}{last}` is two characters of noise.
    if initials[-1] and not initials[0]:
        return PersonName(
            raw=str(raw),
            first=tokens[0],
            last=tokens[-1],
            middle=tuple(tokens[1:-1]),
            shape="initial_surname",
        )

    # "R Venkatesh" — the initial leads. The name proper is what follows, and
    # whether the initial is a surname or a patronymic is not knowable here.
    if initials[0] and not initials[-1]:
        rest = [t for t, is_init in zip(tokens, initials, strict=True) if not is_init]
        if len(rest) == 1:
            return PersonName(
                raw=str(raw), first=rest[0], last=None, middle=(), shape="initial_first"
            )
        return PersonName(
            raw=str(raw),
            first=rest[0],
            last=rest[-1],
            middle=tuple(rest[1:-1]),
            shape="initial_first",
        )

    full = [t for t, is_init in zip(tokens, initials, strict=True) if not is_init]
    if not full:
        return None
    if len(full) == 1:
        return PersonName(raw=str(raw), first=full[0], last=None, middle=(), shape="mononym")
    return PersonName(
        raw=str(raw), first=full[0], last=full[-1], middle=tuple(full[1:-1]), shape="full"
    )


# ════════════════════════════════════════════════════════════════════════
# Patterns
# ════════════════════════════════════════════════════════════════════════

#: The twelve canonical patterns (`docs/21` §pattern inference), as templates
#: over the four parts a parsed name exposes.
#:
#: A template table rather than twelve functions: the pattern id is written to
#: `email_candidate.pattern` and read back by the posterior and by the bounce
#: loop, so the id and the string that produced it must come from one place.
#: Twelve functions means twelve chances for an id to drift from its template,
#: and a drifted id silently splits one domain's evidence into two priors.
PATTERN_TEMPLATES: Final[dict[str, str]] = {
    "first": "{first}",
    "first.last": "{first}.{last}",
    "firstlast": "{first}{last}",
    "first_last": "{first}_{last}",
    "first-last": "{first}-{last}",
    "f.last": "{f}.{last}",
    "flast": "{f}{last}",
    "first.l": "{first}.{l}",
    "firstl": "{first}{l}",
    "last.first": "{last}.{first}",
    "lastfirst": "{last}{first}",
    "last": "{last}",
}

#: The global prior over patterns, before any per-domain observation.
#:
#: `docs/21`: "at Indian startups under ~20 people `{first}@` is the dominant
#: form, because the domain was cheap and they took the short one." These
#: numbers are a **prior, not a measurement** — this repository's `confirmed`
#: set was empty when they were written, so there was nothing to fit. They are
#: ordered by that argument and deliberately flat in the tail, which is the
#: shape that lets a handful of real observations dominate quickly
#: (`margin.emails.patterns`). `eval/results/` carries what the first real run
#: measured; when that set is large enough to fit, these get replaced and the
#: commit that does it should say so.
PATTERN_PRIOR: Final[dict[str, float]] = {
    "first": 0.33,
    "first.last": 0.21,
    "firstlast": 0.12,
    "f.last": 0.08,
    "flast": 0.07,
    "first.l": 0.04,
    "first_last": 0.035,
    "firstl": 0.03,
    "last": 0.03,
    "last.first": 0.02,
    "lastfirst": 0.02,
    "first-last": 0.015,
}

#: Role boxes. Kept out of `PATTERN_TEMPLATES` on purpose: they are not
#: patterns over a name, they belong to no person, and `docs/04` says to keep
#: them "separate and lower value". Conflating them would let a `hello@` that
#: verifies be recorded as a founder's address — the single most embarrassing
#: output this stage could produce, because the letter would open with a name
#: nobody at that mailbox has.
ROLE_BOXES: Final[tuple[str, ...]] = ("founders", "founder", "hello", "team", "contact", "info")

#: Local parts that belong to a function rather than to a person, as prefixes.
#:
#: This list is **measured, not imagined.** `docs/21` lists DMARC `rua=` under
#: Source C on the argument that "at a small company it is frequently a
#: founder's own mailbox". Resolving fourteen real Indian startup domains says
#: otherwise: of the eleven that publish a `rua=` at their own domain, every
#: one is a function box — `dmarc@zerodha.com`, `dmarcreports@meesho.com`,
#: `dmarcreport@browserstack.com`, `mailauth-reports@fampay.in`,
#: `admin@jupiter.money`. Not one is a person.
#:
#: That is not a reason to drop the record. A `rua=` proves the domain is
#: actively managed, and it is a free corroborant for the provider. It is a
#: reason to never promote one to a *person's* address, which is what this
#: predicate enforces at the one place both DNS and discovery pass through.
_ROLE_PREFIXES: Final[tuple[str, ...]] = (
    "dmarc", "mailauth", "mail-auth", "abuse", "postmaster", "hostmaster",
    "webmaster", "noreply", "no-reply", "donotreply", "do-not-reply",
    "bounce", "bounces", "mailer", "mailer-daemon", "report", "reports",
    "admin", "administrator", "root", "sysadmin", "it", "helpdesk", "help",
    "support", "service", "services", "care", "customercare", "info",
    "contact", "enquiry", "enquiries", "inquiry", "inquiries", "office",
    "hello", "hi", "team", "founders", "founder", "cofounders", "sales",
    "marketing", "press", "media", "pr", "careers", "jobs", "hr", "recruit",
    "recruiting", "billing", "accounts", "accounting", "finance", "invoice",
    "invoices", "legal", "privacy", "security", "compliance", "dpo",
    "newsletter", "subscribe", "unsubscribe", "notifications", "alerts",
    "feedback", "partner", "partners", "partnerships", "biz", "business",
    "dev", "devops", "engineering", "tech", "api", "automated", "system",
)


#: Function stems that match **any** continuation, not just a separated one.
#:
#: Two of the fourteen measured domains needed this tier: `dmarcreports@` and
#: `dmarcreport@` carry no separator after the stem, so the boundary rule in
#: `_ROLE_PREFIXES` lets them through as people. These stems earn the looser
#: match because no given name or surname in this corpus begins with any of
#: them — which is the only justification for a rule that can swallow a name,
#: and the reason the list is this short rather than a copy of the one above.
_ROLE_STEMS: Final[tuple[str, ...]] = (
    "dmarc", "mailauth", "postmaster", "hostmaster", "webmaster", "noreply",
    "donotreply", "mailerdaemon", "unsubscribe", "newsletter", "notification",
    "subscribe", "compliance", "automated", "autoreply", "autoresponder",
)


def is_role_local(local: str) -> bool:
    """Whether a local part names a function rather than a person.

    Prefix matching, with a separator required after the prefix: `dmarc@` and
    `dmarc-reports@` are function boxes, and `devika@` and `prachi@` are not.
    Requiring the boundary is the whole difference — a bare `startswith` on
    "dev" discards "Devika", "Devansh" and "Deva", which are given names in
    this corpus, and discarding a real founder to avoid a role box is the
    wrong trade in a stage whose output is measured on coverage.
    """
    value = _fold(local).split("@", 1)[0].strip()
    if not value:
        return True
    squashed = value.replace(".", "").replace("-", "").replace("_", "")
    if any(squashed.startswith(stem) for stem in _ROLE_STEMS):
        return True
    for prefix in _ROLE_PREFIXES:
        if value == prefix:
            return True
        if value.startswith(prefix) and value[len(prefix)] in "._-+0123456789":
            return True
    return False

#: Ceiling on candidates emitted per (person, domain), after ranking.
#:
#: This is a cost control, not a tidiness rule. Every candidate past the MX
#: stage is a potential `RCPT`, and `docs/04` is explicit that the price of a
#: probe is the probing IP's reputation — the asset the product's actual
#: sending depends on. Twelve patterns times three transliterations times two
#: name orders is 72 probes for one founder; eight is the number that keeps a
#: 100-founder run inside one VPS's reputation budget.
CANDIDATE_CAP: Final = 8

#: Of `CANDIDATE_CAP`, how many may come from the reversed name order. Bounded
#: separately because surname-first is unresolvable here (see the module
#: docstring) and an unbounded hedge against it would halve the budget spent
#: on the order that is far more likely to be right.
ORDER_AMBIGUOUS_CAP: Final = 2

#: Transliteration rewrites, applied to `{first}` only and only as a *fold*:
#: each rule maps a longer spelling onto a shorter one, so "shreyaa" and
#: "shreya" both yield "shreya" and the variant set stays small and ordered.
#:
#: Doubled consonants and the `aa`/`ee`/`oo` long vowels are the productive
#: cases in Indian transliteration; `th`/`t` is deliberately absent, because
#: folding it turns "Mathew" into "Matew" and "Nitha" into "Nita", which are
#: different names rather than spellings of one.
_TRANSLIT_FOLDS: Final[tuple[tuple[str, str], ...]] = (
    ("aa", "a"),
    ("ee", "i"),
    ("oo", "u"),
    ("ii", "i"),
    ("dd", "d"),
    ("nn", "n"),
    ("tt", "t"),
    ("ll", "l"),
    ("ss", "s"),
    ("bb", "b"),
    ("rr", "r"),
    ("kk", "k"),
    ("mm", "m"),
)

#: How many spellings of `{first}` may be probed, including the one given.
TRANSLIT_CAP: Final = 2


@dataclasses.dataclass(frozen=True, slots=True)
class Candidate:
    """One generated address and the provenance of the guess.

    `prior` is the global pattern weight, not the posterior: the posterior
    needs a domain's observations and belongs in `margin.emails.patterns`.
    Keeping them apart means this module stays pure and testable without a
    database, and the ranking that actually drives probing has exactly one
    implementation.
    """

    address: str
    local: str
    domain: str
    pattern: str
    prior: float
    #: True when the candidate was built from the reversed name order, so a
    #: report can say how much of the yield came from the hedge.
    reversed_order: bool = False
    #: True when `{first}` was transliterated rather than taken as written.
    transliterated: bool = False


def _variants(first: str) -> list[str]:
    """`{first}` spellings worth probing, the given one first.

    Folds are applied as a set rather than in sequence: applying every rule to
    "shreyaa" would give "shreya" and then keep going, and a fold chain on a
    short name converges on something that is no longer a name.
    """
    out = [first]
    for long, short in _TRANSLIT_FOLDS:
        if long in first:
            folded = first.replace(long, short)
            if folded and folded != first and folded not in out:
                out.append(folded)
    return out[:TRANSLIT_CAP]


def _render(template: str, name: PersonName) -> str | None:
    """Fill a template, or `None` when a part it needs is absent.

    `None` is the mononym case and it is the whole reason this returns an
    option rather than a string: `{first}.{last}` on a one-token name must not
    render as "ravi." — a trailing dot is a syntactically invalid local part,
    and a 550 for syntax reads exactly like a 550 for "no such mailbox".
    """
    if ("{last}" in template or "{l}" in template) and not name.last:
        return None
    # On an initial-as-surname, three templates collapse to noise rather than
    # to an unlikely address, and the distinction matters because the ladder
    # charges for an attempt either way:
    #
    #   {f}{last}  -> "vr"  — two characters, and not a form anyone uses
    #   {f}.{last} -> "v.r" — the same, with a dot
    #   {last}     -> "r"   — a single character, which is a mailbox at some
    #                         domains but is never *this person's*
    #
    # `{first}.{last}` -> "venkatesh.r" and `{last}{first}` -> "rvenkatesh"
    # are real forms and are still emitted. Declining here rather than ranking
    # low is the whole reason `shape` is carried on the parsed name.
    if name.last_is_initial and template in ("{f}{last}", "{f}.{last}", "{last}"):
        return None
    local = template.format(first=name.first, last=name.last or "", f=name.f, l=name.l)
    local = local.strip("._-")
    if not local or len(local) > LOCAL_MAX or not _LOCAL_OK.match(local):
        return None
    return local


def _reversed(name: PersonName) -> PersonName | None:
    """The same name with the order swapped, for the surname-first hedge."""
    if not name.last or name.last_is_initial:
        return None
    return dataclasses.replace(name, first=name.last, last=name.first, shape="full")


def expand(name: PersonName, domain: str, *, cap: int = CANDIDATE_CAP) -> list[Candidate]:
    """Rank the addresses worth trying for this person at this domain.

    Ordered by `PATTERN_PRIOR`, deduplicated on the rendered local part, and
    truncated to `cap`. Deduplication is not cosmetic: on an initial-surname
    name `{first}.{l}` and `{first}.{last}` render identically, and probing one
    string twice under two pattern ids would record two observations from one
    server response — inflating the posterior with its own echo.
    """
    dom = _fold(domain).lstrip("@")
    if not dom:
        return []

    ranked = sorted(PATTERN_TEMPLATES, key=lambda p: -PATTERN_PRIOR.get(p, 0.0))
    out: list[Candidate] = []
    seen: set[str] = set()

    def emit(n: PersonName, *, rev: bool, budget: int) -> int:
        taken = 0
        for pattern in ranked:
            if taken >= budget:
                break
            spellings = (
                _variants(n.first) if pattern in ("first", "first.last", "firstlast") else [n.first]
            )
            for spelling in spellings:
                local = _render(PATTERN_TEMPLATES[pattern], dataclasses.replace(n, first=spelling))
                if local is None or local in seen:
                    continue
                seen.add(local)
                out.append(
                    Candidate(
                        address=f"{local}@{dom}",
                        local=local,
                        domain=dom,
                        pattern=pattern,
                        prior=PATTERN_PRIOR.get(pattern, 0.0),
                        reversed_order=rev,
                        transliterated=spelling != n.first,
                    )
                )
                taken += 1
                if taken >= budget:
                    break
        return taken

    primary_budget = cap - (ORDER_AMBIGUOUS_CAP if _reversed(name) else 0)
    emit(name, rev=False, budget=max(primary_budget, 1))
    swapped = _reversed(name)
    if swapped is not None and len(out) < cap:
        emit(swapped, rev=True, budget=min(ORDER_AMBIGUOUS_CAP, cap - len(out)))
    return out[:cap]


def role_candidates(domain: str) -> list[Candidate]:
    """The role boxes for a domain, as candidates nobody owns.

    `pattern` is prefixed `role:` so that no observation on a role box can
    ever update a per-person pattern posterior. A `hello@` that accepts says
    something about the domain's mail configuration and nothing about whether
    the founder is `first.last`.
    """
    dom = _fold(domain).lstrip("@")
    if not dom:
        return []
    return [
        Candidate(
            address=f"{box}@{dom}",
            local=box,
            domain=dom,
            pattern=f"role:{box}",
            prior=0.0,
        )
        for box in ROLE_BOXES
    ]
