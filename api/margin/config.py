"""Configuration. Every value comes from the environment.

§0.4: no keys in the repository, ever. There is therefore no default for
`DATABASE_URL` or `TICK_TOKEN`, and the process refuses to start without them
rather than falling back to something that happens to work locally.
"""

from __future__ import annotations

import functools

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # `env_ignore_empty`: a variable set to the empty string means "use the
    # default", which is what `.env.example` promises ("the first column is
    # what you get by leaving it empty"). Without it a copied template, or a
    # compose `${VAR:-}` passthrough, handed `""` to `SEND_TRANSPORT` and
    # `EMBED_PROVIDER` — both of which refuse an empty name — so leaving a
    # documented switch blank stopped the API instead of defaulting it.
    model_config = SettingsConfigDict(env_prefix="", extra="ignore", env_ignore_empty=True)

    database_url: str = Field(alias="DATABASE_URL")
    """Postgres DSN. SQLAlchemy/psycopg3 form: postgresql+psycopg://..."""

    tick_token: str = Field(alias="TICK_TOKEN")
    """Bearer token for POST /tick. §7.2: the endpoint is public, so it is
    authenticated. Compared in constant time (see margin.app)."""

    tick_default_budget_ms: int = Field(200_000, alias="TICK_DEFAULT_BUDGET_MS")
    """Default work budget for one tick. The GitHub Actions job sends 200000
    against a 240 s curl timeout, leaving 40 s of margin for the Space to wake."""

    tick_max_budget_ms: int = Field(240_000, alias="TICK_MAX_BUDGET_MS")
    """A caller cannot ask for an unbounded tick. §7.2: bounded, not best effort."""

    lease_seconds: int = Field(300, alias="LEASE_SECONDS")
    """§7.11: a five-minute lease, so a crashed worker loses at most that."""

    max_attempts: int = Field(5, alias="MAX_ATTEMPTS")
    """After this many claims an item is `failed` and stops being retried.
    A row that retries forever is a queue that never drains."""

    claim_batch: int = Field(16, alias="CLAIM_BATCH")
    """Rows claimed per `FOR UPDATE SKIP LOCKED` round."""

    extra_handler_modules: str = Field("", alias="MARGIN_EXTRA_HANDLERS")
    """Comma-separated importable modules that register extra work handlers.

    The pipeline grows one handler module per milestone, so the worker needs a
    way to load them without `margin.handlers` importing every stage. The soak
    harness uses the same door (`ops/soak_probe.py`) rather than a test hook
    inside production code."""

    data_gov_api_key: str = Field("", alias="DATA_GOV_API_KEY")
    """Key for `api.data.gov.in`, which serves the MCA Company Master (§7.4).

    Empty by default, and the `mca` source reports itself disabled rather than
    failing when it is. §0.4's rule is "no keys in the repo, ever", and this
    one is no exception even though data.gov.in publishes a sample key in its
    own documentation: a key in a repository is a key in a repository.

    What the sample key buys, measured rather than assumed: **10 rows per
    request, and HTTP 429 after a few dozen requests.** That makes the API a
    refresh path, not a bulk-load path, which is why `mca` has a second mode
    reading an operator-supplied snapshot (ADR-0003)."""

    github_token: str = Field("", alias="GITHUB_TOKEN")
    """Token for `api.github.com`, which serves `docs/21`'s Source B.

    Empty by default, and empty is a supported configuration rather than a
    degraded one: every GitHub route reports itself refused rather than
    failing, and M2's cohort builder does not need the API at all.

    What the token buys, measured rather than assumed: **the rate limit goes
    from 60 requests an hour to 5,000.** That is the whole of it — no endpoint
    opens up, no field appears — which is why it is worth stating that the
    unauthenticated figure is the one that bites. M2 exhausted 60 twice in a
    single afternoon reading 20 organisations' event feeds.

    `quota.limit_for` reads this, so the ledger's ceiling matches the real
    ceiling. Before it did, `LIMITS` claimed 5,000 unconditionally, the ledger
    never refused anything, and GitHub did the refusing with a 403 — a budget
    control that could not fire, in front of the one rate-limited route in the
    system. §0.4's "no keys in the repo, ever" applies here as to every other
    credential: this is read from the environment and nowhere else."""

    snapshot_dir: str = Field("", alias="MARGIN_SNAPSHOT_DIR")
    """Directory holding operator-supplied source snapshots.

    `data.gov.in/robots.txt` is `Disallow: /` for every agent, so the portal
    itself must never be crawled (§0.4). A human downloading a file in a
    browser is not a crawler; this is where they put it. A source whose
    snapshot is absent reports itself disabled."""

    ingest_enabled: bool = Field(True, alias="INGEST_ENABLED")
    """Whether the tick schedules §7.4's source cadences.

    On by default, because a deployment that does not ingest is not doing its
    job. Off in the test suite, and that is the reason this flag exists: with
    the source cadences live, every `/tick` in a test reaches out to
    inc42.com, yourstory.com, entrackr.com and the YC index. §13's discipline
    is "fake the network, never the database", and a suite that quietly fetches
    four real sites is both slow and dependent on them being up — a red test
    that means nothing about this code.

    It is a scheduling gate, not an ingest gate: an `ingest` row that already
    exists still runs, so an operator can enqueue one by hand with this off.
    That is the useful shape for a dev machine too — nothing happens unless you
    ask for it."""

    ingest_sources: str = Field("", alias="INGEST_SOURCES")
    """Source keys scheduled even when `INGEST_ENABLED` is off, comma-separated.

    Compose sets `openings`: that source reads the job boards of companies the
    database already holds, so it is how a dev stack's openings stay current,
    and it opens no newsroom. Empty — the default, and the suite's value —
    schedules nothing extra."""

    # ── M3, retrieval (§7.6) ───────────────────────────────────────────
    embed_provider: str = Field("hashing", alias="EMBED_PROVIDER")
    """`bge` or `hashing`. §7.6 specifies `bge`; the default here is
    `hashing`.

    That inversion is deliberate and it is the honest default for *this*
    repository rather than for a production deployment. `bge` needs
    `sentence-transformers`, which means torch: about 2 GB installed, and a
    hard failure on any machine that does not have it. A default that cannot
    run on a clean checkout turns `pytest` into an installation problem, and
    §0.4's whole posture is that a stranger clones the repo and it works.

    What the default costs is stated where it cannot be missed: the provider's
    name lands in `company.embed_model`, so a corpus embedded with it is
    self-identifying, and every retrieval report names the model it searched
    with. §7.6's measured figures — R@1 0.445, MRR@20 0.493 — apply to `bge`
    and to nothing else. A deployment that wants them sets this to `bge`."""

    embed_model: str = Field("BAAI/bge-small-en-v1.5", alias="EMBED_MODEL")
    """The sentence-transformers model id for `EMBED_PROVIDER=bge`.

    `company.embedding` is `halfvec(384)`, so a model of another width is
    refused at construction rather than row by row mid-sweep. §7.6 rejected
    `EmbeddingGemma-300m` for exactly that reason: 768 dimensions doubles
    vector storage and breaks §9.2's 500 MB budget."""

    rerank_provider: str = Field("none", alias="RERANK_PROVIDER")
    """`none` or `cross-encoder`. §7.6's stage 3.

    `none` is the free tier, not a degraded mode: the stage is skipped, the
    fusion order stands, and the retrieval report says `reranked: false` so a
    reader can tell "not run" from "ran and changed nothing"."""

    rerank_model: str = Field(
        "cross-encoder/ms-marco-MiniLM-L-6-v2", alias="RERANK_MODEL"
    )
    """§7.6's reranker. Chosen for two free vCPUs, not for the leaderboard —
    `bge-reranker-v2-m3` scores better and is ~25× the parameters."""

    retrieval_w_lex: float = Field(0.1, alias="RETRIEVAL_W_LEX")
    """The lexical arm's weight in §7.6's weighted RRF.

    **A config value, not a constant**, and the reason is G12. §8.9 measured
    0.1 as the lowest-cost setting that still wins on the rare-token slice at
    every depth, against a plain equal-weight RRF that was the worst
    configuration tested. But E0's query distribution is E0's — 33% rare-token
    because of how E0 builds queries — and the product's real distribution is
    unknown. E1 re-fits this; until then it is a measured floor rather than a
    tuned optimum, and it must be changeable without a deploy."""

    hnsw_ef_search: int = Field(100, alias="HNSW_EF_SEARCH")
    """§7.6's `SET hnsw.ef_search = 100`, applied per statement with `SET
    LOCAL` rather than on the pool: a higher `ef_search` buys recall for a
    query and costs latency for every other user of the connection, and the
    pool is shared with ingest."""

    # ── M6, generation and the gate stack (§7.8, §7.9) ─────────────────
    compose_provider: str = Field("template", alias="COMPOSE_PROVIDER")
    """`template`, `groq` or `ollama`. §7.8 specifies `groq`; the default here
    is `template`.

    The same inversion as `EMBED_PROVIDER`, for the same reason and with the
    same cost stated in the same two places. §7.8's primary needs `GROQ_API_KEY`
    and §0.4 forbids one in the repository, so a clean checkout has no
    generator — and a default that cannot run turns `pytest` into a credentials
    problem.

    `template` is a deterministic composer, not a mock: it produces real
    sentences bound to real facts with exact spans, so every property
    downstream of generation is genuinely exercised. What it cannot do is vary
    its prose, which means it **fails G8 by construction** when a scorer is
    configured — and a test asserts that, because an offline default that
    quietly passed the gate designed to catch templates would make that gate
    meaningless in CI, which is where it runs most often.

    The provider's name lands in `draft.model`, so a draft is self-identifying
    for as long as it exists."""

    entailment_provider: str = Field("coverage", alias="ENTAILMENT_PROVIDER")
    """`coverage` or `nli`. §7.9's G6 specifies `DeBERTa-v3-base-MNLI`.

    `nli` is that gate and needs the `gates` extra (torch). `coverage` is an
    offline word-coverage check that catches docs/06's named failure — fact
    says "raised a $4M seed", sentence says "congrats on the Series A" — and
    misses a reversal built from the premise's own words, because word
    coverage has no syntax.

    That gap is not left to this docstring. The provider's name and its own
    statement of what it cannot catch are written into every `gate_result.detail`
    row, so no stored G6 verdict is ambiguous about what judged it, and
    `/health` reports which one is live."""

    perplexity_provider: str = Field("", alias="PERPLEXITY_PROVIDER")
    """`gpt2`, `gpt2-torch`, or empty — and empty makes G8 **abstain** rather
    than pass.

    `gpt2` is the numpy forward pass of §8.11's checkpoint (`generate/gpt2.py`,
    weights in `GPT2_DIR`); `gpt2-torch` is the same model through
    `transformers`. They agree token for token, so the floor below is theirs.

    §8.11 measured G8 at AUC 0.955 with an independent scorer and AUC 1.000
    with one from the generator's own family, and called the second reading
    false: scoring a model's output with its own family measures family
    resemblance. So the scorer is a correctness requirement, and a cheap
    substitute would be a different statistic wearing G8's name and its
    measured threshold. §8.10's finding is that exactly that is worse than no
    gate at all, so with nothing configured the gate records `abstain` and the
    draft's report says which check did not run."""

    perplexity_floor: float = Field(26.01, alias="PERPLEXITY_FLOOR")
    """§7.9's G8 threshold: below this, the letter is a template.

    26.01 is §8.11's measurement **for `gpt2` scoring Qwen2.5 output**, and
    §7.9 says it plainly: "Threshold is per-scorer configuration, not a
    constant." A deployment that changes `PERPLEXITY_PROVIDER` and not this
    value is running a gate whose cut point was fitted for a different
    scorer."""

    send_enabled: bool = Field(False, alias="SEND_ENABLED")
    """§0.4: no emails to real founders. Deny by default, at the config layer
    as well as in assert_sendable(), because two independent controls is the
    point of a control."""

    # ── M8, delivery (§7.10) ───────────────────────────────────────────
    margin_env: str = Field("development", alias="MARGIN_ENV")
    """§7.10's `MARGIN_ENV`. Anything but `production` makes the allowlist
    mandatory, and the default is therefore the restrictive reading: a
    deployment that forgets to set this is a deployment that cannot write to a
    stranger."""

    send_allowlist: str = Field("", alias="MARGIN_SEND_ALLOWLIST")
    """§7.10's allowlist, comma-separated. **Empty sends to nobody.**

    This is the control that keeps §0.4's "no emails to real founders" true
    while the send path is exercised, and it is deny-by-default rather than
    warn-by-default because the failure it prevents is irreversible. The
    addresses that belong here are the developer's own; `tests/test_m8_guard.py`
    asserts that an empty value throws."""

    send_transport: str = Field("record", alias="SEND_TRANSPORT")
    """`gmail` or `record`. §11.3 specifies the Gmail API; the default here is
    `record`.

    The same inversion as `EMBED_PROVIDER` and `COMPOSE_PROVIDER`, and it has
    to be said more plainly than either: `record` **does not send**. It renders
    the message, drives the whole outbox — the lease, the idempotency key, the
    quota, the guard, the state machine, the audit row — and writes the result
    to `MARGIN_OUTBOX_DIR` as `.eml` instead of handing it to a provider. Every
    figure measured against it is a figure about this system and not about
    deliverability, and `docs/milestones/m8-exit-report.md` says so where it
    cannot be missed.

    `gmail` needs `GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET` and a connected
    mailbox, and §0.4 forbids those credentials living in the repository."""

    outbox_dir: str = Field("", alias="MARGIN_OUTBOX_DIR")
    """Where `SEND_TRANSPORT=record` writes the messages it does not send.

    Empty keeps them in memory only, which is what the test suite wants. A
    directory is what the exit test wants: twenty `.eml` files a person can
    open in a mail client to check that RFC 8058's headers are really there."""

    send_require_auth: bool = Field(True, alias="SEND_REQUIRE_AUTH")
    """§7.10: "SPF, DKIM and DMARC are prerequisites for the first send, not a
    later improvement."

    True by default, so a sending domain with no SPF or no DMARC record fails
    before the message leaves rather than at the receiver. `margin.deliver.auth`
    is precise about what this can and cannot establish — it reads what the
    domain publishes and cannot verify a signature — and a resolver that cannot
    be reached defers the send instead of refusing it.

    The honest reason it is settable at all: a local Postgres and a `record`
    transport have no sending domain worth resolving, and a test suite that
    made four DNS queries per send would be a suite that fails on a train."""

    # ── M9, the reply loop (§11.4) ─────────────────────────────────────
    reply_inbox: str = Field("bag", alias="REPLY_INBOX")
    """`gmail` or `bag`. §11.4 specifies Gmail `historyId` polling; the default
    here is `bag`.

    The same inversion as `SEND_TRANSPORT`, and it must be read with the same
    plainness: `bag` **does not read a mailbox**. It takes its messages from a
    directory of `.eml` files and drives the whole reply loop — the cursor, the
    `In-Reply-To` match, the classifier, every action in §11.4's table, the
    referral chain and the warranted draft. Every figure measured against it is
    a figure about this system and not about Gmail, and
    `docs/milestones/m9-exit-report.md` says so where it cannot be missed.

    It pairs with `SEND_TRANSPORT=record` on purpose: `record` writes `.eml`
    and `bag` reads it, so the headers that thread a replayed reply to its
    letter are the headers the send path actually produced."""

    reply_bag_dir: str = Field("", alias="MARGIN_REPLY_DIR")
    """Where `REPLY_INBOX=bag` reads the messages it did not receive.

    Empty means an empty bag, which is what most of the test suite wants — a
    poll that finds nothing is the ordinary case and should need no fixture. A
    directory is what the exit drill wants."""

    reply_classifier: str = Field("lexical", alias="REPLY_CLASSIFIER")
    """`lexical`, `groq` or `ollama`. §11.4 specifies "a local model, few-shot,
    over the reply body"; the default here is `lexical`.

    **The headers are not part of this choice**, and that is the one deviation
    from §11.4 worth stating in the configuration itself: RFC 3834's
    `Auto-Submitted: auto-replied` is decisive evidence that a message is an
    out-of-office, and §11.4's own reason for giving `auto_reply` a row —
    "counting an out-of-office as a reply corrupts every downstream metric and
    every fitted prior in §7.13" — is an argument for deciding it from the
    header rather than from a model's reading of the prose. So
    `margin.replies.classify` reads headers first, whatever this is set to, and
    this setting chooses what classifies the *rest*.

    `lexical` is a transparent pattern classifier, not a mock: its rules are
    data in one dictionary, every verdict carries the rule that fired, and it
    abstains to `unclear` rather than guessing. What it cannot do is read a
    sentence it has no pattern for, and G23 is open precisely because there is
    no labelled set here to say how often that happens."""

    reply_confidence_floor: float = Field(0.55, alias="REPLY_CONFIDENCE_FLOOR")
    """Below this, a classification becomes `unclear` and a person decides.

    G23 names `auto_reply` as the class that must not be wrong, and this is the
    knob that trades the two error directions against each other for the other
    six. It is not applied to the header rules, which are evidence rather than
    inference, and it is not applied to `unsubscribe`, which §11.5 requires be
    honoured on a weaker signal than it would take to act on anything else."""

    referral_autosend: bool = Field(False, alias="REFERRAL_AUTOSEND")
    """Whether a referral-warranted draft goes to the outbox or to review.

    False, and this is the one place M9 declines a capability it has. §11.4
    calls the referral chain "the highest-value event in cold outreach" and the
    chain ends at a *draft*; §6's whole review interface exists because a
    letter is sent by a person and not by a pipeline. A referral extracted from
    free text by the patterns in `margin.replies.referral` is exactly the kind
    of inference that should meet a human before it meets a stranger's inbox,
    and the name of the person it writes to was typed by somebody else."""

    # ── M4, the account layer (Part XI) ────────────────────────────────
    mailbox_key: str = Field("", alias="MAILBOX_KEY")
    """Base64 of 32 random bytes — the libsodium secretbox key for §11.3's
    refresh tokens.

    Empty by default, and empty disables **one** route rather than degrading
    the system: a mailbox cannot be connected and `margin.account.crypto`
    says so. There is deliberately no generated fallback. A key invented at
    startup encrypts a token the next restart cannot read, and that failure
    arrives a day later as an unexplained reauthorisation prompt rather than
    at the moment it was caused.

        python -c "import base64,os;print(base64.b64encode(os.urandom(32)).decode())"
    """

    google_client_id: str = Field("", alias="GOOGLE_CLIENT_ID")
    """OAuth client for §11.3's Gmail grant. Empty means the mailbox routes
    report themselves unconfigured — the same shape as `DATA_GOV_API_KEY`."""

    google_client_secret: str = Field("", alias="GOOGLE_CLIENT_SECRET")
    """The other half. §0.4: read from the environment and nowhere else."""

    public_base_url: str = Field("http://localhost:8000", alias="PUBLIC_BASE_URL")
    """Where a recipient's one-click unsubscribe link points (§11.5), and where
    a sign-in link resolves.

    It has to be configuration rather than a request header: the sign-in link
    and the `List-Unsubscribe` URL are both minted in a background path with no
    request to read a `Host` from, and trusting `Host` on the routes that do
    have one is how a link ends up pointing at an attacker's domain."""

    auth_link_in_response: bool = Field(False, alias="AUTH_LINK_IN_RESPONSE")
    """Whether `POST /auth/magic-link` returns the link in its response body.

    **False by default, and it must stay false anywhere reachable:** with it
    on, any caller can sign in as any address by typing it. It exists because
    no mail path exists until M8 and §0.4 makes adding a second one a decision
    rather than a convenience, so a local developer needs *some* way to finish
    a sign-in. `tools/m4.py link` is the other, and is the supported one."""

    session_cookie: str = Field("margin_session", alias="SESSION_COOKIE")
    """§11.2: "refreshed in an httpOnly cookie". The name is configurable so a
    deployment can scope two environments on one domain without one signing the
    other out."""

    cookie_secure: bool = Field(True, alias="COOKIE_SECURE")
    """`Secure` on the session cookie. True by default and turned off only for
    a local HTTP dev server: a default of false is a default that ships."""

    # ── the web perimeter (margin/perimeter.py) ────────────────────────
    cors_origins: str = Field("", alias="CORS_ORIGINS")
    """Comma-separated browser origins allowed to call this API with
    credentials. **Empty is correct for a same-origin deployment** and wrong
    for any deployment whose SPA lives elsewhere; `/health` reports
    `cross_origin_ready` so the second case is visible rather than discovered
    in a browser console.

    A `*` is rejected outright: the fetch spec forbids a wildcard origin on a
    credentialed request, so it would block the client rather than allow it.
    `MARGIN_ENV=development` adds Vite's dev and preview origins."""

    web_base_url: str = Field("", alias="WEB_BASE_URL")
    """Where the SPA lives, so a link in an email can come back to it.

    **Found by following a sign-in link in a browser.** `GET /auth/callback`
    and `GET /mailbox/callback/{provider}` both end a flow that *began* in the
    client, and both answered with `JSONResponse`. The session cookie was set
    correctly and the person was left looking at a JSON document on the API's
    origin, with nothing on the page leading back to the product. Every test
    passed, because `TestClient` reads the body and a body was there.

    Empty means "derive it": the first entry of `CORS_ORIGINS`, which is
    exactly the origin the SPA calls from, and which `docker-compose.yml`
    already derives from `WEB_PORT`. A same-origin deployment needs neither
    and gets neither — `web.redirect_target()` returns `None` and the JSON
    answer stands, which is also what an API client gets at any deployment.

    Set it explicitly when the SPA is not the first CORS origin."""

    rate_limit_enabled: bool = Field(True, alias="RATE_LIMIT_ENABLED")
    """§11.7's brake on the unauthenticated routes. On by default — the one
    that matters is `POST /auth/magic-link`, which sends mail to an address the
    caller chose. Turned off only in tests that assert the unlimited path."""

    csrf_enabled: bool = Field(True, alias="CSRF_ENABLED")
    """Double-submit CSRF on cookie-authenticated mutations. Defence in depth
    behind `SameSite=lax`; see `margin.perimeter` for the three exemptions."""

    trust_proxy_header: bool = Field(False, alias="TRUST_PROXY_HEADER")
    """Read the client address from `X-Forwarded-For`. **False by default,
    because the header is attacker-controlled unless a proxy strips it** — and
    a rate limiter keyed on a spoofable header silently limits nothing. Set it
    true only when something in front of this app overwrites that header."""

    legal_dir: str = Field("", alias="MARGIN_LEGAL_DIR")
    """Where §11.10's four documents are read from. M10.

    Empty means `docs/legal/` beside this checkout, which is where they are
    committed. The setting exists because the documents are **served**, not
    compiled in (`margin.ops.legal` says why there is one copy), and a
    deployment whose working directory is not the repository root would
    otherwise publish three documents and a 404 — which is exactly the
    condition G24 describes."""

    @field_validator("database_url")
    @classmethod
    def _require_psycopg_driver(cls, v: str) -> str:
        if v.startswith("postgres://"):
            v = "postgresql+psycopg://" + v[len("postgres://") :]
        elif v.startswith("postgresql://"):
            v = "postgresql+psycopg://" + v[len("postgresql://") :]
        if not v.startswith("postgresql+psycopg://"):
            raise ValueError("DATABASE_URL must be a Postgres DSN")
        return v

    @field_validator("tick_token")
    @classmethod
    def _reject_weak_token(cls, v: str) -> str:
        if len(v) < 24:
            raise ValueError("TICK_TOKEN must be at least 24 characters")
        return v


@functools.lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
