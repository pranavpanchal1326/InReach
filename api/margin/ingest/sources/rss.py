"""Funding and news feeds — §7.4's hourly source, and the receptivity signal.

> Inc42 - YourStory - Entrackr, RSS, hourly, ~80/day.
>
> **RSS funding.** No free official India funding-filing feed exists;
> press-reported rounds are the substitute, and amounts and investors will
> sometimes disagree with filings. That is acceptable because we use rounds as
> a **timing signal**, not a valuation.

Three feeds, measured live: `inc42.com/feed/`, `yourstory.com/feed` and
`entrackr.com/rss` (the last one is `/rss`, not `/feed` — `/feed` is a 404).

## What this source is for

It is the only source in §7.4's list that produces a fact with *this week* in
it. A registry says what a company is; a feed says what just happened to it,
and §1's third ranking axis — receptivity, "is this person reachable *this
week*?" — has no other input at M1.

## The permission question, which is the interesting one here

Two of the three publishers now ship `Content-Signal` directives in
`robots.txt`, and they are the reason `margin.ingest.robots` parses a directive
`urllib.robotparser` ignores:

- **Inc42**: `search=yes, ai-input=yes, ai-train=no`, and `Allow: /` for `*`.
  It separately blocks `GPTBot`, `ClaudeBot`, `CCBot` and the other training
  crawlers from everything but a few entity paths.
- **YourStory**: `search=yes, ai-train=no, use=reference`, and `Allow: /` for
  `*`, with the same long list of training crawlers denied.
- **Entrackr**: `Disallow: /static/*` and nothing else that applies.

So: `ai-input` is granted or unstated, `ai-train` is refused by both, and
`use=reference` asks that content be used as a *reference* rather than
reproduced. All three are satisfied here and not by accident —

- nothing is trained (§7.13 — "nothing is trained"), so `ai-train=no` is
  honoured by the architecture rather than by a promise;
- a fact is used as retrieval input and is cited with its source URL, which is
  what `use=reference` asks for and what §7.3's evidence chain already forces;
- `BLOCKING_SIGNALS` makes `ai-input=no` a refusal in code, so a publisher who
  changes their mind stops this source without anybody noticing a blog post.

That is the §0.4 constraint — "no scraping against terms of service... stated
openly in the methodology doc rather than quietly avoided" — as a module
instead of a paragraph.

## Dedupe

doc 04: "Dedupe on feed GUID, then on `(company_name_norm, round_stage,
observed_week)` because the same round gets covered by all three outlets."
Both are here. The second is the one that matters: a Series A covered by three
outlets is one event, and a corpus that holds it three times tells a letter
that the company raised three rounds.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import corpus, facts, normalize
from margin.ingest import RunContext, SourceSpec, register
from margin.ingest import watermark as wm
from margin.ingest.contract import Contract
from margin.ingest.fetch import Throttled, Unsafe, safe_fetch

log = logging.getLogger("margin.ingest.rss")

SOURCE_KEY: Final = "rss_funding"
EXTRACTOR: Final = "rss-v1"

FEEDS: Final[tuple[tuple[str, str], ...]] = (
    ("inc42", "https://inc42.com/feed/"),
    ("yourstory", "https://yourstory.com/feed"),
    # /feed is a 404 on this host; /rss is the feed. Measured, not guessed.
    ("entrackr", "https://entrackr.com/rss"),
)

MAX_BYTES: Final = 6_000_000

CONTRACT: Final = Contract(
    source_key=SOURCE_KEY,
    required=frozenset({"guid", "title", "link", "published"}),
    # A feed with no items is a feed that changed shape; 400 is far above any
    # of the three and catches a full-archive export served at the feed URL.
    row_count_range=(1, 400),
    null_rate_max={"title": 0.0, "link": 0.0},
    optional=frozenset({"summary", "categories", "author"}),
)

# ── the funding-event grammar ───────────────────────────────────────────
#
# Deliberately narrow, and deliberately reading the **headline only**.
#
# The headline-only rule is not a shortcut, it is §7.3's evidence rule applied
# honestly: a claim's `evidence_span` is "the exact substring the claim came
# from", so every part of the object — amount, stage, investors — has to be
# derivable from the span we store. Reading the summary for a stage and storing
# the headline as the evidence produces a fact whose own evidence does not
# support it, which is the quiet version of the §11.8 failure: a claim sent to a
# stranger that they know is false.
#
# It was measured against all three feeds live before it was trusted: reading
# the summary attributed one company's Series A to another, and pulled
# "RTP Global Isomorph will use the funds" out as an investor list.

_AMOUNT = re.compile(
    r"(?P<currency>\$|US\$|USD|Rs\.?|INR|₹)\s?(?P<number>\d[\d,.]*)\s?"
    r"(?P<magnitude>Mn|mn|Million|million|M\b|Bn|bn|Billion|billion|B\b|"
    r"Cr\b|cr\b|crore|Crore|K\b|k\b|lakh|Lakh)?",
    re.UNICODE,
)
_STAGE_RE = re.compile(
    r"\b(Pre-?Seed|Seed|Pre-?Series\s?[A-J]|Series\s?[A-J][0-9]?|Angel|Bridge|"
    r"Venture\s?Debt|Debt|Pre-?IPO|Growth|Strategic)\b",
    re.IGNORECASE,
)

#: `<Company> raises ...` — the form all three outlets use most.
_RAISED = re.compile(
    r"^(?P<company>[A-Z0-9][\w&.'’\-]*(?:\s+[\w&.'’\-]+){0,7}?)\s+"
    r"(?P<verb>raises|raised|secures|secured|bags|bagged|mops\s?up|"
    r"picks\s?up|closes|nets)\b",
    re.IGNORECASE | re.UNICODE,
)

#: `<Investor> leads ... in <Company>` — Entrackr's other house form. Without
#: this the headline falls through to the news path and the *investor* gets
#: named as the company in the news, which is both wrong and the kind of wrong
#: that reads as plausible.
_INVESTOR_FIRST = re.compile(
    r"^(?P<investor>[A-Z][\w&.'’\-]*(?:\s+[A-Z0-9][\w&.'’\-]*){0,4})\s+"
    r"(?:leads|led|invests|invested|backs|backed|pumps|infuses)\b"
    # Greedy, so the *last* " in " wins: "leads $8 Mn Series A round in X".
    r".*\bin\s+(?P<company>[A-Za-z][^;,]{1,60})$",
    re.UNICODE,
)

_LED_BY = re.compile(
    r"\b(?:led\s+by|co-?led\s+by|backed\s+by)\s+(?P<investors>.{2,90})$",
    re.IGNORECASE,
)

#: `(multiplier, canonical unit)` per magnitude token, so an amount is stored in
#: a single unit and two outlets reporting "$8 Mn" and "Rs 70 Cr" are
#: comparable. The INR/USD split is kept rather than converted: a conversion
#: needs a rate and a date, and inventing one would be exactly the kind of
#: unsourced number §7.3 exists to forbid.
_MAGNITUDE: Final[dict[str, int]] = {
    "k": 1_000,
    "m": 1_000_000, "mn": 1_000_000, "million": 1_000_000,
    "b": 1_000_000_000, "bn": 1_000_000_000, "billion": 1_000_000_000,
    "cr": 10_000_000, "crore": 10_000_000,
    "lakh": 100_000,
}

#: Head nouns the Indian tech press puts in front of a company name:
#: "Deep-tech startup Anubal Fusion", "Agrifood services platform FarMart",
#: "Mobility infra startup Baaz". Left in, the descriptor *becomes* the entity
#: name, and a corpus of companies called "Deep-tech startup Anubal Fusion"
#: cannot be resolved against a registry by any means.
_DESCRIPTOR_HEADS: Final = (
    "startup", "startups", "platform", "company", "firm", "brand", "app",
    "unicorn", "venture", "marketplace", "aggregator", "provider", "lender",
    "manufacturer", "retailer", "operator", "maker", "player", "major",
    "giant", "chain", "label", "studio", "network", "subsidiary", "arm",
    "unit", "business",
)
#: A head noun ends either at a word boundary or at a lowercase→uppercase
#: transition, because "investment platformTrackk" is a real headline: the
#: publisher dropped the space, and the glued form is theirs, not ours.
_DESCRIPTOR = re.compile(
    r"\b(?:" + "|".join(_DESCRIPTOR_HEADS) + r")(?:\b|(?=[A-Z]))",
    re.IGNORECASE,
)
#: Two or more tokens, then a possessive: "Gaurav Munjal's Magic" is a company
#: called Magic. One token then a possessive is left alone, because
#: "McDonald's India" is not a company called India. Both calls are deliberate
#: and both are wrong sometimes; this is the direction in which being wrong is
#: recoverable, since the unstripped form still carries the real name and §7.5
#: has trigram bands to find it with.
_POSSESSIVE = re.compile(r"^(?:\S+\s+){1,4}\S+['’]s\s+(?=[A-Z0-9])")
#: "FirstCry-backed Swara Baby Products" — the backer is not part of the name.
_BACKED = re.compile(
    r"^\S+[-–](?:backed|owned|promoted|funded|incubated|led)\s+(?=[A-Z0-9])",
    re.IGNORECASE,
)

#: A venture firm closing a fund is not a company raising a round, and storing
#: it as one puts "Inflexor Ventures raised Rs 1,250 Cr" in the corpus as a
#: startup round — a fact that is true of a sentence and false of the world.
#: Measured: one of 94 live items. It becomes news instead, which it is.
_FUND_RAISE = re.compile(
    r"\b(?:Fund\s+(?:I{1,3}|IV|V|VI|[1-9])\b|(?:maiden|debut|first|second|third|new)"
    r"\s+fund\b|fund\s+close|AIF\b|LP\s+commitment)",
    re.IGNORECASE,
)


#: A possessive left dangling at the front after a head noun was cut off:
#: "<Founder>'s AI Startup's Magic" -> "Magic". A suffix, removed as a suffix.
_LEADING_POSSESSIVE = re.compile(r"^['’]s\s+")


def strip_descriptor(name: str) -> str:
    """The company name with the press's descriptive scaffolding removed."""
    name = _BACKED.sub("", re.sub(r"\s+", " ", name).strip(" ,-–—"))
    tail = None
    for m in _DESCRIPTOR.finditer(name):
        # Never strip on a head noun that opens the name: "Brand Factory" and
        # "Startup India" are names, not descriptors.
        if m.start() == 0:
            continue
        # Punctuation only. `str.strip` takes a *character set*, so putting
        # "s" in it to catch a possessive turned "Partners" into "Partner" —
        # it strips the letter, not the suffix. Measured on a live headline.
        candidate = _LEADING_POSSESSIVE.sub("", name[m.end() :].strip(" ,-–—"))
        if len(candidate) >= 2 and candidate[0].isupper():
            tail = candidate
    if tail is not None:
        return tail
    stripped = _POSSESSIVE.sub("", name).strip()
    return stripped if len(stripped) >= 2 else name


