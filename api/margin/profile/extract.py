"""Résumé text to fields, each bound to the span it came from (§5.1).

Three properties, in the order they matter:

1. **Every field carries a span and a quote.** §5.1: "Every extracted item
   points back at the span it came from. Clicking a skill scrolls the document
   to the sentence that produced it." The span is a half-open `[start, end)`
   into the submitted text, and the quote is that slice, kept because the
   submitted text is discarded (§9.7). A field with neither is not emitted.
2. **It abstains.** §5.1's right-hand column has a fourth group — "claims the
   extractor was unsure about" — and this module fills it rather than pushing
   a guess into the confident set. A line that looks like an employer but has
   no date range, a skills blob that is really a sentence, a degree with no
   institution: `status="unsure"`, and S1 asks.
3. **Offsets are never invalidated.** Nothing here rewrites the input. Case
   folding happens on a slice of the *same length*; section boundaries are
   offsets; whitespace is matched, never collapsed. The one normalisation that
   does change text — `skills.normalise_skill` — is applied to the *value* and
   never to the quote, so the value is canonical and the quote is verbatim.

## Why rules and not a model

A model is the obvious answer and it is the wrong one here, for three reasons
specific to this milestone rather than general.

- **The exit criterion is field-level F1 ≥ 0.90 on a labelled set.** That is a
  measurement a rule set can be held to and a 7B model cannot: the same prompt
  returns different fields on different runs, and §8.7's `--fail-on-diff`
  discipline treats non-determinism in an extractor as a build failure rather
  than as noise.
- **Spans.** A generative extractor returns values, not offsets, and
  re-locating a returned value in the source is a second extraction problem
  with its own failure modes — a skill that appears in two sections binds to
  whichever one `str.find` reaches first. Rules produce the span as a
  by-product of matching, which is the only way §5.1's interaction is exact.
- **It is the user's own document.** The person is sitting in front of S1 with
  the résumé open, correcting what was read. A recall gap they can see and fix
  in one keystroke costs far less than a fluent invention they do not notice,
  and abstention is cheap in a UI built around correction.

The honest limit, stated here because `eval/e5_profile.py` cannot state it:
this handles the layout conventions of a plain-text or text-extracted
single-column résumé. A two-column PDF whose text layer interleaves columns
produces interleaved lines, and no rule set recovers from that. Detecting it
is in scope and saying so is the whole of the response — `layout_warning`,
surfaced by `POST /profile` rather than left as a thin extraction the person
has to diagnose themselves.
"""

from __future__ import annotations

import dataclasses
import hashlib
import re
from collections.abc import Sequence
from typing import Final

from margin.profile.skills import SKILL_ALIASES, SPLIT, normalise_skill

#: The closed field vocabulary. `eval/e5_profile.py` computes F1 per kind, so
#: a kind that is not here cannot be graded — which is the reason the list is
#: closed rather than the reason it is short.
FIELD_KINDS: Final[tuple[str, ...]] = (
    "name",
    "email",
    "phone",
    "link",
    "skill",
    "employer",
    "role",
    "employment_period",
    "institution",
    "degree",
    "artefact",
)

#: Section headings, mapped to the section name the extractors switch on.
#: Ordered longest-first within a line test, so "TECHNICAL SKILLS" is not read
#: as "SKILLS" with "TECHNICAL" left dangling.
_SECTIONS: Final[tuple[tuple[str, str], ...]] = (
    ("professional experience", "experience"),
    ("work experience", "experience"),
    ("relevant experience", "experience"),
    ("employment history", "experience"),
    ("experience", "experience"),
    ("employment", "experience"),
    ("work history", "experience"),
    # Bare "work". `work experience` and `work history` were here and this was
    # not, which E5's r03 found: a résumé whose headings are the single words
    # `work`, `education`, `skills` sectioned as one undivided header, so every
    # employer and role in it was missed while the contact details came out
    # fine — a thin extraction with no obvious cause.
    ("work", "experience"),
    ("technical skills", "skills"),
    ("core competencies", "skills"),
    ("skills & tools", "skills"),
    ("skills and tools", "skills"),
    ("skills", "skills"),
    ("technologies", "skills"),
    ("tech stack", "skills"),
    ("education", "education"),
    ("academics", "education"),
    ("academic background", "education"),
    ("projects", "projects"),
    ("personal projects", "projects"),
    ("side projects", "projects"),
    ("open source", "projects"),
    ("publications", "writing"),
    ("writing", "writing"),
    ("talks", "writing"),
    ("links", "links"),
    ("profiles", "links"),
    ("summary", "summary"),
    ("objective", "summary"),
    ("profile", "summary"),
    ("about", "summary"),
    ("awards", "awards"),
    ("honors", "awards"),
    ("honours", "awards"),
    ("certifications", "awards"),
    ("certificates", "awards"),
    ("interests", "other"),
    ("references", "other"),
    ("languages", "other"),
)

#: A heading is a short line that is one of the names above, with optional
#: trailing decoration. It is **not** detected by case: plenty of résumés write
#: "Experience" and plenty write a bullet in capitals.
_HEADING_MAX_WORDS: Final = 4

