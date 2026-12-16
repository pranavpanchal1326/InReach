"""Normalisation — the functions entity resolution and blocking agree on.

Everything here is pure, total and deterministic. That is not a style
preference: §7.5's `entity_block` rows are written by the ingest path and read
by the resolver, sometimes weeks apart and from different processes, so a key
that depends on anything but its input is a key that silently stops matching.
Every function in this module is therefore testable without a database and is
tested that way.

Four things are computed here, and §7.5 names all of them:

- **the normalised name** — casefolded, de-accented, legal suffix removed. The
  suffix removal is the load-bearing part: "JODO EDUCATION SERVICES PRIVATE
  LIMITED" and "Jodo Education Services Pvt. Ltd." are the same string with two
  spellings of one statutory suffix, and Jaro–Winkler on the raw forms scores
  them at 0.88 — below §7.5's 0.90 auto-merge line — purely because of it.
- **the registered domain** — eTLD+1, with India's second-level suffixes
  handled, because `foo.co.in` and `bar.co.in` are different companies and a
  naive "last two labels" rule says they are the same.
- **a phonetic key** — §7.5 asks for "metaphone of the normalised name". This
  module computes something else and says so in `phonetic_key`'s docstring,
  with the reason and the test that justifies it.
- **CIN structure** — the registrar's identifier is not opaque. It carries the
  state, the year of incorporation, the company class and the NIC industry
  code, which means §7.5's "CIN match 1.00" is not the only thing a CIN is
  worth: three of ER's seven signals can be read straight off it.
"""

from __future__ import annotations

import dataclasses
import hashlib
import re
import unicodedata
from typing import Final

# ════════════════════════════════════════════════════════════════════════
# Names
# ════════════════════════════════════════════════════════════════════════

#: Statutory and conventional company suffixes, longest first so that
#: "private limited" is removed before "limited" can match inside it.
#:
#: Ordered by length rather than alphabetically on purpose: removing "limited"
#: from "private limited" leaves a dangling "private", which then looks like a
#: distinguishing word and is not one.
_SUFFIXES: Final[tuple[str, ...]] = tuple(
    sorted(
        (
            "private limited",
            "private ltd",
            "pvt limited",
            "pvt ltd",
            "pvt. ltd.",
            "public limited",
            "limited liability partnership",
            "llp",
            "limited",
            "ltd",
            "incorporated",
            "inc",
            "corporation",
            "corp",
            "company",
            "co",
            "opc private limited",
            "opc",
            # A statutory class, not a distinguishing name: Chapter XXIA of the
            # Companies Act 2013 (§378A–378ZU, inserted by the Companies
            # (Amendment) Act 2020, previously Part IXA of the 1956 Act)
            # requires the words "Producer Company" at the end of the name, and
            # every such row in the register reads "… PRODUCER COMPANY
            # LIMITED". Leaving it in makes 275 of 879 companies share the
            # token "producer", and `trigram_bands` then hands 206 of them the
            # same band-0 key — a block over `er.BLOCK_CAP` built out of a
            # suffix. The same argument as "private limited", for the same
            # reason, on a class that happens to dominate this register.
            "producer company",
            "and company",
            "& co",
            "gmbh",
            "bv",
            "pte ltd",
            "pte limited",
            "sa",
            "ag",
            "plc",
        ),
        key=len,
        reverse=True,
    )
)

#: The same suffixes with their spaces removed, for the register's run-together
#: spellings. Measured, not hypothesised: of 1,091 companies read from the MCA
#: master-data API, 324 carry a glued statutory suffix — `COMPANYLIMITED` (135),
#: `PRODUCERCOMPANY` (96), `PRIVATELIMITED` (93). The register stores the
#: filed string, and the filer's missing space is part of it.
#:
#: Left unhandled this is not a cosmetic defect. `trigram_bands` hashes the
#: normalised name, so a surviving `companylimited` donates the trigrams
#: `com com…imi ted` to every Farmer Producer Company in the register, and the
#: band-0 MinHash picks `imi` out of all of them: 198 of 879 companies landed
#: in one block, 22% of the corpus in a block whose cap is 200. The suffix was
#: generating the blocking key it is supposed to be removed before.
#:
#: Only suffixes of seven characters or more are matched this way. Short ones
#: are ambiguous as word endings and would corrupt real names: `eco`, `nico`
#: and `anemco` end in "co", `sirsa` and `dhimsa` in "sa", `vizag` in "ag" —
#: all of them live rows in the same register.
_GLUED_SUFFIXES: Final[tuple[str, ...]] = tuple(
    sorted(
        {
            joined
            for suffix in _SUFFIXES
            if (joined := suffix.replace(" ", "")).isalnum() and len(joined) >= 7
        },
        key=len,
        reverse=True,
    )
)

