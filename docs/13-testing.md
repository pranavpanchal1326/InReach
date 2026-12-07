# 13 — Testing

The system has three properties that make naive testing useless: it talks to six external
services, it contains a stochastic component, and its worst failure mode (a wrong send) is
the one you must never trigger in a test.

So: **no test touches the network, and no test can send mail.**

## Layers

| Layer | Scope | Count | Runtime |
| --- | --- | --- | --- |
| Unit | pure functions: normalisation, pattern generation, feature math, fusion, gates 1–4, state transitions | ~150 | <5 s |
| Golden-file | extractors against recorded inputs | ~40 | <20 s |
| Contract | upstream source formats | 6 | <5 s |
| Integration | full pipeline on fixtures, offline | ~15 | <90 s |
| Eval | the sets in [09](09-evaluation.md) | 9 | ~3 min |

Total CI under five minutes, fully offline. A suite that needs keys or network is a suite
that gets skipped.

## Fixtures and recorded HTTP

Every external response is recorded once and replayed forever (`vcrpy` / `respx`):

```
fixtures/
  http/
    data.gov.in/dpiit-2026-11.csv.gz
    api.github.com/orgs-{slug}-repos.json
    inc42.com/feed-2026-12-01.xml
    yc-oss/companies-india.json
  resumes/     5 real (consented) + 3 synthetic, varied formats
  emails/
    human/     80 real human cold emails → eval set E8
    dsn/       6 bounce messages: hard, soft, block, Gmail, Workspace, malformed
  db/          seed snapshot: 40 companies, 60 people, 15k facts
```

Recorded fixtures do double duty: they make tests deterministic, and they make **schema
drift detectable as a test failure** rather than as a production surprise. When
`data.gov.in` changes a column, the contract test fails against the *new* fetch while the
recorded one still passes — which tells you unambiguously that upstream moved rather than
that you broke something.

## The send guard tests

These are the most important tests in the repo.

```python
def test_send_blocked_when_allowlist_empty(monkeypatch):
    monkeypatch.delenv("SEND_ALLOWLIST", raising=False)
    with pytest.raises(SendBlocked):
        assert_sendable("founder@realstartup.in")

def test_send_blocked_for_non_allowlisted(monkeypatch):
    monkeypatch.setenv("SEND_ALLOWLIST", "me@example.com")
    with pytest.raises(SendBlocked):
        assert_sendable("founder@realstartup.in")

def test_no_smtp_socket_in_test_suite():
    """Any attempt to open port 25/465/587 during tests fails the suite."""
    # socket.socket patched suite-wide to refuse mail ports
```

`SEND_ALLOWLIST` is **unset in CI**, so the deny-by-default branch is the one under test.
The socket guard is the belt to the allowlist's braces: even a bug that bypasses
`assert_sendable` cannot reach a mail server from a test run.

`smtp4dev` in `docker-compose` is the only mail sink the integration tests know about, and
it delivers nowhere.

## Property-based tests

Where the input space is large and the invariants are crisp (`hypothesis`):

| Property | Invariant |
| --- | --- |
| pattern generation | every output is RFC-5322-valid; never empty; local part ≤ 64 chars |
| name normalisation | idempotent — `norm(norm(x)) == norm(x)` |
| ER symmetry | `match(a,b) == match(b,a)` |
| ER transitivity | deterministic rules R1–R3 must not produce conflicting merges |
| fusion | abstention-renormalised total always in [0,1], for any subset of present features |
| idempotency key | distinct bodies → distinct keys; identical inputs → identical key |
| state machine | no illegal transition reachable from any legal state sequence |

The normalisation idempotence property catches a real bug class: a suffix-stripper that
removes `"ltd"` from `"ltd technologies ltd"` only once, leaving results that depend on
how many times the function ran.

Indian-name edge cases get explicit cases rather than generated ones: single-token names
(`"Kumar"`), surname-as-given-name, initials-with-periods (`"R. Venkatesh"`), and names
with more than two tokens.

## Testing the stochastic parts

Generation cannot be asserted on exact output. Three strategies:

1. **Mock the provider for structure.** A `FakeProvider` returning a fixed valid JSON
   payload tests the whole pipeline — bindings, gates, rendering, persistence —
   deterministically. Most draft-pipeline bugs are structural and this catches them.
2. **Assert invariants, not text.** For real model output: every sentence has ≥1 fact ID;
   every cited fact exists; word count within budget; no blocklisted phrase; exactly one
   ask. Properties hold across any sampling.
3. **Eval sets for quality.** Measured, thresholded, trending ([09](09-evaluation.md)).
   Quality is a metric with a target, never an assertion.

Gates 1–4 are deterministic and get ordinary unit tests with hand-built inputs, including
adversarial ones — a draft that is exactly at the word limit, a tricolon split across two
sentences, an em-dash inside a quoted fact.

## Database testing

- Every test runs against a **real Postgres** (container), never SQLite. pgvector,
  `ltree`, partial indexes, RLS and `SKIP LOCKED` do not exist in a SQLite substitute, and
  those are precisely the features the design leans on.
- Transaction-per-test with rollback for isolation.
- **Migrations tested against seeded data**, not an empty schema
  ([03](03-data-model.md)). A migration that has only run against empty tables is
  untested; backfills and `NOT NULL` additions fail on real rows.
- RLS test: user A's session cannot read user B's drafts, scores or profile. One test per
  user-scoped table, generated from the table list so a new table without a policy fails.

## Concurrency

The outbox is the one place where a race is unacceptable, so it gets explicit tests:

| Test | Asserts |
| --- | --- |
| two workers drain concurrently | each `send_attempt` claimed exactly once (`SKIP LOCKED`) |
| duplicate enqueue of same draft | second insert violates the unique idempotency key; no second send |
| worker dies after claim | row lands in `review`, **not** auto-retried |
| job dedupe under concurrent enqueue | exactly one pending row for a `dedupe_key` |

These run with real connections and real contention, not mocks. A mocked race proves
nothing.

## What is deliberately not tested

Named, so the gaps are decisions:

- **Real SMTP verification** (E4) — needs live network; run manually, results committed.
- **Deliverability** — unmeasurable without sending at volume, which the brief forbids.
  Designed, documented, unexercised.
- **Load/perf** — the scale analysis in [12](12-costs-scale.md) is arithmetic, not a
  benchmark. Honest about which it is.
- **Browser E2E** — one smoke test through the five screens; no full Playwright matrix.
  Wrong investment at this size.
