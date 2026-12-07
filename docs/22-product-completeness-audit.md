# 22 — Product completeness audit

**Audited:** `BLUEPRINT.md` v3.0 (6 Dec 2026), `docs/00`–`docs/21`, `prototype/`, `eval/`
**Date:** 7 December 2026
**Method:** full read of all 3,350 lines of BLUEPRINT.md and the headings, schemas and
decision tables of every file in `docs/`, asking one question per layer — *if a real
person signed up tomorrow, what would they hit that this document does not describe?*

---

> **Status: applied.** BLUEPRINT.md v3.1 (7 Dec 2026) closes F0–F19.
> Part XI is the account layer, Appendix B is the merged schema of record,
> Appendix C carries the account and reply routes, §9.9–§9.11 add backup, the
> audit log and the retention job, §10.2 is the reconciled eleven-milestone
> list, and `docs/03` is marked superseded. F20 (billing) remains deliberately
> out of scope. Four new gaps opened by the fix are tracked as G21–G24 in
> BLUEPRINT Appendix F.

## Verdict

BLUEPRINT.md is a **complete and unusually rigorous engineering blueprint for a
single-tenant pipeline.** It is **not yet a product blueprint**, and the reason is
narrow and fixable: it is missing the **account layer** — the user, their mailbox,
their replies, their settings, and their consent obligations to the recipient.

This is not a thinking gap. `docs/03`, `docs/07`, `docs/11`, `docs/17` and `docs/18`
already contain most of that layer, and contain it well. **Version 3.0 dropped it in the
rewrite and did not say so.** The blueprint declares itself "the construction document
for the whole product" (§0.1) and "supersedes `docs/15`–`docs/20`" (header), but it also
restated the backend — and in restating it, silently replaced the data model from
`docs/03` with a smaller one that has no user in it.

So the work is **reconciliation, not invention**. That is a much better position to be
in, and it is the only reason this audit is 20 fixes rather than a rewrite.

---

## F0 — The headline: two incompatible schemas are live in this repo

| | `docs/03-data-model.md` | `BLUEPRINT.md` Appendix B (L3177) |
|---|---|---|
| User | `app_user` (L262), `user_profile` (L268) | **absent** |
| Email candidates | `email_candidate` (L236) | **absent** — only `email_pattern` |
| Sending | `send_attempt` with `rfc_message_id` (L318) | `outbox` — **no `rfc_message_id`** |
| Outcomes | `outreach_event` (L332) | **absent** |
| Scores | `candidate_score`, invalidated by `user_profile.version` | **absent** |
| Embeddings | `embedding`, versioned (L352) | inlined on `company` |
| Jobs | `job`, `job_dead_letter` | `work_item`, `quota_ledger` |
| Raw docs | `raw_document` (L102) | **absent** — only `source.evidence_hash` |

Both are internally coherent. Neither references the other. An engineer handed this repo
cannot tell which to migrate from, and `docs/04` and `docs/07` both write to tables
(`email_candidate`, `outreach_event`) that the superseding document does not define.

**Severity: blocking.** Nothing below can be built until this is settled.

**Fix:** BLUEPRINT Appendix B becomes the single schema of record and **absorbs** the
tables it dropped. The ledger, `work_item` and bitemporality from v3.0 are the better
design and stay; the user side from `docs/03` is additive and returns unchanged except
for the corrections in F1–F6. `docs/03` is then marked *superseded, see Appendix B*, the
same way `docs/15`–`docs/20` already are.

---

## Gap register

Severity: **B** blocking · **H** high (product does not work without it) · **M** medium
(product works, is worse) · **L** low (polish or hygiene).