#: Characters a glued suffix must leave behind before it may be split off, so
#: that "unlimited" keeps its "un" and does not become a two-letter name. A
#: residue of exactly zero is allowed and this floor does not apply to it: a
#: last token that *is* a glued suffix outright is the unambiguous case, and
#: refusing it is worse than allowing it. Refusing `privatelimited` for leaving
#: nothing behind made the shorter `limited` match instead, which left the
#: dangling "private" that `_SUFFIXES`' own ordering exists to prevent.
_GLUED_RESIDUE_MIN: Final[int] = 3

_PUNCT = re.compile(r"[^\w\s]+", re.UNICODE)
_SPACE = re.compile(r"\s+")


def strip_accents(s: str) -> str:
    """NFKD fold, then drop combining marks. `Café` → `Cafe`."""
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def norm_name(raw: str | None) -> str:
    """The canonical comparison form of a company name.

    Idempotent — `norm_name(norm_name(x)) == norm_name(x)` — which matters
    because a normalised name is sometimes stored and sometimes recomputed, and
    a function that is not idempotent makes those two paths disagree.
    """
    if not raw:
        return ""
    s = strip_accents(str(raw)).casefold()
    s = _PUNCT.sub(" ", s)
    s = _SPACE.sub(" ", s).strip()
    # Remove every trailing suffix, not just one: "foo technologies pvt ltd co"
    # exists in the register and so does "foo opc private limited".
    changed = True
    while changed and s:
        changed = False
        for suffix in _SUFFIXES:
            if s.endswith(" " + suffix) or s == suffix:
                s = s[: -len(suffix)].strip()
                changed = True
                break
        if changed:
            continue
        # Then the run-together spellings, on the last token only. Splitting
        # "companylimited" into "company" puts a spaced suffix at the end, so
        # the loop above removes that on the next pass and the two spellings
        # converge on one answer.
        head, _, last = s.rpartition(" ")
        for glued in _GLUED_SUFFIXES:
            residue = len(last) - len(glued)
            if last.endswith(glued) and (residue == 0 or residue >= _GLUED_RESIDUE_MIN):
                s = f"{head} {last[: -len(glued)]}".strip()
                changed = True
                break
    return _SPACE.sub(" ", s).strip()


#: Titles `person_key` drops when one leads a name. Deliberately short.
#:
#: **"Sri" is not here**, and that is the decision this list most needs to get
#: right: it is a given name in this corpus far more often than it is a title
#: ("Sri Harsha Reddy"), and dropping it would make two different people at one
#: company share a key — the over-merge 03-data-model calls the worse error.
#: "Shri" and "Smt" are the forms DPIIT and MCA filings use as titles.
_PERSON_TITLES: Final[frozenset[str]] = frozenset(
    {"mr", "mrs", "ms", "miss", "dr", "prof", "shri", "smt"}
)


