"""M2 — discovery: artefacts with an author field (`margin.emails.discover`).

`docs/21`'s premise is that the address is never on a page that lists
addresses, so every test here feeds a collector the *shape of a real
artefact* — a `.patch` with a diff under its header, an events feed with a
bot commit in it, a `security.txt` with an `Encryption:` line, an HN hit whose
comment mentions two domains — and asserts what is extracted and, more often,
what is not.

The extraction half is pure and tested without a database. The collectors are
tested with `safe_fetch` stubbed, because what needs testing there is the
decision logic — the org-corroboration rule, the two `security.txt`
locations, the HN domain filter — and not `httpx`.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.orm import Session

from margin.emails import discover
from margin.ingest import fetch as fetch_mod

# ════════════════════════════════════════════════════════════════════════
# Filtering — what is never a person's address
# ════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    "address",
    [
        # GitHub's privacy setting. Harvesting it would override the founder's
        # own choice *and* produce a string that cannot receive mail.
        "arjun@users.noreply.github.com",
        "49699333+dependabot[bot]@users.noreply.github.com",
        "action@github.com",
        "actions@github.com",
        "renovate[bot]@users.noreply.github.com",
        "semantic-release-bot@martynus.net",
        # Placeholders out of READMEs, configs and templates.
        "your.name@example.com",
        "youremail@domain.com",
        "firstname.lastname@company.com",
        "name@domain.com",
        "user@host.com",
        "root@localhost",
        # Not deliverable, or not the company's own mail.
        "arjun@zyro.local",
        "arjun@zyro.test",
        "arjun@zyro.invalid",
        "arjun@sr.ht",
        "arjun@simplelogin.io",
        # Malformed.
        "arjun@@zyro.in",
        "@zyro.in",
        "arjun@",
        "arjun..mehta@zyro.in",
    ],
)
def test_implausible_addresses_are_refused(address: str) -> None:
    assert discover.plausible(address) is False


@pytest.mark.parametrize(
    "address",
    [
        "arjun@zyro.in",
        "a.mehta@zyro.in",
        "arjun+oss@zyro.in",
        "arjun@mail.zyro.co.in",
        "founder@zyro.in",
    ],
)
def test_plausible_addresses_survive(address: str) -> None:
    assert discover.plausible(address) is True


def test_an_over_long_local_part_is_refused() -> None:
    assert discover.plausible("a" * 65 + "@zyro.in") is False


def test_addresses_in_carries_the_line_it_read() -> None:
    """The excerpt exists so a human can judge the find without refetching."""
    text = "intro\nwrite to me at arjun@zyro.in about the API\noutro"
    found = discover.addresses_in(text)
    assert found == [("arjun@zyro.in", "write to me at arjun@zyro.in about the API")]


def test_addresses_in_deduplicates_and_lowercases() -> None:
    found = discover.addresses_in("Arjun@Zyro.in and again arjun@zyro.in")
    assert [a for a, _ in found] == ["arjun@zyro.in"]


def test_addresses_in_strips_trailing_punctuation() -> None:
    found = discover.addresses_in("mail arjun@zyro.in.")
    assert [a for a, _ in found] == ["arjun@zyro.in"]


def test_addresses_in_is_bounded() -> None:
    """An unbounded extractor on a large page is a memory decision nobody
    made on purpose."""
    blob = " ".join(f"person{i}@zyro.in" for i in range(200))
    assert len(discover.addresses_in(blob, limit=5)) == 5


# ════════════════════════════════════════════════════════════════════════
# Source B — code the founder wrote
# ════════════════════════════════════════════════════════════════════════

PATCH = """From a1b2c3d4 Mon Sep 17 00:00:00 2001
From: Arjun Mehta <arjun@zyro.in>
Date: Mon, 3 Nov 2026 11:21:04 +0530
Subject: [PATCH] retry the webhook

---
 config/mail.yml | 2 +-

diff --git a/config/mail.yml b/config/mail.yml
-  from: old-ops@vendor.example
+  from: ops@zyro.in
"""


def test_a_patch_yields_its_author_with_a_name() -> None:
    url = "https://github.com/zyro/api/commit/a1b2c3d4.patch"
    found = discover.from_patch(PATCH, url)
    assert len(found) == 1
    assert found[0].address == "arjun@zyro.in"
    assert found[0].person_hint == "Arjun Mehta"
    assert found[0].found_via == discover.GIT_COMMIT
    assert found[0].evidence_url == url
    assert found[0].confirms is True


def test_a_patch_ignores_addresses_in_the_diff() -> None:
    """An address inside a diff is a line of someone's code — a config
    example, a fixture, a CODEOWNERS entry — and attributing it to the
    commit's author would be false provenance."""
    found = discover.from_patch(PATCH, "https://github.com/zyro/api/commit/x.patch")
    addresses = {o.address for o in found}
    assert "ops@zyro.in" not in addresses
    assert "old-ops@vendor.example" not in addresses