_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

#: Indian and international forms, with the separators résumés actually use.
#: Anchored on a ten-digit national number or a `+` country code so that a
#: six-digit PIN code and a date range are not phone numbers.
_PHONE = re.compile(
    r"(?<![\d-])(?:\+91[\s-]?|0)?(?:\d{5}[\s-]?\d{5}|\d{4}[\s-]?\d{3}[\s-]?\d{3}|"
    r"\d{3}[\s-]\d{3}[\s-]\d{4})(?![\d-])"
)

_URL = re.compile(
    r"\b(?:https?://|www\.)[A-Za-z0-9][A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]*"
    r"|\b(?:github\.com|gitlab\.com|linkedin\.com|medium\.com|substack\.com)"
    r"/[A-Za-z0-9._~:/?#@!$&'()*+,;=%-]+",
    re.IGNORECASE,
)

#: Hosts whose URL is an *artefact* — a thing the person made — rather than a
#: contact link. docs/06's evidence selection wants artefacts: they are what
#: §7.7 axis 2's "a cited piece of the sender's work" is made of.
_ARTEFACT_HOSTS: Final[frozenset[str]] = frozenset(
    {
        "github.com",
        "gitlab.com",
        "bitbucket.org",
        "medium.com",
        "substack.com",
        "dev.to",
        "hashnode.dev",
        "npmjs.com",
        "pypi.org",
        "huggingface.co",
        "kaggle.com",
        "arxiv.org",
    }
)

#: §0.4 and docs/00: LinkedIn is never scraped. A LinkedIn URL the *user* typed
#: into their own résumé is theirs to give and is stored as a `link` — but it
#: is never classified as an artefact, because an artefact is a thing a later
#: stage may fetch and read, and this one may not be.
NEVER_FETCH: Final[frozenset[str]] = frozenset({"linkedin.com", "www.linkedin.com"})

#: A date range in an experience or education line. The year is the part that
#: has to be right; the month is optional at both ends.
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_PERIOD = re.compile(
    rf"(?:{_MONTH}\s*,?\s*)?(?:19|20)\d{{2}}"
    rf"\s*(?:[-–—]|to|until|till)\s*"
    rf"(?:(?:{_MONTH}\s*,?\s*)?(?:19|20)\d{{2}}|present|current|now|date)",
    re.IGNORECASE,
)

#: One year, where a résumé gives no range: `Intern, Swiggy (2021)` or
#: `Intern, Swiggy, Jun 2021`. Only ever read off a line that already looks
#: like a title (see `_experience`), because a bare year anywhere else is as
#: likely to be "users since 2019" as the dates of a position.
_SINGLE_YEAR = re.compile(
    rf"(?:\(\s*)?(?:{_MONTH}\s*,?\s*)?(?<!\d)(?:19|20)\d{{2}}(?!\d)(?:\s*\))?\s*$",
    re.IGNORECASE,
)

#: A bracket pair left holding nothing once its dates were blanked out, as in
#: `Razorpay (2022 - 2025)`. Left in, it becomes part of the employer's name.
_EMPTY_BRACKETS = re.compile(r"[(\[]\s*[)\]]")

#: A year in brackets on an education line: `IIT Bombay (2022)`.
_PAREN_YEAR = re.compile(r"[(\[]\s*(?:19|20)\d{2}\s*[)\]]")


def _blank(pattern: re.Pattern[str], line: str) -> str:
    """`line` with every match of `pattern` overwritten by spaces.

    Spaces rather than deletion, so every offset after a match is still an
    offset into the same line, which is what keeps each span holding its quote.
    """
    return pattern.sub(lambda m: " " * len(m.group(0)), line)


#: Role titles that appear in Indian startup résumés. Used to split an
#: experience line into role and employer, and to decide which half is which
#: when the line has no separator at all. Longest first: "software engineer"
#: must not be found inside "software engineering intern" as the shorter match.
_ROLE_WORDS: Final[tuple[str, ...]] = tuple(
    sorted(
        (
            "software development engineer",
            "software engineering intern",
            "software engineer",
            "backend engineer",
            "back-end engineer",
            "frontend engineer",
            "front-end engineer",
            "full stack engineer",
            "full-stack engineer",
            "fullstack developer",
            "platform engineer",
            "infrastructure engineer",
            "site reliability engineer",
            "data engineer",
            "data scientist",
            "data analyst",
            "machine learning engineer",
            "ml engineer",
            "research engineer",
            "mobile engineer",
            "android engineer",
            "ios engineer",
            "devops engineer",
            "qa engineer",
            "test engineer",
            "security engineer",
            "engineering manager",
            "technical lead",
            "tech lead",
            "team lead",
            "product manager",
            "associate product manager",
            "product designer",
            "ux designer",
            "ui designer",
            "founding engineer",
            "co-founder",
            "cofounder",
            "founder",
            "engineering intern",
            "summer intern",
            "consultant",
            "developer",
            "designer",
            "engineer",
            "analyst",
            "manager",
            "intern",
            "cto",
            "ceo",
        ),
        key=len,
        reverse=True,
    )
)

