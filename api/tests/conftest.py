"""Test fixtures.

These tests run against a **real Postgres**, never SQLite. Every property M0
has to prove — `FOR UPDATE SKIP LOCKED`, partial indexes, `ltree`, `halfvec`,
a `BEFORE DELETE` trigger, `num_nonnulls` — is a Postgres property. A test
suite that passes on SQLite would be testing a different system, which is
exactly how §13's fake-SMTP discipline reads: fake the network, never the
database.

`ops/pg.sh up` starts one locally; CI uses a service container.
"""

from __future__ import annotations

import base64
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

API = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API))

#: Tables the schema seeds and the tests must not empty.
#:
#: `survivorship_rule` is here because migration 0002 seeds §7.3's 24 rules and
#: a test that truncates them is a test running against a ledger with no
#: conflict policy — where the first disagreement either crashes or overwrites.
#: That is the condition the seed exists to prevent, so emptying it makes every
#: survivorship test measure the wrong system.
SEEDED = frozenset({"sector_node", "survivorship_rule", "alembic_version"})


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Refuse a run that needs Postgres and has none, before it starts.

    Every database test used to *skip* when `DATABASE_URL` was unset, so a bare
    `pytest` printed "1,324 skipped" and exited 0: a green that tested nothing,
    for a developer or a CI step that forgot one variable (docs/23 P1.1).

    `trylast` so this sees the selection after `-m` and `-k` have deselected:
    `pytest -m no_db`, which needs no database, must still run without one.
    """
    if os.environ.get("DATABASE_URL"):
        return
    needs = [item for item in items if item.get_closest_marker("no_db") is None]
    if needs:
        raise pytest.UsageError(
            f"DATABASE_URL is not set, and {len(needs)} of the {len(items)} selected "
            "tests need Postgres. Start one with `bash ops/pg.sh up` and export "
            "DATABASE_URL, or run only the database-free tests with `-m no_db`."
        )

TEST_TOKEN = "test-token-not-a-secret-0123456789"


def _admin_url(url: str) -> str:
    base, _, _ = url.rpartition("/")
    return f"{base}/postgres"


@pytest.fixture(scope="session")
def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        # Unreachable through a normal run — the collection hook above refuses
        # first — and a failure rather than a skip if it is ever reached.
        pytest.fail("DATABASE_URL is not set; run `bash ops/pg.sh up` first", pytrace=False)
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix) :]
            break
    # A separate database, so a test run never truncates a developer's data.
    base, _, name = url.rpartition("/")
    test_url = f"{base}/{name}_test" if not name.endswith("_test") else url
    admin = create_engine(_admin_url(url), isolation_level="AUTOCOMMIT", future=True)
    target = test_url.rpartition("/")[2]
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{target}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{target}"'))
    admin.dispose()

    env = {**os.environ, "DATABASE_URL": test_url, "TICK_TOKEN": TEST_TOKEN}
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=API,
        env=env,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        pytest.fail(f"alembic upgrade head failed:\n{proc.stdout}\n{proc.stderr}")
    return test_url


@pytest.fixture(scope="session")
def _configured(database_url: str) -> Iterator[None]:
    """Point `margin.config` and `margin.db` at the test database."""
    from margin import config, db

    os.environ["DATABASE_URL"] = database_url
    os.environ["TICK_TOKEN"] = TEST_TOKEN
    os.environ.setdefault("CLAIM_BATCH", "8")
    # §13: "fake the network, never the database". With §7.4's source cadences
    # live, every `/tick` in this suite would fetch inc42.com, yourstory.com,
    # entrackr.com and the YC index for real — slow, and red whenever one of
    # them is down, which says nothing about this code. The adapters are tested
    # against fixtures and a stubbed fetcher instead.
    os.environ["INGEST_ENABLED"] = "false"
    # M4. A fixed key, so a sealed row written by one test can be opened by
    # another and `test_m4_mailbox` can assert on the ciphertext. Not a secret
    # by any reading: it encrypts refresh tokens that do not exist, in a
    # database this fixture drops at the start of every run.
    os.environ.setdefault("MAILBOX_KEY", base64.b64encode(b"m4-test-key-not-a-secret-32bytes").decode())
    os.environ.setdefault("GOOGLE_CLIENT_ID", "test-client-id.apps.googleusercontent.invalid")
    os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test-client-secret")
    # `TestClient` speaks http://testserver, and a `Secure` cookie is not sent
    # back over it. Production default stays true (config.py).
    os.environ.setdefault("COOKIE_SECURE", "false")
    # M8. §7.10's authentication preflight resolves SPF, DMARC and up to four
    # DKIM selectors for the sending domain, which is four DNS queries per
    # send — §13's "fake the network, never the database" applied to the one
    # stage that has a resolver in it. `tests/test_m8_auth.py` drives
    # `deliver.auth` against a `DictResolver`, and `test_m8_send.py` passes one
    # into the handler, so the check is exercised without the suite depending
    # on the weather. Production default stays true (config.py).
    os.environ.setdefault("SEND_REQUIRE_AUTH", "false")
    # §0.4 and §7.10, both: the suite must not be able to send, and the
    # allowlist must be set *by the test that needs it* rather than globally.
    # `SEND_ENABLED` is false here for the same reason it is false in
    # config.py — two independent controls — and `test_m8_guard.py` is what
    # turns each of them on, one at a time, to prove each refuses alone.
    os.environ.setdefault("SEND_ENABLED", "false")
    os.environ.setdefault("SEND_TRANSPORT", "record")
    # M11, the web perimeter. **CSRF is off here for the same reason
    # `SEND_ENABLED` is: the control it guards belongs to the test that owns
    # it.** This suite drives the API as a non-browser client — `TestClient`,
    # `curl` and `tools/*.py` all present a cookie or a bearer token with no
    # browser attaching anything automatically — and a forged cross-site
    # request is not a condition any of them can be in. Enforcing it globally
    # would make every existing mutation test assert the CSRF check instead of
    # the behaviour it was written for. `tests/test_m11_perimeter.py` turns it
    # on, one case at a time, and proves it refuses and admits correctly.
    os.environ.setdefault("CSRF_ENABLED", "false")
    # Rate limits stay **on**, because unlike CSRF they are a property the rest
    # of the suite should not be able to violate quietly: a test that hammers
    # `/auth/magic-link` two hundred times is describing an abuse path, and it
    # should go red. The autouse `perimeter_state` fixture clears the windows
    # between tests, so the budget is per test rather than per session.
    os.environ.setdefault("RATE_LIMIT_ENABLED", "true")
    # Development, so `perimeter.cors_origins()` includes Vite's origins and
    # `test_m11_perimeter` can assert a real preflight without inventing one.
    os.environ.setdefault("MARGIN_ENV", "development")
    for cached in (config.settings, db.engine, db.session_factory):
        cached.cache_clear()
    yield
    for cached in (config.settings, db.engine, db.session_factory):
        cached.cache_clear()


@pytest.fixture(scope="session")
def engine(_configured: None) -> Iterator[Engine]:
    from margin.db import engine as make

    eng = make()
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def clean(request: pytest.FixtureRequest) -> Iterator[None]:
    """Empty every table but the seeded ones, before each test.

    TRUNCATE rather than DELETE: `audit_log` refuses DELETE by trigger
    (§9.10), and a test fixture should not be the one exception to that rule.

    `engine` is resolved through `request` rather than declared as a parameter
    so that `@pytest.mark.no_db` can opt out. Being autouse, this fixture
    otherwise makes *every* test in the suite require Postgres — including the
    ones in `test_m11_packaging.py`, which only parse source files and whose
    whole value is that CI can run them without a database. They were silently
    skipped, which is the worst outcome available: a guard that reports
    "skipped" looks like a guard.
    """
    if request.node.get_closest_marker("no_db") is not None:
        yield
        return
    engine: Engine = request.getfixturevalue("engine")
    insp = __import__("sqlalchemy").inspect(engine)
    tables = [t for t in insp.get_table_names(schema="public") if t not in SEEDED]
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " CASCADE"))
    yield


@pytest.fixture(autouse=True)
def perimeter_state() -> Iterator[None]:
    """Forget every rate-limit window between tests.

    The limiter is in-process and keyed on the client address, which is the
    constant `testclient` for every test in this suite. Without this, the
    fifth magic-link test of the session would be refused by the fourth's
    budget — an order-dependent failure of exactly the kind
    `docs/23-release-readiness-gaps.md` P1.1 describes, introduced by the fix
    for P1.3. Cleared on the way out as well, so a test that installs its own
    store does not leave it behind.
    """
    from margin import perimeter

    perimeter.reset()
    yield
    perimeter.reset()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    s = factory()
    try:
        yield s
        s.commit()
    finally:
        s.rollback()
        s.close()


@pytest.fixture
def sending(monkeypatch: pytest.MonkeyPatch):
    """Turn §0.4's two send controls on for one test, for named addresses only.

    A fixture rather than a line in `_configured`, and that is the whole
    point: `SEND_ENABLED` and `MARGIN_SEND_ALLOWLIST` are off for the suite,
    so a test that sends has to say so, and a test that forgets cannot. The
    settings cache is cleared on the way in and on the way out, because
    `config.settings` is an `lru_cache` and a leaked value would make the next
    test's guard behave like this one's.
    """
    from margin import config

    def _enable(*addresses: str) -> None:
        monkeypatch.setenv("SEND_ENABLED", "true")
        monkeypatch.setenv("MARGIN_SEND_ALLOWLIST", ",".join(addresses))
        config.settings.cache_clear()

    yield _enable
    config.settings.cache_clear()


@pytest.fixture
def make_user(session: Session):
    """A user row, for the per-user work kinds (§10.1 principle 5)."""

    def _make(email: str = "dev@example.invalid") -> str:
        row = session.execute(
            text("INSERT INTO app_user (email) VALUES (:e) RETURNING user_id"), {"e": email}
        ).one()
        session.commit()
        return str(row.user_id)

    return _make