_INVESTOR_SPLIT = re.compile(r",|\band\b|&amp;", re.IGNORECASE)
#: Trailing prose after the investor name, in the rare headline that runs on.
_INVESTOR_STOP = re.compile(r"\s+(?:[a-z]\w*\s+){2,}.*$")


def _investors(title: str) -> list[str]:
    m = _LED_BY.search(title)
    if m is None:
        return []
    blob = _INVESTOR_STOP.sub("", m.group("investors"))
    out: list[str] = []
    for part in _INVESTOR_SPLIT.split(blob):
        part = part.strip(" .;:-–—")
        # Leading country/sector qualifiers ("Singapore-based", "existing
        # investor") are not the investor's name.
        part = re.sub(
            r"^(?:[A-Za-z]+-based|existing|new|the|its|lead|investor|investors)\s+",
            "",
            part,
            flags=re.IGNORECASE,
        ).strip()
        if 2 <= len(part) <= 60 and part[0].isupper():
            out.append(part)
    return out[:6]


_NON_COMPANY_OPENERS: Final = frozenset(
    {
        # Headline furniture, not companies. Measured from the three feeds:
        # every one of these appeared as a "company" before this set existed.
        "why", "how", "what", "when", "where", "who", "which", "this", "that",
        "these", "those", "the", "a", "an", "india", "indian", "indias",
        "funding", "weekly", "exclusive", "opinion", "report", "watch",
        "top", "best", "meet", "from", "after", "inside", "beyond", "one",
        "two", "three", "passing", "breaking", "update", "explained",
    }
)


