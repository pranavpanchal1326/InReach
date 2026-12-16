# M11 — Perimeter & deploy: exit report

> **M11 · Perimeter & deploy** — CORS for the credentialed case · rate limits ·
> CSRF double submit · the lifetime cap · a lockfile and an image that boots ·
> S0, S1 and S8
>
> — BLUEPRINT.md §10.2, quoted whole

**Verdict: all six clauses pass against an image built from the commit in the
report and booted beside the compose database. What M11 does not establish is
in its name: nothing has been deployed.** The image has never run on a real
host, behind a real proxy, over TLS, or with a mailer in place of the sign-in
link in the response body. The report is
`eval/results/m11_20261216T070058Z.json`, produced by `python -m tools.m11 exit-test` on
commit `7949935`, with no uncommitted changes to tracked files.

| §10.2's clause | Result |
| --- | --- |
| CORS for the credentialed case | **Passes.** A preflight from the client's origin is answered with that origin (not `*`), `Allow-Credentials: true`, the three non-safelisted headers the SPA sends, and `Vary: Origin`. An unlisted origin gets no `Allow-Origin` at all. §1 |
| rate limits | **Passes, with the limit the module states.** Both sign-in budgets were spent on purpose and both refused with `429` and the right `Retry-After`. The limiter is in memory and per process. §3 |
| CSRF double submit | **Passes.** `DELETE /me` refused without the token and with a wrong one, and succeeded with the right one, which deleted the drill's own account. §2 |
| the lifetime cap | **Passes, and the half that reads live data is vacuous.** 25 tests of the guard pass. The live check covered every person this deployment has written to, which is nobody. §4 |
| a lockfile and an image that boots | **Passes, after a fix the exit test made necessary.** The first run found a package in the image that the lock did not pin. §5 |
| S0, S1 and S8 | **Passes on this machine's baselines.** 146 component tests and 36 screenshot and phone-width checks; CI runs the Linux baselines on every push. §6 |
| — | **UNRUN: a deployment on real infrastructure.** §7 |

Three things up front.

1. **The image did not install what the lock says.** The Dockerfile ran
   `pip install -r requirements.lock.txt`, which resolves, so anything the lock
   left out was installed anyway at that day's newest version. FastAPI needs
   `opentelemetry-api`, the lock did not pin it, and it shipped unpinned. The
   exit test's first run (`eval/results/m11_20261216T064629Z.json`) is the
   evidence: it lists the package under `installed_but_not_pinned`. §5.1.
2. **A test described a property the code did not have.** The docstring of
   `test_the_runtime_lock_pins_every_declared_runtime_dependency` says the
   image installs the lock "with --no-deps". It did not, and nothing checked
   the Dockerfile; the test compared the lock with `pyproject.toml`, which
   agreed with each other and not with the image. §5.1.
3. **"0 people over the cap" means 0 people.** This deployment has never sent
   a letter (§0.4), so the live half of the lifetime-cap check is true of an
   empty set. The report gives `people_ever_written_to: 0` beside the result so
   the zero cannot be read as a measurement. The guard itself is covered by the
   suite, against a disposable database. §4.

## How the exit test works, and why it builds its own image

Every M11 claim before this was checked against whichever container was up at
the time, built from whatever the tree said then. `tools/m11.py` instead:

1. builds `api/Dockerfile` from the repository root, tagged
   `inreach-api:m11-exit` and `inreach-api:local`;
2. reads the installed distributions inside the image and compares them with
   `api/requirements.lock.txt`, imports every `margin.*` module, and records
   the uid;
3. boots the image as its own container on the compose network, with the
   compose API service's environment as `docker compose config` renders it
   (the environment is written to a temporary file and deleted after
   `docker run`);
4. probes it over HTTP: CORS, then a sign-in, then CSRF, then the rate limits,
   in that order, because the sign-in spends one event of the IP budget the
   rate-limit check then exhausts;
5. checks the lifetime cap inside the container against the compose database,
   read-only, and runs `tests/test_m11_lifetime_cap.py` against a disposable
   one;
6. runs the M11 suites (`test_m11_perimeter`, `_packaging`, `_deployment` —
   now including its Docker test, which used to skip — and
   `test_m12_return_to_client`) and the client's gates;
7. removes the container and writes the report.