| # | Gap | Sev | Where it should be | Evidence |
|---|---|---|---|---|
| F0 | Two incompatible schemas | B | App B | above |
| F1 | No user/account entity in the live schema | B | App B | `profile.owner` is a bare text column; `draft`, `outbox`, `suppression`, `quota_ledger` have no owner |
| F2 | No mailbox connection or OAuth token storage | B | Part VII, App B | `docs/07` L117 specifies Gmail API; `docs/11` L25 specifies encryption; **no table anywhere** |
| F3 | No reply ingestion | H | Part VII, App B | S5 (L825) shows threads and replies; §7.13 (L1871) fits ranking on "reply outcomes"; nothing collects them |
| F4 | Unsubscribe promised, not implemented | H | §9.6, App B, App C | §9.6 (L3013) promises one-click unsubscribe; no token, no route, no `List-Unsubscribe` header |
| F5 | No settings surface or sending windows | H | Part V, App B | warmup is in §7.10; nothing exposes it; Mapped sells "the days and hours you choose" |
| F6 | No per-user quota or sender identity | H | §7.11, §7.10 | `quota_ledger` is global; `outbox` has no `from` and no mailbox reference |
| F7 | No onboarding / first-run route | H | Part V, §6.2 | `docs/18` L85 specifies 90-second first run; §6.2 (L895) lists `s1-intake/…s7-field/`, no `s0` |
| F8 | No email templates | M | App B | Mapped's Pro plan sells user templates; nothing here |
| F9 | No timezone model | M | §7.10, App B | Appendix F G6 says "timezone still open"; send windows are meaningless without it |
| F10 | No responsive / mobile spec | M | Part VI | `docs/17` L354 has pane collapse; BLUEPRINT dropped it; §6.4 budgets assume a laptop |
| F11 | No admin roles | M | §9.5, Part V | S6 is "(admin)"; RLS is mentioned; no role model, no route guard |
| F12 | No audit log table | M | §9.5, App B | `docs/11` has an Audit log section; App B has no table |
| F13 | **No backup** | H | Part IX | Appendix F G7: *"Backup is the most urgent: there is currently none."* Still open. |
| F14 | Retention is a policy with no job | M | §9.7 | §9.7 (L3044) states durations; no `work_item.kind='retain'`, no runbook step |
| F15 | No re-engagement loop | M | Part V | `docs/18` has "Done for today"; nothing brings the user back tomorrow |
| F16 | Milestones contradict | M | §10.2 | 7 milestones (L3077) vs 9 in `docs/14`; the two dropped are **founder emails** and **profile intake** |
| F17 | Groq vs Ollama contradiction | M | §9.1 | §9.1 (L2895) makes Groq primary; `PLAN.md` hard constraints make Ollama the default |
| F18 | No component for upload, field-with-error, or date/time | M | §4.2 | C1–C30 (L577) has no dropzone, no form field, no time picker — S1 and settings need all three |
| F19 | API contract has no auth, settings, or reply routes | M | App C | App C (L3214) is 10 pipeline routes |
| F20 | No billing / plan model | L | — | out of scope for the assignment; named so the omission is deliberate |

---

## The solutions

### L1 — Account and identity (F1)

Restore `app_user` from `docs/03` L262, extend it, and put an owner on everything that
is a user's rather than the world's.

```sql
CREATE TABLE app_user (
  user_id      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email        citext UNIQUE NOT NULL,
  display_name text,
  timezone     text NOT NULL DEFAULT 'Asia/Kolkata',   -- F9
  role         text NOT NULL DEFAULT 'user',           -- user | admin  (F11)
  created_at   timestamptz NOT NULL DEFAULT now(),
  deleted_at   timestamptz
);
```

Then: `profile.owner` becomes `profile.user_id uuid REFERENCES app_user`, and
`user_id` is added to `draft`, `outbox`, `work_item`, `quota_ledger` and `suppression`.

**The world/user boundary is the design rule.** `entity`, `company`, `person`,
`affiliation`, `fact`, `source` are **shared across all users** — they are the corpus,
and that sharing is what makes the marginal cost of user N+1 approximately zero.
Everything else is per-user and row-level-security-scoped. Write this boundary down,
because getting it wrong in either direction is expensive: shared drafts leak, and a
per-user fact ledger multiplies storage by the user count and blows the 500 MB tier on
the third signup.

`suppression` is the one deliberate exception — it is **global**, because an unsubscribe
from one user must bind all of them. A recipient who opted out should not hear from the
next user of the same tool. This is both a DPDP position and the only defensible one.

**Auth:** Supabase Auth, which is already in the stack and free to 50,000 monthly active
users. Magic-link only, no passwords to store, no reset flow to build.

### L2 — Mailbox connection (F2, F6)