#: Degree forms. The dotted and undotted spellings are both common and a
#: résumé may mix them in one document.
_DEGREE = re.compile(
    r"\b(?:b\.?\s?tech|m\.?\s?tech|b\.?\s?e\.?|m\.?\s?e\.?|b\.?\s?sc|m\.?\s?sc|"
    r"b\.?\s?c\.?a|m\.?\s?c\.?a|b\.?\s?com|m\.?\s?com|"
    r"ph\.?\s?d|mba|pgdm|bachelor(?:'?s)?|master(?:'?s)?|doctorate|diploma)\b"
    r"(?:\s+(?:of|in)\s+[A-Za-z&\s]{3,40})?",
    re.IGNORECASE,
)

#: Words that mark a line as an institution even with no degree on it.
_INSTITUTION_WORDS: Final[tuple[str, ...]] = (
    "indian institute of technology",
    "national institute of technology",
    "indian institute of science",
    "indian institute of management",
    "university",
    "college",
    "institute",
    "iit ",
    "nit ",
    "iiit",
    "iim ",
    "bits ",
    "polytechnic",
    "school of",
)

#: Separators an experience line uses between role, employer and place.
_LINE_SPLIT = re.compile(r"\s+[|–—]\s+|\s+-\s+|,\s+(?=[A-Z])|\s+at\s+|\s+@\s+")

#: Bullet leaders, so a bullet's text can be matched without its marker.
_BULLET = re.compile(r"^\s*(?:[-*•·•‣●▪⁃>]+|\d+[.)])\s*")

#: Separators the institution clause is bounded by.
_CLAUSE_SEPARATORS: Final[tuple[str, ...]] = (",", "|", " - ", " – ", "—")


@dataclasses.dataclass(frozen=True, slots=True)
class Extracted:
    """One field, bound to the text that produced it.

    `value` is canonical (a normalised skill, a trimmed employer name);
    `quote` is verbatim. Both are kept because they answer different
    questions: the value is what the matcher and the generator use, and the
    quote is what the person is shown when they ask *where did you get that?*
    """

    kind: str
    value: str
    span: tuple[int, int]
    quote: str
    confidence: float
    section: str
    status: str = "extracted"

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "value": self.value,
            "span": [self.span[0], self.span[1]],
            "quote": self.quote,
            "confidence": round(self.confidence, 3),
            "section": self.section,
            "status": self.status,
        }


@dataclasses.dataclass(frozen=True, slots=True)
class Extraction:
    """What one document yielded, plus what the extractor noticed about it."""

    fields: tuple[Extracted, ...]
    sections: tuple[tuple[str, int, int], ...]
    digest: str
    characters: int
    layout_warning: str | None = None

    def by_kind(self, kind: str) -> tuple[Extracted, ...]:
        return tuple(f for f in self.fields if f.kind == kind)

    @property
    def unsure(self) -> tuple[Extracted, ...]:
        return tuple(f for f in self.fields if f.status == "unsure")

    def as_dict(self) -> dict[str, object]:
        return {
            "fields": [f.as_dict() for f in self.fields],
            "sections": [{"name": n, "span": [a, b]} for n, a, b in self.sections],
            "resume_ref": self.digest,
            "characters": self.characters,
            "layout_warning": self.layout_warning,
            "counts": {k: len(self.by_kind(k)) for k in FIELD_KINDS if self.by_kind(k)},
            "unsure": len(self.unsure),
        }


# ════════════════════════════════════════════════════════════════════════
# sectioning
# ════════════════════════════════════════════════════════════════════════


def _lines(text: str) -> list[tuple[int, int, str]]:
    r"""Every line as `(start, end, text)`, offsets into `text`.

    Built by walking rather than by `splitlines()` because the offsets are the
    product: `splitlines` discards how long each separator was, so on a
    `\r\n` document every span after the first line would be off by the number
    of lines above it.
    """
    out: list[tuple[int, int, str]] = []
    pos = 0
    n = len(text)
    while pos <= n:
        nl = text.find("\n", pos)
        if nl == -1:
            if pos < n:
                out.append((pos, n, text[pos:n]))
            break
        out.append((pos, nl, text[pos:nl]))
        pos = nl + 1
    return out


def _heading(line: str) -> str | None:
    """The section a line is a heading for, or `None`.

    A heading is short, has no sentence punctuation, and *is* one of the known
    names once its decoration is stripped. "Experience building payments
    systems" is a summary sentence and not a heading, which is why the word
    count is checked before the name is.
    """
    s = line.strip().strip("_=-—–~*#:").strip()
    if not s or len(s) > 48:
        return None
    if len(s.split()) > _HEADING_MAX_WORDS:
        return None
    if any(c in s for c in ".;!?@"):
        return None
    folded = re.sub(r"\s+", " ", s).casefold()
    for name, section in _SECTIONS:
        if folded == name:
            return section
    return None