A fresh process also has a fresh rate limiter, so the drill cannot spend the
budget of a stack someone is using.

## 1. CORS for the credentialed case

The preflight is `OPTIONS /auth/magic-link` with `Origin:
http://localhost:5173`, `Access-Control-Request-Method: POST` and
`Access-Control-Request-Headers: content-type,idempotency-key,x-csrf-token`.

| Check | Result |
| --- | --- |
| preflight answered `200` | yes |
| `Access-Control-Allow-Origin` is the origin, not `*` | yes |
| `Access-Control-Allow-Credentials: true` | yes |
| all three SPA headers allowed | yes |
| `Vary: Origin` | yes |
| an unlisted origin (`https://not-listed.invalid`) gets no `Allow-Origin` | yes: `400`, no header |
| `X-Trace-Id` exposed to the client | yes |

`Allow-Origin: *` with credentials is invalid under the fetch spec, so the
check that matters is the second row: a wildcard would look permissive and
block every real request. `perimeter.cors_origins` refuses `*` outright.

## 2. CSRF double submit

The drill signs in as `m11-exit-<timestamp>@inreach.invalid` (RFC 2606: no
mail can be delivered there) through `AUTH_LINK_IN_RESPONSE`, which compose
sets and a test forbids anywhere reachable.

| Check | Result |
| --- | --- |
| session cookie `HttpOnly` | yes |
| session cookie `SameSite=lax` | yes |
| CSRF cookie readable by the SPA (not `HttpOnly`) | yes |
| `DELETE /me` without `X-CSRF-Token` → `403` | yes, "CSRF token missing or invalid" |
| `DELETE /me` with a wrong token → `403` | yes |
| `GET /me` needs no token | yes, `200` |
| `DELETE /me` with the right token succeeds | yes |
| afterwards `GET /me` → `401` | yes |

The positive case is the account deleting itself, so the drill leaves no
account behind. If a run fails before that, the report names the address
under `clean_up_by_hand`. No run so far has needed it.

The session cookie was **not** `Secure`, because the drill is plain HTTP and
compose sets `COOKIE_SECURE=false`. The default is `true`, and a reachable
deployment needs TLS in front for it to work. That configuration has not been
run (§7).

## 3. Rate limits

The drill's sign-in spent one event of `magic_link_ip` (5 per 15 minutes).

| Request | Bucket that decides | Result |
| --- | --- | --- |
| 1–3 for one address | `magic_link_email` (3/hour) | `202` each |
| 4 for the same address | `magic_link_email`, spent | `429`, `Retry-After: 3600` |
| 1 for a never-seen address | `magic_link_ip`, now 5 of 5 | `429`, `Retry-After: 900` |

The last row is the one that matters: an address the API has never seen is
refused because of who is asking, so walking an address list from one IP is
stopped. Both budgets are counted before the address is looked up, so neither
refusal says whether an account exists.

**The limit is in memory, per process.** Two workers would each allow the
full budget, and a restart forgets it. The image pins one worker for that
reason (`docs/24-deployment.md`). This is a brake on accidents and crude
abuse, not a defence against a distributed attacker; §11.7's structural costs
carry that.

## 4. The lifetime cap

§11.7: no more than two messages to one person, ever, across the platform,
unless they reply.

- **The guard:** `tests/test_m11_lifetime_cap.py`, 25 tests, pass. Among
  them: a capped person refused, the second letter admitted, a reply lifting
  the cap for good, a refusal not counted as a contact, an audit row written
  without the address, and the cap holding across two users of the platform.
  The list half (`retrieval.search` hiding a spent founder) is covered too.
- **The live data:** every person this deployment has an `outbox` row for,
  read through `guard.lifetime_contacts`. Result: `people_ever_written_to: 0`,
  `over_the_cap_without_a_reply: []`. True, and empty.

## 5. A lockfile and an image that boots

| | |
| --- | --- |
| pins in `requirements.lock.txt` | 42 |
| installed at a different version from the lock | none |
| installed but not pinned | none (after §5.1) |
| `margin.*` modules that import inside the image | 104 of 104 |
| runs as | uid 10001, not root |
| image size | 112.9 MB |
| build | 135 s with the dependency layer rebuilt; 4.3 s cached |
| first `/health` after the build | 11.4 s, `200`, `status: ok`, `send_enabled: false` |