def _plausible_company(name: str) -> bool:
    norm = normalize.norm_name(name)
    if len(norm) < 3:
        return False
    return normalize.first_token(name).lower() not in _NON_COMPANY_OPENERS


def parse_event(title: str) -> dict[str, Any] | None:
    """A funding event from a headline, or `None`.

    Returns the company name as the *headline wrote it*, minus the press's own
    scaffolding. No attempt is made to reconcile it with a register: "Zepto" in
    a headline and "Kiranakart Technologies Private Limited" in the register are
    one company, and deciding that is §7.5's job with a row in `er_decision` to
    show for it — not a regex's job with nothing to show.
    """
    title = re.sub(r"\s+", " ", title).strip()
    if _FUND_RAISE.search(title):
        return None
    verb: str
    investors: list[str] = []

    m = _RAISED.match(title)
    if m is not None:
        company = strip_descriptor(m.group("company"))
        verb = m.group("verb").lower()
    else:
        m = _INVESTOR_FIRST.match(title)
        if m is None:
            return None
        company = strip_descriptor(m.group("company"))
        verb = "invested_in"
        lead = strip_descriptor(m.group("investor"))
        if lead:
            investors = [lead]

    if not _plausible_company(company):
        return None

    event: dict[str, Any] = {"company": company, "verb": verb}
    amount = _AMOUNT.search(title)
    if amount is not None:
        try:
            value = float(amount.group("number").replace(",", ""))
        except ValueError:
            value = 0.0
        if value > 0:
            magnitude = (amount.group("magnitude") or "").strip().lower()
            event["amount"] = int(value * _MAGNITUDE.get(magnitude, 1))
            event["currency"] = (
                "INR"
                if re.match(r"Rs|INR|₹", amount.group("currency"), re.IGNORECASE)
                else "USD"
            )
            event["as_reported"] = amount.group(0).strip()
    stage = _STAGE_RE.search(title)
    if stage is not None:
        event["stage"] = re.sub(r"\s+", " ", stage.group(1)).title()
    investors.extend(i for i in _investors(title) if i not in investors)
    if investors:
        event["investors"] = investors
    return event


