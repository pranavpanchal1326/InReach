"""SPF, DKIM and DMARC for the **sending** domain — §7.10's prerequisite.

> *Authentication.* SPF, DKIM and DMARC are prerequisites for the first send,
> not a later improvement. `p=none` initially, `p=quarantine` after two clean
> weeks.

Three things have to be said plainly before any of this reads as more than it
is.

**This product does not sign anything.** Letters go out through the Gmail API
from the user's own mailbox (§11.3), so Google's SPF record authorises the
send, Google's DKIM key signs it, and the alignment DMARC evaluates is
between Google's `d=` and the user's `From:`. There is no private key in this
repository and there must not be. What this module does is therefore a
**preflight**: it reads what the sending domain publishes and refuses to send
from a domain whose records would make the message fail authentication at the
receiver.

**A consumer Gmail address passes by construction** — `gmail.com` publishes
SPF, DKIM and `p=none`. The check earns its place on the other case: a user
sending from `@theirstartup.com` as a Workspace alias, where the domain was
set up for a website and nobody added the mail records. That message fails
DMARC at Gmail and Outlook, lands in spam or is rejected outright, and no
amount of good prose fixes it. Finding that out before forty letters is the
whole value.

**DNS that could not be asked is evidence about us, not about the domain.**
`margin.emails.dnsq` already draws that line — `TIMEOUT` and `ERROR` are not
terminal — and this module keeps it: an unreachable resolver *defers* the
send, it does not refuse it. The alternative is a network blip suppressing a
user's sending identity.

**What this cannot check**, and the exit report says so rather than this
docstring alone: whether the DKIM signature Google applies actually verifies,
and whether the receiving provider's own reputation system accepts the
message. Both are observable only from the receiving side, which is what
§7.10's bounce taxonomy and §11.4's reply loop are for. The preflight is
necessary and nowhere near sufficient, and a green verdict here is not a
deliverability guarantee.
"""

from __future__ import annotations

import dataclasses
import re
from typing import Any, Final

from margin.emails import dnsq

#: DKIM selectors to look for, in order. A selector is chosen by whoever signs,
#: so this is a lookup for the *known* signers rather than a general test:
#: `google` is what Workspace publishes, `selector1`/`selector2` are
#: Microsoft 365's, `s1`/`s2` are what several ESPs use. A domain that signs
#: with something else is reported `unknown_selector`, which is not a failure —
#: there is no way to enumerate selectors from DNS, and claiming a domain has
#: no DKIM because four guesses missed would be a false negative stated as a
#: fact.
DKIM_SELECTORS: Final[tuple[str, ...]] = ("google", "selector1", "selector2", "s1")

#: Providers whose own SPF record is what authorises this product's sends. The
#: user sends through Gmail, so `include:_spf.google.com` is the line that has
#: to be present on a custom domain.
GOOGLE_SPF: Final = "_spf.google.com"

_DMARC_POLICY = re.compile(r"\bp\s*=\s*(none|quarantine|reject)\b", re.I)
_DKIM_RECORD = re.compile(r"\bv\s*=\s*DKIM1\b", re.I)


@dataclasses.dataclass(frozen=True, slots=True)
class Authentication:
    """What the sending domain publishes, and the one verdict that follows."""

    domain: str
    spf_present: bool
    spf_authorises_google: bool
    dkim_selector: str | None
    dmarc_policy: str | None
    #: True when a lookup failed for a reason that is about the resolver rather
    #: than the domain. Callers defer on this and never refuse.
    undetermined: bool
    notes: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        """§7.10's prerequisite, read strictly but not more strictly than it is.

        SPF and DMARC must be published. DKIM is **not** required to be found,
        for the reason `DKIM_SELECTORS` gives: a missing selector is a failed
        guess, not a missing signature. A domain with SPF and DMARC and no
        discoverable selector sends; the note says the selector was not found.
        """
        return bool(self.spf_present and self.dmarc_policy)

    @property
    def summary(self) -> str:
        if self.undetermined:
            return "dns_undetermined"
        if not self.spf_present:
            return "no_spf"
        if not self.dmarc_policy:
            return "no_dmarc"
        return f"ok_p={self.dmarc_policy}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "spf": self.spf_present,
            "spf_includes_google": self.spf_authorises_google,
            "dkim_selector": self.dkim_selector,
            "dmarc_policy": self.dmarc_policy,
            "undetermined": self.undetermined,
            "verdict": self.summary,
            "notes": list(self.notes),
        }


def parse_policy(records: list[str]) -> str | None:
    """`p=` from a `_dmarc` TXT record set. `None` when there is no record.

    A record with no `p=` tag is not a policy — RFC 7489 requires it — so it
    reads as absent rather than as `none`. The difference matters: `p=none` is
    a domain that has set DMARC up and is monitoring, and a tagless record is
    one where somebody pasted something.
    """
    for raw in records:
        value = str(raw).strip().strip('"')
        if "v=dmarc1" not in value.lower():
            continue
        found = _DMARC_POLICY.search(value)
        if found:
            return found.group(1).lower()
    return None


def check(domain: str, *, resolver: dnsq.Resolver | None = None) -> Authentication:
    """Resolve SPF, DKIM and DMARC for one sending domain.

    Four queries at most, and the DKIM selectors stop at the first hit, so a
    Workspace domain costs three. Cheap enough to run per send; the send
    handler caches nothing, because a user who fixes their DNS should not have
    to wait for a cache to expire to find out.
    """
    dom = (domain or "").strip().lower().lstrip("@").rstrip(".")
    if not dom or "." not in dom:
        return Authentication(dom, False, False, None, None, False, ("not_a_domain",))

    res = resolver or dnsq.SystemResolver()
    notes: list[str] = []

    spf_outcome, spf_records = res.query(dom, "TXT")
    if spf_outcome in (dnsq.TIMEOUT, dnsq.ERROR):
        return Authentication(dom, False, False, None, None, True, ("spf_lookup_failed",))
    spf_present, includes = dnsq.parse_spf(spf_records)
    authorises = any(
        inc == GOOGLE_SPF or inc.endswith("." + GOOGLE_SPF) for inc in includes
    )
    if spf_present and not authorises:
        # Not a refusal: a domain may authorise Google by `ip4:` ranges, or the
        # user may be sending from an address at a domain Google itself owns.
        notes.append("spf_does_not_include_google")

    dmarc_outcome, dmarc_records = res.query(f"_dmarc.{dom}", "TXT")
    if dmarc_outcome in (dnsq.TIMEOUT, dnsq.ERROR):
        return Authentication(
            dom, spf_present, authorises, None, None, True, ("dmarc_lookup_failed",)
        )
    policy = parse_policy(dmarc_records)

    selector: str | None = None
    for candidate in DKIM_SELECTORS:
        outcome, records = res.query(f"{candidate}._domainkey.{dom}", "TXT")
        if outcome in (dnsq.TIMEOUT, dnsq.ERROR):
            notes.append(f"dkim_lookup_failed:{candidate}")
            continue
        if outcome == dnsq.OK and any(_DKIM_RECORD.search(str(r)) for r in records):
            selector = candidate
            break
    if selector is None:
        notes.append("unknown_selector")

    return Authentication(
        domain=dom,
        spf_present=spf_present,
        spf_authorises_google=authorises,
        dkim_selector=selector,
        dmarc_policy=policy,
        undetermined=False,
        notes=tuple(notes),
    )