def _sections(text: str) -> list[tuple[str, int, int]]:
    """Split into `(name, start, end)`, offsets into `text`.

    Everything before the first heading is the `header` section: it is where
    the name and the contact details live, and treating it as a section rather
    than as a special case means the header's fields carry a section label like
    every other field's.
    """
    marks: list[tuple[str, int, int]] = []
    for start, end, line in _lines(text):
        name = _heading(line)
        if name is not None:
            marks.append((name, start, end))
    if not marks:
        return [("header", 0, len(text))]
    out: list[tuple[str, int, int]] = []
    if marks[0][1] > 0:
        out.append(("header", 0, marks[0][1]))
    for i, (name, _start, end) in enumerate(marks):
        body_start = min(end + 1, len(text))
        body_end = marks[i + 1][1] if i + 1 < len(marks) else len(text)
        if body_end > body_start:
            out.append((name, body_start, body_end))
    return out


# ════════════════════════════════════════════════════════════════════════
# the field extractors
# ════════════════════════════════════════════════════════════════════════


def _emit(
    kind: str,
    value: str,
    span: tuple[int, int],
    text: str,
    confidence: float,
    section: str,
    status: str = "extracted",
) -> Extracted | None:
    """Build one field, or nothing if the span does not hold.

    The span check is not defensive padding: an extractor that computes an
    offset arithmetically can be wrong, and a field whose quote does not come
    from its span is the one defect this module cannot be allowed to ship —
    §5.1's interaction would scroll the document to the wrong sentence, and
    the person would conclude the system is reading something else.
    """
    value = value.strip()
    if not value:
        return None
    start, end = span
    if not (0 <= start < end <= len(text)):
        return None
    return Extracted(
        kind=kind,
        value=value,
        span=(start, end),
        quote=text[start:end],
        confidence=confidence,
        section=section,
        status=status,
    )


def _host_of(raw: str) -> str:
    host = re.sub(r"^(?:https?://)?(?:www\.)?", "", raw, flags=re.IGNORECASE)
    return host.split("/")[0].casefold()


def _contacts(
    text: str, section: str, a: int, b: int, *, urls_are_artefacts: bool = True
) -> list[Extracted]:
    out: list[Extracted] = []
    window = text[a:b]
    for m in _EMAIL.finditer(window):
        f = _emit("email", m.group(0), (a + m.start(), a + m.end()), text, 0.98, section)
        if f:
            out.append(f)
    for m in _PHONE.finditer(window):
        digits = re.sub(r"\D", "", m.group(0))
        if not 10 <= len(digits) <= 13:
            continue
        f = _emit("phone", m.group(0).strip(), (a + m.start(), a + m.end()), text, 0.9, section)
        if f:
            out.append(f)
    for m in _URL.finditer(window):
        raw = m.group(0).rstrip(".,;)")
        host = _host_of(raw)
        kind = "artefact" if (urls_are_artefacts and host in _ARTEFACT_HOSTS) else "link"
        # A bare `github.com/<user>` with no repository is a profile, not a
        # thing made. Axis 2 cites a *piece of work*, so the distinction is
        # load-bearing rather than pedantic.
        if kind == "artefact" and host in {"github.com", "gitlab.com", "bitbucket.org"}:
            _, _, path = raw.partition(host)
            if path.strip("/").count("/") < 1:
                kind = "link"
        f = _emit(
            kind,
            raw,
            (a + m.start(), a + m.start() + len(raw)),
            text,
            0.95 if kind == "link" else 0.85,
            section,
        )
        if f:
            out.append(f)
    return out


def _name(text: str, header: tuple[int, int] | None) -> Extracted | None:
    """The first header line that looks like a person's name.

    Two to five capitalised words, no digits, no `@`, no URL. This is the field
    with the highest cost of being wrong — it is what a letter is signed with —
    so it abstains readily: a header whose first line is an address or a job
    title yields nothing, and S1 asks.
    """
    if header is None:
        return None
    a, b = header
    for start, _end, line in _lines(text[a:b]):
        s = line.strip()
        if not s or _EMAIL.search(s) or _URL.search(s) or any(c.isdigit() for c in s):
            continue
        words = s.split()
        if not 2 <= len(words) <= 5:
            continue
        if not all(w[0].isupper() or w.isupper() for w in words if w[:1].isalpha()):
            continue
        # A capitalised skills line is not a name. Only the alias table is
        # consulted, because `normalise_skill` passes unknown tokens through
        # and every name is an unknown token.
        if s.casefold() in SKILL_ALIASES or s.casefold() in set(SKILL_ALIASES.values()):
            continue
        if any(w in s.casefold() for w in _ROLE_WORDS):
            continue
        offset = a + start + (len(line) - len(line.lstrip()))
        return _emit("name", s, (offset, offset + len(s)), text, 0.8, "header")
    return None


