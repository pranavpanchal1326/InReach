"""The deployment manifests, held to the promises they make.

M11. `docs/23-release-readiness-gaps.md` P0.2 — "never deployed anywhere".
Before this milestone the repository had no Dockerfile, no Procfile and no
deploy configuration of any kind, while `.github/workflows/tick.yml` had been
posting to a `TICK_URL` secret every twenty minutes for five milestones. The
control plane's schedule pointed at infrastructure that did not exist.

`api/Dockerfile` and `docker-compose.yml` now exist. The trouble with a deploy
manifest is that it is only exercised by deploying, so it rots in a way the
suite cannot feel: `SEND_ENABLED: 'true'` added to compose "just to try it"
survives review far more easily than the same line in `config.py`, and a
`USER` line deleted during a debugging session looks like nothing.

These tests read the two files as text and assert the decisions that must not
be quietly reversed. They are deliberately shallow — a text match on a
Dockerfile is not a deployment test — and they are honest about which promises
they cover: the §0.4 send controls, the non-root user, the lock being the
resolution, and the SPA↔API seam from P0.1. Anything deeper needs Docker, and
the one test here that does is skipped unless asked for.

Its companion is `test_m11_packaging.py`, which checks the dependency manifest
against the code that imports it.
"""

from __future__ import annotations

import base64
import os
import pathlib
import shutil
import subprocess
from typing import Final

import pytest

pytestmark = pytest.mark.no_db

API: Final = pathlib.Path(__file__).resolve().parents[1]
ROOT: Final = API.parent
DOCKERFILE: Final = API / "Dockerfile"
COMPOSE: Final = ROOT / "docker-compose.yml"
ENV_EXAMPLE: Final = ROOT / ".env.example"
GITIGNORE: Final = ROOT / ".gitignore"


def _dockerfile() -> str:
    return DOCKERFILE.read_text(encoding="utf-8")


def _compose() -> str:
    return COMPOSE.read_text(encoding="utf-8")


def _compose_effective() -> str:
    """The compose file with its comments removed.

    Every assertion below about what compose *does* reads this rather than the
    raw text. Both manifests explain their own decisions in prose, and the
    first run of these tests failed on exactly that: the header sentence
    "`SEND_ENABLED` is absent and so false" tripped the test that forbids
    `SEND_ENABLED`, and the sentence about `${VAR}` interpolation made the
    template check demand an entry for a variable called `VAR`. A grep that
    cannot tell a rule from a description of the rule is not checking
    anything.
    """
    kept = []
    for line in COMPOSE.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("#"):
            continue
        # A trailing comment on a real line. Naive, and safe here because no
        # value in this file contains a `#`.
        kept.append(line.split(" #")[0])
    return "\n".join(kept)


# ── the image ───────────────────────────────────────────────────────────


def test_the_image_exists_at_all() -> None:
    """P0.2's first sentence, as a test."""
    assert DOCKERFILE.is_file(), "api/Dockerfile is the whole of P0.2"


def test_the_image_does_not_run_as_root() -> None:
    """A container that faces the internet as uid 0 is a choice, not a default."""
    body = _dockerfile()
    assert "USER margin" in body, "the runtime stage must drop to an unprivileged user"
    assert "useradd" in body, "the unprivileged user has to be created first"
    # Ordering matters more than presence: a `USER` before the last `COPY`
    # would make the copies fail, and a `USER` that is never the final word
    # buys nothing.
    assert body.rindex("USER margin") > body.rindex("COPY --chown"), (
        "USER must come after the COPYs, or it is not the user the process runs as"
    )


def test_the_lock_is_the_resolution() -> None:
    """`--no-deps`, or the pinning the lock exists for is undone at build time."""
    body = _dockerfile()
    assert "requirements.lock.txt" in body, "the image must install the lock"
    assert "pip install --no-deps ." in body, (
        "installing the package without --no-deps lets pip re-resolve the "
        "pinned set from pyproject.toml's ranges"
    )


def test_the_build_is_two_stages_and_the_compiler_does_not_ship() -> None:
    """psycopg and PyNaCl need a compiler; the internet-facing image must not have one."""
    body = _dockerfile()
    assert body.count("FROM python:") >= 2, "expected a build stage and a run stage"
    build_half, _, run_half = body.partition("AS run")
    assert "build-essential" in build_half, "the build stage is where the compiler belongs"
    assert "build-essential" not in run_half, (
        "build-essential must not reach the runtime stage"
    )


