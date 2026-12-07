"""A configured `GITHUB_TOKEN`: the ceiling it raises, and where it may go.

Three separate properties, one class each, because they fail independently and
the third is a credential leak rather than a wrong number:

1. `quota.limit_for` reports 60 without a token and 5,000 with one, so the
   ledger's ceiling is the real ceiling. Before this, `LIMITS` held only the
   authenticated figure, `consume` never returned `False`, and GitHub did the
   refusing with a 403 — §7.11's budget control inert in front of the only
   rate-limited route in the system.
2. The ledger's stored `limit_val` is corrected downwards inside a window, so
   a row created while a token was present stops admitting 5,000 once it is
   gone.
3. The token reaches GitHub and nowhere else — including after a redirect,
   which is the case the per-URL check at the call site cannot see.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from margin import quota
from margin.config import settings
from margin.emails import discover
from margin.ingest import fetch as fetch_mod

TOKEN = "ghp_" + "x" * 32


@pytest.fixture
def with_token(monkeypatch: pytest.MonkeyPatch):
    def _set(value: str | None) -> None:
        if value is None:
            monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        else:
            monkeypatch.setenv("GITHUB_TOKEN", value)
        settings.cache_clear()

    _set(None)
    yield _set
    settings.cache_clear()


class TestTheCeilingFollowsTheToken:
    def test_without_a_token_the_limit_is_githubs_anonymous_ceiling(
        self, with_token
    ) -> None:
        with_token(None)
        assert quota.limit_for("github_api") == (quota.GITHUB_API_ANONYMOUS, "hour")
        assert quota.GITHUB_API_ANONYMOUS == 60

    def test_with_a_token_the_limit_is_the_authenticated_ceiling(
        self, with_token
    ) -> None:
        with_token(TOKEN)
        assert quota.limit_for("github_api") == (5_000, "hour")

    def test_whitespace_is_not_a_token(self, with_token) -> None:
        with_token("   ")
        assert quota.limit_for("github_api")[0] == quota.GITHUB_API_ANONYMOUS

    def test_the_window_grain_is_the_same_either_way(self, with_token) -> None:
        # An hourly resource whose grain changed with its ceiling would put two
        # windows in the ledger for one hour.
        with_token(None)
        anonymous = quota.limit_for("github_api")[1]
        with_token(TOKEN)
        assert anonymous == quota.limit_for("github_api")[1] == "hour"

    def test_no_other_resource_is_affected(self, with_token) -> None:
        with_token(TOKEN)
        assert quota.limit_for("groq_tokens") == (200_000, "day")
        assert quota.limit_for("smtp_sends") == (100, "day")
        assert quota.limit_for("fetch_pages:example.com")[0] == quota.HOST_PAGES_PER_DAY

    def test_an_unreadable_configuration_gives_the_lower_limit(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # `limit_for` runs inside `_ensure`, which every `consume` goes
        # through. A settings problem must not become a crash in the ledger,
        # and it must fail towards the smaller budget.
        def boom() -> None:
            raise RuntimeError("DATABASE_URL is not set")

        monkeypatch.setattr(quota, "settings", boom)
        assert quota.limit_for("github_api")[0] == quota.GITHUB_API_ANONYMOUS


class TestTheLedgerIsCorrectedDownwards:
    def test_a_stale_higher_ceiling_is_lowered(
        self, session: Session, with_token
    ) -> None:
        with_token(TOKEN)
        assert quota.remaining(session, "github_api") == 5_000
        session.commit()

        # The token goes away mid-window. The row already exists at 5,000.
        with_token(None)
        assert quota.remaining(session, "github_api") == quota.GITHUB_API_ANONYMOUS
        session.commit()

    def test_a_token_added_mid_window_does_not_raise_the_ceiling(
        self, session: Session, with_token
    ) -> None:
        # `least` only ever lowers, so the larger budget starts at the next
        # window. The safe direction: the alternative over-spends against
        # somebody else's rate limit on the strength of a row we just wrote.
        with_token(None)
        quota.remaining(session, "github_api")
        session.commit()
        with_token(TOKEN)
        assert quota.remaining(session, "github_api") == quota.GITHUB_API_ANONYMOUS
        session.commit()

    def test_an_operators_lower_ceiling_survives(
        self, session: Session, with_token
    ) -> None:
        # The column is documented as lowerable without a deploy. A refresh
        # that overwrote it would undo an operator's decision.
        with_token(None)
        quota.remaining(session, "github_api")
        session.execute(
            text(
                "UPDATE quota_ledger SET limit_val = 5 WHERE resource = 'github_api'"
            )
        )
        session.commit()
        with_token(TOKEN)
        assert quota.remaining(session, "github_api") == 5
        session.commit()

    def test_consume_refuses_once_the_anonymous_ceiling_is_spent(
        self, session: Session, with_token
    ) -> None:
        # The property the whole change exists for: the ledger stops the run
        # instead of GitHub stopping it with a 403.
        with_token(None)
        assert quota.consume(session, "github_api", quota.GITHUB_API_ANONYMOUS) is True
        assert quota.consume(session, "github_api", 1) is False
        session.commit()


class TestTheTokenGoesToGitHubOnly:
    def test_it_is_sent_to_the_api_host(self, with_token) -> None:
        with_token(TOKEN)
        got = discover.github_headers("https://api.github.com/orgs/dyte-io")
        assert got["Authorization"] == f"Bearer {TOKEN}"
        assert got["X-GitHub-Api-Version"] == "2022-11-28"

    def test_it_is_sent_to_the_patch_host(self, with_token) -> None:
        # `.patch` files come from the web host, not the API host.
        with_token(TOKEN)
        assert "Authorization" in discover.github_headers(
            "https://github.com/dyte-io/x/commit/abc.patch"
        )

    def test_no_token_means_no_header(self, with_token) -> None:
        with_token(None)
        assert discover.github_headers("https://api.github.com/orgs/x") == {}

    def test_another_host_gets_nothing(self, with_token) -> None:
        with_token(TOKEN)
        for url in (
            "https://example.com/",
            "https://gitlab.com/acme",
            "https://news.ycombinator.com/item?id=1",
            "https://cardboard.ai/.well-known/security.txt",
        ):
            assert discover.github_headers(url) == {}, url

    def test_a_lookalike_host_gets_nothing(self, with_token) -> None:
        with_token(TOKEN)
        # The check is a membership test, not a suffix test, so a host that
        # merely ends in the right letters does not qualify.
        for url in (
            "https://api.github.com.evil.example/orgs/x",
            "https://notapi.github.com/orgs/x",
            "https://github.com.evil.example/x.patch",
        ):
            assert discover.github_headers(url) == {}, url

    def test_a_userinfo_prefix_does_not_smuggle_the_host(self, with_token) -> None:
        with_token(TOKEN)
        assert discover.github_headers("https://api.github.com@evil.example/x") == {}


class TestARedirectDoesNotCarryTheCredential:
    """The leak the call-site check cannot prevent.

    `safe_fetch` forwards the caller's headers down a redirect chain. The
    caller decided the token could go because the URL was on GitHub; a `302`
    decides which host actually receives it.
    """

    def test_a_cross_host_redirect_drops_the_credential(self) -> None:
        headers = {"Authorization": "Bearer secret", "Accept": "application/json"}
        got = fetch_mod._headers_for_redirect(headers, "api.github.com", "evil.example")
        assert got == {"Accept": "application/json"}

    def test_a_same_host_redirect_keeps_it(self) -> None:
        # The ordinary case: a canonical path, or http to https. Dropping the
        # credential here would break authenticated fetches for no gain.
        headers = {"Authorization": "Bearer secret"}
        assert (
            fetch_mod._headers_for_redirect(headers, "api.github.com", "api.github.com")
            == headers
        )

    def test_the_host_comparison_ignores_case(self) -> None:
        headers = {"Authorization": "Bearer secret"}
        assert (
            fetch_mod._headers_for_redirect(headers, "API.GitHub.com", "api.github.com")
            == headers
        )

    def test_every_credential_header_is_dropped_not_just_authorization(self) -> None:
        headers = {
            "Authorization": "Bearer a",
            "Proxy-Authorization": "Basic b",
            "Cookie": "session=c",
            "X-Api-Key": "d",
            "API-Key": "e",
            "Accept": "application/json",
            "User-Agent": "margin",
        }
        got = fetch_mod._headers_for_redirect(headers, "a.example", "b.example")
        assert got == {"Accept": "application/json", "User-Agent": "margin"}

    def test_the_match_is_case_insensitive_on_the_header_name(self) -> None:
        got = fetch_mod._headers_for_redirect(
            {"AUTHORIZATION": "Bearer a"}, "a.example", "b.example"
        )
        assert got == {}

    def test_no_headers_stays_none(self) -> None:
        assert fetch_mod._headers_for_redirect(None, "a.example", "b.example") is None
