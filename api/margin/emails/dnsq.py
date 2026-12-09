"""DNS for the waterfall — MX, SPF and DMARC (`docs/04` step 3, `docs/21` C).

Step 3 of the ladder is the cheapest disposal in the whole system: a domain
with no MX cannot receive mail, so every candidate address for it is dead
before any server is contacted. `docs/04`: "This alone removes a meaningful
share of pattern guesses before any SMTP conversation."

Two further records are read in the same pass because they are free once the
resolver is already open, and both pay:

- **DMARC `rua=` / `ruf=`** is an address a human chose to receive aggregate
  reports at. `docs/21` lists it under Source C — at a small company it is
  frequently a founder's own mailbox, and it is published by definition.
- **SPF `include:`** names the sending provider, which corroborates the MX
  classification. It is a corroborant and not a primary: a domain can include
  a sender it does not receive on, so `margin.emails.providers` classifies on
  MX and this only ever agrees or disagrees.

Three properties this module is built for:

**A seam, not a mock.** `Resolver` is a protocol with one method. Tests pass a
dict-backed implementation, so every parse path is exercised without a packet
leaving the machine — §13's "fake the network, never the database" applied to
DNS. The default implementation is the only code here that needs the network.

**Per-run caching.** A 100-founder cohort has far fewer domains than founders,
and the same domain is asked about once per candidate. Caching by `(name,
type)` turns a few hundred queries into a few dozen; without it the resolver
is the slowest stage in a run that touches no mail server at all.

**Failures are values.** A timeout, `NXDOMAIN` and "no MX records" are three
different facts and the ladder treats them differently — only one of them
means the domain is dead. A resolver that raised would make the caller choose
between a crash and a bare `except`, and a bare `except` here would classify a
transient timeout as "cannot receive mail" and discard a real founder.
"""

from __future__ import annotations

import dataclasses
import re
from typing import Final, Protocol

#: Resolver timeouts. Short on purpose: a 100-founder run resolves a few dozen
#: domains and a slow authoritative server must not dominate it. Two tries,
#: because one UDP loss is ordinary and a second attempt is cheaper than
#: treating a lost packet as a dead domain.
TIMEOUT_SECONDS: Final = 4.0
LIFETIME_SECONDS: Final = 8.0

#: Outcome of a lookup, kept apart from the data so a caller can tell "no
#: records" from "could not ask". Only `NO_RECORDS` and `NXDOMAIN` are
#: evidence about the domain; `TIMEOUT` and `ERROR` are evidence about us.
OK: Final = "ok"
NO_RECORDS: Final = "no_records"
NXDOMAIN: Final = "nxdomain"
TIMEOUT: Final = "timeout"
ERROR: Final = "error"

#: Outcomes that justify discarding every candidate at a domain. A timeout is
#: deliberately absent: `docs/04` discards on "no MX", and a run that also
#: discarded on its own network trouble would report a coverage number that
#: moved with the weather.
TERMINAL: Final[frozenset[str]] = frozenset({NO_RECORDS, NXDOMAIN})


class Resolver(Protocol):
    """One method, so a test can be a dict. Returns `(outcome, records)`."""

    def query(self, name: str, rdtype: str) -> tuple[str, list[str]]: ...


@dataclasses.dataclass(frozen=True, slots=True)
class DomainMail:
    """Everything DNS knows about a domain's mail, in one pass."""

    domain: str
    outcome: str
    #: MX hosts in preference order, lowest preference value first — the order
    #: a sender would actually try them in.
    mx_hosts: tuple[str, ...] = ()
    spf_includes: tuple[str, ...] = ()
    dmarc_addresses: tuple[str, ...] = ()
    #: True when the SPF record exists but publishes no `include:`, which is
    #: what a self-hosted or `ip4:`-only sender looks like.
    spf_present: bool = False

    @property
    def can_receive(self) -> bool:
        """Whether mail can be delivered here at all."""
        return bool(self.mx_hosts)

    @property
    def is_terminal(self) -> bool:
        """Whether this result justifies discarding the domain's candidates."""
        return self.outcome in TERMINAL and not self.mx_hosts


# ════════════════════════════════════════════════════════════════════════
# Parsing — pure, and the part worth testing hardest
# ════════════════════════════════════════════════════════════════════════

#: `include:` and `redirect=` in an SPF record. Both name a delegated sender;
#: `redirect=` is the form a domain uses when it has no policy of its own.
_SPF_INCLUDE = re.compile(r"(?:include:|redirect=)([a-z0-9._-]+\.[a-z]{2,})", re.I)

