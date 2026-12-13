"""The ingest machinery — politeness, safety, contracts, watermarks, Bloom.

None of these tests touch the network. §13's rule is "fake the network, never
the database", so DNS is stubbed at the socket layer and Postgres is real.

The four things under test are the four M1 claims that are not about data at
all, and each is the kind of claim usually asserted in prose and never checked:

1. **Politeness is code, not a paragraph.** `robots.txt`, `Content-Signal`, a
   per-host token bucket and a per-host daily page ceiling.
2. **The fetcher cannot be aimed inward.** SSRF and DNS rebinding.
3. **An upstream change is distinguishable from our own regression.** §7.4's
   schema-drift contracts.
4. **A source that fails backs off; one that is interrupted resumes.**
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import quota
from margin.ingest import bloom, contract, robots
from margin.ingest import fetch as fetch_mod
from margin.ingest import watermark as wm

# ════════════════════════════════════════════════════════════════════════
# robots.txt and Content-Signal
# ════════════════════════════════════════════════════════════════════════

#: All three bodies below are the shape the real sites serve. Inc42 and
#: YourStory really do ship `Content-Signal`, which is why this project parses
#: `robots.txt` by hand instead of trusting `urllib.robotparser`.
INC42_ROBOTS = """
User-agent: *
Content-Signal: search=yes, ai-input=yes, ai-train=no
Allow: /
Disallow: /wp-admin/