### 5.1 The package the lock did not pin

The first run reported `installed_but_not_pinned: ["margin-api",
"opentelemetry-api"]`. `margin-api` is the package itself. `opentelemetry-api`
was not in the lock, and `pip show` inside the image said why it was there:
`Required-by: fastapi`.

The Dockerfile installed the lock in one step and the package in another:

```
pip install -r requirements.lock.txt      # resolves
pip install --no-deps .                   # does not
```

The comment on the second line said "the lock is the resolution", and for
that line it was true. The first line let pip fill any gap in the lock with the
newest release on the day of the build, which is the reproducibility problem
the lock was written to close. The fix, in `7949935`:

- `opentelemetry-api==1.46.1` pinned, the version that had shipped;
- the lock installed with `--no-deps`, then `pip check`, so a gap in the lock
  fails the build instead of floating;
- `test_the_image_installs_the_lock_without_resolving_it`, which reads the
  Dockerfile and fails if either flag goes;
- the drill now fails on any unpinned package, not only on a wrong version.

The build after the fix passed `pip check`, so the lock is now complete as
well as pinned.

### 5.2 What the lock still does not do

It pins versions, not artefacts. There are no `--hash=` lines, so it defends
against a surprise release and not against a compromised index.
`docs/23-release-readiness-gaps.md` records that as open, and M11 does not
close it.

## 6. S0, S1 and S8

`npm test` (vitest): **15 files, 146 tests, pass**. That includes the S1 and
S8 forms, the résumé upload, axe across the screens, the CSRF echo in
`web/src/lib/api/client.ts`, and the header-safe idempotency keys.

`npx playwright test`: **36 checks, pass**: the screenshot baselines in both
themes, with S0's two states, S1 and S8 among them, and the 375px
reachability check (no horizontal scroll, nav in view, 24px targets).

Baselines are per platform. This run diffed the `-win32` ones; CI diffs the
`-linux` ones on every push, and passed on `ee65ff5`. M7's unrun clause still
applies to these screens: nobody outside this repository has used them.

## 7. What is unrun, stated as unrun

1. **No deployment on real infrastructure.** Everything here ran on one
   machine against compose. Not exercised:
   - TLS and a reverse proxy, which the image expects in front of it;
   - `COOKIE_SECURE=true`, the default, which only works over HTTPS;
   - `TRUST_PROXY_HEADER=true`, without which every client behind a proxy
     shares one rate-limit identity;
   - a mailer for sign-in links. Without one, a reachable deployment has no
     way to sign anybody in, because `AUTH_LINK_IN_RESPONSE` must be off there.
2. **No hash-locked dependencies.** §5.2.
3. **The rate limiter at more than one worker.** It is wrong there by design,
   and the image does not run more than one.
4. **The lifetime cap against real sending.** §4: nothing has been sent.
5. **Three of the nine screens.** S6, S7 and S5's full form do not exist
   (`docs/23` P0.3). M11's clause is S0, S1 and S8, and those pass.

## 8. Re-running it

```
docker compose up -d db migrate
bash ops/pg.sh up                       # the disposable test database
cd api
python -m tools.m11 exit-test --test-db "$(bash ../ops/pg.sh url)" --web
```

Without `--test-db`, the lifetime cap is reported `unrun`, not passed. Without
`--web`, so are S0, S1 and S8. The report goes to
`eval/results/m11_<timestamp>.json`, and the exit code is `0` only when all six
clauses and the suites pass.

## 9. What changed

M11's earlier work (CORS, the limiter, CSRF end to end, the lifetime cap, the
lock, compose, S0/S1/S8, the phone layout, and the defects a browser found) is
in `CHANGELOG.md`. Closing it changed:

| File | Change |
| --- | --- |
| `api/tools/m11.py` | the exit test |
| `api/Dockerfile` | the lock installed `--no-deps`, then `pip check` |
| `api/requirements.lock.txt` | `opentelemetry-api` pinned |
| `api/tests/test_m11_packaging.py` | a test that the Dockerfile keeps both flags |
| `BLUEPRINT.md` | §10.2 gains M11's row, copied from the README where it was first written |
| `README.md`, `CHANGELOG.md`, `docs/24-deployment.md`, `docs/assets/readme/*` | M11 closed; the timeline and counts regenerated |