#: `rua=` / `ruf=` in a DMARC record. The value is a comma-separated list of
#: URIs, each `mailto:` with an optional `!10m` size limit the RFC allows.
_DMARC_TAG = re.compile(r"\b(?:rua|ruf)\s*=\s*([^;]+)", re.I)
_MAILTO = re.compile(r"mailto:\s*([^,!\s]+@[^,!\s]+)", re.I)


def parse_mx(records: list[str]) -> tuple[str, ...]:
    """MX hosts in preference order from `"<pref> <host>"` strings.

    A single `"0 ."` is RFC 7505's **null MX**: an explicit statement that the
    domain accepts no mail. It is returned as *no hosts*, which is the correct
    reading and is strictly better evidence than an absent record — the owner
    said so rather than simply not having configured it.
    """
    parsed: list[tuple[int, str]] = []
    for raw in records:
        parts = str(raw).strip().split()
        if not parts:
            continue
        if len(parts) == 1:
            host, pref = parts[0], 0
        else:
            try:
                pref = int(parts[0])
            except ValueError:
                continue
            host = parts[1]
        host = host.strip().rstrip(".").casefold()
        if not host or host == "":
            continue
        parsed.append((pref, host))
    # Null MX: a lone root-label target.
    if len(parsed) == 1 and parsed[0][1] in ("", "."):
        return ()
    parsed = [(p, h) for p, h in parsed if h not in ("", ".")]
    parsed.sort(key=lambda t: (t[0], t[1]))
    seen: set[str] = set()
    out: list[str] = []
    for _, host in parsed:
        if host not in seen:
            seen.add(host)
            out.append(host)
    return tuple(out)


def parse_spf(records: list[str]) -> tuple[bool, tuple[str, ...]]:
    """`(an SPF record exists, the senders it delegates to)`."""
    present = False
    includes: list[str] = []
    for raw in records:
        text = str(raw).strip().strip('"')
        if not text.lower().startswith("v=spf1"):
            continue
        present = True
        for match in _SPF_INCLUDE.finditer(text):
            value = match.group(1).casefold().rstrip(".")
            if value not in includes:
                includes.append(value)
    return present, tuple(includes)


def parse_dmarc(records: list[str]) -> tuple[str, ...]:
    """Report addresses from a DMARC record.

    Addresses at a third-party report processor are dropped. `rua=` pointing
    at dmarc.postmarkapp.com or a vendor's ingest host is a *service*, not a
    person, and recording one as a founder's address would be the role-box
    mistake with extra steps — worse, in fact, because the string looks like
    a personal mailbox rather than announcing itself as shared.
    """
    out: list[str] = []
    for raw in records:
        text = str(raw).strip().strip('"')
        if "v=dmarc1" not in text.lower():
            continue
        for tag in _DMARC_TAG.finditer(text):
            for addr in _MAILTO.finditer(tag.group(1)):
                value = addr.group(1).casefold().strip("<>")
                if "@" not in value:
                    continue
                host = value.rsplit("@", 1)[1]
                if any(host == v or host.endswith("." + v) for v in DMARC_VENDORS):
                    continue
                if value not in out:
                    out.append(value)
    return tuple(out)


#: DMARC aggregate-report processors. An `rua=` here names a product.
#:
#: Six of these were added after resolving fourteen real domains, because the
#: list written from memory missed every one of them: `dmarc-report.com`
#: (MXToolbox's ingest host, not `mxtoolbox.com`), `easydmarc.asia` (not
#: `.com`), `vali.email` (not `valimail.com`), `dmarc-reports.cloudflare.net`,
#: `rua.*` subdomains generally. A vendor list assembled by recall rather than
#: by measurement is a vendor list that records a reporting service as a
#: founder — which is why the real run's output is read before the report is
#: written, not after.
DMARC_VENDORS: Final[frozenset[str]] = frozenset(
    {
        "dmarc.postmarkapp.com", "postmarkapp.com", "dmarcian.com", "dmarc.report",
        "valimail.com", "vali.email", "agari.com", "easydmarc.com", "easydmarc.asia",
        "dmarcdigests.com", "ondmarc.redsift.com", "redsift.com", "fraudmarc.com",
        "mxtoolbox.com", "dmarc-report.com", "dmarcanalyzer.com", "powerdmarc.com",
        "proofpoint.com", "mimecast.com", "sendgrid.net", "amazonses.com",
        "google.com", "cloudflare.net", "uriports.com", "learndmarc.com",
        "dmarcadvisor.com", "skysnag.com", "emailauth.io", "dmarchelper.com",
        "sendmarc.com", "ultradns.com", "akamai.com", "barracuda.com",
    }
)


