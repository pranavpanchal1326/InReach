# M8 — Delivery: exit report

> **M8 · Delivery** — 20 messages to self-addresses, 0 duplicates, 0
> uncertain rows · SPF/DKIM/DMARC · **one-click unsubscribe works from a real
> client** · bounce taxonomy feeding the pattern table
>
> — BLUEPRINT.md §10.2, quoted whole

**Verdict: four clauses pass, one passes in a different shape than it is
written, and two are unrun.** The drill's own report says the same thing, in
`eval/results/m8_20261207T231552Z.json`, and it reports itself as
`"pass": false` rather than rounding up.

| §10.2's clause | Result |
| --- | --- |
| 20 messages | **20**, and they left the outbox |
| …to self-addresses | **No — twenty distinct `.invalid` domains.** §7.10's own per-domain bucket refuses twenty letters to one address. §1. |
| 0 duplicates | **0** duplicate rows, 0 duplicate work items, 20 distinct idempotency keys from 40 `enqueue` calls |
| 0 uncertain rows | **0** |
| SPF/DKIM/DMARC | **Implemented and enforced as a send preflight. Not satisfied by the drill's sender**, because a `.invalid` domain can never publish a record. §4. |
| one-click unsubscribe **works from a real client** | **UNRUN.** The headers are asserted and `POST /u/{token}` is tested; whether Gmail renders the native control is observable only from a real mailbox. §5. |
| bounce taxonomy feeding the pattern table | **Passes**, against a real Gmail DSN, and it is where two bugs were found. §6. |

**Nothing in this milestone sent an email.** `SEND_TRANSPORT` defaults to
`record`, which writes the rendered message to a file and touches no network;
`SEND_ENABLED` defaults false; `assert_sendable()` denies every address
outside `MARGIN_SEND_ALLOWLIST`, which is empty. Three independent controls,
and §0.4 is why. What the drill exercises is the outbox, the idempotency key,
the guard, the warmup ladder, the per-domain bucket, the two clocks, the
render, the audit trail and the bounce loop. What it does not exercise is
deliverability, and the report says so in the same sentence every time it
reports a number.

149 tests across eleven files, one migration, `tools/m8.py`, and a rendered
letter committed at `eval/results/m8_sample.eml`.

Three things up front.

1. **Three real defects were found by running the path end to end, and two of
   them were in code M2 and M4 shipped.** They are the part of this report
   worth reading.
2. **`uncertain` is a state, not an error path.** §7.10 says a send whose
   outcome cannot be determined is never retried automatically. It is a
   column value, it has its own count on `GET /outbox`, it has an
   adjudication route, and S5 leads with it.
3. **The idempotency key had to become deterministic before it could do its
   job**, and the thing that broke it was the unsubscribe token. §3.

| Found | Severity | Where |
| --- | --- | --- |
| `patterns.observe_bounce` inserted `+weight` where a bounce must subtract | **a bounce made the guessed pattern more likely, not less** | §6 |
| `bounce.parse_dsn` read every field of a real Gmail DSN as `None` | the taxonomy silently classified nothing | §6 |
| A random unsubscribe token made the idempotency key unstable | **two `enqueue` calls produced two rows — the exact double-send the key exists to prevent** | §3 |
| `approve` left the draft `approved` after a `NotSendable` refusal | the half-state the transactional outbox is named after | §2 |

---

## 1. Twenty messages, and why not to one address

§10.2 says "20 messages to self-addresses". §7.10's per-domain token bucket is
**1 per domain per 6 hours and 3 per day**. Twenty letters to one address is
the precise pattern that bucket exists to refuse — and it refuses it here, as
it should.

So the drill addresses twenty distinct `.invalid` domains
(`founder@m8drill01.invalid` … `m8drill20.invalid`) and reports
`"self_addresses": false` with that reason attached, rather than raising the
bucket for the duration of its own test. A drill that relaxes the control it
is meant to demonstrate has measured the relaxation.

`tools/m8.py` enqueues each draft **twice** and sends once per row. The result:

```
sent                       20   (19 sent, 1 bounced — a bounced message left the outbox)
duplicate rows              0
duplicate work items        0
distinct idempotency keys  20   from 40 enqueue calls
files written              20
uncertain                   0
```

