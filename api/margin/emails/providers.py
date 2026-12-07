"""Mail-provider classification — `docs/21` §verification, point 1.

> "Record the provider before probing, and let it set expectations. […]
> Verification coverage is therefore a **function of provider mix**, and the
> honest deliverable is the distribution, not an accuracy claim."

This module is what makes that sentence operational, and it is why M2's exit
test asks for the six-status distribution *broken down by mail provider*
rather than as one number. The reason is not reporting convenience:

A `RCPT TO` that returns `250` means "this mailbox exists" at Zoho, Titan,
cPanel and a self-hosted Postfix. At Google Workspace and Microsoft 365 it
means "we accept mail for this domain and will decide later" — the same
response for a real mailbox and for a string nobody owns. Treating the two
alike is how verification vendors arrive at a 97% accuracy claim on a corpus
where a large share of domains cannot be verified at all. So the provider is
resolved **before** any probe, and it decides whether a `250` is allowed to
mean anything.

Classification is by MX hostname suffix, which is the only signal that is both
free and authoritative: a domain's MX records are what mail actually follows,
and they are published. SPF `include:` is a useful corroborant and a poor
primary — plenty of domains include a sender they do not receive on.
"""

from __future__ import annotations

import dataclasses
from typing import Final

#: What a `RCPT TO` response is worth at a provider.
#:
#: - `usable`    — a 250/550 distinguishes a real mailbox from a guess.
#: - `opaque`    — the provider accepts uniformly, or rate-limits probes from
#:                 cloud and residential ranges, so no response carries
#:                 mailbox-level information. Candidates land `unverifiable`.
#: - `forwarder` — mail is accepted for onward delivery; the accepting server
#:                 does not know whether the destination mailbox exists.
SIGNAL_USABLE: Final = "usable"
SIGNAL_OPAQUE: Final = "opaque"
SIGNAL_FORWARDER: Final = "forwarder"


@dataclasses.dataclass(frozen=True, slots=True)
class Provider:
    """A mail provider and what probing it can establish."""

    id: str
    label: str
    signal: str

    @property
    def rcpt_is_informative(self) -> bool:
        return self.signal == SIGNAL_USABLE


#: MX hostname suffix -> provider. Longest suffix wins, so a more specific
#: entry can override a broader one without the table needing to be ordered.
#:
#: Indian-market coverage is the point of several of these. Zoho is the single
#: most common paid provider at Indian startups (`docs/21` calls out
#: `mx.zoho.in`), Titan ships with Hostinger and BigRock domains, and
#: `secureserver.net` is GoDaddy, which sells more .in domains than anyone.
#: Omitting them would classify a third of this corpus as `unknown` and make
#: the provider breakdown useless for exactly the market it is about.
_MX_SUFFIXES: Final[dict[str, Provider]] = {
    # ── Opaque: the two that make verification a function of provider mix ──
    "aspmx.l.google.com": Provider("google_workspace", "Google Workspace", SIGNAL_OPAQUE),
    "googlemail.com": Provider("google_workspace", "Google Workspace", SIGNAL_OPAQUE),
    "google.com": Provider("google_workspace", "Google Workspace", SIGNAL_OPAQUE),
    "mail.protection.outlook.com": Provider("microsoft_365", "Microsoft 365", SIGNAL_OPAQUE),
    "outlook.com": Provider("microsoft_365", "Microsoft 365", SIGNAL_OPAQUE),
    "hotmail.com": Provider("microsoft_consumer", "Microsoft consumer", SIGNAL_OPAQUE),
    # ── Usable: a 250 here is worth something ──
    "zoho.com": Provider("zoho", "Zoho Mail", SIGNAL_USABLE),
    "zoho.in": Provider("zoho", "Zoho Mail", SIGNAL_USABLE),
    "zoho.eu": Provider("zoho", "Zoho Mail", SIGNAL_USABLE),
    "zohomail.com": Provider("zoho", "Zoho Mail", SIGNAL_USABLE),
    "titan.email": Provider("titan", "Titan", SIGNAL_USABLE),
    "secureserver.net": Provider("godaddy", "GoDaddy", SIGNAL_USABLE),
    "hostinger.com": Provider("hostinger", "Hostinger", SIGNAL_USABLE),
    "bigrock.in": Provider("bigrock", "BigRock", SIGNAL_USABLE),
    "rediffmailpro.com": Provider("rediff", "Rediffmail Pro", SIGNAL_USABLE),
    "yandex.net": Provider("yandex", "Yandex 360", SIGNAL_USABLE),
    "mail.ru": Provider("mailru", "Mail.ru", SIGNAL_USABLE),
    "migadu.com": Provider("migadu", "Migadu", SIGNAL_USABLE),
    "mailfence.com": Provider("mailfence", "Mailfence", SIGNAL_USABLE),
    "fastmail.com": Provider("fastmail", "Fastmail", SIGNAL_USABLE),
    "messagingengine.com": Provider("fastmail", "Fastmail", SIGNAL_USABLE),
    # ── Privacy providers: accept-all by design ──
    "protonmail.ch": Provider("proton", "Proton Mail", SIGNAL_OPAQUE),
    "proton.me": Provider("proton", "Proton Mail", SIGNAL_OPAQUE),
    "tutanota.de": Provider("tutanota", "Tutanota", SIGNAL_OPAQUE),
    "icloud.com": Provider("icloud", "iCloud", SIGNAL_OPAQUE),
    "apple.com": Provider("icloud", "iCloud", SIGNAL_OPAQUE),
    # ── Security gateways: they answer for the domain, not for the mailbox ──
    "pphosted.com": Provider("proofpoint", "Proofpoint", SIGNAL_OPAQUE),
    "ppe-hosted.com": Provider("proofpoint", "Proofpoint", SIGNAL_OPAQUE),
    "mimecast.com": Provider("mimecast", "Mimecast", SIGNAL_OPAQUE),
    "barracudanetworks.com": Provider("barracuda", "Barracuda", SIGNAL_OPAQUE),
    "mailcontrol.com": Provider("forcepoint", "Forcepoint", SIGNAL_OPAQUE),
    "trendmicro.com": Provider("trendmicro", "Trend Micro", SIGNAL_OPAQUE),
    "sophos.com": Provider("sophos", "Sophos", SIGNAL_OPAQUE),
    # ── Forwarders: the accepting host is not the destination ──
    "improvmx.com": Provider("improvmx", "ImprovMX", SIGNAL_FORWARDER),
    "forwardemail.net": Provider("forwardemail", "ForwardEmail", SIGNAL_FORWARDER),
    "mxroute.com": Provider("mxroute", "MXroute", SIGNAL_USABLE),
    "registrar-servers.com": Provider("namecheap", "Namecheap", SIGNAL_FORWARDER),
    "privateemail.com": Provider("namecheap", "Namecheap", SIGNAL_USABLE),
}