This is the single most important missing piece, because it determines whether the
product's central promise is true. The promise is *the letter comes from you*. Without
it, letters come from our domain, our reputation absorbs every complaint, the sending
cost stops being free, and the recipient sees infrastructure instead of a person.

`docs/07` L117 already made the right call — **Gmail API, not SMTP**, scopes
`gmail.send` + `gmail.readonly`, never `mail.google.com`. `docs/11` L25 already specified
libsodium encryption at rest and a revoke endpoint that actually calls Google. Neither
was ever given a table:

```sql
CREATE TABLE mailbox (
  mailbox_id      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         uuid NOT NULL REFERENCES app_user(user_id) ON DELETE CASCADE,
  provider        text NOT NULL,              -- gmail | microsoft | smtp
  address         citext NOT NULL,
  display_name    text,
  refresh_token   bytea NOT NULL,             -- libsodium secretbox; key from env
  token_nonce     bytea NOT NULL,
  scopes          text[] NOT NULL,
  status          text NOT NULL DEFAULT 'active',  -- active | expired | revoked | blocked
  daily_cap       int  NOT NULL DEFAULT 500,  -- 500 consumer, 2000 Workspace
  warmup_day      int  NOT NULL DEFAULT 1,    -- drives the §7.10 ladder, per mailbox
  history_id      text,                       -- Gmail incremental sync cursor (F3)
  last_polled_at  timestamptz,
  connected_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, address)
);

ALTER TABLE outbox ADD COLUMN mailbox_id uuid NOT NULL REFERENCES mailbox(mailbox_id);
ALTER TABLE outbox ADD COLUMN rfc_message_id text;   -- from docs/03 send_attempt, for F3
ALTER TABLE outbox ADD COLUMN thread_id text;
```

Three consequences worth stating:

1. **The warmup ladder in §7.10 is per mailbox, not per system.** A new user starts at
   5/day regardless of how long the platform has been running. The current spec reads as
   though the system has one sending identity, which was true when there was one user.
2. **`quota_ledger` gains `user_id`.** Groq tokens are a platform resource and stay
   global; SMTP sends are a *user* resource and must be scoped, or one heavy user starves
   everyone.
3. **Revocation is a real endpoint**, per `docs/11`: deleting our row while Google's
   grant lives on is a misleading "disconnect", and saying "disconnected" when it is not
   is the kind of small lie that costs trust.

### L3 — Replies and the outreach graph (F3)

Currently a dangling dependency, not just a missing screen: §7.13 (L1871) fits ranking
weights "against reply outcomes" and §8.6 reports reply rate, and **no component in the
blueprint gathers a reply.** `docs/07` L156–L200 specifies the whole thing — classifier,
referral chaining, `historyId` polling — and it was dropped.

```sql
CREATE TABLE thread (
  thread_id     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       uuid NOT NULL REFERENCES app_user(user_id) ON DELETE CASCADE,
  person_id     uuid NOT NULL REFERENCES person(person_id),
  provider_thread_id text,
  state         text NOT NULL DEFAULT 'sent',
                -- sent | replied | bounced | meeting | closed | unsubscribed
  last_event_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE message (
  message_id     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  thread_id      uuid NOT NULL REFERENCES thread(thread_id) ON DELETE CASCADE,
  direction      text NOT NULL,              -- outbound | inbound
  rfc_message_id text,
  in_reply_to    text,
  body_text      text,
  classification text,                       -- interested | not_now | referral
                                             -- wrong_person | rejection | auto_reply
                                             -- unsubscribe        (docs/07 L160)
  received_at    timestamptz NOT NULL
);

CREATE TABLE outreach_event (                -- restored from docs/03 L332
  event_id    bigserial PRIMARY KEY,
  user_id     uuid NOT NULL REFERENCES app_user(user_id) ON DELETE CASCADE,
  draft_id    uuid REFERENCES draft(draft_id),
  person_id   uuid NOT NULL REFERENCES person(person_id),
  type        text NOT NULL,   -- sent|bounced_hard|bounced_soft|replied|meeting|referral
  payload     jsonb,
  occurred_at timestamptz NOT NULL
);
```