A bounced row counts as having left the outbox. Ingesting a DSN must not
silently reduce the drill's own count — that would make the exit criterion
easier to satisfy by bouncing more.

## 2. The outbox, and the half-state

§7.10's transactional outbox was already in Appendix B from migration 0001.
M8's migration adds seven columns the table had nowhere to hold: `payload`,
`last_error`, `not_before`, `sent_at`, and the bounce fields. `payload` is the
load-bearing one — **the bytes that were hashed have to be the bytes that are
sent**, so the message is rendered once at approval, stored, and that stored
rendering is what the tick hands to the transport. Re-rendering at send time
would mean a signature changed between approval and the tick produces a
message whose body no longer matches the key meant to make it unique.

It also makes `uncertain` adjudicable: a person cannot decide whether an
ambiguous send happened without seeing what was sent.

**`approve` left the draft `approved` after a refusal.** `POST
/draft/{id}/approve` moves the draft and enqueues in one transaction. When
`enqueue` raised `NotSendable` — no mailbox, no address, not a sendable draft
— the handler returned a 409 and `db.session`'s context manager **committed on
the normal exit from its `with` block**, leaving the draft `approved` with no
outbox row. That is the half-state the phrase "transactional outbox" names.
It is an explicit `scoped.rollback()` now, and
`test_m8_api.py::test_approve_with_nothing_to_send_it_with_is_a_409_and_the_draft_does_not_move`
is what found it, because it is only observable from outside the function.

## 3. The key, and the token that broke it

§7.10's idempotency key is `sha256(draft_id || recipient || body_hash)`,
NUL-joined, with a unique constraint behind it. `body_hash` is over the
rendered message — and §11.5's RFC 8058 headers put a one-click unsubscribe
URL in that message.

The first implementation minted that token with `secrets.token_urlsafe`. Every
render produced a different URL, so every render produced a different
`body_hash`, so **two `enqueue` calls for the same draft produced two rows**:
the key was unique in the database and useless in practice. The failure is
quiet in exactly the wrong way — a retry after a timeout sends twice, and the
constraint that was supposed to stop it is satisfied.

The token is now derived: `crypto.derive("unsubscribe-token:v1", draft_id,
recipient)`, an HMAC-SHA256 over a labelled, NUL-joined message, keyed by the
same secret M4's secretbox uses. It is 32 bytes of credential, it is unique
per (draft, recipient), and it is **the same every time** — which is what the
key needs and what a recipient clicking the link in a forwarded copy of the
letter needs too. `test_m8_render.py::test_the_token_is_sized_as_a_credential_and_is_the_same_every_time`
asserts both halves.

## 4. SPF, DKIM and DMARC

`deliver/auth.py` resolves the **sending** domain's records and the send path
refuses when they are absent. That is the right direction: §10.2 lists the
three under M8 because a domain that does not publish them has its mail
filtered, and the check belongs before the send rather than in a runbook.

**The drill's own sender fails it, and the report says so rather than
arranging otherwise.** `drill@example.invalid` cannot publish SPF: `.invalid`
is reserved by RFC 2606 and resolves to nothing, ever. So:

- the drill passes a **recorded resolver** to the send path, so that the thing
  under test is the send path and not the preflight, and records
  `"dns": "recorded"` with a paragraph saying what that substitutes;
- beside it, it records `sending_domain_live_verdict` — the real answer,
  `no_spf` — and the exit test reads **that** one. The criterion is reported
  `false`.

A drill that pointed the criterion at its own recorded answer would have
reported a green SPF check for a domain that has none.

## 5. One-click unsubscribe

§11.5's headers are on every rendered message and `eval/results/m8_sample.eml`
is a committed example:

```
List-Unsubscribe: <http://localhost:8000/u/HNYvMJbIRLocAtiA8rI8sR5yPW8yTZJGH46VDlZexQ8>, <mailto:me@example.invalid>
List-Unsubscribe-Post: List-Unsubscribe=One-Click
```

`POST /u/{token}` exists, is unauthenticated by design (the recipient has no
account), records a domain-level opt-out, and is covered by M4's consent
tests. The exit test asserts every sent message carries the pair and that
every token is unique.

**"works from a real client" is unrun, and cannot be run here.** Whether Gmail
renders its native unsubscribe control and posts to that URL is observable
only from a real mailbox receiving a real message — which §0.4 keeps out of
this repository. The drill lists it under `unmeasurable` in those words.