def test_a_patch_with_a_privacy_address_yields_nothing() -> None:
    patch = "From: Someone <someone@users.noreply.github.com>\nSubject: x\n"
    assert discover.from_patch(patch, "https://github.com/x/y/commit/z.patch") == []


EVENTS: list[dict[str, Any]] = [
    {
        "type": "PushEvent",
        "repo": {"name": "zyro/api"},
        "created_at": "2026-11-03T05:51:04Z",
        "payload": {
            "commits": [
                {
                    "sha": "a" * 40,
                    "message": "retry the webhook\n\nlonger body",
                    "author": {"name": "Arjun Mehta", "email": "arjun@zyro.in"},
                },
                {
                    "sha": "b" * 40,
                    "message": "bump deps",
                    "author": {
                        "name": "dependabot[bot]",
                        "email": "49699333+dependabot[bot]@users.noreply.github.com",
                    },
                },
            ]
        },
    },
    # A non-push event carries no commit authors and must be skipped rather
    # than crash the extractor.
    {"type": "WatchEvent", "repo": {"name": "zyro/api"}, "payload": {}},
]


def test_events_yield_commit_authors_and_drop_bots() -> None:
    found = discover.from_github_events(EVENTS, org_or_user="zyro")
    assert [o.address for o in found] == ["arjun@zyro.in"]
    assert found[0].person_hint == "Arjun Mehta"
    assert found[0].observed_at == "2026-11-03T05:51:04Z"


def test_an_events_evidence_url_is_where_a_reviewer_would_look() -> None:
    """Rebuilt as the commit's HTML page: `api.github.com/repos/...` is not
    somewhere a person checks provenance."""
    found = discover.from_github_events(EVENTS, org_or_user="zyro")
    assert found[0].evidence_url == f"https://github.com/zyro/api/commit/{'a' * 40}"
    assert "retry the webhook" in found[0].evidence_excerpt


def test_events_deduplicate_on_address_and_sha() -> None:
    found = discover.from_github_events(EVENTS + EVENTS, org_or_user="zyro")
    assert len(found) == 1


@pytest.mark.parametrize("payload", [None, {}, [], [None], [{"type": "PushEvent"}], "nonsense"])
def test_events_tolerate_a_malformed_feed(payload: Any) -> None:
    """A source changing shape silently is `§10.4`'s high-likelihood risk, and
    an extractor that raises on it fails the whole item."""
    assert discover.from_github_events(payload, org_or_user="zyro") == []


def test_org_guesses_strip_the_statutory_suffix() -> None:
    guesses = discover.github_org_guesses("razorpay.com", "Razorpay Software Private Limited")
    assert guesses[0] == "razorpay"
    assert "razorpaysoftwareprivatelimited" not in guesses


def test_org_guesses_are_bounded_and_valid_logins() -> None:
    guesses = discover.github_org_guesses("zyro.in", "Zyro Labs Pvt. Ltd.")
    assert guesses == ["zyro", "zyrolabs", "zyro-labs"]
    assert all(1 <= len(g) <= 39 for g in guesses)


def test_org_guesses_ignore_a_www_label() -> None:
    assert "www" not in discover.github_org_guesses("www.zyro.in", None)


# ════════════════════════════════════════════════════════════════════════
# Source C — the company's own origin
# ════════════════════════════════════════════════════════════════════════

SECURITY_TXT = """# our policy
Contact: mailto:security@zyro.in
Contact: https://zyro.in/security
Encryption: https://keys.example.org/pgp/vendor-contact@keyserver.example
Acknowledgments: https://zyro.in/thanks
Expires: 2027-01-01T00:00:00Z
"""


def test_security_txt_reads_only_the_contact_lines() -> None:
    """Scanning the whole file would pick up the address of whoever hosts the
    PGP key."""
    url = "https://zyro.in/.well-known/security.txt"
    found = discover.from_security_txt(SECURITY_TXT, url)
    assert [o.address for o in found] == ["security@zyro.in"]
    assert found[0].evidence_url == url


def test_a_security_txt_contact_is_a_role_not_a_person() -> None:
    found = discover.from_security_txt(SECURITY_TXT, "https://zyro.in/security.txt")
    assert found[0].is_role is True
    assert found[0].confirms is False