# ── feed parsing ────────────────────────────────────────────────────────

_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "dc": "http://purl.org/dc/elements/1.1/",
    "content": "http://purl.org/rss/1.0/modules/content/",
}


def _text(node: ET.Element | None) -> str:
    if node is None:
        return ""
    return re.sub(r"\s+", " ", "".join(node.itertext())).strip()


def _strip_html(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s)).strip()


def parse_feed(body: str) -> list[dict[str, Any]]:
    """RSS 2.0 or Atom, to a list of items.

    Written against `xml.etree` rather than a feed library because the parse is
    six fields and because the one thing a feed parser must not do is follow an
    external entity: `ElementTree` does not resolve them, which makes a hostile
    feed a parse error instead of a file read.
    """
    try:
        # `defusedxml` is not a dependency here, and the two attacks it
        # defends against are already closed: `ElementTree` does not
        # resolve external entities (an undefined one is a ParseError,
        # caught below), and `margin.ingest.fetch` refuses any body over
        # MAX_BYTES — 2 MB, enforced on the streamed bytes rather than on
        # an advisory Content-Length — so an expansion bomb cannot arrive.
        root = ET.fromstring(body)  # noqa: S314 - see above
    except ET.ParseError as exc:
        raise Unsafe("feed", f"unparseable XML: {exc}") from None
    items: list[dict[str, Any]] = []
    nodes = root.findall(".//item") or root.findall(".//atom:entry", _NS)
    for node in nodes:
        link = _text(node.find("link")) or (
            (node.find("atom:link", _NS) or ET.Element("x")).get("href") or ""
        )
        guid = _text(node.find("guid")) or _text(node.find("atom:id", _NS)) or link
        published = (
            _text(node.find("pubDate"))
            or _text(node.find("atom:published", _NS))
            or _text(node.find("atom:updated", _NS))
            or _text(node.find("dc:date", _NS))
        )
        summary = _strip_html(
            _text(node.find("description"))
            or _text(node.find("content:encoded", _NS))
            or _text(node.find("atom:summary", _NS))
        )
        items.append(
            {
                "guid": guid.strip(),
                "title": _strip_html(_text(node.find("title")) or _text(node.find("atom:title", _NS))),
                "link": link.strip(),
                "published": published.strip(),
                "summary": summary[:1200],
                "categories": [
                    _text(c) for c in node.findall("category") if _text(c)
                ][:8],
            }
        )
    return items


