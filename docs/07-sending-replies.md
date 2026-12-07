# 07 — Sending & replies

The most dangerous subsystem in the project. Every other bug is recoverable; a wrong send
is not. You cannot unsend an email to a founder, and the brief explicitly forbids it.

So this is designed defensively first and functionally second.

## The double-send problem

A retry that re-sends is the worst bug class here, and it arises from the most innocent
code: sending inside a request handler, or inside a job that can be retried after a
partial success. Network timeout after the SMTP server accepted → the job retries → two
emails.

Three stacked defences:

### 1 — Transactional outbox

Never send from a request. Never send from a job that did anything else.

```sql
BEGIN;
  UPDATE draft SET state = 'queued' WHERE id = $1 AND state = 'approved';
  INSERT INTO send_attempt (draft_id, idempotency_key, recipient, state)
  VALUES ($1, $2, $3, 'queued');
COMMIT;
```

The request's only job is to record *intent*, atomically with the state change. A separate
worker drains the outbox. If the request fails, nothing is queued; if it succeeds, exactly
one row exists.

### 2 — Idempotency key, enforced by the database

```
idempotency_key = sha256(draft_id ‖ user_id ‖ recipient_lower ‖ body_sha256)
```

`UNIQUE` in [03](03-data-model.md). A duplicate insert raises a constraint violation, which
the enqueue path treats as success — the intent is already recorded. Double-send becomes
**structurally impossible** rather than merely unlikely. Edit the body and it is a
different key, which is correct: that is a different email.

### 3 — Claim-based draining

```sql
UPDATE send_attempt SET state = 'claimed', claimed_at = now(), attempts = attempts + 1
WHERE id = (
  SELECT id FROM send_attempt
  WHERE state = 'queued' AND created_at < now() - interval '10 seconds'
  ORDER BY created_at LIMIT 1
  FOR UPDATE SKIP LOCKED
) RETURNING *;
```

`FOR UPDATE SKIP LOCKED` gives safe concurrent drain with no distributed lock. The
10-second delay is a deliberate **undo window** — a user who clicks approve and
immediately regrets it has ten seconds, which is a product feature implemented as a `WHERE`
clause.

A `claimed` row that is still `claimed` after 5 minutes is assumed orphaned (worker died)
and is **not** automatically retried. It goes to review, because the one thing we cannot
know is whether the provider accepted it before the worker vanished. Uncertain send →
human decision. Automatic retry here is how duplicates happen.

## State machine

```
 draft:  generating → blocked
                    → ready → edited → approved → queued → sent
                                    ↘ discarded

 send_attempt:  queued → claimed → sent
                              ↘ failed → queued   (retriable, attempts < max)
                              ↘ abandoned         (attempts exhausted / permanent)
                              ↘ review            (orphaned claim — human decides)
```

Transitions are enforced in one function with an explicit allowed-transition table;
anything else raises. Illegal transitions are a bug class worth making loud, because in
this subsystem they are how emails get sent twice or sent after a user discarded them.

## The safety guard

The brief: *"Do not email real founders from your tool during the assignment."*

That is a **control**, not a policy in the README:

```python
ALLOWLIST = set(filter(None, os.environ.get("SEND_ALLOWLIST", "").split(",")))

def assert_sendable(recipient: str) -> None:
    addr = recipient.strip().lower()
    if not ALLOWLIST:                        # deny by default, not allow
        raise SendBlocked("no allowlist configured")
    if addr not in ALLOWLIST:
        raise SendBlocked(f"recipient not allowlisted: {addr}")
    if is_suppressed(sha256(addr)):
        raise SendBlocked("suppressed")
    if not system_flag("sending_enabled"):   # kill switch
        raise SendBlocked("sending disabled")
```

Four properties that make it real:

- **Deny by default.** Empty config sends nothing. The insecure state is unreachable by
  omission.
- **Called in the send path**, immediately before the provider call — not at enqueue time,
  where a later code path could bypass it.
- **Tested.** `test_assert_sendable_raises_for_non_allowlisted` is a required test, and
  `SEND_ALLOWLIST` is empty in CI, so a bug that bypasses the guard fails the build.
- **Kill switch** in `system_flag`, flippable without a deploy.

Ten lines. The judgment it demonstrates is worth more than the time it costs, and it is
the difference between "we were careful" and "it was not possible".

## Gmail integration

| Concern | Decision |
| --- | --- |
| API vs SMTP | **Gmail API**. No password handling, visible quota, real message IDs for threading, native reply watch |
| Scope | `gmail.send` only (+ `gmail.readonly` for reply detection). Never `mail.google.com` full access |
| Token storage | refresh token encrypted at rest; see [11](11-security-compliance.md) |
| Quota | `messages.send` = 100 units; per-user limit 250 units/s. The real ceiling is the account's daily send cap: ~500/day consumer, ~2,000/day Workspace |
| Backoff | 429/5xx → exponential with jitter, honour `Retry-After`; `403 rateLimitExceeded` is retriable, `403 forbidden` is not |

Minimal scopes are not pedantry. A tool that asks for full mailbox access to send three
emails is one a thoughtful user declines, and the OAuth consent screen says so out loud.

