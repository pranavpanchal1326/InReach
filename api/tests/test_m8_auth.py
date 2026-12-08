"""§7.10's authentication preflight, against a `DictResolver`.

§13: "fake the network, never the database". Four DNS queries per send is the
one place in this system where a real resolver would make the suite report the
weather, so every test here drives `dnsq.DictResolver` — the same class
`tools/m2.py --offline` uses, which is why it lives in production code.

The two claims worth stating before the assertions:

- **a missing DKIM selector is not a missing signature.** There is no way to
  enumerate selectors from DNS. Four guesses missing is a failed guess, and
  reporting it as "this domain does not sign" would be a false negative stated
  as a fact.
- **DNS that could not be asked is evidence about us, not about the domain.**
  A resolver outage defers; it never refuses. The alternative is a network
  blip suppressing a user's sending identity.
"""

from __future__ import annotations

from margin.deliver import auth
from margin.emails import dnsq

WORKSPACE = {
    ("theirstartup.com", "TXT"): (dnsq.OK, ["v=spf1 include:_spf.google.com ~all"]),
    ("_dmarc.theirstartup.com", "TXT"): (dnsq.OK, ["v=DMARC1; p=quarantine; rua=mailto:d@x"]),
    ("google._domainkey.theirstartup.com", "TXT"): (dnsq.OK, ["v=DKIM1; k=rsa; p=MIIB"]),
}


def _check(answers: dict, domain: str = "theirstartup.com") -> auth.Authentication:
    return auth.check(domain, resolver=dnsq.DictResolver(answers))


def test_a_correctly_set_up_workspace_domain_passes_and_names_its_policy() -> None:
    result = _check(WORKSPACE)

    assert result.ok is True
    assert result.spf_present is True
    assert result.spf_authorises_google is True
    assert result.dkim_selector == "google"
    assert result.dmarc_policy == "quarantine"
    assert result.summary == "ok_p=quarantine"
    assert result.notes == ()


def test_the_case_this_check_exists_for_a_domain_set_up_for_a_website() -> None:
    """§7.10's own example: a user sending from `@theirstartup.com` as a
    Workspace alias, where the domain has a website and nobody added the mail
    records. That message fails DMARC at Gmail and Outlook and no amount of
    good prose fixes it. Finding out before forty letters is the whole value."""
    result = _check(
        {
            ("theirstartup.com", "TXT"): (dnsq.OK, ["google-site-verification=abc"]),
            ("_dmarc.theirstartup.com", "TXT"): (dnsq.NO_RECORDS, []),
        }
    )

    assert result.ok is False
    assert result.summary == "no_spf"


def test_spf_without_dmarc_is_not_enough() -> None:
    result = _check(
        {
            ("theirstartup.com", "TXT"): (dnsq.OK, ["v=spf1 include:_spf.google.com ~all"]),
            ("_dmarc.theirstartup.com", "TXT"): (dnsq.NO_RECORDS, []),
        }
    )
    assert result.ok is False
    assert result.summary == "no_dmarc"


def test_a_dmarc_record_with_no_policy_tag_reads_as_absent() -> None:
    """RFC 7489 requires `p=`. A tagless record is somebody having pasted
    something, and treating it as `p=none` would report a domain as
    DMARC-protected because it has a TXT record at `_dmarc`."""
    assert auth.parse_policy(["v=DMARC1; rua=mailto:d@x"]) is None
    assert auth.parse_policy(["v=DMARC1; p=none"]) == "none"
    assert auth.parse_policy(['"v=DMARC1; p = reject; pct=100"']) == "reject"
    assert auth.parse_policy(["v=spf1 -all"]) is None
    assert auth.parse_policy([]) is None


def test_p_equals_none_is_a_pass_and_the_verdict_says_which_policy() -> None:
    """A user on `@gmail.com` — where Google publishes SPF, DKIM and `p=none` —
    must not be refused. The check earns its place on custom domains, and a
    verdict that conflated `p=none` with `p=reject` would hide from the user
    that their domain is monitoring rather than enforcing."""
    result = _check({**WORKSPACE, ("_dmarc.theirstartup.com", "TXT"): (dnsq.OK, ["v=DMARC1; p=none"])})
    assert result.ok is True
    assert result.summary == "ok_p=none"