def _skills(text: str, section: str, a: int, b: int) -> list[Extracted]:
    """Skills from a skills section.

    Every skill's span is its own occurrence, walked alongside the split rather
    than searched for: a value that has been normalised cannot be found in the
    source at all, and `str.find` on the raw token would bind the second
    "Python" to the first one's offset.
    """
    out: list[Extracted] = []
    for start, _end, line in _lines(text[a:b]):
        bare = _BULLET.sub("", line)
        lead = len(line) - len(bare)
        # "Languages: Python, Go" — the label is dropped, the colon is where
        # the values begin, and the offset moves with it.
        colon = bare.find(":")
        if 0 < colon <= 28 and not _URL.search(bare[:colon]):
            lead += colon + 1
            bare = bare[colon + 1 :]
        if not bare.strip():
            continue
        # A sentence in a skills section is prose, not a list. Emitted whole
        # and unsure rather than shredded into words.
        if len(bare.split()) > 14 and bare.count(",") < 2:
            body = bare.rstrip()
            offset = len(body) - len(body.strip())
            f = _emit(
                "skill",
                body.strip()[:120],
                (a + start + lead + offset, a + start + lead + len(body)),
                text,
                0.3,
                section,
                status="unsure",
            )
            if f:
                out.append(f)
            continue
        pos = 0
        for part in SPLIT.split(bare):
            idx = bare.find(part, pos)
            if idx < 0:
                idx = pos
            pos = idx + len(part)
            value = normalise_skill(part)
            if not value:
                continue
            raw = part.strip()
            raw_at = idx + part.find(raw)
            f = _emit(
                "skill",
                value,
                (a + start + lead + raw_at, a + start + lead + raw_at + len(raw)),
                text,
                0.9,
                section,
            )
            if f:
                out.append(f)
    return out


def _split_parts(remainder: str) -> list[tuple[int, str]]:
    """The pieces of an experience line, each with its offset in `remainder`."""
    parts: list[tuple[int, str]] = []
    pos = 0
    for piece in _LINE_SPLIT.split(remainder):
        if not piece:
            continue
        idx = remainder.find(piece, pos)
        if idx < 0:
            idx = pos
        pos = idx + len(piece)
        if piece.strip():
            parts.append((idx, piece))
    return parts