def test_security_txt_ignores_comments() -> None:
    body = "# Contact: mailto:old@zyro.in\nContact: mailto:security@zyro.in\n"
    found = discover.from_security_txt(body, "https://zyro.in/security.txt")
    assert [o.address for o in found] == ["security@zyro.in"]


# ════════════════════════════════════════════════════════════════════════
# Source D — published in order to be emailed
# ════════════════════════════════════════════════════════════════════════

HN_PAYLOAD = {
    "hits": [
        {
            "objectID": "38120001",
            "author": "arjunm",
            "created_at": "2026-02-11T09:00:00Z",
            "comment_text": "We built Zyro. Happy to talk: arjun@zyro.in. "
            "Our vendor is ops@someoneelse.com.",
        },
        {"objectID": "38120002", "author": "nobody", "comment_text": "congrats!"},
    ]
}


def test_hn_yields_the_address_and_the_permalink() -> None:
    found = discover.from_hn_algolia(HN_PAYLOAD, query="zyro")
    addresses = {o.address for o in found}
    assert "arjun@zyro.in" in addresses
    arjun = next(o for o in found if o.address == "arjun@zyro.in")
    assert arjun.evidence_url == "https://news.ycombinator.com/item?id=38120001"
    assert arjun.person_hint == "arjunm"
    assert arjun.confirms is True


@pytest.mark.parametrize("payload", [None, {}, {"hits": None}, {"hits": [None]}, []])
def test_hn_tolerates_a_malformed_response(payload: Any) -> None:
    assert discover.from_hn_algolia(payload, query="zyro") == []


# ════════════════════════════════════════════════════════════════════════
# Evidence
# ════════════════════════════════════════════════════════════════════════


def test_the_evidence_hash_covers_the_span_not_just_the_url() -> None:
    """A page that changes under a stable URL is the ordinary case, and the
    hash exists to detect it."""
    first = discover.Observation(
        address="a@zyro.in", found_via=discover.HN_COMMENT,
        evidence_url="https://news.ycombinator.com/item?id=1", evidence_excerpt="write to me",
    )
    same_url = discover.Observation(
        address="a@zyro.in", found_via=discover.HN_COMMENT,
        evidence_url="https://news.ycombinator.com/item?id=1", evidence_excerpt="edited text",
    )
    assert first.evidence_hash() != same_url.evidence_hash()
    assert len(first.evidence_hash()) == 64


def test_only_authored_artefacts_can_confirm() -> None:
    """Gravatar proves an address was registered, not who by; a DMARC `rua=`
    is a reporting mailbox. Neither is an authored artefact."""
    for found_via, confirms in (
        (discover.GIT_COMMIT, True),
        (discover.HN_COMMENT, True),
        (discover.MCA_FILING, True),
        (discover.GRAVATAR, False),
        (discover.DMARC_RUA, False),
        (discover.PATTERN, False),
    ):
        observation = discover.Observation(
            address="arjun@zyro.in", found_via=found_via, evidence_url="https://x/y"
        )
        assert observation.confirms is confirms, found_via


def test_a_role_address_cannot_confirm_even_from_a_commit() -> None:
    observation = discover.Observation(
        address="noreply@zyro.in", found_via=discover.GIT_COMMIT,
        evidence_url="https://github.com/x/y/commit/z",
    )
    assert observation.confirms is False


# ════════════════════════════════════════════════════════════════════════
# Collectors — the decision logic, with the network stubbed
# ════════════════════════════════════════════════════════════════════════


class _Stub:
    """Answers `safe_fetch` from a dict of URL substring -> (status, body)."""

    def __init__(self, routes: dict[str, tuple[int, str]]) -> None:
        self.routes = routes
        self.requested: list[str] = []

    def __call__(self, _session: Session, url: str, **_kwargs: Any) -> fetch_mod.Fetched:
        self.requested.append(url)
        for fragment, (status, body) in self.routes.items():
            if fragment in url:
                return fetch_mod.Fetched(
                    url=url, status=status, body=body.encode(), headers={},
                    robots_ok=True, peer="127.0.0.1",
                )
        return fetch_mod.Fetched(
            url=url, status=404, body=b"", headers={}, robots_ok=True, peer="127.0.0.1"
        )


