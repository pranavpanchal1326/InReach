# Contributing

## The one thing to read first

`BLUEPRINT.md` is the specification and it is binding. Section numbers in
this repository (§7.9, §11.13, Appendix B) refer to it, and code comments
cite it because the citation is how you tell a decision from an accident. If
a change contradicts the blueprint, the change is wrong **or** the blueprint
is — and settling which is part of the work, not something to leave for the
reader of a diff.

Two conventions that look like mistakes and are not:

- **The product is InReach; every internal identifier is `margin`.** The
  Python package, the env var prefix, the database role. The rename was
  deliberately not propagated into code. Do not "fix" it.
- **The comments are long.** They explain *why*, usually with a section
  number, and often record what was tried and rejected. A comment that only
  restates the code is the kind to delete.

## Setting up

```
cp .env.example .env     # then fill in the two required values
docker compose up        # db, migrations, api, web
```

`docs/24-deployment.md` is the longer version, including what `up` actually
proves and what it does not.

For the test suite you need a PostgreSQL with `pgvector`; `ops/pg.sh` starts
one on port 55432 and `api/tests/conftest.py` derives a `_test` database from
`DATABASE_URL`.

```
cd api
./.venv/Scripts/python.exe -m pytest -q          # the suite
./.venv/Scripts/python.exe -m pytest -q -m no_db # the part that needs no database
./.venv/Scripts/python.exe -m ruff check .
./.venv/Scripts/python.exe -m mypy
```

```
cd web
npm run typecheck && npm test && npm run gate
```

`npm run gate` is §6.6's design gate: stylelint, axe on every screen story,
token contrast, route bundle budgets, and per-screen visual baselines in
light and dark. Rule 5 keeps baselines **per platform** —
`s2-list-win32.png` beside `s2-list-linux.png` — so a screenshot recorded on
one does not invalidate the other. If you change anything the shell renders,
both need regenerating: `npx playwright test --update-snapshots` locally, and
the Linux pair inside the image CI pins, which is
`mcr.microsoft.com/playwright:v1.65.2-noble`.

## What a change has to come with

- **A test that fails without it.** Not coverage for its own sake: the
  question is which wrong behaviour the test would catch. For a bug fix,
  write the test first and watch it go red.
- **Green gates.** ruff, mypy, pytest, typecheck, vitest, and the design
  gate. CI runs a `gates` job (lint, types, manifests) that finishes in about
  a minute, so most mistakes come back fast.
- **Migrations that only go forward** (§11.13). No edits to a migration that
  has been applied — `api/migrations/MANIFEST.sha256` freezes their contents
  and a test fails if one changes. Add a new revision instead, and
  regenerate the Appendix B lock with `python -m margin.schema_summary`.
- **The contract pinned from both sides** when a response shape changes.
  `web/src/lib/api/contract.json` is read by the frontend at runtime, by
  `api/tests/test_m7_contract.py` against the live application, and by
  `web/tests/contract.test.ts` against the story fixtures. Adding a route to
  the file without teaching the Python test to drive it fails on purpose.

## What not to do

- **Do not add a second mail path**, a second scheduler, or a second place
  that holds a secret, without saying why in the blueprint first. §0.4.
- **Do not widen a gate to make a test pass.** §7.9's Don't-Send gate
  refusing a draft is the system working.
- **Do not swallow an exception.** `except Exception` with nothing in the
  body is how the two real bugs in this repo's history stayed hidden. If a
  handler is for reporting, say so and mark it `# noqa: BLE001` with the
  reason.
- **Do not put a credential in the repository.** Not even a test one that
  looks obviously fake.

## Commits and pull requests

One logical change per commit, in the imperative, with the *why* in the body
when it is not obvious from the subject. The history reads as prose
deliberately — look at `git log` before writing one.

A pull request should say what it changes, what it deliberately leaves alone,
and how it was verified. "Tests pass" is not how it was verified; "the test
at `tests/test_m11_perimeter.py:612` fails without the fix" is.
