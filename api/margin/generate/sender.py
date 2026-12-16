"""The sender, as the letter is allowed to describe them.

§7.8's contract binds every claim about the **recipient** to a fact in the
ledger. It said nothing about claims about the **sender**, and
`gates.makes_claim` filled the silence with a carve-out: a first-person
sentence with no proper noun asserts nothing, so it needs no binding. That was
enough while letters said nothing about the person writing them. It is not
enough for a letter that sounds like a person, because the one thing a founder
reads a cold letter for is the sentence about what the sender has done, and
that sentence names things: "I built NEMESIS, an event-sourced platform, in
Python and Postgres."

Two failures were possible, and the old rules had both:

1. **The true sentence was refused.** "I built NEMESIS" has a proper noun, so
   `makes_claim` called it a claim, G1 found no binding, and the letter was
   rejected for telling the truth about its own author. A model that learned
   from the feedback would write "I build things", which is the generic letter
   this whole project exists to stop.
2. **An invented sentence passed.** "I've run kubernetes in production for
   years" has no proper noun the regex can see, so it was not a claim, nothing
   checked it, and a letter could put a skill on the sender's résumé that is
   not on it.

## The résumé is the sender's ledger

`Sender` is built from the profile's **live fields** — the spans the person
reviewed in S1 and did not remove — and it is the only thing the composer is
told about them. A sentence *about the sender* (it speaks in the first person
and addresses nobody else) is then held to that material the way a sentence
about the recipient is held to its facts:

- **every name and number in it must come from the résumé**, and
- **every skill it names must be one of the résumé's skills.**

A sentence that meets both needs no fact binding: the résumé supports it, and
the résumé is the sender's own document, which they have read. A sentence that
fails either is a claim about the sender that nothing supports, and G1 refuses
it with the words it could not find, so the regeneration knows what to drop.

**What this does not check, said plainly.** It checks the *specifics* —
names, numbers and skills — and not the verbs around them. "I led the NEMESIS
team" and "I built NEMESIS" pass equally when the résumé says only "NEMESIS
Event-Sourced Civic Accountability Platform". That is the same gap
`CoverageEntailment` declares for recipient claims, and it is narrower here,
because the person reading the draft is the one person who knows exactly what
they did.

**Contact details never reach the composer.** Phone and email are in the
profile because S1 extracts them; they are not material for a letter, and the
cheapest way to keep a provider from seeing them is never to put them in the
brief.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable, Iterable, Sequence
from typing import Any, Final

from margin.profile import skills as skills_mod

#: Field kinds that describe the sender's work. `phone`, `email` and links are
#: excluded on purpose (see the module docstring); `name` is read separately.
MATERIAL_KINDS: Final[tuple[str, ...]] = (
    "role",
    "employer",
    "employment_period",
    "artefact",
    "skill",
    "degree",
    "institution",
)

#: How many skills the composer is shown. The résumé in the dev database has
#: 53; a prompt that lists all of them invites a letter that lists them too.
#: The skills a ranking reason names come first, because those are the ones
#: this recipient's facts are about.
MAX_PROMPT_SKILLS: Final = 12
MAX_PROMPT_PROJECTS: Final = 4

#: Skills a résumé supports without naming them, because it names a tool that
#: is only used for them. Deliberately short, and one-directional: a résumé
#: naming scikit-learn supports "machine learning"; one naming "machine
#: learning" does not support scikit-learn. Measured need, 2026-12-16: four of
#: six letters to the dev profile (scikit-learn, xgboost, feature engineering,
#: model evaluation) were refused for saying "machine learning" or "ML".
IMPLIED_SKILLS: Final[dict[str, frozenset[str]]] = {
    "machine learning": frozenset(
        {"scikit-learn", "xgboost", "pytorch", "tensorflow", "keras", "lightgbm",
         "feature engineering", "model evaluation", "deep learning"}
    ),
    "deep learning": frozenset({"pytorch", "tensorflow", "keras"}),
    "data science": frozenset({"pandas", "scikit-learn", "xgboost"}),
}
#: Abbreviations of an implied skill, as a capitalised token would appear.
_SKILL_ABBREVIATIONS: Final[dict[str, str]] = {"ml": "machine learning", "dl": "deep learning"}

#: Capitalised words that are not claims about anyone: the pronoun, the days
#: and months a sentence may use to propose a time, and the greeting and
#: sign-off words a sentence-initial rule does not see after a dash.
_ORDINARY_CAPITALS: Final[frozenset[str]] = frozenset(
    {
        "i", "i'm", "i’m", "i've", "i’ve", "i'd", "i’d", "i'll", "i’ll",
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
        "january", "february", "march", "april", "may", "june", "july", "august",
        "september", "october", "november", "december",
        "hi", "hey", "hello", "thanks", "thank", "cheers", "best", "regards",
        "ok", "okay",
    }
)

#: Ordinary English words, capitalised only because a sentence starts with
#: them. `unsupported` treats the first word of a sentence as a possible name
#: ("NEMESIS taught me…" starts with the claim), and refused every one of
#: these: "My main tools are Python", "At Ledgerly I shipped…", "Recently I
#: built…". That is why every sentence about the sender began "I built" or
#: "I worked on". Only in that position. A capitalised word anywhere else is
#: still read as a name.
_SENTENCE_STARTERS: Final[frozenset[str]] = frozenset(
    [
        "a", "an", "the", "this", "that", "these", "those", "my", "our", "each",
        "every", "some", "any", "all", "both", "most", "many", "much", "several", "few",
        "no", "another", "such", "one", "at", "in", "on", "for", "with",
        "from", "to", "by", "of", "as", "after", "before", "during", "over", "under",
        "since", "until", "through", "across", "around", "about", "between", "within",
        "without", "into", "onto", "upon", "like", "unlike", "besides", "beside",
        "despite", "via", "per", "outside", "inside", "beyond", "among", "along",
        "toward", "towards", "and", "but", "or", "so", "yet", "nor", "because", "while",
        "when", "where", "whereas", "although", "though", "if", "once", "unless",
        "whether", "then", "also", "plus", "recently", "currently", "previously",
        "lately", "now", "today", "yesterday", "earlier", "later", "last", "next",
        "first", "second", "third", "finally", "mostly", "mainly", "primarily",
        "largely", "partly", "especially", "particularly", "still", "already", "just",
        "only", "even", "again", "often", "usually", "sometimes", "always", "never",
        "here", "there", "together", "personally", "professionally", "meanwhile",
        "otherwise", "instead", "additionally", "alongside", "originally", "initially",
        "eventually", "ultimately", "actually", "really", "honestly", "basically",
        "simply", "lastly", "overall", "nowadays", "back", "happy", "glad", "would",
        "could", "can", "will", "should", "might", "must", "do", "does", "did", "have",
        "has", "had", "is", "are", "was", "were", "be", "been", "being", "let",
        "please", "sure", "yes", "not", "part", "more", "less", "apart", "it", "its",
        "we", "us", "what", "which", "who", "how", "why",
    ]
)

_FIRST_PERSON: Final = re.compile(
    r"\b(?:i|i'm|i’m|i've|i’ve|i'd|i’d|i'll|i’ll|me|my|mine|myself)\b", re.IGNORECASE
)
_ADDRESSES_SOMEONE: Final = re.compile(
    r"\b(?:you|your|yours|you're|you’re|you've|you’ve|they|their|theirs|them|he|she|his|her)\b",
    re.IGNORECASE,
)
#: A name or a number: a capitalised word or a numeral, not inside a word.
#: The sentence-initial word is included on purpose — "NEMESIS taught me…"
#: starts with the claim.
_SPECIFIC: Final = re.compile(r"(?<![\w'’])(?:[A-Z][A-Za-z0-9.+#&'’-]*|\d[\d,.%+]*)")
_WORDS: Final = re.compile(r"[a-z0-9][a-z0-9+#.'’-]*")
#: Where one claim ends and the next begins: a full stop or semicolon, or
#: "and", "but", "while" or "so" opening a clause the sender is the subject of
#: ("…ledger-sync, and I work in Go"). A project and a skill in one clause are
#: a claim about each other; in two, they are two claims about the sender.
_NEW_CLAUSE: Final = re.compile(
    r"[.;!?](?:\s+|$)"
    r"|,?\s+\b(?:and|but|while|so)\s+(?=(?:i|i'm|i’m|i've|i’ve|i'd|i’d|i'll|i’ll|my)\b)",
    re.IGNORECASE,
)


def words_of(text: str) -> set[str]:
    """Casefolded words, with hyphenated compounds also split into parts."""
    out: set[str] = set()
    for w in _WORDS.findall((text or "").casefold()):
        w = w.strip(".'’-")
        if w:
            out.add(w)
            # "event-sourced" is also "event" and "sourced".
            out.update(p for p in re.split(r"[-/]", w) if p)
    return out


@dataclasses.dataclass(frozen=True, slots=True)
class Sender:
    """What the letter may say about the person sending it."""

    name: str | None
    roles: tuple[str, ...] = ()
    projects: tuple[str, ...] = ()
    skills: tuple[str, ...] = ()
    education: tuple[str, ...] = ()
    #: Every word of every live material field, casefolded. The grounding
    #: check reads this; the prompt reads the tuples above.
    vocabulary: frozenset[str] = frozenset()
    #: The résumé's skills, canonical (`skills.normalise_skill`), all of them —
    #: not only the ones shown to the composer, because a letter that names a
    #: real skill the prompt happened to leave out is still telling the truth.
    skill_set: frozenset[str] = frozenset()
    #: Words a sentence about the sender may use without claiming anything
    #: about anyone: the recipient's name and their company's, as in "I'd like
    #: to build that at Lab0". Set per letter by `addressed_to`.
    context: frozenset[str] = frozenset()
    #: The user's own signature (S8), which ends the letter verbatim.
    signature: str | None = None
    #: The employers on the résumé, by name, for `tied_to_work`. `roles`
    #: carries them too, joined to titles and dates for the prompt.
    employers: tuple[str, ...] = ()
    #: Each canonical skill as the résumé writes it: ("postgresql",
    #: "PostgreSQL"), ("retrieval augmented generation", "RAG"). The prompt
    #: shows these, because a model copies what it is shown, and the first
    #: real letters said "I work in aws, backend, fullstack, node.js".
    spellings: tuple[tuple[str, str], ...] = ()
    #: The résumé's own named things — projects, titles, employers, degrees,
    #: schools — casefolded. Blanked out of a sentence before its skills are
    #: mined, because a project called `kafka-stream-replayer` is the sender's
    #: name for their work, not a claim to "apache kafka" the résumé must
    #: separately support. Found by the test that names it.
    phrases: frozenset[str] = frozenset()

    def addressed_to(self, *names: str | None) -> Sender:
        """This sender, writing to `names` (the recipient, their company)."""
        return dataclasses.replace(
            self, context=frozenset(words_of(" ".join(n for n in names if n)))
        )

    @property
    def sign_off(self) -> str | None:
        """What the letter ends with: the signature, else the first name."""
        if self.signature and self.signature.strip():
            return self.signature.strip()[:120]
        return self.first_name

    @property
    def first_name(self) -> str | None:
        """The name's first word, as a person signs it.

        A résumé that sets the whole name in capitals ("PRANAV SANTOSH
        PANCHAL") is a heading style, not a spelling, and a letter signed
        "PRANAV" shouts its last word. So a name with no lower-case letter in
        it is read in title case. A short all-capital word ("AJ") is left as
        written, since that is more likely initials than a heading; a name
        with any lower-case letter is the person's own spelling ("McKenzie",
        "DeSouza") and is never touched.
        """
        name = (self.name or "").strip()
        if not name:
            return None
        first = name.split()[0]
        if not any(ch.islower() for ch in name) and len(first) > 2:
            first = "-".join(part[:1] + part[1:].lower() for part in first.split("-"))
        return first

    @property
    def empty(self) -> bool:
        return not (self.roles or self.projects or self.skills or self.education)

    def as_prompt(self) -> dict[str, Any]:
        """The brief's `sender` object. Empty lists are left out, so the model
        is never invited to fill one in."""
        # No `"name": null`: a value of null was copied into letters as "None".
        out: dict[str, Any] = {"name": self.name} if self.name else {}
        if self.roles:
            out["experience"] = list(self.roles)
        if self.projects:
            out["projects"] = list(self.projects)
        if self.skills:
            spelled = dict(self.spellings)
            out["skills"] = [spelled.get(s, s) for s in self.skills]
        if self.education:
            out["education"] = list(self.education)
        return out

    def respell(self, text: str) -> str:
        """`text` with each canonical skill name written as the résumé writes
        it. The ranker's reasons say "…, and aws and python are on your
        résumé", and a model writing about the sender copies those words.

        One pass over every name at once, longest first, so "local llm
        inference" is replaced whole and a replacement is never replaced
        again. Only the lowercase canonical form matches: a role's title
        keeps its own capitals.
        """
        pairs = {
            c: w
            for c, w in self.spellings
            if c and w and c != w and c not in _TEMPLATE_WORDS
        }
        if not text or not pairs:
            return text
        names = "|".join(re.escape(c) for c in sorted(pairs, key=len, reverse=True))
        pattern = re.compile(r"(?<![\w.+#-])(" + names + r")(?![\w+#-]|\.\w)")
        out = pattern.sub(lambda m: pairs[m.group(1)], text)
        # `rank` chose "is" for one canonical name, and a résumé that writes it
        # as a plural ("llm" as "LLMs") makes that "LLMs is on your résumé".
        # Only a spelling that *adds* the s: "Pandas" was singular all along.
        plural = sorted({w for c, w in pairs.items() if w.casefold() == f"{c}s"}, key=len, reverse=True)
        if plural:
            alternation = "|".join(re.escape(w) for w in plural)
            out = re.sub(
                r"(?<![\w.+#-])(" + alternation + r") is on your résumé", r"\1 are on your résumé", out
            )
        return out

    # ── grounding ────────────────────────────────────────────────────

    @staticmethod
    def is_about_sender(sentence: str) -> bool:
        """First person, and addressed to nobody else.

        "I built NEMESIS" is about the sender. "I saw you're hiring" is about
        the recipient, whatever its first word is, and stays under §7.8's
        binding rule.
        """
        s = sentence or ""
        return bool(_FIRST_PERSON.search(s)) and not _ADDRESSES_SOMEONE.search(s)

    def unsupported(self, sentence: str, *, also_known: Iterable[str] = ()) -> list[str]:
        """The names, numbers and skills in `sentence` the résumé does not hold.

        `also_known` is extra vocabulary that is not a claim about anyone; the
        sign-off's own name is the one caller. Empty means the sentence is
        supported.
        """
        known = self.vocabulary | self.context | words_of(" ".join(also_known))
        missing: list[str] = []
        # A question asserts nothing (§7.8), so its names and numbers are not
        # claims: "Open to a 15-minute call?" Its skills still are checked,
        # because "want someone who's run Kubernetes?" says the sender has.
        question = (sentence or "").rstrip().endswith("?")
        text = sentence or ""
        for m in ([] if question else _SPECIFIC.finditer(text)):
            token = m.group(0).rstrip(".,;:!?'’")
            low = token.casefold()
            if not low or low in _ORDINARY_CAPITALS:
                continue
            if low in _SENTENCE_STARTERS and _starts_a_sentence(text, m.start()):
                continue
            parts = words_of(low)
            if parts and parts <= known:
                continue
            # "Postgres", "Sklearn", "K8s": how people write skills the
            # résumé names in full. The alias table says which is which.
            if skills_mod.normalise_skill(low) in self.skill_set:
                continue
            if token not in missing:
                missing.append(token)
        for skill in sorted(skills_mod.mine(self._without_phrases(sentence))):
            if skill in self.skill_set:
                continue
            # A skill whose words are all in the résumé ("machine learning"
            # from "Machine Learning Intern") is supported by those words.
            if words_of(skill) <= self.vocabulary:
                continue
            if skill not in missing:
                missing.append(skill)
        return missing

    def tied_to_work(self, sentence: str) -> list[str]:
        """Skills a sentence says one of the sender's projects or jobs used.

        The résumé's projects and employers are names, and its skills are a
        list. Nothing on file says which project or job used which skill. So
        "I built ARGUS-PRISM, which uses LLMs" is assembled from two true
        fields into a claim neither makes, and every skill in it passes
        `unsupported`. The first real letters made one in six of seven:
        "ARGUS-PRISM Predictive Fraud Detection System using LLM and natural
        language processing", for a project whose name says nothing of either.

        Returns `"<skill> (with <work>)"` for each skill in a clause that names
        a project or employer. A skill that is part of that work's own name is
        the name, not a claim ("an AI desktop companion" for one called "ORBY
        Proactive Offline AI Desktop Companion"). Empty when there is none.
        """
        if not self.is_about_sender(sentence):
            return []
        works = [w for w in (*self.projects, *self.employers) if w]
        out: list[str] = []
        for clause in _NEW_CLAUSE.split(sentence or ""):
            if not clause or not clause.strip():
                continue
            named = [w for w in works if _names(clause, w)]
            if not named:
                continue
            for skill in sorted(skills_mod.mine(self._without_phrases(clause))):
                # The work's own name says the skill, or the work is named
                # only inside the skill ("Google Cloud", by a Google alumna).
                if any(
                    _in_its_name(skill, w) or words_of(w.replace("-", " ")) <= words_of(skill)
                    for w in named
                ):
                    continue
                pair = f"{skill} (with {named[0]})"
                if pair not in out:
                    out.append(pair)
        return out

    def _without_phrases(self, sentence: str) -> str:
        out = sentence or ""
        for phrase in sorted(self.phrases, key=len, reverse=True):
            out = re.sub(re.escape(phrase), " ", out, flags=re.IGNORECASE)
        return out

    def signs_as_someone_else(self, sentence: str) -> list[str]:
        """The names in a sign-off line that are not the sender's.

        A model told nothing about the sender's name signed "Best, Alex" and
        "Ayan" on the first real letters. A bare line of three words or fewer,
        not a greeting and not a question, is a sign-off, and every
        capitalised word in it must be the sender's own (or a closing word).
        """
        s = (sentence or "").strip()
        if not s or s.endswith("?") or len(s.rstrip(".").split()) > 3:
            return []
        if re.match(r"^\s*(?:hi|hey|hello|dear|namaste|yo)\b", s, re.IGNORECASE):
            return []
        own = self.vocabulary | words_of(self.signature or "")
        out: list[str] = []
        for m in _SPECIFIC.finditer(s):
            token = m.group(0).rstrip(".,;:!'’")
            low = token.casefold()
            if not low or low in _ORDINARY_CAPITALS or low[:1].isdigit():
                continue
            if not words_of(low) <= own:
                out.append(token)
        return out

    def supports(self, sentence: str, *, also_known: Iterable[str] = ()) -> bool:
        """A sentence about the sender whose every specific is on the résumé."""
        return self.is_about_sender(sentence) and not self.unsupported(
            sentence, also_known=also_known
        )


#: Words the ranker's reason templates are made of. A skill spelled like one
#: ("IT") is left alone, or "asks for it" would read "asks for IT".
_TEMPLATE_WORDS: Final[frozenset[str]] = frozenset(
    {"a", "an", "and", "are", "as", "asks", "at", "do", "for", "has", "in", "is",
     "it", "of", "on", "or", "so", "the", "them", "they", "to", "uses", "you", "your"}
)


def _as_written(raw: Any) -> str:
    """A skill's quote as the letter may show it: no list label before it
    ("Tools & Cloud: Docker"), no bullet or separator around it."""
    s = _clean(raw)
    label, sep, rest = s.rpartition(": ")
    if sep and len(label) <= 28:
        s = rest
    return s.strip("•·–—:;, ")


def _starts_a_sentence(text: str, at: int) -> bool:
    """Nothing but space, quotes or an opening bracket before `at`, back to the
    start or to a sentence's end (`. ! ? : ;` or a dash)."""
    before = text[:at].rstrip(" \t\"'“‘(")
    return not before or before[-1] in ".!?:;\u2014\u2013"


def _in_its_name(skill: str, work: str) -> bool:
    """`skill` is what `work`'s own name says, read as the ranker reads it
    for "You built kafka-stream-replayer, which uses apache kafka" (`rank`,
    warrant 4), so a letter may say what the ranker's reason says."""
    spaced = work.replace("-", " ").replace("_", " ")
    return skill in skills_mod.mine(spaced) or words_of(skill.replace("-", " ")) <= words_of(spaced)


def _names(clause: str, work: str) -> bool:
    """`clause` names `work`, a project or an employer: its whole name, its
    first two words, or a first word that is coined ("ARGUS-PRISM", "ORBY",
    "kafka-stream-replayer"), as a model shortens a long one."""
    low = " ".join((clause or "").casefold().split())
    words = (work or "").split()
    if not words:
        return False
    # Whole words: an employer called "Meta" is not named by "metadata".
    whole = " ".join(w.casefold() for w in words)
    if re.search(r"(?<![\w-])" + re.escape(whole) + r"(?![\w-])", low):
        return True
    if len(words) >= 2 and re.search(
        r"(?<![\w-])" + re.escape(" ".join(words[:2]).casefold()) + r"(?![\w-])", low
    ):
        return True
    first = words[0].strip(".,()")
    coined = (
        bool(re.search(r"[-\d]", first))
        or (first.isupper() and len(first) >= 3)
        or bool(re.search(r"[a-z][A-Z]", first))
    )
    return coined and first.casefold() in words_of(clause)


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().rstrip(".").strip()


def _start(field: dict[str, Any]) -> int:
    span = field.get("span") or [0]
    try:
        return int(span[0])
    except (TypeError, ValueError, IndexError):
        return 0


def from_profile(
    profile: dict[str, Any] | None,
    *,
    display_name: str | None = None,
    prefer_skills: Sequence[str] = (),
    prefer_projects: Sequence[str] = (),
    signature: str | None = None,
) -> Sender:
    """Build the sender's material from the profile's live fields.

    `prefer_skills` orders the skills shown to the composer: the ranker's
    reasons name the résumé skills a recipient's roles ask for, and those are
    the ones worth a sentence. Order within the résumé is kept otherwise,
    because people list their strongest skills first.
    """
    from margin.profile import store as profile_store

    fields = profile_store.live_fields(profile)
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for f in fields:
        by_kind.setdefault(str(f.get("kind")), []).append(f)

    def ordered(kind: str) -> list[dict[str, Any]]:
        return sorted(by_kind.get(kind, []), key=_start)

    # A role reads as "AI Intern at Launched Global (July 2026 – Present)".
    # The three kinds are extracted separately, so they are paired by order
    # within the experience section: the extractor emits them entry by entry,
    # and the n-th role and the n-th employer come from the n-th entry.
    roles_f, employers_f, periods_f = (
        ordered("role"),
        ordered("employer"),
        ordered("employment_period"),
    )
    roles: list[str] = []
    for i in range(max(len(roles_f), len(employers_f))):
        title = _clean(roles_f[i]["value"]) if i < len(roles_f) else ""
        employer = _clean(employers_f[i]["value"]) if i < len(employers_f) else ""
        period = _clean(periods_f[i]["value"]) if i < len(periods_f) else ""
        line = " at ".join(p for p in (title, employer) if p)
        if line and period:
            line = f"{line} ({period})"
        if line:
            roles.append(line)

    projects = [_clean(f["value"]) for f in ordered("artefact")]
    # The projects a ranking reason names ("You built kafka-stream-replayer,
    # which uses…") are the ones this recipient's roles ask for.
    lead = [p for p in projects if any(p.casefold() == w.casefold() for w in prefer_projects)]
    projects = (lead + [p for p in projects if p not in lead])[:MAX_PROMPT_PROJECTS]

    canonical: list[str] = []
    spelled: dict[str, str] = {}
    for f in ordered("skill"):
        value = skills_mod.normalise_skill(str(f.get("value") or ""))
        if value and value not in canonical:
            canonical.append(value)
            # The résumé's own words for it, when they still mean it: a quote
            # that normalises to something else ("C" for "c#") is not used.
            written = _as_written(f.get("quote") or f.get("value"))
            ok = written and skills_mod.normalise_skill(written) == value
            spelled[value] = written if ok else value
    wanted = [s for s in (skills_mod.normalise_skill(p) for p in prefer_skills) if s]
    shown = [s for s in wanted if s in canonical]
    shown += [s for s in canonical if s not in shown]

    degrees, schools = ordered("degree"), ordered("institution")
    education = []
    for i in range(max(len(degrees), len(schools))):
        degree = _clean(degrees[i]["value"]) if i < len(degrees) else ""
        school = _clean(schools[i]["value"]) if i < len(schools) else ""
        line = ", ".join(p for p in (degree, school) if p)
        if line:
            education.append(line)

    name = (display_name or "").strip() or None
    if not name:
        names = by_kind.get("name") or []
        name = _clean(names[0]["value"]) if names else None

    vocabulary: set[str] = set()
    for f in fields:
        if f.get("kind") in MATERIAL_KINDS or f.get("kind") == "name":
            vocabulary |= words_of(str(f.get("value") or ""))
            vocabulary |= words_of(str(f.get("quote") or ""))
    vocabulary |= words_of(name or "")
    for s in canonical:
        vocabulary |= words_of(s)
    implied = {
        skill for skill, tools in IMPLIED_SKILLS.items() if tools & set(canonical)
    }
    for skill in implied:
        vocabulary |= words_of(skill)
    vocabulary |= {abbr for abbr, skill in _SKILL_ABBREVIATIONS.items() if skill in implied}

    phrases = {
        _clean(f.get("value")).casefold()
        for f in fields
        if f.get("kind") in ("artefact", "role", "employer", "degree", "institution")
    }

    return Sender(
        name=name,
        roles=tuple(roles),
        projects=tuple(projects),
        skills=tuple(shown[:MAX_PROMPT_SKILLS]),
        education=tuple(education[:2]),
        vocabulary=frozenset(vocabulary),
        skill_set=frozenset(canonical) | frozenset(implied),
        signature=(signature or "").strip() or None,
        phrases=frozenset(p for p in phrases if len(p) >= 3),
        employers=tuple(e for e in (_clean(f["value"]) for f in employers_f) if e),
        spellings=tuple(spelled.items()),
    )


#: Skills a ranking reason names, in the shapes `rank` writes them:
#: "…, and docker and kubernetes are on your résumé" and "…, which uses apache
#: kafka, and their Backend Engineer role asks for it".
#: `rank._and` writes "a, b and c" with no Oxford comma, so the list is
#: everything after the reason's last ", and ".
_REASON_SKILLS: Final = re.compile(
    r",\s+and\s+(?P<list>(?:(?!,\s+and\s).)+?)\s+(?:is|are) on your résumé"
    r"|which uses (?P<uses>.+?)(?:,\s+and\s|\.\s|\.$|$)",
    re.IGNORECASE,
)


def skills_in_reasons(reasons: Iterable[str | None]) -> list[str]:
    """The résumé skills the ranker said this recipient's facts ask for."""
    out: list[str] = []
    for reason in reasons:
        if not reason:
            continue
        for m in _REASON_SKILLS.finditer(reason):
            chunk = m.group("list") or m.group("uses") or ""
            for part in re.split(r",\s*|\s+and\s+", chunk):
                value = skills_mod.normalise_skill(part)
                if value and value not in out:
                    out.append(value)
    return out


def respell_reasons(value: Any, spell: Callable[[str], str]) -> Any:
    """`value` with the `text` of every ranking reason in it passed through
    `spell`, wherever it sits: a list row's `reasons`, and the same reasons
    again under each of its `axes`.

    For **display only**. `rank` writes canonical names because they are what
    matching and `skills_in_reasons` read back, and they are lower-case and
    read as such: S2 showed "aws, backend, fullstack, google cloud, node.js
    and postgresql are on your résumé" to the person whose résumé says AWS,
    Node.js and PostgreSQL. The letter's brief has been respelled since
    `Sender.respell` was written; the list a person chooses from was not.
    """
    if isinstance(value, list):
        return [respell_reasons(v, spell) for v in value]
    if not isinstance(value, dict):
        return value
    out = {k: respell_reasons(v, spell) for k, v in value.items()}
    if {"axis", "text", "fact_id"} <= out.keys() and isinstance(out["text"], str):
        out["text"] = spell(out["text"])
    return out


_REASON_PROJECT: Final = re.compile(r"\bYou built (?P<name>.+?), which uses\b")


def projects_in_reasons(reasons: Iterable[str | None]) -> list[str]:
    """The sender's projects the ranker said this recipient's roles ask for."""
    out: list[str] = []
    for reason in reasons:
        for m in _REASON_PROJECT.finditer(reason or ""):
            name = m.group("name").strip()
            if name and name not in out:
                out.append(name)
    return out