def test_github_requires_the_org_to_point_back_at_the_domain(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The org guess is a heuristic, so it is corroborated rather than
    trusted: a wrong guess must yield nothing, never someone else's commits."""
    import json

    stub = _Stub(
        {
            "/orgs/zyro/events": (200, json.dumps(EVENTS)),
            "/orgs/zyro": (200, json.dumps({"login": "zyro", "blog": "https://unrelated.io"})),
        }
    )
    monkeypatch.setattr(fetch_mod, "safe_fetch", stub)
    monkeypatch.setattr(discover.fetch_mod, "safe_fetch", stub)

    run = discover.collect_github(session, "zyro.in", company_name="Zyro Labs")
    assert run.observations == ()
    assert "no GitHub org corroborated" in run.note
    assert not any("/events" in u for u in stub.requested), (
        "the events budget must not be spent on an uncorroborated org"
    )


def test_github_collects_when_the_org_corroborates(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    stub = _Stub(
        {
            "/orgs/zyro/events": (200, json.dumps(EVENTS)),
            "/orgs/zyro": (200, json.dumps({"login": "zyro", "blog": "https://zyro.in"})),
        }
    )
    monkeypatch.setattr(discover.fetch_mod, "safe_fetch", stub)

    run = discover.collect_github(session, "zyro.in", company_name="Zyro Labs")
    assert [o.address for o in run.observations] == ["arjun@zyro.in"]
    assert run.ran is True
    assert "confirmed via blog field" in run.note


def test_github_reports_an_exhausted_budget_rather_than_an_empty_org(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """"The API budget ran out after 12" is a finding about the run; "these
    companies yielded nothing" is a finding about the corpus. They must not
    look alike."""
    monkeypatch.setattr(discover.quota, "consume", lambda *_a, **_k: False)
    run = discover.collect_github(session, "zyro.in", company_name="Zyro Labs")
    assert run.ran is False
    assert "budget exhausted" in run.note


def test_security_txt_tries_both_locations(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RFC 9116 puts the file under `/.well-known/`; the pre-RFC convention
    put it at the root, and plenty of sites never moved it."""
    stub = _Stub({"/security.txt": (200, "Contact: mailto:security@zyro.in\n")})
    monkeypatch.setattr(discover.fetch_mod, "safe_fetch", stub)
    run = discover.collect_security_txt(session, "zyro.in")
    assert [o.address for o in run.observations] == ["security@zyro.in"]
    assert any(".well-known" in u for u in stub.requested)


def test_an_spa_that_returns_200_for_everything_is_not_a_security_txt(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A site serving its app shell for every path returns 200 and HTML, so
    the absence of a `Contact:` line is the test, not the status code."""
    stub = _Stub({"security.txt": (200, "<!doctype html><html><body>app</body></html>")})
    monkeypatch.setattr(discover.fetch_mod, "safe_fetch", stub)
    run = discover.collect_security_txt(session, "zyro.in")
    assert run.observations == ()
    assert run.note == "no security.txt"


def test_a_robots_refusal_is_recorded_not_raised(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_a: Any, **_k: Any) -> fetch_mod.Fetched:
        raise fetch_mod.Unsafe("robots", "https://zyro.in/.well-known/security.txt")

    monkeypatch.setattr(discover.fetch_mod, "safe_fetch", refuse)
    run = discover.collect_security_txt(session, "zyro.in")
    assert run.ran is False
    assert run.observations == ()
    assert "robots" in run.note


def test_hn_is_filtered_to_the_companys_own_domain(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unfiltered search attributes every address in a thread to the
    company: a real address, a real URL, and the wrong person."""
    import json

    stub = _Stub({"hn.algolia.com": (200, json.dumps(HN_PAYLOAD))})
    monkeypatch.setattr(discover.fetch_mod, "safe_fetch", stub)
    run = discover.collect_hn(session, "Zyro", domain="zyro.in")
    assert [o.address for o in run.observations] == ["arjun@zyro.in"]


def test_gravatar_distinguishes_a_hit_a_miss_and_a_failure(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`True` is a strong positive, `False` is weak — most people have no
    Gravatar — and `None` means the check could not run."""
    for status, expected in ((200, True), (404, False), (500, None)):
        stub = _Stub({"gravatar.com": (status, "")})
        monkeypatch.setattr(discover.fetch_mod, "safe_fetch", stub)
        assert discover.gravatar_exists(session, "arjun@zyro.in") is expected


def test_gravatar_refuses_a_non_address(session: Session) -> None:
    assert discover.gravatar_exists(session, "not-an-address") is None


def test_the_mca_collector_reads_only_a_full_address(session: Session) -> None:
    """The committed sample is redacted to `email_domain`, and a domain is not
    an address — the one thing worse than finding none is manufacturing one
    from the half of the fact that survived redaction."""
    run = discover.mca_filed_addresses(session, "00000000-0000-0000-0000-000000000000")
    assert run.observations == ()
    assert "no filed address" in run.note