def person_key(raw: str | None) -> str:
    """The comparison form of a **person's** name, within one company.

    P3.5: `corpus._land_person` matched on `lower(name)`, so "Rahul Sharma" and
    "Dr. Rahul Sharma." at the same company became two people — two lifetime
    budgets under §11.7, and an erasure of one that did not refuse the other.
    This folds what a respelling changes and nothing that tells two people
    apart: accents, case, punctuation, spacing, and leading titles.

    Not folded, on purpose: initials ("R. Sharma" may be Rahul or Ritu), token
    order, nicknames, transliterations. Each would merge some pairs that are
    really one person, and also some that are really two, and a merge here
    carries an erasure and a reply across to someone who asked for neither.

    Idempotent, and never strips a name to nothing: "Dr" alone stays "dr".
    Not `norm_name`, which is for companies and removes "& co"-style suffixes.
    """
    if not raw:
        return ""
    s = strip_accents(str(raw)).casefold()
    s = _PUNCT.sub(" ", s)
    tokens = _SPACE.sub(" ", s).strip().split(" ")
    # Every leading title, not one: "Dr. Prof. X" stripped once would leave
    # "prof x", and the key would then change on a second pass.
    while len(tokens) > 1 and tokens[0] in _PERSON_TITLES:
        tokens = tokens[1:]
    return " ".join(t for t in tokens if t)


def first_token(raw: str | None) -> str:
    """The first word of the normalised name, or `""`.

    §7.5's key list has no entry for this and it needs one. "Jodo" and "Jodo
    Education Services" share no phonetic key and few character trigrams, so
    neither of the two weakest keys in §7.5 brings them into the same block —
    and a merge that is never scored is the invisible failure that §7.5's whole
    "recall becomes measurable" argument is about. One extra key closes it.
    """
    n = norm_name(raw)
    return n.split(" ", 1)[0] if n else ""


# ── Jaro–Winkler ────────────────────────────────────────────────────────
#
# Written out rather than pulled in, because §7.5 weights it at 0.25 and a
# scoring function whose definition lives in someone else's minor version is a
# scoring function that can change without a migration.