def test_an_unfound_selector_is_a_note_rather_than_a_refusal() -> None:
    result = _check(
        {
            ("theirstartup.com", "TXT"): (dnsq.OK, ["v=spf1 include:_spf.google.com -all"]),
            ("_dmarc.theirstartup.com", "TXT"): (dnsq.OK, ["v=DMARC1; p=reject"]),
            # Signed with a selector nobody can guess.
        }
    )

    assert result.ok is True
    assert result.dkim_selector is None
    assert "unknown_selector" in result.notes


def test_the_selectors_are_tried_in_order_and_stop_at_the_first_hit() -> None:
    """Three queries for a Workspace domain, not four. Cheap enough to run per
    send, which is why nothing here caches: a user who fixes their DNS should
    not have to wait for a cache to expire to find out."""
    resolver = dnsq.DictResolver(WORKSPACE)
    auth.check("theirstartup.com", resolver=resolver)

    assert resolver.asked == [
        ("theirstartup.com", "TXT"),
        ("_dmarc.theirstartup.com", "TXT"),
        ("google._domainkey.theirstartup.com", "TXT"),
    ]
    assert auth.DKIM_SELECTORS[0] == "google"


def test_an_spf_record_that_does_not_name_google_is_a_note_not_a_failure() -> None:
    """A domain may authorise Google by `ip4:` ranges, or the user may be
    sending from an address at a domain Google itself owns. Refusing on the
    absence of one `include:` would be wrong in both cases."""
    result = _check(
        {
            ("theirstartup.com", "TXT"): (dnsq.OK, ["v=spf1 ip4:35.190.247.0/24 -all"]),
            ("_dmarc.theirstartup.com", "TXT"): (dnsq.OK, ["v=DMARC1; p=reject"]),
        }
    )

    assert result.ok is True
    assert result.spf_authorises_google is False
    assert "spf_does_not_include_google" in result.notes


# ════════════════════════════════════════════════════════════════════════
# undetermined — the half of this module that is about us
# ════════════════════════════════════════════════════════════════════════


def test_a_resolver_timeout_is_undetermined_and_not_a_refusal() -> None:
    for outcome in (dnsq.TIMEOUT, dnsq.ERROR):
        result = _check({("theirstartup.com", "TXT"): (outcome, [])})
        assert result.undetermined is True
        assert result.ok is False, "undetermined is not a pass either"
        assert result.summary == "dns_undetermined"
        assert result.notes == ("spf_lookup_failed",)


def test_a_dmarc_lookup_that_fails_is_undetermined_even_with_spf_in_hand() -> None:
    result = _check(
        {
            ("theirstartup.com", "TXT"): (dnsq.OK, ["v=spf1 include:_spf.google.com -all"]),
            ("_dmarc.theirstartup.com", "TXT"): (dnsq.TIMEOUT, []),
        }
    )
    assert result.undetermined is True
    assert result.spf_present is True
    assert result.notes == ("dmarc_lookup_failed",)


def test_a_dkim_lookup_that_fails_does_not_make_the_whole_verdict_undetermined() -> None:
    """Because DKIM is not required. A resolver that fails on the selector
    query and answers the other two has told us everything §7.10 asks for."""
    result = _check(
        {
            ("theirstartup.com", "TXT"): (dnsq.OK, ["v=spf1 include:_spf.google.com -all"]),
            ("_dmarc.theirstartup.com", "TXT"): (dnsq.OK, ["v=DMARC1; p=reject"]),
            ("google._domainkey.theirstartup.com", "TXT"): (dnsq.TIMEOUT, []),
        }
    )

    assert result.undetermined is False
    assert result.ok is True
    assert "dkim_lookup_failed:google" in result.notes


def test_something_that_is_not_a_domain_is_refused_without_a_query() -> None:
    resolver = dnsq.DictResolver({})
    for junk in ("", "   ", "localhost", "@", "noathere"):
        result = auth.check(junk, resolver=resolver)
        assert result.ok is False
        assert result.notes == ("not_a_domain",)
    assert resolver.asked == []


def test_a_leading_at_and_a_trailing_dot_are_tolerated() -> None:
    """`sender.rsplit("@")` in the handler can leave an `@`, and a resolver
    answer can be a FQDN with a root dot. Neither should look like a domain
    with no records."""
    for spelling in ("@theirstartup.com", "theirstartup.com.", "TheirStartup.COM"):
        assert _check(WORKSPACE, spelling).ok is True