def _experience(text: str, section: str, a: int, b: int) -> list[Extracted]:
    """Employer, role and period from an experience section.

    The anchor is the **date range**, not the line's shape. A line with a
    period is a position; a line without one is either a bullet about a
    position or a heading the sectioner missed, and in both cases guessing an
    employer out of it is how a letter ends up addressed to a project.
    """
    out: list[Extracted] = []
    rows = [(start, line) for start, _end, line in _lines(text[a:b])]
    #: Index of a line whose own date range belongs to the line above it, so
    #: the loop does not read it a second time as a position of its own.
    consumed: set[int] = set()

    def next_dateline(i: int) -> tuple[int, re.Match[str]] | None:
        """The next non-empty line, if it is **nothing but** a date range.

        `Platform Engineer, Chargebee` / `Apr 2022 - Present` is one position
        written over two lines, and it is a common enough layout that E5's r07
        is built from it. Before this, the title line had no date to anchor on
        so it came out as an `unsure` role holding the whole line —
        `"Platform Engineer, Chargebee"` as a single role value — and the
        employer was missed entirely. Two wrong fields and a missing one, from
        a document a person would call unremarkable.

        The test is deliberately `fullmatch`-shaped: a line that is only a date
        range cannot be anything else, so pairing it with the line above is
        safe. A line that merely *contains* a date is a bullet about a
        position and is left alone.
        """
        for j in range(i + 1, len(rows)):
            candidate = _BULLET.sub("", rows[j][1]).strip()
            if not candidate:
                continue
            m = _PERIOD.search(candidate)
            if m is not None and m.group(0).strip() == candidate:
                return j, m
            return None
        return None

    for i, (start, line) in enumerate(rows):
        if i in consumed:
            continue
        bare = _BULLET.sub("", line)
        lead = len(line) - len(bare)
        stripped = bare.strip()
        if not stripped:
            continue
        base = a + start + lead
        period = _PERIOD.search(bare)
        period_base = base
        remainder: str | None = None

        if period is None:
            folded = stripped.casefold()
            titled = any(w in folded for w in _ROLE_WORDS) and len(stripped.split()) <= 12
            looks_like_a_title = titled and not stripped.endswith(".")
            paired = next_dateline(i) if looks_like_a_title else None
            if paired is None and titled and lead == 0 and stripped.endswith("."):
                # `Cognifyz IT Solutions Pvt. Ltd. | Python Development
                # Intern.` over `Jun 2026 – July2026`: a full stop at the end
                # of a title. The rule against one keeps a bullet's sentence
                # from becoming a job, but a line that is not a bullet and has
                # nothing but a date range under it is a title however it is
                # punctuated. Without this the dates were read as a position
                # of their own, and the employer and the role were lost.
                paired = next_dateline(i)
                looks_like_a_title = paired is not None
            single = (
                _SINGLE_YEAR.search(bare) if looks_like_a_title and paired is None else None
            )
            if paired is not None:
                # The dates are on the next line. Read them from there, and
                # treat this whole line as the role-and-employer remainder.
                j, period = paired
                consumed.add(j)
                j_start, j_line = rows[j]
                j_bare = _BULLET.sub("", j_line)
                period_base = a + j_start + (len(j_line) - len(j_bare))
                remainder = bare
            elif single is not None:
                # `Software Engineering Intern, Swiggy (2021)`: one year, not
                # a range. Before this the line came out as an `unsure` role
                # holding the whole line, and the employer was lost.
                period = single
            elif looks_like_a_title:
                # No dates anywhere near it. An abstention rather than
                # nothing at all — the person did hold the job, and S1 asks.
                at = bare.find(stripped)
                f = _emit(
                    "role",
                    stripped,
                    (base + at, base + at + len(stripped)),
                    text,
                    0.45,
                    section,
                    status="unsure",
                )
                if f:
                    out.append(f)
                continue
            else:
                continue

        # The quote is the dates themselves, without the brackets a single
        # year was written in, so S1 highlights `2021` and not `(2021)`.
        when = period.group(0)
        lead_in = len(when) - len(when.lstrip(" ([")) if period.re is _SINGLE_YEAR else 0
        when = when.strip(" ()[]") if period.re is _SINGLE_YEAR else when
        f = _emit(
            "employment_period",
            re.sub(r"\s+", " ", when).strip(),
            (
                period_base + period.start() + lead_in,
                period_base + period.start() + lead_in + len(when),
            ),
            text,
            0.92 if period.re is _PERIOD else 0.75,
            section,
        )
        if f:
            out.append(f)

        if remainder is None:
            # The line minus its date range is role and employer in some
            # order. The range is blanked rather than cut out, so every offset
            # after it is still an offset into the same line.
            remainder = (
                bare[: period.start()]
                + " " * (period.end() - period.start())
                + bare[period.end() :]
            )
        # `Razorpay (2022 - 2025)` blanks to `Razorpay (           )`, and the
        # empty brackets were being read as part of the employer's name.
        remainder = _blank(_EMPTY_BRACKETS, remainder)
        parts = _split_parts(remainder)
        role_part: tuple[int, str] | None = None
        employer_part: tuple[int, str] | None = None
        for idx, piece in parts:
            folded = piece.casefold()
            if role_part is None and any(w in folded for w in _ROLE_WORDS):
                role_part = (idx, piece)
            elif employer_part is None:
                employer_part = (idx, piece)
        if role_part is None and parts:
            # No recognised title. The first part is the employer, on the
            # convention that a résumé leads with the company when it does not
            # lead with a title — and the role is left unsaid rather than
            # invented, because a wrong role is a sentence a founder can
            # contradict.
            employer_part = parts[0]
        for kind, part, conf in (
            ("role", role_part, 0.85),
            ("employer", employer_part, 0.8),
        ):
            if part is None:
                continue
            idx, piece = part
            value = piece.strip(" ,;|-–—\t")
            if kind == "role":
                # A title's closing full stop is punctuation, not part of the
                # title. An employer keeps its own: `Pvt. Ltd.` ends in one.
                value = value.rstrip(". ")
            if not value or len(value) > 80:
                continue
            at = idx + piece.find(value)
            f = _emit(kind, value, (base + at, base + at + len(value)), text, conf, section)
            if f:
                out.append(f)
    return out


def _clause_around(bare: str, at: int) -> tuple[int, int]:
    """The clause containing offset `at`, bounded by a résumé's separators."""
    left = 0
    for sep in _CLAUSE_SEPARATORS:
        found = bare.rfind(sep, 0, at)
        if found >= 0:
            left = max(left, found + len(sep))
    right = len(bare)
    for sep in _CLAUSE_SEPARATORS:
        found = bare.find(sep, at)
        if found > at:
            right = min(right, found)
    return left, right


def _education(text: str, section: str, a: int, b: int) -> list[Extracted]:
    out: list[Extracted] = []
    for start, _end, line in _lines(text[a:b]):
        bare = _BULLET.sub("", line)
        lead = len(line) - len(bare)
        if not bare.strip():
            continue
        base = a + start + lead
        folded = bare.casefold()
        inst_at = min(
            (folded.find(w) for w in _INSTITUTION_WORDS if w in folded),
            default=-1,
        )
        degree = _DEGREE.search(bare)
        if degree is not None:
            matched = degree.group(0).rstrip()
            value = re.sub(r"\s+", " ", matched).strip(" ,")
            f = _emit(
                "degree",
                value,
                (base + degree.start(), base + degree.start() + len(matched)),
                text,
                0.88 if inst_at >= 0 else 0.6,
                section,
                status="extracted" if inst_at >= 0 else "unsure",
            )
            if f:
                out.append(f)
        if inst_at >= 0:
            # The institution is the clause the keyword sits in, bounded by the
            # separators a résumé uses — not the whole line, which also holds
            # the degree and the years. The years are blanked first: the ` - `
            # inside `IIT Bombay (2018 - 2022)` is a separator too, and it cut
            # the institution to `IIT Bombay (2018`.
            masked = _blank(_EMPTY_BRACKETS, _blank(_PAREN_YEAR, _blank(_PERIOD, bare)))
            left, right = _clause_around(masked, inst_at)
            cleaned = masked[left:right]
            value = cleaned.strip(" ,;|-–—\t")
            if value:
                at = left + cleaned.find(value) if value in cleaned else left
                f = _emit(
                    "institution",
                    re.sub(r"\s{2,}", " ", value),
                    (base + at, base + at + len(value)),
                    text,
                    0.9,
                    section,
                )
                if f:
                    out.append(f)
    return out


