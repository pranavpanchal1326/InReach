"""`robots.txt`, fetched, parsed and cached — doc 04's politeness module.

> `robots.txt` fetched, parsed and cached per host (24 h TTL); a disallowed path
> is recorded as `robots_allowed = false` and never fetched. The record exists
> so an audit can show we checked.

Three decisions worth stating, because each one is a place where a politeness
layer usually goes wrong:

**A fetch failure is not permission.** A host whose `robots.txt` times out is
treated as disallowing everything until the cache entry expires. The opposite
default — "we could not read the rules, so there are none" — is how a
well-intentioned crawler ends up in someone's abuse report, and §0.4's
constraint is a control rather than a policy.

**404 is permission.** A host with no `robots.txt` has published no rules, and
the standard says an absent file means unrestricted. This is the one case where
absence is permissive, and it is permissive because the host chose not to
publish rules, not because we failed to read them.

**The cache is in Postgres, not just in the process.** A free Space sleeps
(§7.2) and a worker is evicted mid-run (§9.8), so an in-process cache is
emptied several times a day and the host gets re-asked for `robots.txt` every
time. `ingest_watermark` already is a per-key cursor table with a TTL-shaped
shape, so the robots cache lives there under `robots:<host>` — one table, one
mechanism, and the 24 h TTL survives a restart.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import time
import urllib.robotparser
from datetime import UTC, datetime, timedelta
from typing import Final
from urllib.parse import urlsplit

from sqlalchemy import text
from sqlalchemy.orm import Session

log = logging.getLogger("margin.ingest.robots")

#: doc 04's TTL.
TTL = timedelta(hours=24)

#: A generic agent, with a contact. doc 04: "Never the user's name or email
#: address — that is the user's personal data and it does not belong in an
#: outbound header to a third party." It identifies the tool and nothing else,
#: and it is the token `robots.txt` rules are matched against.
USER_AGENT: Final = "margin-ingest/1.0 (+https://github.com/margin-outreach/about)"

#: `robots.txt` is a small file by convention and an attack surface by
#: construction. 512 kB is far more than any real one and bounds the damage
#: from a host that serves a gigabyte of text at that path.
MAX_ROBOTS_BYTES: Final = 512 * 1024

#: doc 04's default pacing: 1 request / 2 s, burst 3. A `Crawl-delay` in the
#: file overrides it upward, never downward — a host asking for more politeness
#: is obeyed and a host asking for less is not.
DEFAULT_DELAY_SECONDS: Final = 2.0
BURST: Final = 3


#: `Content-Signal` values that forbid what this system does with a page.
#:
#: Two of the three published signals matter here and the third does not:
#:
#: - **`ai-input=no`** forbids "inputting content into one or more AI models
#:   (e.g. retrieval augmented generation, grounding...)", which is exactly
#:   what §7.6 does with a fetched article. A host that says no is not fetched.
#: - **`ai-train=no`** forbids training or fine-tuning. §7.13's answer is
#:   "nothing is trained", so this is honoured by the architecture and needs no
#:   check here. It is parsed and reported anyway, because a claim that nothing
#:   is trained is worth being able to show against the hosts that asked.
#: - **`search=yes|no`** is about building a search index and serving excerpts.
#:   This system is not a search engine and does not republish excerpts to
#:   third parties, so the signal does not apply either way.
#:
#: Two publishers in §7.4's source list carry these headers today — Inc42
#: (`search=yes, ai-input=yes, ai-train=no`) and YourStory (`search=yes,
#: ai-train=no, use=reference`) — which is why this is a parser rather than a
#: paragraph in a methodology document. A stated policy that nothing enforces
#: is the failure mode §1.3 names.
BLOCKING_SIGNALS: Final[tuple[str, ...]] = ("ai-input",)

_SIGNAL_LINE: Final = "content-signal:"


@dataclasses.dataclass(frozen=True, slots=True)
class Policy:
    """A host's parsed rules, plus when they were read."""

    host: str
    body: str
    fetched_at: datetime
    #: `True` when the file was absent (404/410). Recorded rather than folded
    #: into `body == ""`, because an empty file and a missing file are the same
    #: permission and different facts, and the audit trail should say which.
    absent: bool = False
    #: `True` when the file could not be read at all. Disallows everything.
    unreadable: bool = False

    def _parser(self) -> urllib.robotparser.RobotFileParser:
        """Only for `Crawl-delay`, which `urllib` reads correctly and which has
        no match-order subtlety. `allows` does not use it — see its docstring."""
        p = urllib.robotparser.RobotFileParser()
        p.parse(self.body.splitlines())
        return p

    @property
    def content_signals(self) -> dict[str, str]:
        """`Content-Signal` values declared for `User-agent: *`.

        Scoped to the wildcard group on purpose: a signal inside a group for
        `GPTBot` is addressed to GPTBot. The parse is by hand because
        `urllib.robotparser` silently drops directives it does not know, which
        is the correct behaviour for a robots parser and the wrong behaviour
        for the one thing in the file that is a licence term.
        """
        signals: dict[str, str] = {}
        agents: set[str] = set()
        # A run of consecutive `User-agent:` lines is one group's agent list;
        # the first non-agent line ends the list and begins the group's rules.
        collecting_agents = False
        for raw in self.body.splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            lower = line.lower()
            if lower.startswith("user-agent:"):
                if not collecting_agents:
                    agents = set()
                    collecting_agents = True
                agents.add(lower.split(":", 1)[1].strip())
                continue
            collecting_agents = False
            if "*" in agents and lower.startswith(_SIGNAL_LINE):
                for part in line[len(_SIGNAL_LINE) :].split(","):
                    if "=" in part:
                        name, _, value = part.partition("=")
                        signals[name.strip().lower()] = value.strip().lower()
        return signals

    @property
    def signal_refusal(self) -> str | None:
        """The signal that forbids this use, or `None`."""
        signals = self.content_signals
        for name in BLOCKING_SIGNALS:
            if signals.get(name) == "no":
                return f"{name}=no"
        return None

    def group(self) -> list[tuple[bool, str]]:
        """The `Allow`/`Disallow` rules of the group that applies to us.

        RFC 9309 ss2.2.1: a crawler obeys the group whose `User-agent` token it
        matches most specifically, and falls back to `*`. Our token is the
        product name before the slash, so a host can address us by name.
        """
        token = USER_AGENT.split("/", 1)[0].lower()
        groups: dict[str, list[tuple[bool, str]]] = {}
        agents: set[str] = set()
        collecting = False
        for raw in self.body.splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            field, _, value = line.partition(":")
            field, value = field.strip().lower(), value.strip()
            if field == "user-agent":
                if not collecting:
                    agents, collecting = set(), True
                agents.add(value.lower())
                continue
            collecting = False
            if field in ("allow", "disallow") and agents:
                for agent in agents:
                    groups.setdefault(agent, []).append((field == "allow", value))
        for agent in (token, "*"):
            if agent in groups:
                return groups[agent]
        return []

    @staticmethod
    def _matches(pattern: str, path: str) -> int:
        """The length of `pattern` if it matches `path`, else -1.

        RFC 9309 ss2.2.3 allows `*` (any run of characters) and `$` (end of
        path) in a rule, so this is a small glob rather than a prefix test. The
        returned length is the specificity used to choose between rules, and it
        is the length of the *pattern*, not of the match: that is what the RFC
        measures.
        """
        if pattern == "":
            # "Disallow:" with an empty value is the documented way to say
            # nothing is disallowed, so it must never match.
            return -1
        anchored = pattern.endswith("$")
        body = pattern[:-1] if anchored else pattern
        parts = body.split("*")
        pos = 0
        if not path.startswith(parts[0]):
            return -1
        pos = len(parts[0])
        for part in parts[1:]:
            if part == "":
                continue
            found = path.find(part, pos)
            if found < 0:
                return -1
            pos = found + len(part)
        # With a wildcard before it, the tail may match later in the path.
        if (
            anchored
            and pos != len(path)
            and ("*" not in body or not path.endswith(parts[-1]))
        ):
            return -1
        return len(pattern)

    def allows(self, path: str) -> bool:
        """Whether this host's rules permit fetching `path`.

        **Longest match wins, not first match.** `urllib.robotparser` returns
        the first matching rule, which is the behaviour of the 1996 draft; RFC
        9309 ss2.2.2 requires the most specific match, measured by pattern
        length, with `Allow` winning a tie. The two disagree whenever a file
        lists a broad `Allow` before a narrower `Disallow` — and that is
        precisely the shape of inc42.com's file, which has `Allow: /` above
        `Disallow: /wp-admin/`. Under the first-match rule that file permits
        everything, including the paths the host asked us to leave alone.

        Hence the hand-written matcher. Depending on a standard-library quirk
        for a politeness decision would mean this project's §0.4 claim rested
        on which draft of the specification Python happened to implement.
        """
        if self.unreadable:
            return False
        if self.absent or not self.body.strip():
            return True
        if self.signal_refusal is not None:
            return False
        path = path or "/"
        best_allow = best_deny = -1
        for allow, pattern in self.group():
            length = self._matches(pattern, path)
            if length < 0:
                continue
            if allow:
                best_allow = max(best_allow, length)
            else:
                best_deny = max(best_deny, length)
        if best_deny < 0:
            return True
        # RFC 9309: on an equal-length match, the least restrictive rule wins.
        return best_allow >= best_deny

    @property
    def delay_seconds(self) -> float:
        if self.absent or self.unreadable or not self.body.strip():
            return DEFAULT_DELAY_SECONDS
        try:
            declared = self._parser().crawl_delay(USER_AGENT)
        except Exception:  # noqa: BLE001 - a malformed directive is not fatal
            declared = None
        if declared is None:
            return DEFAULT_DELAY_SECONDS
        return max(DEFAULT_DELAY_SECONDS, float(declared))

    @property
    def fresh(self) -> bool:
        return datetime.now(UTC) - self.fetched_at < TTL