User-agent: GPTBot
Content-Signal: ai-input=no
Disallow: /
"""

YOURSTORY_ROBOTS = """
User-agent: *
Content-Signal: search=yes, ai-train=no, use=reference
Allow: /
"""

REFUSING_ROBOTS = """
User-agent: *
Content-Signal: ai-input=no
Allow: /
"""


def policy(host: str, body: str, **kw: object) -> robots.Policy:
    """A Policy as `_fetch_robots` would have built it, without the fetch."""
    return robots.Policy(host=host, body=body, fetched_at=datetime.now(UTC), **kw)  # type: ignore[arg-type]


def test_content_signal_is_parsed_from_the_wildcard_group() -> None:
    """`urllib.robotparser` silently drops directives it does not know — correct
    for a robots parser, wrong for the one line in the file that is a licence
    term. So this is parsed by hand, and this test is why."""
    assert policy("inc42.com", INC42_ROBOTS).content_signals == {
        "search": "yes",
        "ai-input": "yes",
        "ai-train": "no",
    }
    assert policy("yourstory.com", YOURSTORY_ROBOTS).content_signals["use"] == "reference"


def test_a_signal_addressed_to_another_agent_is_not_ours_to_obey() -> None:
    """Inc42's file refuses `ai-input` to GPTBot and grants it to `*`. Reading
    the whole file as one set of signals would have us obey an instruction
    addressed to somebody else, and stop for no reason."""
    signals = policy("inc42.com", INC42_ROBOTS).content_signals
    assert signals["ai-input"] == "yes"


def test_ai_input_no_is_a_refusal_in_code() -> None:
    """§0.4's "no scraping against terms of service", enforced rather than
    promised: a publisher who changes their mind stops this pipeline without
    anyone having to read a blog post."""
    assert policy("example.invalid", REFUSING_ROBOTS).signal_refusal is not None
    assert not policy("example.invalid", REFUSING_ROBOTS).allows("/feed")


def test_ai_train_no_is_not_a_refusal_because_nothing_is_trained() -> None:
    """Both feeds send `ai-train=no`. §7.13 is "nothing is trained", so that
    directive is honoured by the architecture rather than by a promise — and
    treating it as a refusal would stop a use it does not forbid."""
    inc42 = policy("inc42.com", INC42_ROBOTS)
    assert inc42.content_signals["ai-train"] == "no"
    assert inc42.signal_refusal is None
    assert inc42.allows("/feed/") is True


def test_an_unreadable_robots_txt_disallows_everything() -> None:
    """Fail closed. A 500 from a robots endpoint is not permission: the cost of
    waiting is a missed page, the cost of guessing is a breach."""
    assert policy("example.invalid", "", unreadable=True).allows("/anything") is False


def test_a_missing_robots_txt_allows() -> None:
    """A 404 is the standard's documented "no restrictions", and reading it as
    a refusal would make the standard unusable."""
    assert policy("example.invalid", "", absent=True).allows("/anything") is True


def test_the_longest_matching_rule_wins_not_the_first() -> None:
    """RFC 9309 ss2.2.2, and a real bug this test found.

    Inc42's file lists `Allow: /` *above* `Disallow: /wp-admin/`.
    `urllib.robotparser` returns the first matching rule — the behaviour of the
    1996 draft — so under it that file permits every path, including the ones
    the host asked us to leave alone. RFC 9309 requires the most specific
    match, measured by pattern length. `Policy.allows` implements the RFC.
    """
    inc42 = policy("inc42.com", INC42_ROBOTS)
    assert inc42.allows("/feed/") is True
    assert inc42.allows("/article/something") is True
    assert inc42.allows("/wp-admin/options.php") is False
    # The rule is `/wp-admin/` with the slash, so the bare path is not matched.
    assert inc42.allows("/wp-admin") is True


@pytest.mark.parametrize(
    ("rules", "path", "allowed"),
    [
        # Every one of these is an example from RFC 9309 ss2.2.2-2.2.3.
        ("Disallow: /fish", "/fish.html", False),
        ("Disallow: /fish/", "/fish.html", True),
        ("Disallow: /fish/", "/fish/salmon.html", False),
        ("Disallow: /*.gif$", "/a/b.gif", False),
        ("Disallow: /*.gif$", "/a/b.gif.html", True),
        ("Disallow: /\nAllow: /public/", "/public/x", True),
        ("Disallow: /\nAllow: /public/", "/private/x", False),
        # An empty Disallow is the documented way to say "nothing is
        # disallowed"; matching it against everything would block the host.
        ("Disallow:", "/anything", True),
    ],
)
def test_path_matching_follows_rfc_9309(rules: str, path: str, allowed: bool) -> None:
    body = f"User-agent: *\n{rules}"
    assert policy("h.invalid", body).allows(path) is allowed


def test_a_group_naming_us_beats_the_wildcard_group() -> None:
    """RFC 9309 ss2.2.1. A host that singles us out has to be obeyed over the
    general rules, or being nameable is worthless."""
    body = (
        "User-agent: margin-ingest\nDisallow: /private\n\nUser-agent: *\nAllow: /\n"
    )
    assert policy("h.invalid", body).allows("/private/x") is False
    assert policy("h.invalid", body).allows("/public/x") is True


def test_a_policy_is_cached_in_the_watermark_table_with_a_ttl(session: Session) -> None:
    """24 hours, per §7.4. The cache lives in `ingest_watermark` because that
    table already is a per-key cursor with a timestamp; a second cache table
    would be a second thing to keep correct."""
    stored = policy("inc42.com", INC42_ROBOTS)
    robots.store(session, stored)
    session.commit()

    loaded = robots.load(session, "inc42.com")
    assert loaded is not None
    assert loaded.content_signals == stored.content_signals
    assert loaded.fresh is True

    # Age the policy past the TTL. Freshness is read from the stored
    # `fetched_at` rather than from the row's timestamp, so that re-storing an
    # unchanged policy does not reset its age.
    session.execute(
        text(
            """
            UPDATE ingest_watermark
               SET cursor = jsonb_set(
                       cursor, '{fetched_at}',
                       to_jsonb((now() - interval '25 hours')::text))
             WHERE source_key = :k
            """
        ),
        {"k": robots.cache_key("inc42.com")},
    )
    session.commit()
    # `load` returns nothing at all rather than a stale policy, which is the
    # stronger behaviour: a caller cannot accidentally use one.
    assert robots.load(session, "inc42.com") is None


def test_pacing_throttles_once_the_burst_is_spent() -> None:
    """A token bucket, per host. The first few requests go straight through —
    that is what a burst allowance is for — and the next one waits.

    Asserted with `sleep=False`, which the pacer offers for exactly this: a
    test that really slept to prove the pacer sleeps would make the suite
    slower than the thing under test.
    """
    robots.reset_pacing()
    waits = [robots.pace("inc42.com", 2.0, sleep=False) for _ in range(robots.BURST + 1)]
    assert waits[: robots.BURST] == [0.0] * robots.BURST, waits
    assert waits[-1] > 0, "the burst was never throttled"
    assert waits[-1] <= 2.0, "the wait must be bounded by one delay interval"
    # A different host has its own bucket: one slow publisher must not pace
    # another.
    assert robots.pace("yourstory.com", 2.0, sleep=False) == 0.0
    robots.reset_pacing()


def test_a_declared_crawl_delay_is_respected_over_our_default() -> None:
    declared = policy("slow.invalid", "User-agent: *\nCrawl-delay: 20\nAllow: /")
    assert declared.delay_seconds >= 20
    assert policy("x.invalid", "", absent=True).delay_seconds == robots.DEFAULT_DELAY_SECONDS


def test_each_host_has_its_own_daily_page_ceiling(session: Session) -> None:
    """§7.4's per-host quota. Scoping it per host is the point: one source going
    wrong cannot spend another's allowance."""
    assert quota.limit_for(f"{quota.HOST_PREFIX}inc42.com") == (
        quota.HOST_PAGES_PER_DAY,
        "day",
    )
    inc42 = f"{quota.HOST_PREFIX}inc42.com"
    other = f"{quota.HOST_PREFIX}yourstory.com"
    before = quota.remaining(session, inc42)
    quota.consume(session, inc42, 5)
    session.commit()
    assert quota.remaining(session, inc42) == before - 5
    assert quota.remaining(session, other) == before, "hosts must not share a budget"