def jaro(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if not a or not b:
        return 0.0
    window = max(len(a), len(b)) // 2 - 1
    window = max(window, 0)
    a_hit = [False] * len(a)
    b_hit = [False] * len(b)
    matches = 0
    for i, ch in enumerate(a):
        lo = max(0, i - window)
        hi = min(i + window + 1, len(b))
        for j in range(lo, hi):
            if not b_hit[j] and b[j] == ch:
                a_hit[i] = b_hit[j] = True
                matches += 1
                break
    if not matches:
        return 0.0
    transpositions = 0
    k = 0
    for i, ch in enumerate(a):
        if not a_hit[i]:
            continue
        while not b_hit[k]:
            k += 1
        if ch != b[k]:
            transpositions += 1
        k += 1
    t = transpositions / 2
    m = float(matches)
    return (m / len(a) + m / len(b) + (m - t) / m) / 3.0


def jaro_winkler(a: str, b: str, *, prefix_weight: float = 0.1) -> float:
    """Jaro, boosted for a shared prefix. Capped at 4 characters, as specified
    by Winkler; a longer boost would push unrelated same-prefix names
    ("india shelter", "india bulls") over §7.5's 0.90 line on their own."""
    j = jaro(a, b)
    if j < 0.7:  # Winkler's own condition: do not boost a poor match
        return j
    p = 0
    # `strict=False` deliberately: the two names are rarely the same length,
    # and the prefix ends at the shorter one.
    for x, y in zip(a, b, strict=False):
        if x != y:
            break
        p += 1
        if p == 4:
            break
    return j + p * prefix_weight * (1 - j)


# ── the phonetic key ────────────────────────────────────────────────────

#: Digraphs folded before the consonant skeleton is taken. Each entry is a
#: transliteration confusion that occurs in this corpus, not a general English
#: one, and each is covered by a test.
_FOLDS: Final[tuple[tuple[str, str], ...]] = (
    ("ph", "f"),      # 'phonepe' / 'fonepe'
    ("kh", "k"),      # 'shikhar' / 'shikar'
    ("gh", "g"),      # 'meghna' / 'megna'
    ("th", "t"),      # 'thapar' / 'tapar'
    ("dh", "d"),      # 'sudhir' / 'sudir'
    ("bh", "b"),      # 'bharat' / 'barat'
    ("sh", "s"),      # 'shree' / 'sree'
    ("ck", "k"),      # 'flipkart' -> 'flpkrt'
    ("cq", "k"),
    ("qu", "k"),
    ("x", "ks"),      # 'laxmi' / 'lakshmi'
    ("z", "j"),       # 'zomato' / 'jomato'
    ("w", "v"),       # 'wipro' / 'vipro'
    ("y", "i"),
)

_VOWELS: Final[frozenset[str]] = frozenset("aeiou")


def phonetic_key(raw: str | None) -> str:
    """A consonant skeleton with the corpus's transliteration folds applied.

    **This is not Metaphone, and §7.5 asks for Metaphone.** The substitution is
    deliberate and this is the argument for it: Metaphone encodes *English*
    orthography — its rules exist to handle `-ough`, silent `gh`, `tion` and
    initial `wr`. The names in this corpus are Latin transliterations of Indian
    names, where the confusions are a different set entirely: `laxmi`/`lakshmi`,
    `flipkart`/`flipcart`, `phonepe`/`fonepe`, `shree`/`sree`. Metaphone
    collapses none of those four pairs. `_FOLDS` is the list of confusions this
    function does collapse, every one of them is a test case, and that list is
    reviewable in a way "we called a library" is not.

    What it gives up: Metaphone's handling of English surnames, which matters
    for person-level ER. G7 records person-level ER as open, and this function
    should be revisited rather than reused when it opens.

    Blocking only, never scoring. A phonetic key is a *candidate generator*;
    the decision is made by `jaro_winkler` on the normalised names plus the six
    other signals in §7.5, so a key that over-collapses costs pair volume and
    never costs precision.
    """
    s = norm_name(raw).replace(" ", "")
    if not s:
        return ""
    # `ch` is its own consonant and has to survive the hard-c fold below, so it
    # is parked on a character that cannot occur in a normalised name and put
    # back afterwards. Without this, 'chennai' and 'kennai' collapse together
    # while 'flipkart' and 'flipcart' — the pair that matters — do not.
    s = s.replace("ch", "")
    for a, b in _FOLDS:
        s = s.replace(a, b)
    s = s.replace("c", "k").replace("", "c")
    out: list[str] = []
    for i, ch in enumerate(s):
        if not (ch.isalpha() or ch == "c"):
            continue
        if ch in _VOWELS:
            if i == 0:  # a leading vowel distinguishes; an interior one rarely does
                out.append(ch)
            continue
        if out and out[-1] == ch:  # 'swiggy' -> 'swigi'
            continue
        out.append(ch)
    return "".join(out)[:12]


def trigram_bands(raw: str | None, *, bands: int = 2) -> tuple[str, ...]:
    """§7.5's "name trigram bucket", as a two-permutation MinHash band.

    The set is the character trigrams of the normalised, space-stripped name.
    Each band is the trigram with the smallest `sha1(salt + trigram)` — a
    standard MinHash estimator of Jaccard similarity, so two names that share
    most of their trigrams land in the same band with probability equal to that
    similarity, per band.

    Why not "every trigram as a key": a 30-character name has 28 trigrams, and
    a key per trigram makes `entity_block` 28× the size of `entity` and puts
    every company that contains "tec" into one block. Two bands cost two rows
    and recover the typo case, which is the case the first-token and phonetic
    keys both miss.
    """
    s = norm_name(raw).replace(" ", "")
    if len(s) < 3:
        return ()
    grams = {s[i : i + 3] for i in range(len(s) - 2)}
    out: list[str] = []
    for band in range(bands):
        salt = f"{band}:".encode()
        # `usedforsecurity=False` is not decoration: this is a minhash band
        # key for blocking candidate pairs, where the only property needed is
        # a stable spread over trigrams. Saying so lets the call succeed on a
        # FIPS-restricted build, where an unqualified sha1 raises, and tells
        # the next reader that a collision here costs a comparison rather than
        # a security boundary.
        out.append(
            min(
                grams,
                key=lambda g: hashlib.sha1(  # noqa: S324 - not a security hash; see above
                    salt + g.encode(), usedforsecurity=False
                ).digest(),
            )
        )
    return tuple(out)


# ════════════════════════════════════════════════════════════════════════
# Domains
# ════════════════════════════════════════════════════════════════════════

#: Multi-label public suffixes that matter here. Not the whole Public Suffix
#: List — that is 9,000 lines of data with its own update cadence, and vendoring
#: a stale copy is worse than a short list whose contents are visible. These are
#: the suffixes an Indian company's domain actually sits under, plus the generic
#: country-commercial forms the corpus contains.
_PUBLIC_SUFFIXES: Final[frozenset[str]] = frozenset(
    {
        "co.in", "net.in", "org.in", "firm.in", "gen.in", "ind.in", "ac.in",
        "edu.in", "res.in", "gov.in", "nic.in", "mil.in",
        "co.uk", "org.uk", "ac.uk", "gov.uk",
        "com.au", "com.sg", "com.br", "co.jp", "co.za", "co.nz", "com.my",
        "co.id", "com.hk", "com.cn", "co.ke", "com.ng",
        "github.io", "vercel.app", "netlify.app", "pages.dev", "web.app",
        "firebaseapp.com", "herokuapp.com", "wixsite.com", "squarespace.com",
        "myshopify.com", "wordpress.com", "blogspot.com", "notion.site",
    }
)

#: Free mail providers. An e-mail at one of these says nothing about which
#: company the writer belongs to, so it must never become a blocking key: every
#: company whose MCA contact is a gmail address would land in one block, and
#: §7.5's "normalised e-mail domain" key would fuse the register into one
#: entity. This is the single most destructive mistake available in blocking.
FREEMAIL: Final[frozenset[str]] = frozenset(
    {
        "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "yahoo.in",
        "ymail.com", "rediffmail.com", "rediff.com", "hotmail.com",
        "outlook.com", "outlook.in", "live.com", "msn.com", "aol.com",
        "icloud.com", "me.com", "mac.com", "protonmail.com", "proton.me",
        "zoho.com", "zohomail.com", "mail.com", "gmx.com", "yandex.com",
        "sify.com", "vsnl.net", "vsnl.com", "bsnl.in", "airtelmail.in",
        "indiatimes.com", "in.com", "nic.in", "hotmail.co.in", "live.in",
    }
)

_HOST_OK = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


def _host_of(raw: str) -> str:
    s = str(raw).strip().casefold()
    if "://" in s:
        s = s.split("://", 1)[1]
    s = s.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if "@" in s:  # a URL with credentials, or a bare e-mail address
        s = s.rsplit("@", 1)[1]
    s = s.split(":", 1)[0]  # port
    if s.startswith("www."):
        s = s[4:]
    return s.strip(".")


def registered_domain(raw: str | None) -> str | None:
    """eTLD+1 of a URL, host or e-mail address, or `None` if there isn't one.

    `None` rather than `""` on failure, because the caller's next move is an
    `IS NOT NULL` test or a `COALESCE`, and an empty string passes both.
    """
    if not raw:
        return None
    host = _host_of(raw)
    if not host or not _HOST_OK.match(host) or host.replace(".", "").isdigit():
        return None
    labels = host.split(".")
    for n in (3, 2):  # longest public suffix wins
        if len(labels) > n and ".".join(labels[-n:]) in _PUBLIC_SUFFIXES:
            return ".".join(labels[-(n + 1) :])
    if len(labels) < 2:
        return None
    return ".".join(labels[-2:])


def email_domain(raw: str | None) -> str | None:
    """The registered domain of an e-mail address, unless it is free mail.

    Free-mail addresses are dropped here rather than filtered by the caller, so
    that the one place a `mail:` blocking key can be produced is the one place
    that knows the rule.
    """
    if not raw or "@" not in str(raw):
        return None
    dom = registered_domain(str(raw).rsplit("@", 1)[1])
    if dom is None or dom in FREEMAIL:
        return None
    return dom


# ════════════════════════════════════════════════════════════════════════
# CIN
# ════════════════════════════════════════════════════════════════════════

#: L|U + 5-digit NIC + 2-letter state + 4-digit year + 3-letter class +
#: 6-digit registration number. 21 characters, fixed.
_CIN = re.compile(r"^([LU])(\d{5})([A-Z]{2})(\d{4})([A-Z]{3})(\d{6})$")

#: RoC state codes → the state the registrar sits in. Used for the city/state
#: signal when a row carries a CIN and no address, and to catch a CIN whose
#: state code contradicts its `registered_state` column — which is a drift
#: signal, not a company that moved.
CIN_STATE: Final[dict[str, str]] = {
    "AP": "Andhra Pradesh", "AR": "Arunachal Pradesh", "AS": "Assam",
    "BR": "Bihar", "CH": "Chandigarh", "CT": "Chhattisgarh", "DL": "Delhi",
    "GA": "Goa", "GJ": "Gujarat", "HR": "Haryana", "HP": "Himachal Pradesh",
    "JK": "Jammu and Kashmir", "JH": "Jharkhand", "KA": "Karnataka",
    "KL": "Kerala", "MP": "Madhya Pradesh", "MH": "Maharashtra",
    "MN": "Manipur", "ML": "Meghalaya", "MZ": "Mizoram", "NL": "Nagaland",
    "OR": "Odisha", "PY": "Puducherry", "PB": "Punjab", "RJ": "Rajasthan",
    "SK": "Sikkim", "TN": "Tamil Nadu", "TG": "Telangana", "TR": "Tripura",
    "UP": "Uttar Pradesh", "UT": "Uttarakhand", "UR": "Uttarakhand",
    "WB": "West Bengal", "AN": "Andaman and Nicobar Islands",
    "DN": "Dadra and Nagar Haveli", "DD": "Daman and Diu", "LD": "Lakshadweep",
    "FLC": "Foreign", "NA": "Unknown",
}

#: The three-letter class segment. DPIIT recognition is open to a private
#: limited company, a registered partnership and an LLP; of the forms that
#: appear in a CIN, that is `PTC` and `OPC` (a one-person company is a private
#: company under s.2(62)). An LLP has an LLPIN, not a CIN, and does not appear
#: in the Company Master at all — which is a coverage limit, recorded in the
#: M1 exit report rather than papered over.
CIN_CLASS: Final[dict[str, str]] = {
    "PTC": "private limited",
    "PLC": "public limited",
    "OPC": "one person company",
    "SGC": "state government company",
    "GOI": "union government company",
    "NPL": "not for profit (s.8)",
    "GAP": "guarantee and association",
    "ULL": "unlimited liability",
    "ULT": "unlimited liability",
    "FLC": "financial lease company",
    "FTC": "subsidiary of a foreign company",
}

#: Classes a DPIIT-recognised startup can have. §ADR-0003 explains why this
#: set, and not a longer one, stands in for the recognised-startup list.
DPIIT_ELIGIBLE_CLASSES: Final[frozenset[str]] = frozenset({"PTC", "OPC"})


@dataclasses.dataclass(frozen=True, slots=True)
class Cin:
    """A parsed CIN. Every field is read off the identifier, nothing inferred."""

    cin: str
    listed: bool
    nic: str
    state_code: str
    state: str
    year: int
    class_code: str
    company_class: str
    registration_no: str

    @property
    def dpiit_eligible_class(self) -> bool:
        return self.class_code in DPIIT_ELIGIBLE_CLASSES


def parse_cin(raw: str | None) -> Cin | None:
    """Parse a CIN, or `None` if it is not one.

    Strict: the register contains blanks, `NA`, LLPINs and the occasional
    20-character truncation, and a loose parse turns those into a company whose
    incorporation year is whatever the truncation left behind. A CIN that does
    not match is not a CIN, and the row keeps its name and nothing else.
    """
    if not raw:
        return None
    s = str(raw).strip().upper().replace(" ", "").replace("-", "")
    m = _CIN.match(s)
    if m is None:
        return None
    listed, nic, state_code, year, class_code, reg = m.groups()
    y = int(year)
    # The Companies Act of 1913 is the earliest a CIN can honestly refer to,
    # and a year in the future is a typo rather than an incorporation.
    if not (1850 <= y <= 2100):
        return None
    return Cin(
        cin=s,
        listed=listed == "L",
        nic=nic,
        state_code=state_code,
        state=CIN_STATE.get(state_code, "Unknown"),
        year=y,
        class_code=class_code,
        company_class=CIN_CLASS.get(class_code, class_code),
        registration_no=reg,
    )