def cache_key(host: str) -> str:
    return f"robots:{host.lower()}"


def load(session: Session, host: str) -> Policy | None:
    """The cached policy for a host, or `None` when there is none or it is stale."""
    row = session.execute(
        text("SELECT cursor, last_run_at FROM ingest_watermark WHERE source_key = :k"),
        {"k": cache_key(host)},
    ).first()
    if row is None or not row.cursor:
        return None
    cur = row.cursor
    try:
        fetched_at = datetime.fromisoformat(str(cur["fetched_at"]))
    except (KeyError, TypeError, ValueError):
        return None
    policy = Policy(
        host=host.lower(),
        body=str(cur.get("body", "")),
        fetched_at=fetched_at,
        absent=bool(cur.get("absent")),
        unreadable=bool(cur.get("unreadable")),
    )
    return policy if policy.fresh else None


def store(session: Session, policy: Policy) -> None:
    session.execute(
        text(
            """
            INSERT INTO ingest_watermark (source_key, cursor, last_run_at, last_success_at)
            VALUES (:k, CAST(:cur AS jsonb), now(),
                    CASE WHEN :ok THEN now() ELSE NULL END)
            ON CONFLICT (source_key) DO UPDATE
               SET cursor = excluded.cursor,
                   last_run_at = now(),
                   last_success_at = CASE WHEN :ok THEN now()
                                          ELSE ingest_watermark.last_success_at END
            """
        ),
        {
            "k": cache_key(policy.host),
            "cur": json.dumps(
                {
                    "body": policy.body[:MAX_ROBOTS_BYTES],
                    "fetched_at": policy.fetched_at.isoformat(),
                    "absent": policy.absent,
                    "unreadable": policy.unreadable,
                }
            ),
            "ok": not policy.unreadable,
        },
    )