Threading matches on `In-Reply-To` / `References`, never on subject — `docs/07` L130 is
right that subject matching breaks the instant a client localises `Re:`.

Three reasons this is worth building rather than deferring, in ascending order:

- `auto_reply` must be its own class. Counting an out-of-office as a reply corrupts every
  downstream metric and every fitted prior.
- `unsubscribe` detected in free text is a hard stop that `List-Unsubscribe` will miss,
  because most people just reply "please remove me".
- **Referral chaining is the highest-value event in cold outreach and the one thing the
  category ignores.** *"I'm not the right person — talk to Ananya"* becomes a new
  `person`, an `affiliation`, a `referral` edge, and a draft **whose warrant is the
  referral itself**. That draft is not cold outreach at all, and it is in a completely
  different reply-rate class. The graph is the asset; the list is not.

Free-tier mechanics: Gmail `historyId` polling every five minutes on the existing `/tick`.
Pub/Sub push is better and unnecessary — five-minute reply latency is immaterial here.

### L4 — Consent and unsubscribe (F4)

§9.6 (L3013) commits to "one-click unsubscribe in every message". There is no token, no
route, no header, and no table column. A promise in a compliance table with no
implementation is worse than an acknowledged gap, because it reads as done.

```sql
ALTER TABLE outbox ADD COLUMN unsubscribe_token text UNIQUE;  -- 32 bytes, URL-safe
```

- Header on every send: `List-Unsubscribe: <https://…/u/{token}>, <mailto:…>` plus
  `List-Unsubscribe-Post: List-Unsubscribe=One-Click` (RFC 8058). Gmail and Outlook both
  surface a native unsubscribe control when these are present, and both weight their
  absence against you in bulk-sender reputation.
- `POST /u/{token}` writes `suppression` (global, per L1) and closes the thread. It must
  be a `POST` that requires no login and no confirmation screen — one click means one
  click.
- A visible plain-text line in the letter as well, because the header is invisible to a
  recipient reading on a client that does not render it.

This is both a legal position under DPDP and a deliverability one. It is roughly two
hours of work and it is currently zero hours done.

### L5 — Settings, templates, timezone (F5, F8, F9)

```sql
CREATE TABLE user_setting (
  user_id          uuid PRIMARY KEY REFERENCES app_user(user_id) ON DELETE CASCADE,
  send_days        smallint[] NOT NULL DEFAULT '{1,2,3,4,5}',   -- ISO weekday
  send_window      int4range  NOT NULL DEFAULT '[9,18)',        -- local hours
  daily_target     int        NOT NULL DEFAULT 10,
  signature        text,
  never_mention    text[]     NOT NULL DEFAULT '{}',            -- from docs/03 constraints
  updated_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE template (
  template_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES app_user(user_id) ON DELETE CASCADE,
  kind        text NOT NULL,     -- outreach | follow_up | thank_you
  body        text NOT NULL,     -- with {{binding}} slots, never free interpolation
  is_default  boolean NOT NULL DEFAULT false
);
```

**Timezone is load-bearing and currently absent.** A send window of 9–18 means nothing
without knowing whose 9. Store IANA zones on `app_user`, schedule in UTC, render local.
The recipient's zone matters too — `company.hq_city` → zone — because a letter landing at
04:00 reads as automation no matter how good the prose is.

**Templates must not become mail-merge.** The whole thesis is that claims bind to facts.
A template may own the greeting, the ask and the sign-off; the warrant sentences are
always generated and always bound. Enforce it: a template body containing anything other
than whitelisted slots fails validation. Otherwise this feature quietly dismantles the
product.

### L6 — Onboarding and re-engagement (F7, F15)

`docs/18` L85 already has the right first run, and it is good enough to restore verbatim:
upload (0–15 s) → **"what we read", in situ on their own resume** (15–45 s, *the aha*) →
voice capture (45–60 s) → a populated first list (60–90 s). The aha is deliberately not
the generated email but the provenance moment, which is exactly right.

What it needs added, and what §6.2's route list is missing:

```
src/screens/
  s0-connect/      sign-in, mailbox OAuth, consent copy
  s1-intake/       (exists)
  …
  s8-settings/     sending window, signature, templates, mailbox, disconnect, export
```