## Threading

Store `rfc_message_id` on send. On reply, match by `In-Reply-To` / `References` headers —
not by subject, which breaks the moment someone edits it or their client localises `"Re:"`.

Thread identity is what makes the tracking view coherent and what lets a follow-up
actually thread instead of arriving as a second cold email.

## Bounces as labels

Parse DSNs (RFC 3464) from the mailbox. Classify:

| Class | Examples | Action |
| --- | --- | --- |
| **hard** | `550 5.1.1` no such user, domain not found | `email_candidate → invalid`, write `suppression`, **emit label** |
| **soft** | mailbox full, `4xx` greylist, over quota | retry once after 24 h, then abandon |
| **block** | spam-blocked, reputation reject | stop the whole user's sending, alert — this is a deliverability incident, not a per-address problem |

The hard-bounce path is the feedback loop from [04](04-ingestion.md) §loop: a bounce
refits the pattern weights and joins the verifier's eval set. The system's verification
accuracy improves from data it generates anyway, and that data is yours in a way a
vendor's API can never be.

The `block` class is separated deliberately. Treating a reputation block as "one bad
address" is how a sender quietly destroys their domain while the dashboard shows green.

## Reply intelligence

Mapped is fire-and-forget. Replies are where the actual value is.

### Classification

Local model, few-shot, over the reply body:

| Class | Action |
| --- | --- |
| `interested` | surface to top of inbox view, suggest next step |
| `not_now` | extract any stated timeframe → snooze and resurface |
| `referral` | **extract the referred person** → see below |
| `wrong_person` | correct the `affiliation` record; re-target within the company |
| `rejection` | close, suppress follow-up, record as negative label |
| `auto_reply` | ignore entirely, do not count as a reply (OOO is not engagement) |
| `unsubscribe` | **immediate** `suppression` write, hard stop |

Treating an out-of-office as a reply would corrupt every downstream metric and every
learned prior — which is why it is an explicit class rather than an afterthought.

### Referral chaining — the highest-value event in cold outreach

> *"I'm not the right person — talk to Ananya, she runs platform."*

This is the best possible outcome short of a yes, and Mapped does nothing with it. Here it
becomes data:

1. extract the referred name and any role hint
2. resolve or create a `person`, create an `affiliation` to the same company
3. record `outreach_event(type='referral')` linking source → referred person
4. generate a draft to the referred person **whose warrant is the referral itself** —
   *"Rohan suggested I write to you"* — which is no longer cold outreach at all

A referral-warranted email is in a different reply-rate class entirely. **The graph is
the asset, not the list.** Each referral edge raises the value of the whole dataset,
which is a compounding property the list-shaped competitor cannot have.

### Detection mechanics

Gmail `users.watch` → Pub/Sub push where available; otherwise `historyId` polling every
few minutes. Polling is the free-tier default and is sufficient — reply latency of five
minutes is immaterial to this product.

## Deliverability

Designed and documented, deliberately unexercised during the assignment. It is the part
Mapped says nothing about, and it is what separates a working tool from a working
*channel*.

**Authentication** (for a custom sending domain):
- **SPF** — authorises sending IPs
- **DKIM** — cryptographically signs the message
- **DMARC** — tells receivers what to do on failure; start `p=none` with reporting, move
  to `quarantine` once the reports are clean

All three or the mail lands in spam at any meaningful volume. There is no step after this
that compensates for getting it wrong.

**Warmup.** A new domain sending 200 cold emails on day one is a spam complaint waiting to
happen. Ramp: 5/day week 1, 15/day week 2, 40/day week 3, then by reply rate rather than
by calendar. Reply rate is the only ramp signal that reflects what receivers actually
think.

**Send windows.** IST business hours, Tue–Thu best, with **jitter inside the window** —
Mapped does this (*"random times within the send windows you choose"*) and it is correct:
evenly-spaced sends are a machine fingerprint.

**Content rules**, each with a reason:

| Rule | Why |
| --- | --- |
| plain text, not HTML | HTML-only cold mail correlates with bulk; plain text is what a person sends |
| **no tracking pixel** | hurts deliverability, and an open-tracked cold email is a small betrayal of the recipient. We give up open rates deliberately. Replies are the metric anyway |
| ≤ 1 link | multi-link cold email is a spam signature |
| no attachment on first contact | Mapped attaches the resume; we do not. Attachments depress deliverability and raise suspicion. Link on request |
| no unsubscribe footer on a 1:1 email | a footer announces bulk. Honour any unsubscribe request instantly — see [11](11-security-compliance.md) |

The tracking-pixel decision is a real trade-off made on purpose: we lose open-rate
analytics and gain both deliverability and the ability to say honestly that we do not
surveil recipients.

## What is exercised during the assignment

- full pipeline to `approved`
- `assert_sendable` blocking every real address, with a test proving it
- one real send **to the developer's own address**, end to end through the outbox
- reply detection and classification demonstrated on that self-send
- bounce parsing demonstrated against a recorded DSN fixture
- everything else designed, documented, and provably inert