# ════════════════════════════════════════════════════════════════════════
# The fetcher cannot be aimed inward
# ════════════════════════════════════════════════════════════════════════


def _stub_dns(monkeypatch, addresses: list[str]) -> None:
    """Make `socket.getaddrinfo` answer with exactly these addresses.

    Stubbed at the socket layer rather than behind a seam of our own, so the
    test exercises the same path production does — including the parse of
    `getaddrinfo`'s nested tuple, which is where this sort of check is easiest
    to get subtly wrong.
    """
    monkeypatch.setattr(
        fetch_mod.socket,
        "getaddrinfo",
        lambda host, port, *a, **k: [
            (
                fetch_mod.socket.AF_INET6 if ":" in addr else fetch_mod.socket.AF_INET,
                fetch_mod.socket.SOCK_STREAM,
                6,
                "",
                (addr, port),
            )
            for addr in addresses
        ],
    )


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "192.168.1.1",
        "172.16.0.1",
        "169.254.169.254",  # the cloud instance-metadata service
        "::1",
        "fd00::1",
        "0.0.0.0",
    ],
)
def test_a_name_resolving_to_a_private_address_is_refused(monkeypatch, address: str) -> None:
    """SSRF. `169.254.169.254` is the one that matters most: it is the instance
    metadata endpoint, and a fetcher that will follow a URL there hands cloud
    credentials to anyone who can get a URL into the corpus — and a corpus
    built from press feeds is full of URLs other people chose."""
    _stub_dns(monkeypatch, [address])
    with pytest.raises(fetch_mod.Unsafe):
        fetch_mod._resolve_public("evil.invalid", 443)


def test_every_resolved_address_must_be_public_not_just_the_first(monkeypatch) -> None:
    """DNS rebinding in its simplest form. A name answering with one public and
    one private address must be refused outright: taking the public one and
    then connecting *by name* lets the second lookup land inside."""
    _stub_dns(monkeypatch, ["93.184.216.34", "127.0.0.1"])
    with pytest.raises(fetch_mod.Unsafe):
        fetch_mod._resolve_public("rebind.invalid", 443)