Mailbox connection belongs **after** the first list, not before it. Nothing is asked for
that is not used immediately — ask for mail access at the moment the user wants to send,
when the request explains itself, not at signup when it reads as a demand.

**Re-engagement (F15).** The product is a daily habit with no daily hook. `docs/18`'s
"Queue clear. Done for today." is the right end state and currently the last thing that
ever happens. Add one free mechanism: a digest, sent from the platform to the user —
*"3 replies. Zyro posted a backend role. 8 drafts ready."* It costs one email per user per
day, it is the natural consumer of L3's reply data and the receptivity signals in
`docs/21`, and without it a user who closes the tab has no reason to return.

### L7 — Responsive and admin roles (F10, F11)

**F10.** `docs/17` L354 has the pane-collapse table (≥1440 three panes · 1100–1440 icon
rail · 768–1100 single pane with `⌥1/2/3` · <768 read-only but unbroken). Restore it into
Part VI and add mobile numbers to the §6.4 budget table. The blueprint currently budgets
only for "a mid-range laptop under load", which silently decides that the product has no
phone story — a decision worth making on purpose, since reviewing drafts on a phone
between classes is plausibly the dominant usage pattern for a job-hunting student.

**F11.** S6 is labelled "(admin)" with no role model. `app_user.role` from L1 plus a
route guard plus an RLS policy. Three lines, and without them the forensics screen — which
exposes every draft, every prompt and every SMTP transcript — is reachable by anyone who
guesses the path.

### L8 — Operations (F12, F13, F14)

**F13 backup is the most urgent item in this entire audit.** Appendix F G7 has said
"there is currently none" across multiple revisions. Supabase free has no PITR. The fix
is one more GitHub Actions job: nightly `pg_dump --format=custom`, gzip, commit to a
private release asset or an R2 bucket, keep 7 daily and 4 weekly. It is free, it is
twenty lines of YAML, and the alternative is that one bad migration ends the project.

**F12 audit log.** `docs/11` has the section; nothing has the table.

```sql
CREATE TABLE audit_log (
  audit_id   bigserial PRIMARY KEY,
  user_id    uuid REFERENCES app_user(user_id),
  actor      text NOT NULL,          -- user | system | admin
  action     text NOT NULL,          -- send | approve | erase | connect_mailbox | revoke
  subject    text,
  trace_id   text,
  at         timestamptz NOT NULL DEFAULT now()
);
```

Append-only, no `DELETE` grant. It is also the evidence that an erasure request was
honoured, which is the point at which "we have an audit log" stops being paperwork.

**F14 retention.** §9.7's durations become a `work_item.kind='retain'` that runs nightly,
plus a line in §9.8's runbook. A retention policy nothing executes is a statement of
intent, and under DPDP that distinction is not academic.

### L9 — Document integrity (F16, F17, F18, F19)

**F16 — one milestone list.** Reconciled, absorbing the two `docs/14` phases that v3.0
dropped and the account layer this audit adds:

| | Milestone | Exit |
|---|---|---|
| M0 | Foundations | `/tick` advances work unattended for 72 h; **nightly backup green** |
| M1 | Data | 150k companies, ≥3 facts each, refreshed weekly |
| M2 | **Founder emails** | 100 real founders, six-status distribution in `eval/results/`, by provider |
| M3 | Retrieval | Recall@20 ≥ 0.80 on E1 |
| M4 | **Account layer** | sign-in, mailbox connect, revoke, per-user quota, RLS verified |
| M5 | **Profile intake** | E1 field-level F1 ≥ 0.90; corrections stale the right scores |
| M6 | Generation | 40 golden drafts pass with correct bindings |
| M7 | Review interface | 10 drafts reviewed end-to-end by someone who did not build it |
| M8 | Delivery | 20 sends to self-addresses, 0 duplicates, 0 uncertain; one-click unsubscribe works |
| M9 | **Replies** | a reply classified, a referral chained into a new warranted draft |
| M10 | Operate | 14 days unattended; four alerts; erasure endpoint with tombstones |

M4 moves early deliberately: every later table needs `user_id`, and retrofitting an owner
column across a live schema is the most expensive migration in this list.