## 6. The bounce taxonomy, and two bugs in the loop it closes

Six classes — `hard_user`, `hard_domain`, `soft_mailbox`, `soft_greylist`,
`block_reputation`, `complaint` — with `RETRY_AFTER` and `MAX_RETRIES`
(`soft_mailbox: 1`, `soft_greylist: 3`) from §7.10's table. A hard bounce
suppresses the address; a soft one schedules `not_before`; a complaint
suppresses the domain.

The loop §10.2 asks about is the last step: a bounce must reach
`email_pattern`, so that the waterfall which guessed the address learns from
the guess being wrong. Both bugs were in that step.

**`observe_bounce` added weight instead of subtracting it.** The insert was
`VALUES (:d, :p, :w, 1)` where the update beside it subtracted. A pattern that
produced a bouncing address therefore became *more* likely to be guessed next
time, and only for patterns seen for the first time — the update path was
correct, so the defect was invisible on any domain already in the table. It is
`-:w` now, and M2's 160 waterfall and pattern tests were re-run against
the change.

**`parse_dsn` read every field of a real Gmail DSN as `None`.** A
`message/delivery-status` part is a *composite* in Python's `email` package:
its payload is a list of `Message` blocks, one per header group, not a flat
header set. The parser asked the part for its headers, got none, and returned
a bounce with no status, no action and no recipient — which the classifier
then could not classify. Three DSN fixtures are committed
(`tests/fixtures/dsn_hard_user.eml` from Gmail, `dsn_soft_greylist.eml`,
`dsn_minimal.eml` with the code in qmail prose and no structured part at all),
and the drill ingests the first: `hard_user`, one address suppressed, and the
pattern row ends at `weight = -2.0, observed_bounces = 1`.

## 7. The two clocks, the ladder and the bucket

§11.6 has two clocks and the send path checks both. The **sender's** is
`user_setting.send_days` and `send_window` read in `app_user.timezone`. The
**recipient's** is `company.hq_timezone` with a fixed 08:00–20:00 floor that
is not configurable — a user cannot opt into writing to someone at 3 a.m.
local.

That floor made the first end-to-end tick test fail with
`window:recipient_night`, which is the control working. The test fixtures
solve it honestly, with `midday_zone()`: given an instant, it returns the
`Etc/GMT±N` zone in which that instant is midday. The test does not widen the
recipient window; it puts the recipient somewhere it is the afternoon.

§7.6's warmup ladder `((1,5),(4,10),(8,20),(12,40),(16,70),(21,100))` is
applied to the mailbox's `daily_cap`, and the per-user quota ledger spends
`smtp_sends`. `guard.room_to_send` reports which limit stopped a send by name
— `warmup_cap`, not a generic "quota exceeded" — because the two have
different remedies.

## 8. What is not built

| Not built | Why |
| --- | --- |
| **One-click unsubscribe verified from a real client** | §5. Unrun, not substituted. |
| **Measured deliverability** | Not knowable from here. The preflight is about the sending domain; acceptance is the receiving side's. |
| A real Gmail send | §0.4. `SEND_TRANSPORT=gmail` is implemented and has never run; `_arm` refuses to run the drill against it unless an operator sets both controls deliberately. |
| IMAP/POP bounce polling | `POST /outbox/{id}/bounce` ingests a DSN; nothing fetches one. M9's reply loop is where a mailbox gets read. |

## 9. Evidence

```
api
  python -m pytest -q                      full suite green
  python -m tools.m8 controls              the three §0.4 controls, as configured
  python -m tools.m8 drill --count 20      20 enqueued twice, sent once
  python -m tools.m8 exit-test             seven criteria
  python -m tools.m8 report                eval/results/m8_<stamp>.json
```

`eval/results/m8_20261207T231552Z.json` is the committed run.
`eval/results/m8_sample.eml` is one of the twenty rendered letters, kept
because a header assertion in a test is not the same artefact as a message a
person can read.

The run reports `"pass": false`. The single false criterion is
`the_sending_domain_passes_spf_and_dmarc`, for a sender that cannot publish a
record, and two further clauses are listed under `unmeasurable` with the
reason each cannot be reached. That is the honest shape of this milestone: the
send path is built and exercised end to end, and nothing here is evidence that
mail from this system arrives.