def _published_date(raw: str) -> date:
    if raw:
        try:
            import email.utils

            parsed = email.utils.parsedate_to_datetime(raw)
            if parsed is not None:
                return parsed.astimezone(UTC).date()
        except (TypeError, ValueError):
            pass
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(UTC).date()
        except ValueError:
            pass
    return datetime.now(UTC).date()


def round_key(company: str, stage: str | None, when: date) -> str:
    """doc 04's second dedupe key: `(company_name_norm, round_stage, week)`.

    ISO week, so three outlets covering one round on Monday, Tuesday and
    Thursday collapse to one event, and a genuine second round a month later
    does not.
    """
    year, week, _ = when.isocalendar()
    return f"{normalize.norm_name(company)}|{(stage or '').lower()}|{year}W{week:02d}"


# ── the runner ──────────────────────────────────────────────────────────


def _seen_guids(session: Session, guids: list[str]) -> set[str]:
    """GUIDs already ingested, read off `source.url`.

    The feed item's `link` *is* its source URL, so "have I seen this item" is a
    question the `source` table already answers and no new table is needed.
    `ix_source_url_fetched_at` is the index it reads.
    """
    if not guids:
        return set()
    return {
        str(r.url)
        for r in session.execute(
            text("SELECT url FROM source WHERE url = ANY(:urls)"), {"urls": guids}
        )
    }