def test_the_legal_documents_are_in_the_image() -> None:
    """§11.10: `GET /legal` reads four files from disk and 503s without them.

    This is also why the build context is the repository root rather than
    `api/`; a context of `api/` cannot reach `docs/legal`.
    """
    assert "docs/legal" in _dockerfile(), (
        "an image that cannot serve its own privacy policy is not deployable"
    )


def test_the_healthcheck_tolerates_a_stale_tick() -> None:
    """`/health` 503s when no tick has succeeded; a fresh worker has never ticked.

    A healthcheck that treats that 503 as death restarts the worker in a loop
    for as long as the queue is quiet.
    """
    body = _dockerfile()
    assert "HEALTHCHECK" in body, "a container with no healthcheck has no liveness signal"
    assert "503" in body.split("HEALTHCHECK")[1], (
        "the healthcheck must accept 503: /health reports the queue's health, "
        "not the process's"
    )


# ── the compose topology ────────────────────────────────────────────────


def test_compose_exists_and_names_every_service_the_product_needs() -> None:
    assert COMPOSE.is_file()
    body = _compose_effective()
    for service in ("db:", "migrate:", "api:", "web:"):
        assert f"\n  {service}" in body, f"compose is missing the {service[:-1]} service"


def test_the_database_image_carries_the_extensions_the_schema_needs() -> None:
    """`ltree`, `halfvec` and `citext` are load-bearing from migration 0003 on.

    A plain `postgres:16` starts, then fails the migration — which is a worse
    failure than not starting, because the API comes up against half a schema.
    """
    assert "pgvector/pgvector:pg16" in _compose_effective(), (
        "the suite and CI both use pgvector/pgvector:pg16; compose must agree"
    )


def test_migrations_run_before_the_api_starts() -> None:
    """A worker serving against a schema it does not match is the failure to avoid."""
    body = _compose_effective()
    assert "alembic" in body and "upgrade" in body, "compose must run the migrations"
    assert "service_completed_successfully" in body, (
        "the api service must wait for migrate to finish, not merely to start"
    )


def test_compose_closes_the_cross_origin_gap() -> None:
    """P0.1. The one line whose absence was the P0.

    The client sends `credentials: 'include'`; without an allowed origin the
    browser refuses every request and no server log explains it.
    """
    body = _compose_effective()
    assert "CORS_ORIGINS:" in body, "the api service must be given an allowed origin"
    assert "VITE_API_BASE:" in body, "the web service must be told where the API is"


def test_compose_never_turns_on_sending() -> None:
    """§0.4, and the one line in this repository that must never appear.

    `SEND_ENABLED` absent means false (`config.py`). A compose file is the
    easiest place in a repository for `true` to arrive unnoticed, and the
    consequence is real letters to real founders from a dev environment.
    """
    body = _compose_effective()
    assert "SEND_ENABLED" not in body, (
        "SEND_ENABLED must stay absent from compose. If a deployment needs to "
        "send, that belongs in that deployment's own configuration, where "
        "someone decided it."
    )
    assert "REFERRAL_AUTOSEND" not in body, (
        "§9's referral must not be auto-sent by a dev topology either"
    )