#: The mining vocabulary: every canonical skill the alias table knows, plus
#: every alias, longest first so `machine learning` wins over `learning`.
_MINING_VOCABULARY: Final[tuple[str, ...]] = tuple(
    sorted(
        {*SKILL_ALIASES.keys(), *SKILL_ALIASES.values()},
        key=len,
        reverse=True,
    )
)


#: The text a résumé shows where a link is — `[GitHub]`, `Demo`, `(Code)` —
#: which names where the work lives, not the work.
_LINK_LABEL: Final = re.compile(
    r"[\[(]?\s*(?:github|gitlab|bitbucket|link|links|demo|live|live demo|code|"
    r"source|source code|repo|repository|website|site|paper|video|preview|app)\s*[\])]?",
    re.IGNORECASE,
)

#: Separators a projects line puts between the thing's name and its
#: description or URL. Ordered longest-first so " — " is not read as "-".
_PROJECT_SEPARATORS: Final[tuple[str, ...]] = (" — ", " – ", " -- ", " - ", " | ", ": ")


def _projects(text: str, section: str, a: int, b: int) -> list[Extracted]:
    """The **name** of each thing the person made, not the URL beside it.

    `_contacts` classifies a repository URL as an artefact, which is right in
    an experience bullet where there is nothing else to take. In a projects
    section it is wrong: the line gives the thing a name, and the name is what
    a letter can use. §7.7's axis 2 cites "a piece of the sender's work", and
    the sentence that gets written is *I wrote pgbouncer-exporter*, never *I
    wrote github.com/arjunrao/pgbouncer-exporter*.

    E5's r05 is the case: two projects, both named, both with the name
    discarded in favour of a URL — and one of them (`litestream-notes`, a
    write-up with no repository) lost entirely, because it had no URL to be
    mistaken for it.

    A line is read as a named project when the text before its first separator
    is short, free of sentence punctuation, and not itself a URL. Everything
    else in the section is left to `_mined_skills`, which is the right
    treatment for a projects section written as prose.
    """
    out: list[Extracted] = []
    for start, _end, line in _lines(text[a:b]):
        bare = _BULLET.sub("", line)
        lead = len(line) - len(bare)
        stripped = bare.strip()
        if not stripped:
            continue
        base = a + start + lead

        cut = len(stripped)
        for separator in _PROJECT_SEPARATORS:
            found = stripped.find(separator)
            if found > 0:
                cut = min(cut, found)
        name = stripped[:cut].strip(" ,;|-–—	")
        if not name or len(name.split()) > 6 or len(name) > 60:
            continue
        if any(c in name for c in ".;!?@") and not re.fullmatch(r"[\w.+-]+", name):
            continue
        if _URL.search(name) or _EMAIL.search(name):
            continue
        if _LINK_LABEL.fullmatch(name):
            # `[GitHub]` printed at the end of a project's last line is where
            # the link was, not a second project. A real résumé put four of
            # them on separate lines, and one was read as a project the
            # letter could have cited: "I built [GitHub]".
            continue

        at = bare.find(name)
        if at < 0:
            continue
        f = _emit("artefact", name, (base + at, base + at + len(name)), text, 0.8, section)
        if f:
            out.append(f)
    return out


def _mined_skills(
    text: str,
    known: set[str],
    sections: list[tuple[str, int, int]],
    *,
    exclude: Sequence[tuple[int, int]] = (),
) -> list[Extracted]:
    """Skills named in experience and project prose that the skills section
    omitted.

    Bounded deliberately to the alias table's own range, matched on a word
    boundary. Free mining over prose yields "systems", "scale" and "team" —
    words a letter cannot use as evidence of capability — and the whole value
    of §7.7's axis 1 is that both sides mean the same thing by a token.

    **`exclude` is the spans of the role and employer fields already found,
    and it is what stops a job title becoming a capability.** The alias table
    deliberately contains `backend` and `full stack` — they are skills in a job
    posting, which is the other side this axis intersects — so mining
    `Backend Engineer | Razorpay` yielded the skills `backend` and `razorpay`.
    Both are wrong in the same way and the second is worse: `razorpay` is the
    employer's name, and a profile claiming it as a capability would match
    every payments company in the corpus on `capability_fit`'s numerator while
    naming nothing the person can do. E5 found five of these across eight
    documents, all of them inside a span this module had already identified as
    a title.

    A token is mined only from prose that is not part of a title. The same
    token inside a bullet still counts, which is the point: "wrote the backend
    for the ledger" is a claim about work, `Backend Engineer` is a job.
    """
    out: list[Extracted] = []
    seen: set[str] = set(known)
    blocked = tuple(exclude)

    def inside_a_title(start: int, end: int) -> bool:
        return any(start < hi and end > lo for lo, hi in blocked)

    for name, a, b in sections:
        if name not in {"experience", "projects", "summary", "writing"}:
            continue
        folded = text[a:b].casefold()
        for token in _MINING_VOCABULARY:
            if len(token) < 3:
                continue
            value = normalise_skill(token)
            if not value or value in seen:
                continue
            pattern = re.compile(
                rf"(?<![A-Za-z0-9+#.]){re.escape(token)}(?![A-Za-z0-9+#])"
            )
            for m in pattern.finditer(folded):
                start, end = a + m.start(), a + m.end()
                if inside_a_title(start, end):
                    continue
                seen.add(value)
                f = _emit("skill", value, (start, end), text, 0.65, name)
                if f:
                    out.append(f)
                break
    return out