def test_a_public_name_resolves_and_is_pinned(monkeypatch) -> None:
    """The positive case, and the reason the function returns an address at
    all: the socket connects to the *resolved IP* with the name in the `Host`
    header and the TLS SNI, so there is no second resolution to race."""
    _stub_dns(monkeypatch, ["93.184.216.34"])
    assert fetch_mod._resolve_public("example.com", 443) == "93.184.216.34"


def test_a_name_that_does_not_resolve_is_unsafe_not_an_exception(monkeypatch) -> None:
    def boom(*a, **k):
        raise OSError("no such host")

    monkeypatch.setattr(fetch_mod.socket, "getaddrinfo", boom)
    with pytest.raises(fetch_mod.Unsafe):
        fetch_mod._resolve_public("nowhere.invalid", 443)


@pytest.mark.parametrize(
    ("header", "expected"),
    [("120", 120.0), ("0", 0.0), ("86400", 86400.0), ("999999", 86400.0)],
)
def test_retry_after_accepts_the_seconds_form(header: str, expected: float) -> None:
    """Capped at 24 h: a host asking us to wait a year is almost certainly a
    misconfiguration, and honouring it would retire the source silently."""
    assert fetch_mod._retry_after_seconds(header) == expected


@pytest.mark.parametrize(
    "header", ["", None, "not-a-number", "Mon, 32 Xxx", "soon", "   "]
)
def test_an_unreadable_retry_after_falls_back_to_a_minute(header: str | None) -> None:
    """It returns a number, never `None`. A 429 with an unparseable header is
    still a 429, and the one thing we must not do is treat it as permission to
    retry immediately — which is what a `None` meaning "no delay" would become
    at the call site."""
    assert fetch_mod._retry_after_seconds(header) == 60.0


def test_retry_after_accepts_the_http_date_form() -> None:
    """RFC 9110 allows both forms and real servers send both. Reading only the
    integer form means ignoring half the `429`s we are being told to honour —
    api.data.gov.in sends them."""
    when = datetime.now(UTC) + timedelta(seconds=90)
    got = fetch_mod._retry_after_seconds(when.strftime("%a, %d %b %Y %H:%M:%S GMT"))
    assert got is not None and 60 <= got <= 120


def test_a_retry_after_date_in_the_past_is_not_a_negative_wait() -> None:
    past = datetime.now(UTC) - timedelta(hours=1)
    got = fetch_mod._retry_after_seconds(past.strftime("%a, %d %b %Y %H:%M:%S GMT"))
    assert got is None or got >= 0


# ════════════════════════════════════════════════════════════════════════
# Schema-drift contracts
# ════════════════════════════════════════════════════════════════════════

SAMPLE = contract.Contract(
    source_key="sample",
    required=frozenset({"cin", "company_name", "company_status"}),
    row_count_range=(2, 10),
    null_rate_max={"cin": 0.0, "company_name": 0.1},
    optional=frozenset({"email_domain"}),
)

GOOD_ROWS = [
    {"cin": "U1", "company_name": "A", "company_status": "Active"},
    {"cin": "U2", "company_name": "B", "company_status": "Active"},
    {"cin": "U3", "company_name": "C", "company_status": "Strike Off"},
]


def test_a_satisfied_contract_says_so_and_names_nothing() -> None:
    report = SAMPLE.observe(GOOD_ROWS)
    assert report["ok"] is True
    assert report["missing"] == []
    assert report["null_rate_breaches"] == {}


def test_a_missing_column_fails_loudly() -> None:
    """§7.4: a contract violation "fails loudly and writes nothing". The
    failure is the feature — a renamed upstream column read silently as null
    produces a corpus that looks fine and is empty."""
    rows = [{k: v for k, v in r.items() if k != "company_status"} for r in GOOD_ROWS]
    assert SAMPLE.observe(rows)["ok"] is False
    with pytest.raises(contract.ContractViolation) as caught:
        SAMPLE.check(rows)
    assert "company_status" in str(caught.value)


def test_an_extra_column_warns_but_does_not_fail() -> None:
    """An upstream addition is not a breakage, and failing on it would make
    every harmless publisher change an outage. It is still reported, because an
    unexplained new column is usually the first sign of a real schema change."""
    rows = [dict(r, new_upstream_field="x") for r in GOOD_ROWS]
    report = SAMPLE.observe(rows)
    assert report["ok"] is True
    assert report["extra"] == ["new_upstream_field"]