#: A domain whose MX points inside itself is running its own mail, or a
#: provider nobody else uses. Either way `RCPT` is usually informative, which
#: is the opposite of the `unknown` default — so it is worth distinguishing.
SELF_HOSTED: Final = Provider("self_hosted", "Self-hosted / own MX", SIGNAL_USABLE)

#: No MX at all. Not a provider, and it is the cheapest possible disposal: the
#: domain cannot receive mail, so every candidate for it is dead before any
#: server is contacted (`docs/04` step 3).
NO_MX: Final = Provider("none", "No MX — cannot receive mail", SIGNAL_OPAQUE)

#: MX present, suffix unrecognised. Deliberately `opaque` rather than
#: `usable`: an unknown provider is one whose `250` semantics nobody here has
#: checked, and the default for an unchecked signal must be "carries no
#: information". The alternative — assuming usable — would quietly promote
#: candidates to `inferred` on the strength of a guess about a server.
UNKNOWN: Final = Provider("unknown", "Unrecognised MX", SIGNAL_OPAQUE)


def classify(mx_hosts: list[str] | tuple[str, ...], *, domain: str | None = None) -> Provider:
    """The provider serving these MX hosts.

    The *longest* matching suffix wins, across every host rather than only the
    lowest-preference one. A domain commonly lists a gateway and a mailbox
    provider together — Mimecast in front of Microsoft 365 is a standard
    enterprise shape — and the honest classification is the one that decides
    what a probe will hit, which is the host that answers port 25.

    Preference order among matches, when more than one provider is present:
    opaque beats usable. If any host in the chain cannot give mailbox-level
    information, then the chain cannot, because the prober does not choose
    which host answers.
    """
    hosts = [str(h).strip().rstrip(".").casefold() for h in mx_hosts if str(h).strip()]
    hosts = [h for h in hosts if h]
    if not hosts:
        return NO_MX

    matches: list[tuple[int, Provider]] = []
    for host in hosts:
        for suffix, provider in _MX_SUFFIXES.items():
            if host == suffix or host.endswith("." + suffix):
                matches.append((len(suffix), provider))

    if matches:
        best = max(m[0] for m in matches)
        finalists = [p for length, p in matches if length == best]
        for p in finalists:
            if p.signal == SIGNAL_OPAQUE:
                return p
        # An opaque provider anywhere in the chain makes the chain opaque.
        for _, p in matches:
            if p.signal == SIGNAL_OPAQUE:
                return p
        return finalists[0]

    if domain:
        dom = str(domain).strip().rstrip(".").casefold()
        if dom and any(h == dom or h.endswith("." + dom) for h in hosts):
            return SELF_HOSTED
    return UNKNOWN


def all_provider_ids() -> list[str]:
    """Every provider id this module can emit, for a report's column set.

    A breakdown whose columns come from the run's own output silently loses
    the providers that scored zero, and "no Zoho domains in the sample" is a
    finding rather than an absence.
    """
    ids = {p.id for p in _MX_SUFFIXES.values()}
    ids.update({SELF_HOSTED.id, NO_MX.id, UNKNOWN.id})
    return sorted(ids)