# ── pacing ──────────────────────────────────────────────────────────────
#
# The token bucket is per process and per host. That is the right scope: it
# paces the requests one worker makes inside one tick, which is the only place
# two requests to the same host can be adjacent in time. The *daily* ceiling is
# the thing that has to be shared between workers, and that one lives in
# `quota_ledger` where the admission rule already is (§7.11).

_buckets: dict[str, tuple[float, float]] = {}


def pace(host: str, delay_seconds: float, *, sleep: bool = True) -> float:
    """Wait until a request to `host` is polite. Returns the seconds waited.

    `sleep=False` returns the wait without taking it, which is what the tests
    assert on: a test that sleeps for two seconds to prove the pacer works is a
    test that makes the suite slower than the thing it is testing.
    """
    now = time.monotonic()
    tokens, last = _buckets.get(host, (float(BURST), now))
    tokens = min(float(BURST), tokens + (now - last) / max(delay_seconds, 0.001))
    if tokens >= 1.0:
        _buckets[host] = (tokens - 1.0, now)
        return 0.0
    wait = (1.0 - tokens) * delay_seconds
    if sleep:
        time.sleep(wait)
        _buckets[host] = (0.0, time.monotonic())
    else:
        _buckets[host] = (tokens, last)
    return wait


def reset_pacing() -> None:
    """For tests. Production never needs it: a new process starts empty."""
    _buckets.clear()


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()