def test_a_row_count_outside_the_range_fails() -> None:
    """The check that catches a truncated download — a failure that otherwise
    looks exactly like a successful import of a smaller register."""
    assert SAMPLE.observe(GOOD_ROWS[:1])["ok"] is False
    assert SAMPLE.observe(GOOD_ROWS * 10)["ok"] is False


def test_a_column_that_went_mostly_null_fails() -> None:
    """The subtlest of the three upstream changes: the column is still there,
    still correctly named, and has stopped carrying data."""
    rows = [dict(r, cin=None) for r in GOOD_ROWS]
    report = SAMPLE.observe(rows)
    assert report["ok"] is False
    assert "cin" in report["null_rate_breaches"]


def test_observe_measures_without_raising_and_check_raises() -> None:
    """Two entry points on purpose: a run that wants to *report* its data
    quality calls `observe`, and a run that must not write bad data calls
    `check`. Collapsing them would force every reporter to catch an exception."""
    bad = [{"cin": None, "company_name": None, "company_status": None}]
    assert SAMPLE.observe(bad)["ok"] is False  # no raise
    with pytest.raises(contract.ContractViolation):
        SAMPLE.check(bad)


# ════════════════════════════════════════════════════════════════════════
# Bloom, then exact
# ════════════════════════════════════════════════════════════════════════


def test_bloom_never_reports_a_false_negative() -> None:
    """The only property a Bloom filter must have, and the only one the MCA
    stream filter relies on: a CIN that was added is always found, so nothing
    in the DPIIT cohort is ever dropped from the stream."""
    f = bloom.Bloom(capacity=1_000, error_rate=0.01)
    members = [f"U{i:05d}KA2017PTC{i:06d}" for i in range(1_000)]
    for cin in members:
        f.add(cin)
    assert all(cin in f for cin in members)


def test_bloom_false_positive_rate_is_near_what_was_asked_for() -> None:
    f = bloom.Bloom(capacity=2_000, error_rate=0.01)
    for i in range(2_000):
        f.add(f"member-{i}")
    strangers = [f"stranger-{i}" for i in range(20_000)]
    hits = sum(1 for s in strangers if s in f)
    assert hits / len(strangers) < 0.05, hits


def test_cin_filter_is_exact_and_counts_what_the_bloom_saved() -> None:
    """"Bloom first, then exact" — the Bloom answers cheaply and the set
    answers correctly, so the filter has no false positives at all, and the
    counters show how much work the cheap stage avoided."""
    cohort = {f"U{i:05d}KA2017PTC{i:06d}" for i in range(500)}
    f = bloom.CinFilter(cohort)
    assert all(c in f for c in cohort)
    strangers = [f"U99999MH2020PLC{i:06d}" for i in range(5_000)]
    assert not any(s in f for s in strangers)

    stats = f.stats()
    assert stats["probes"] == len(cohort) + len(strangers)
    assert stats["bloom_rejected"] > 0
    # Everything the Bloom waved through that was not a member was caught by
    # the exact set. That is what makes the filter exact rather than
    # probabilistic, and the count is how much the Bloom cost us in extra set
    # lookups rather than in wrong answers.
    assert stats["bloom_false_positives"] >= 0
    assert stats["bloom_rejected"] + stats["bloom_false_positives"] == len(strangers)


def test_an_empty_cohort_rejects_everything() -> None:
    """The DPIIT-absent case. It must reject rather than pass everything
    through, or a missing cohort file silently turns a filtered import into a
    full one — which on the MCA register is a 2.6 million row surprise."""
    f = bloom.CinFilter(set())
    assert "U80903KA2017PTC104591" not in f


# ════════════════════════════════════════════════════════════════════════
# Watermarks
# ════════════════════════════════════════════════════════════════════════