def _layout_warning(text: str, fields: list[Extracted]) -> str | None:
    """The one failure the module docstring admits it cannot recover from.

    A two-column PDF's text layer interleaves the columns, which shows up as
    many very short lines with no date ranges anywhere. Said out loud rather
    than returned as a thin extraction the person has to diagnose themselves.
    """
    lines = [t for _a, _b, t in _lines(text) if t.strip()]
    if not lines:
        return "The document is empty."
    if len(lines) <= 2 and len(text.strip()) > 400:
        # The other direction of the same failure. A PDF copied out of some
        # viewers arrives as one unbroken paragraph, and every anchor this
        # module uses is a line: sectioning finds nothing, `_experience` finds
        # no date-anchored rows, and what survives is a handful of contact
        # fields mined from a document that had an employment history in it.
        # Thin enough to look like a sparse résumé, so it would not trip the
        # `len(fields) < 4` branch below, and wrong in a way the person cannot
        # see from the correction screen — only from the jobs that are missing.
        return (
            "The whole document arrived as one line, so its sections could not be "
            "found and any job history was not read. Paste it again keeping the "
            "line breaks, or correct the fields below by hand."
        )
    if len(lines) >= 12:
        short = sum(1 for t in lines if len(t.strip()) < 24) / len(lines)
        if short > 0.7 and not any(f.kind == "employment_period" for f in fields):
            return (
                "Most lines are very short and no date ranges were found, which is "
                "what a two-column PDF looks like after text extraction. Paste the "
                "text one column at a time, or correct the fields below by hand."
            )
    if len(fields) < 4:
        return "Very little was recognised. Check that the text pasted in full."
    return None


def extract_resume(text: str) -> Extraction:
    """Extract every field from one résumé, with spans into `text`.

    The input is the submitted document verbatim. It is **not** stored by this
    function and the caller must not store it either; `Extraction.digest` is
    what survives (§9.7 and the M5 exit criterion).
    """
    if text is None:
        text = ""
    digest = "sha256:" + hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    sections = _sections(text)
    header = next(((a, b) for n, a, b in sections if n == "header"), None)

    fields: list[Extracted] = []
    name = _name(text, header)
    if name is not None:
        fields.append(name)

    for section, a, b in sections:
        # Contacts are looked for in every section but the two where a URL is
        # always somebody else's: an experience bullet and a project line are
        # where a repository URL usually sits, and a links section is where the
        # rest live.
        if section not in {"education", "skills"}:
            # In a projects section the named thing is the artefact and the
            # URL is only where to see it — see `_projects`.
            fields.extend(
                _contacts(text, section, a, b, urls_are_artefacts=section != "projects")
            )
        if section == "projects":
            fields.extend(_projects(text, section, a, b))
        if section == "skills":
            fields.extend(_skills(text, section, a, b))
        elif section == "experience":
            fields.extend(_experience(text, section, a, b))
        elif section == "education":
            fields.extend(_education(text, section, a, b))

    declared = {f.value for f in fields if f.kind == "skill"}
    titles = [f.span for f in fields if f.kind in {"role", "employer", "institution"}]
    fields.extend(_mined_skills(text, declared, sections, exclude=titles))

    # Deduplicate on `(kind, value)`, keeping the most confident occurrence and
    # therefore its span. Two mentions of Postgres are one capability, and the
    # span shown should be the one in the skills line rather than the one
    # buried in a bullet.
    best: dict[tuple[str, str], Extracted] = {}
    for f in fields:
        key = (f.kind, f.value.casefold())
        prior = best.get(key)
        if prior is None or f.confidence > prior.confidence:
            best[key] = f
    ordered = tuple(sorted(best.values(), key=lambda f: (f.span[0], f.kind)))

    return Extraction(
        fields=ordered,
        sections=tuple(sections),
        digest=digest,
        characters=len(text),
        layout_warning=_layout_warning(text, list(ordered)),
    )