# ════════════════════════════════════════════════════════════════════════
# The live resolver, and the cache in front of it
# ════════════════════════════════════════════════════════════════════════


class SystemResolver:
    """`dnspython` against the host's configured nameservers.

    Imported lazily so that the pure half of this module — and every test that
    uses it — does not require `dnspython` to be installed.
    """

    def __init__(self, *, timeout: float = TIMEOUT_SECONDS) -> None:
        import dns.resolver  # noqa: PLC0415 - lazy on purpose

        self._res = dns.resolver.Resolver()
        self._res.timeout = timeout
        self._res.lifetime = max(timeout, LIFETIME_SECONDS)

    def query(self, name: str, rdtype: str) -> tuple[str, list[str]]:
        import dns.exception  # noqa: PLC0415
        import dns.resolver  # noqa: PLC0415

        try:
            answer = self._res.resolve(name, rdtype)
        except dns.resolver.NXDOMAIN:
            return NXDOMAIN, []
        except (dns.resolver.NoAnswer, dns.resolver.NoNameservers):
            return NO_RECORDS, []
        except dns.exception.Timeout:
            return TIMEOUT, []
        except Exception:  # noqa: BLE001 - see below
            # Deliberately broad: a malformed zone, a resolver configuration
            # problem and an unexpected rdtype are all "we could not ask", and
            # none of them is evidence that the domain takes no mail.
            return ERROR, []
        return OK, [r.to_text() for r in answer]


class MailDns:
    """MX + SPF + DMARC for a domain, cached for the life of the run."""

    def __init__(self, resolver: Resolver | None = None) -> None:
        self._resolver = resolver
        self._cache: dict[str, DomainMail] = {}
        #: Counted so a run can report how much of its DNS work the cache
        #: absorbed, rather than asserting that caching helped.
        self.queries = 0
        self.cache_hits = 0

    @property
    def resolver(self) -> Resolver:
        if self._resolver is None:
            self._resolver = SystemResolver()
        return self._resolver

    def _ask(self, name: str, rdtype: str) -> tuple[str, list[str]]:
        self.queries += 1
        return self.resolver.query(name, rdtype)

    def lookup(self, domain: str) -> DomainMail:
        dom = str(domain).strip().rstrip(".").casefold().lstrip("@")
        if not dom:
            return DomainMail(domain="", outcome=ERROR)
        if dom in self._cache:
            self.cache_hits += 1
            return self._cache[dom]

        outcome, records = self._ask(dom, "MX")
        hosts = parse_mx(records) if outcome == OK else ()
        # An MX answer that parses to nothing is a null MX or a malformed
        # record set; either way the domain takes no mail, and saying
        # `no_records` keeps `is_terminal` honest about why.
        if outcome == OK and not hosts:
            outcome = NO_RECORDS

        spf_present: bool = False
        includes: tuple[str, ...] = ()
        dmarc: tuple[str, ...] = ()
        # Only worth asking when mail can arrive. Two queries per dead domain
        # is the kind of waste that turns a polite run into an impolite one.
        if hosts:
            spf_outcome, spf_records = self._ask(dom, "TXT")
            if spf_outcome == OK:
                spf_present, includes = parse_spf(spf_records)
            dmarc_outcome, dmarc_records = self._ask(f"_dmarc.{dom}", "TXT")
            if dmarc_outcome == OK:
                dmarc = parse_dmarc(dmarc_records)

        result = DomainMail(
            domain=dom,
            outcome=outcome,
            mx_hosts=hosts,
            spf_includes=includes,
            dmarc_addresses=dmarc,
            spf_present=spf_present,
        )
        self._cache[dom] = result
        return result


class DictResolver:
    """A resolver backed by a dict, for tests and for replaying a run.

    Lives in production code rather than in the test tree because
    `tools.m2 --offline` uses it to re-run a cohort from recorded answers: a
    measurement that cannot be replayed without the network is a measurement
    nobody can check.
    """

    def __init__(self, answers: dict[tuple[str, str], tuple[str, list[str]]]) -> None:
        self.answers = {(k[0].casefold(), k[1].upper()): v for k, v in answers.items()}
        self.asked: list[tuple[str, str]] = []

    def query(self, name: str, rdtype: str) -> tuple[str, list[str]]:
        key = (str(name).casefold().rstrip("."), str(rdtype).upper())
        self.asked.append(key)
        return self.answers.get(key, (NO_RECORDS, []))