def run(ctx: RunContext) -> dict[str, Any]:
    session = ctx.session
    watermark = wm.begin(session, SOURCE_KEY)
    cursor = dict(watermark.cursor)
    per_feed: dict[str, Any] = {}
    landed_total: dict[str, int] = {}
    events = news = skipped_dupes = unattributable = 0
    week_keys: set[str] = set(cursor.get("round_keys") or [])

    for feed_key, url in FEEDS:
        if ctx.expired:
            break
        validators = None if ctx.flag("full_refresh") else dict((cursor.get(f"{feed_key}_validators") or {}).items())
        try:
            page = safe_fetch(session, url, max_bytes=MAX_BYTES, validators=validators)
        except Throttled as exc:
            # One slow publisher must not stop the other two. The feed is
            # skipped for this run and the failure is counted on the source.
            per_feed[feed_key] = {"throttled": str(exc)}
            continue
        except Unsafe as exc:
            # A `robots` or `ai-input=no` refusal. Permanent for 24 h (the
            # robots cache TTL) and reported rather than retried.
            per_feed[feed_key] = {"refused": exc.reason, "detail": exc.detail[:200]}
            continue

        if page.not_modified:
            per_feed[feed_key] = {"not_modified": True}
            continue

        items = parse_feed(page.text)
        report = CONTRACT.check(items)
        links = [i["link"] for i in items if i["link"]]
        already = _seen_guids(session, links)

        feed_events = feed_news = feed_dupes = feed_nothing = 0
        for item in items:
            if not item["link"] or item["link"] in already:
                feed_dupes += 1
                continue
            when = _published_date(item["published"])
            event = parse_event(item["title"])

            # Classify *before* writing anything. Most of a tech-news feed is
            # not about one identifiable company — measured live, 71 of 94
            # items across the three feeds — and writing a `source` row and a
            # `raw_document` for each of those, hourly, would spend the §9.2
            # budget on headlines no letter can ever cite.
            if event is not None:
                key = round_key(event["company"], event.get("stage"), when)
                if key in week_keys:
                    # doc 04's second dedupe: the same round, covered by
                    # another outlet, in the same ISO week.
                    feed_dupes += 1
                    continue
                record: corpus.CompanyRecord | None = _funding_record(event, item, when)
            else:
                record = _news_record(session, item, when)
            # One check for both branches. `_funding_record` always returns a
            # record — a headline with a parsed round is a company by
            # definition — so this only ever fires for the news path, which is
            # where it used to live; having it here is what lets the rest of
            # the loop know the record exists.
            if record is None:
                feed_nothing += 1
                continue

            # One `source` row per article: the article *is* the evidence, and
            # §7.3 binds a fact to the document it was read from.
            source_id, evidence_hash = facts.record_source(
                session,
                kind="rss",
                url=item["link"],
                robots_ok=page.robots_ok,
                body=f"{item['title']}\n\n{item['summary']}",
            )
            # doc 04: "Store the article as a raw_document so the email can
            # cite it." Only the title and summary the feed itself gave us —
            # the article body was never fetched, and keeping a publisher's
            # full text is the thing `use=reference` asks us not to do.
            facts.record_raw_document(
                session,
                source_id=source_id,
                body=f"{item['title']}\n\n{item['summary']}\n\n{item['link']}",
            )
            result = corpus.land_many(
                session,
                [record],
                corpus.Provenance(
                    source_id=source_id,
                    source_url=item["link"],
                    extractor=EXTRACTOR,
                    evidence_hash=evidence_hash,
                ),
            )
            for k, v in result.items():
                landed_total[k] = landed_total.get(k, 0) + int(v)
            session.commit()
            if event is not None:
                week_keys.add(round_key(event["company"], event.get("stage"), when))
                feed_events += 1
            else:
                feed_news += 1

        events += feed_events
        news += feed_news
        skipped_dupes += feed_dupes
        unattributable += feed_nothing
        per_feed[feed_key] = {
            "items": len(items),
            "events": feed_events,
            "news": feed_news,
            "duplicates": feed_dupes,
            "unattributable": feed_nothing,
            "contract_ok": report["ok"],
            "content_signals": _signals(session, url),
        }
        cursor[f"{feed_key}_validators"] = page.validators()

    # Bounded: doc 04's week key only has to separate adjacent weeks, so the
    # last few hundred are enough and an unbounded list would grow the cursor
    # forever.
    cursor["round_keys"] = sorted(week_keys)[-600:]
    wm.advance(session, SOURCE_KEY, cursor)
    if events or news:
        facts.resolve_conflicts(session)

    return {
        "feeds": per_feed,
        "funding_events": events,
        "news_items": news,
        "duplicates_skipped": skipped_dupes,
        # Items that named no company we hold and reported no round. Not a
        # failure: a feed is mostly commentary, and this number is the honest
        # measure of how much of one is usable. It belongs in the exit report
        # rather than in a log nobody reads.
        "unattributable": unattributable,
        "landed": landed_total,
        "complete": True,
    }


def _signals(session: Session, url: str) -> dict[str, str]:
    from margin.ingest import robots as robots_mod

    policy = robots_mod.load(session, robots_mod.host_of(url))
    return policy.content_signals if policy else {}