**F17 — settle Groq vs Ollama.** §9.1 (L2895) and `PLAN.md` currently contradict each
other in the repo's two most-read files. Recommendation: **local Qwen2.5 via Ollama is
the default and documented path**; Groq is an opt-in accelerator the user enables with
their own free key. That makes the "no API keys needed" claim literally true rather than
true-with-an-asterisk, removes the hardest binding constraint in §9.2 (Groq's 200k
tokens/day → ~30 drafts/day, the tightest number in the cost model), and costs latency
rather than correctness. Constrained decoding (GBNF) is what makes a 7B sufficient here —
the usual reason to reach for a 70B is format compliance, and a grammar solves that for
free.

**F18 — three missing components.** C31 Dropzone (S1 cannot be built without it), C32
Field (label · control · hint · error — every form in L5 needs it), C33 Time range
(the send window). Each extends the system rather than adding a bespoke device, which is
§3.1's rule.

**F19 — API contract.** Appendix C gains:

```
POST   /auth/magic-link                 request sign-in
GET    /auth/callback                   establish session
GET    /me                              user, settings, mailboxes, quota
PATCH  /me/settings                     send window, signature, caps
POST   /mailbox/connect/{provider}      begin OAuth
DELETE /mailbox/{id}                    revoke at provider, then delete locally
GET    /threads?state=replied           S5
GET    /thread/{id}                     messages, classification, bindings
POST   /u/{token}                       one-click unsubscribe — no auth, no confirm
GET    /export                          DPDP portability: all of a user's data as JSON
```

---

## What is deliberately not fixed

Named so each omission reads as a decision:

- **Billing (F20).** No payment flow. The assignment has no commercial requirement and a
  payment integration would be the only paid dependency in the stack.
- **Team / multi-seat.** One user, one or more mailboxes. Teams change the permission
  model and nothing in the brief asks for them.
- **Mobile composition.** Phone is read-and-approve; drafting and editing stay desktop.
- **Fine-tuning.** §7.13's position is correct and unchanged — a frozen model that rejects
  a sentence can be pointed at, and a fine-tuned one that learned our own overclaiming
  cannot.
- **Account-enumeration endpoints for verification.** See `docs/21`.

---

## Where the blueprint is genuinely strong

Recorded because an audit that lists only faults misrepresents the document, and because
these are the properties every fix above is forbidden to break:

- The **bitemporal content-addressed fact ledger** (§7.3) — `fact_id` as content hash
  makes ingestion idempotent for free; retract-and-reassert makes the ledger an audit log;
  `valid_to` makes "is this still true?" a query rather than a hope.
- **Sentence→fact bindings as first-class data**, produced with the sentence, not after.
- **The gate stack's intellectual honesty.** G3 and G4 were specified, measured, found to
  *invert* with generator quality, and deleted. Deleting your own work on evidence is rare.
- **E0 refuting the document's own three-revision assumption** about dense retrieval and
  rare tokens, and saying so in the text.
- **Appendix F**, which marks a previous revision's invented number as invented.
- **The transactional outbox with a DB-enforced idempotency key** and `uncertain` as a
  real state requiring human adjudication.
- **`assert_sendable()` deny-by-default** as a control rather than a policy.
- **The CI design-system gate** (§6.6) — stylelint on colour literals is what makes
  §3.1 mechanical instead of aspirational.
- **Tiers, not ranks** (§5.2), justified by §8.4's finding that score differences below
  0.06 are not reproducible. A product decision with a measurement behind it.

---

## Summary

| Layer | State |
|---|---|
| Data, retrieval, generation, gates, evaluation | complete, partly measured, strong |
| Delivery mechanics | complete |
| Design system and component library | complete |
| Screens S1–S7 | specified; S1, S3, S5–S7 not built |
| **Account, mailbox, replies, consent, settings** | **specified in `docs/03`, `07`, `11`, `17`, `18` — dropped from BLUEPRINT v3.0** |
| Backup | **does not exist** |

Twenty gaps. Three are blocking (F0, F1, F2), one is urgent regardless of everything else
(F13, backup), and roughly half are restorations rather than new design. The distance
from "rigorous pipeline" to "complete product blueprint" is one reconciliation pass and
one new layer — not a rewrite.