def test_advance_merges_the_cursor_rather_than_replacing_it(session: Session) -> None:
    """Two kinds of position in one cursor — an etag and a page — and a writer
    that only knows one of them must not erase the other."""
    wm.advance(session, "probe", {"etag": "W/abc"})
    wm.advance(session, "probe", {"page": 7})
    session.commit()
    mark = wm.read(session, "probe")
    assert mark.cursor == {"etag": "W/abc", "page": 7}
    assert mark.validators == {"etag": "W/abc"}


def test_reset_cursor_replaces_it_outright(session: Session) -> None:
    """The backfill path. "Start again from the top" and "I made progress" must
    not be the same call: one of them loses a resume point, and the other is
    how a resumable pipeline works."""
    wm.advance(session, "probe", {"etag": "W/abc", "page": 7})
    session.commit()
    wm.reset_cursor(session, "probe", {})
    session.commit()
    assert wm.read(session, "probe").cursor == {}


def test_failures_back_off_exponentially_and_are_capped(session: Session) -> None:
    """§7.4's retry policy. Capped, because an uncapped doubling reaches a month
    inside twenty failures and a source that was down for an hour must not be
    abandoned for a month."""
    waits = []
    for attempt in range(1, 13):
        until = wm.fail(session, "probe")
        session.commit()
        delay = (until - datetime.now(UTC)).total_seconds()
        # Full jitter, as doc 04 specifies: the delay is drawn uniformly from
        # (0, 2**attempt], floored at a second. So each draw has a *bound* that
        # grows, and consecutive draws are deliberately not monotonic —
        # asserting that they rise would be asserting a bug.
        ceiling = min(2.0**attempt, wm.BACKOFF_CEILING_SECONDS)
        assert 0.9 <= delay <= ceiling + 1.0, (attempt, delay, ceiling)
        waits.append(delay)
    assert max(waits) <= wm.BACKOFF_CEILING_SECONDS, waits
    # Full jitter is only worth having if it actually spreads the retries out;
    # twelve identical delays would mean the jitter was not wired up.
    assert len({round(w, 3) for w in waits}) > 3, waits
    mark = wm.read(session, "probe")
    assert mark.in_backoff is True
    assert mark.backoff_seconds_remaining > 0


def test_a_retry_after_header_overrides_our_own_backoff(session: Session) -> None:
    """When a server says how long to wait, that is the number to use: our
    curve is a guess, theirs is an instruction."""
    until = wm.fail(session, "probe", retry_after_seconds=300)
    session.commit()
    assert 250 < (until - datetime.now(UTC)).total_seconds() < 360


def test_a_success_clears_the_backoff(session: Session) -> None:
    wm.fail(session, "probe")
    session.commit()
    assert wm.read(session, "probe").in_backoff is True
    wm.advance(session, "probe", {"page": 1})
    session.commit()
    mark = wm.read(session, "probe")
    assert mark.in_backoff is False
    assert mark.consecutive_failures == 0


def test_a_source_that_never_succeeded_is_stale(session: Session) -> None:
    """`None` is not "fresh" — the same choice `/health` makes about a control
    plane that has never ticked. A source that has never worked is the one you
    most need to be told about."""
    mark = wm.read(session, "never-run")
    assert mark.last_success_at is None
    assert mark.stale is True


def test_status_reports_every_source_including_the_quiet_ones(session: Session) -> None:
    wm.advance(session, "probe", {"page": 1})
    wm.fail(session, "broken")
    session.commit()
    rows = {r["source_key"]: r for r in wm.status(session)}
    assert "probe" in rows and "broken" in rows
    assert rows["broken"]["consecutive_failures"] >= 1
    assert rows["probe"]["stale"] is False


def test_yc_locations_drop_the_region_that_repeats_the_city() -> None:
    """`"Gurugram, HR, India; HR, India"` is one place, said once."""
    from margin.ingest.sources.yc import _places

    assert _places("Gurugram, HR, India; HR, India") == "Gurugram, HR, India"
    assert (
        _places("San Francisco, CA, USA; Bengaluru, KA, India; KA, India")
        == "San Francisco, CA, USA; Bengaluru, KA, India"
    )
    assert _places("  ") == ""