def test_compose_holds_no_secret_in_plain_text() -> None:
    """§0.4: "no keys in the repo, ever".

    Every credential is `${VAR}` interpolation from a gitignored `.env`. The
    check is mechanical: no line that assigns one of the credential names may
    carry a literal value.
    """
    credential = (
        "TICK_TOKEN",
        "POSTGRES_PASSWORD",
        "MAILBOX_KEY",
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "DATA_GOV_API_KEY",
        "GITHUB_TOKEN",
    )
    offenders: list[str] = []
    for n, line in enumerate(_compose_effective().splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("#") or ":" not in stripped:
            continue
        key, _, value = stripped.partition(":")
        key = key.strip().lstrip("- ")
        if key not in credential:
            continue
        value = value.strip()
        if value and "${" not in value:
            offenders.append(f"docker-compose.yml:{n}: {key} has a literal value")
    assert not offenders, "\n  ".join(["secrets in version control:"] + offenders)


def test_the_published_ports_do_not_fight_the_test_database() -> None:
    """`ops/pg.sh` publishes 55432. Compose must not want the same port.

    Found by running both at once: the stack refused to start with "Bind for
    0.0.0.0:55432 failed: port is already allocated", which is a thing to
    discover from a test rather than from a developer's afternoon.
    """
    pg_sh = (ROOT / "ops" / "pg.sh").read_text(encoding="utf-8")
    assert "55432" in pg_sh, "ops/pg.sh's port moved; update this test with it"
    body = _compose_effective()
    assert "55432:5432" not in body, (
        "compose's database port collides with the suite's database (ops/pg.sh)"
    )
    # And every published port is overridable, because one machine runs more
    # than one project.
    for var in ("DB_PORT", "API_PORT", "WEB_PORT"):
        assert f"${{{var}:-" in body, f"{var} must have an overridable default"


def test_the_origins_and_the_ports_cannot_disagree() -> None:
    """`CORS_ORIGINS` and `VITE_API_BASE` are derived from the port variables.

    If one is hard-coded and the other interpolated, moving a port half-moves
    the seam — and the symptom is a CORS error that looks like the P0 all over
    again.
    """
    body = _compose_effective()
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("CORS_ORIGINS:"):
            assert "${WEB_PORT" in stripped, "CORS_ORIGINS must track WEB_PORT"
        if stripped.startswith("VITE_API_BASE:"):
            assert "${API_PORT" in stripped, "VITE_API_BASE must track API_PORT"


# ── the environment template ────────────────────────────────────────────


def test_the_env_template_is_committed_and_the_real_one_is_not() -> None:
    """`.gitignore` claimed `.env.example` was committed before it existed."""
    assert ENV_EXAMPLE.is_file(), ".env.example is the documented shape of the environment"
    ignore = GITIGNORE.read_text(encoding="utf-8")
    assert "\n.env\n" in ignore, ".env must be ignored"
    assert "!.env.example" in ignore, ".env.example must be exempted from that rule"


def test_the_env_template_carries_no_values() -> None:
    """A template with a value in it is a secret with a disclaimer."""
    offenders = []
    for n, line in enumerate(ENV_EXAMPLE.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        if value.strip():
            offenders.append(f".env.example:{n}: {key.strip()} has a value")
    assert not offenders, "\n  ".join(["values in the committed template:"] + offenders)


def test_the_template_covers_what_compose_requires() -> None:
    """A `${VAR:?}` with no entry in the template is a failed `up` and a hunt."""
    body = _compose_effective()
    required = {
        seg.split("}")[0].split(":?")[0].split(":-")[0]
        for seg in body.split("${")[1:]
    }
    # The port overrides have defaults and need no entry.
    required -= {"DB_PORT", "API_PORT", "WEB_PORT", "SITE_PORT"}
    template = ENV_EXAMPLE.read_text(encoding="utf-8")
    missing = sorted(
        var for var in required
        if f"\n{var}=" not in template and not template.startswith(f"{var}=")
    )
    assert not missing, (
        f"compose interpolates these but .env.example does not list them: {missing}"
    )


# ── the ground truth, when asked for ────────────────────────────────────

DOCKER_TESTS: Final = os.environ.get("MARGIN_DOCKER_TESTS") == "1"


@pytest.mark.skipif(
    not DOCKER_TESTS,
    reason="set MARGIN_DOCKER_TESTS=1 (and build inreach-api:local) to run this",
)
def test_every_module_imports_inside_the_built_image() -> None:
    """The test that would have caught the httpx bug on the first try.

    Everything else in this file and in `test_m11_packaging.py` is a proxy for
    this one question: does `import margin.<anything>` work in an environment
    that installed only the runtime set? The proxies run everywhere and this
    runs where Docker does.

        docker build -f api/Dockerfile -t inreach-api:local .
        MARGIN_DOCKER_TESTS=1 pytest tests/test_m11_deployment.py
    """
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("docker is not on PATH")
    # Passed on stdin rather than as `-c`: the sweep needs a loop with a
    # try, and a readable failure matters more than brevity.
    script = (
        "import importlib, pkgutil, margin\n"
        "bad = []\n"
        "for m in pkgutil.walk_packages(margin.__path__, 'margin.'):\n"
        "    try:\n"
        "        importlib.import_module(m.name)\n"
        "    except Exception as e:\n"
        "        bad.append(f'{m.name}: {type(e).__name__}: {e}')\n"
        "print(len(bad))\n"
        "for b in bad:\n"
        "    print(b)\n"
    )
    proc = subprocess.run(
        [docker, "run", "--rm", "-i", "--entrypoint", "python", "inreach-api:local", "-"],
        input=script,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0, f"docker run failed:\n{proc.stdout}\n{proc.stderr}"
    lines = proc.stdout.strip().splitlines()
    assert lines and lines[0] == "0", (
        "modules failed to import inside the runtime image — the lock is "
        "missing a dependency:\n  " + "\n  ".join(lines[1:])
    )


# ── the real sample and the documented switches ─────────────────────────


def test_a_fresh_stack_seeds_the_real_sample_after_migrating() -> None:
    """A stack that came up empty was the gap: compose turns `INGEST_ENABLED`
    off, so nothing else ever put a company in the database."""
    body = _compose_effective()
    assert "\n  seed:" in body, "compose must load the committed sample"
    seed_block = body.split("\n  seed:", 1)[1].split("\n  api:", 1)[0]
    assert "margin.seed" in seed_block and "load" in seed_block
    assert "migrate: { condition: service_completed_successfully }" in seed_block
    assert "COPY --chown=margin:margin data/seed ./data/seed" in _dockerfile()
    assert "MARGIN_SEED_PATH" in _dockerfile()


def test_the_documented_switches_reach_the_api_container() -> None:
    """Compose reads `.env` only to interpolate itself. A variable the `api`
    service does not name never reaches the process, so `.env.example`'s
    provider table was documentation for settings that could not be set."""
    body = _compose_effective()
    api_block = body.split("\n  api:", 1)[1].split("\n  ticker:", 1)[0]
    for name in (
        "COMPOSE_PROVIDER",
        "EMBED_PROVIDER",
        "RERANK_PROVIDER",
        "ENTAILMENT_PROVIDER",
        "PERPLEXITY_PROVIDER",
        "REPLY_CLASSIFIER",
        "REPLY_INBOX",
        "SEND_TRANSPORT",
        "GROQ_API_KEY",
        "OLLAMA_URL",
        "OLLAMA_NUM_CTX",
        "OLLAMA_KEEP_ALIVE",
    ):
        assert f"{name}: ${{{name}:-" in api_block, f"{name} is documented and not passed"
    # G8's weights: a fixed path in the container, mounted read-only from the
    # host directory `.env.example` documents. PERPLEXITY_PROVIDER=gpt2 with
    # no weights there fails loudly (`gpt2.NumpyGptTwo`), it never passes.
    assert "GPT2_DIR: /models/gpt2" in api_block
    assert "${GPT2_HOST_DIR:-./.models/gpt2}:/models/gpt2:ro" in api_block


def test_the_local_model_is_opt_in() -> None:
    """Gigabytes of model weights must not be the price of `docker compose up`."""
    body = _compose_effective()
    for service in ("ollama", "ollama-pull"):
        assert f"\n  {service}:" in body, f"compose has no {service} service"
        head = body.split(f"\n  {service}:", 1)[1].lstrip("\n").splitlines()[0]
        assert head.strip() == "profiles: [local-model]", (
            f"{service} must sit behind the local-model profile"
        )


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_setup_writes_fresh_secrets_once_and_never_overwrites(tmp_path) -> None:
    """`ops/setup.sh --env-only`: the one-step quick start, minus `up`.

    An existing `.env` may hold the only MAILBOX_KEY that decrypts stored
    grants, so a second run must leave it byte-for-byte alone.
    """
    (tmp_path / "ops").mkdir()
    shutil.copy(ROOT / "ops" / "setup.sh", tmp_path / "ops" / "setup.sh")
    shutil.copy(ENV_EXAMPLE, tmp_path / ".env.example")
    run = [shutil.which("bash") or "bash", str(tmp_path / "ops" / "setup.sh"), "--env-only"]

    subprocess.run(run, check=True, capture_output=True)  # noqa: S603
    written = (tmp_path / ".env").read_text(encoding="utf-8")
    values = dict(
        line.split("=", 1) for line in written.splitlines() if line and not line.startswith("#")
    )
    assert len(values["TICK_TOKEN"]) >= 24, "config.py refuses a shorter tick token"
    assert values["POSTGRES_PASSWORD"]
    assert len(base64.b64decode(values["MAILBOX_KEY"])) == 32
    assert not values.get("SEND_ENABLED"), "setup must never turn sending on"

    subprocess.run(run, check=True, capture_output=True)  # noqa: S603
    assert (tmp_path / ".env").read_text(encoding="utf-8") == written