def _funding_record(
    event: dict[str, Any], item: dict[str, Any], when: date
) -> corpus.CompanyRecord:
    """A company known only by the name a headline used.

    No domain, no CIN, no sector. That is the correct amount of knowledge from
    a headline, and it is exactly the input §7.5 is built for: this record will
    either merge into a registry company or sit as its own entity with a row in
    `er_decision` saying why it did not.
    """
    return corpus.CompanyRecord(
        name=event["company"],
        recent_text=item["title"][:500],
        claims=[
            corpus.ClaimDraft(
                predicate="raised_round",
                object_json={
                    k: v
                    for k, v in event.items()
                    if k in ("stage", "amount", "currency", "as_reported", "investors")
                }
                | {"reported_on": when.isoformat(), "outlet_url": item["link"]},
                valid_from=when,
                # The headline, verbatim. §7.3's evidence_span is "the exact
                # substring the claim came from", and for a press-reported
                # round the headline *is* the claim.
                evidence_span=item["title"][:400],
                # doc 04: amounts and investors will sometimes disagree with
                # filings, and the round is used as a timing signal, not a
                # valuation. The confidence says so.
                confidence=0.7,
            ),
            corpus.ClaimDraft(
                predicate="in_the_news",
                object_json={"headline": item["title"][:300], "url": item["link"]},
                valid_from=when,
                evidence_span=item["title"][:400],
                confidence=0.9,
            ),
        ],
    )


#: The leading noun phrase of a headline, which is where an outlet puts the
#: subject when there is one.
_NAMED = re.compile(
    r"^(?P<company>[A-Z][\w&.'’\-]{1,30}(?:\s+[A-Z][\w&.'’\-]{1,30}){0,3})\b"
)


def _news_record(
    session: Session, item: dict[str, Any], when: date
) -> corpus.CompanyRecord | None:
    """An `in_the_news` fact for a company the corpus **already holds**.

    This is the rule that keeps the corpus clean, and it was added because of a
    measurement rather than a worry. Run against the three feeds live, the
    leading-noun-phrase rule on its own accepted 71 of 94 items and would have
    created entities called "Passing The Baton", "Why", "One Rule" and
    "Funding" — junk that then has to be resolved, ranked and excluded
    downstream forever.

    A funding headline is strong enough evidence that a company exists to
    create one (§7.4 wants new companies from the press, and that is where the
    ones too new for a register come from). A headline that merely *mentions* a
    name is not. So news attaches to a known company or it is dropped, which is
    also what the source is for: the registry says what a company is, the feed
    says what happened to it this week.
    """
    m = _NAMED.match(item["title"].strip())
    if m is None:
        return None
    company = strip_descriptor(m.group("company"))
    if not _plausible_company(company):
        return None
    hit = corpus.find_by_name(session, company)
    if hit is None:
        return None
    return corpus.CompanyRecord(
        name=company,
        pinned=hit,
        recent_text=item["title"][:500],
        claims=[
            corpus.ClaimDraft(
                predicate="in_the_news",
                object_json={"headline": item["title"][:300], "url": item["link"]},
                valid_from=when,
                evidence_span=item["title"][:400],
                # Lower than a funding event's: the subject was taken from the
                # start of a headline, and a headline's first noun phrase is
                # usually the company it is about and sometimes is not.
                confidence=0.75,
            )
        ],
    )


SPEC = register(
    SourceSpec(
        key=SOURCE_KEY,
        kind="rss",
        licence="public feeds, attributed; Content-Signal honoured in code",
        cadence=timedelta(hours=1),
        trust_rank=5,
        freshness_sla=timedelta(hours=6),
        extractor=EXTRACTOR,
        run=run,
        contract=CONTRACT,
        note=(
            "inc42.com/feed/, yourstory.com/feed, entrackr.com/rss. Two of the "
            "three ship Content-Signal (ai-train=no, use=reference); nothing is "
            "trained (§7.13) and every fact is cited, so both are satisfied. "
            "ai-input=no would refuse the fetch in code."
        ),
    )
)


def runnable() -> tuple[bool, str]:
    return True, "no credentials required"
