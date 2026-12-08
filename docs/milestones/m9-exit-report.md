# M9 — Replies: exit report

> **M9 · Replies** — a reply ingested, classified, and a **referral chained
> into a new warranted draft** · out-of-office correctly not counted
>
> — BLUEPRINT.md §10.2, quoted whole

**Verdict: every clause of §10.2's M9 row passes against a real database, and
two things it does not ask for are unrun and matter.** The drill's own report
is `eval/results/m9_20261208T063028Z.json`; it lists both unrun items as
`unrun` rather than rounding them into the pass.

`python -m tools.m9 drill` delivered three messages to a sent letter's thread
and the run reads, in full: the referral matched on `In-Reply-To`, classified
`referral` at 0.90, chained **Drill Founder 03 → Ananya Iyer** with a warrant
fact, and produced draft `81cfcf10` in `review`, `warranted: true`, bound to
that fact. The out-of-office matched the same thread, classified `auto_reply`
at 0.70 from its `Auto-Submitted` header, and changed nothing. A third message
addressed to the same mailbox but answering an id this system never generated
was **dropped unread and never stored**.

| §10.2's clause | Result |
| --- | --- |
| a reply ingested | **Passes** — matched on `In-Reply-To`, stored, idempotent on `provider_msg_id`. §2 |
| classified | **Passes** — nine classes, headers before any model, `classifier`/`confidence`/`classified_at` stored. §3 |
| a referral chained into a new **warranted** draft | **Passes** — the referral becomes a `was_referred_by` fact whose source is the reply, and that fact satisfies §7.9's gate ② on its own. §4 is the argument for why it should. |
| out-of-office correctly not counted | **Passes, in four independent places**, which is the only way a *not* can be asserted. §5 |
| — | **UNRUN: no mailbox was polled.** §0.4 forbids a credential here, so `users.history.list` has never been called against Gmail. §6 |
| — | **UNRUN: the classifier has no accuracy figure.** G23 is open; M9 makes the evaluation possible and claims no number. §7 |

**Nothing in this milestone read a mailbox.** `REPLY_INBOX` defaults to `bag`,
which reads `.eml` files from a directory and touches no network.
`REFERRAL_AUTOSEND` defaults false, so a chained referral ends at a draft in
`review` and the review interface stands between it and a send. What the work
exercises is the match, the privacy drop, the header rules, the classifier,
§11.4's action table, the referral chain, the warrant, the draft and §11.9's
numerator. What it does not exercise is Gmail's `historyId` cursor, and every
sentence that reports a number says so.

One migration, six modules under `api/margin/replies/`, one handler module,
five routes, `tools/m9.py`, and **173 tests across eight files** — 52 on the
classifier, 41 on the referral extractor and its chain, 19 on the routes, 15
each on the action table and the poll, 13 on the numbers, 12 on the thread
match, 6 on the warrant. The whole api suite is 1,238 tests and passes.

Three things up front.

1. **Seven real defects were found by running the loop end to end, and the first
   of them would have made the whole milestone a no-op in production: a sent
   letter's message id is stored bracketed and an inbound `In-Reply-To` is
   parsed unbracketed, so no real reply could ever have matched a real
   letter.** Every test passed throughout. The drill found it. §8.
2. **§10.2's vocabulary and Appendix B's did not agree, and the migration had
   to choose.** Appendix B (migration 0001) constrained
   `message.classification` to `positive, decline, later, referral,
   auto_reply, unsubscribe, unclear`; §11.4 names `interested, not_now,
   referral, wrong_person, rejection, auto_reply, unsubscribe`. §1.
3. **The referral is the milestone.** Everything else in M9 is plumbing that
   M8 made obvious; the one decision with consequences is that a colleague's
   sentence is allowed to be sufficient warrant for a letter. §4.

| Found | Severity | Where |
| --- | --- | --- |
| `outbox.rfc_message_id` is stored bracketed and an inbound `In-Reply-To` is parsed unbracketed | **no real reply could ever match a real sent letter — the entire loop was dead in production and every test passed** | §8.1 |
| `thread.store` wrote the sender's `Date` into `message.received_at` while outbound rows use `now()` | **a conversation was ordered by two clocks; a reply could sort above the letter it answered** | §8.2 |
| `stats.reply_rate` counted an unclassified inbound row as a reply | **the north star rose with poll latency** | §8.3 |
| `stats.threads`' optional `:state` filter was an uninferable parameter | a 500 on the unfiltered thread list — the common case | §8.4 |
| `re.IGNORECASE` on a whole trigger pattern let `[A-Z]` match lowercase | three realistic referrals extracted no name at all | §8.5 |
| `referral.extract` read the address only inside the evidence sentence | a founder's address, written down by a colleague one sentence later, was dropped | §8.6 |
| `stats.threads` counted referral events arriving at a person, not ones they made | **the only visible sign that a conversation paid off read 0 on exactly the conversations that paid off** | §8.7 |

---

## 1. Nine classes, and the two vocabularies that had to be reconciled

Migration 0001 wrote this CHECK, from Appendix B:

```
classification IN ('positive','decline','later','referral',
                   'auto_reply','unsubscribe','unclear')
```

§11.4, written later in the same document, names seven classes and a table of
what each one does:

> `interested` · `not_now` · `referral` · `wrong_person` · `rejection` ·
> `auto_reply` · `unsubscribe`

Three of the names are the same thing under different words, one class exists
in each list and not the other, and `wrong_person` — which §11.4 gives its own
row and its own action — had no value to store at all.

**§11.4 wins, and migration 0010 migrates the rows before swapping the
constraint.** Part XI is the later and more specific text, it is the one with
an action table attached, and `wrong_person` is not expressible in the older
vocabulary. The mapping is explicit in the migration rather than implied:

| 0001 | 0010 |
| --- | --- |
| `positive` | `interested` |
| `decline` | `rejection` |
| `later` | `not_now` |

Two values from neither list are kept, and both are abstentions rather than
classes:

- **`bounce`.** §7.10 already owns the bounce taxonomy and M8 shipped it. A
  DSN is not a reply, and a class for it is what lets §11.9's numerator
  exclude it by naming one constant instead of joining to `outbox`.
- **`unclear`.** The classifier must be able to say it could not read a
  message. Without the value the only honest alternative is a NULL, and a
  NULL cannot be distinguished from *not classified yet* — which is precisely
  the distinction §8.2's defect turned on.

So the shipped set is nine: §11.4's seven, plus two ways of declining to use
them. `classify.CLASSES`, the CHECK in migration 0010 and `actions.ACTIONS`
are all driven from the same tuple, and `tests/test_m9_actions.py` asserts the
three agree — because the failure mode here is not a wrong action, it is a
tenth class added in one place and not the others.

## 2. Ingested — and the part that matters is what is *not* ingested

`users.history.list` reports every change in the mailbox. The user's mail from
their accountant is in that list. So is their doctor's.

**The match is the privacy boundary, and it is the only writer.** `thread.match`
tries each id from `In-Reply-To` and then `References`, against `outbox`
(letters this system sent) and then `message`; for a delivery report it also
tries the original message id parsed out of the RFC 3464 parts. If none hits,
it returns `None`, and `thread.store` is never called. Nothing is written, no
body is read a second time, and the message is dropped unread.

There is deliberately **no subject-line fallback and no sender-address
fallback.** Either would make the system able to store a message that does not
answer a letter it sent, and both are the kind of convenience that turns an
outreach tool into a mail client with a copy of somebody's inbox. `POST
/replies/deliver` reports the drop as `202 {"matched": false}` with the reason,
so the boundary is visible from outside rather than inferred from an absence.

Idempotency is a partial unique index on `message.provider_msg_id`, and
`store` is `ON CONFLICT … DO NOTHING`. The poll advances its cursor **last**,
so a crash re-reads rather than skips; re-reading is free and skipping is a
reply the user never sees.

## 3. Classified — headers before any model, and one documented deviation

§11.4 describes a classifier over the reply's prose. M9 reads the **headers
first**, and that is a deviation stated here because it is a deviation:

RFC 3834 exists so that an automatic responder can say so. `Auto-Submitted:
auto-replied` is not a hint about the text, it is the sending system
declaring what it is. Asking a language model to infer from "I am out of the
office" what the message already states in a standard header is slower, costs
money, and is wrong more often. So `from_headers` runs first and no
configuration can skip it — the DSN content type, `X-Failed-Recipients`,
`Auto-Submitted`, `X-Autoreply`, `X-Auto-Response-Suppress` and `Precedence`,
in that order.

The prose classifier runs only when the headers abstain. It is `lexical` by
default: an ordered rule list, each rule a class, a weight and a set of
patterns. Two properties of it are worth the report:

- **`unsubscribe` is first and its patterns are generous.** §11.5's asymmetry:
  a missed opt-out is a legal and moral failure, and a false positive costs
  one lost conversation. The rule set is tuned accordingly, and `unsubscribe`
  is the one class that **bypasses the confidence floor** — the second
  documented deviation, for the same reason.
- **`interested` is deliberately narrow.** A polite acknowledgement is not a
  yes. §11.9's north star is replies per week, and a rule set that rewards
  optimism produces a metric that reads better than the product performs. The
  consequence is visible and intended: "Yes, let's talk." classifies as
  `unclear`, and a person resolves it through `POST
  /thread/{id}/classify`.

`classifier`, `confidence` and `classified_at` are stored on every row. That
is not telemetry — it is the only mechanism by which G23's evaluation set can
ever exist. §7.

## 4. The referral, the warrant, and the argument against it

This is the milestone.

§7.9's gate ② — the Don't-Send gate — refuses a draft without enough strong,
specific facts. A referred person fails it almost by definition: they were
named in an email, not found by a crawl, so the corpus holds one fact about
them and the ranker has no reason sentence to score. Under the ordinary path a
referral produces a person row, a queued `generate`, and a refusal.

**So the referral is written into the ledger as a fact.** `chain` writes, in
one transaction: the person, scoped to the referrer's company; two blocking
keys; an affiliation with the role hint or `'unknown'`; a `source` of kind
`first_party` whose URL is `margin:message:{id}` and whose body is the
referrer's own sentence; and a `was_referred_by` fact citing it. The address,
when the referrer wrote one down, becomes a `confirmed` `email_candidate` with
that same message as its evidence. Then the `generate` item, carrying
`warrant_fact_id`.

`evidence.select` gives that fact `WARRANT_RELEVANCE = 1.0`, marks it `strong`
without the specificity test, and — this is the load-bearing line — lets it
satisfy ② **alone**.

**The argument for it.** A colleague who knows both parties has stated in
writing that this contact should happen. That is the strongest evidence this
system will ever hold about a pairing, and it is the only fact in the ledger
authored by a human about this specific one. Scoring it through a ranker built
for public-web facts asks the wrong question of it.

**The argument against it, stated because it is real.** It is a single-fact
exemption to the gate that exists to stop single-fact letters, and the fact is
asserted by code that parsed a sentence with a regular expression. If
`extract` takes the wrong name, the system writes a person row, a fact about a
stranger, and a letter. Four things bound that, and none of them is the
regex being good:

1. **`extract` refuses rather than guesses.** No trigger, or no plausible name
   after one, and nothing is written — not a partial row, not a `work_item`.
   §8.4 and §8.5 are both failures *of that refusal being too strict*, which is
   the direction to fail in.
2. **`never_mention` still outranks the warrant.** A letter the sender would
   not have written is not improved by being warranted, and the forbidden fact
   never reaches the prompt.
3. **`REFERRAL_AUTOSEND` is false.** The chain ends in `review`. The whole of
   §6's review interface stands between a parsed sentence and a send, and the
   name on that draft was typed by somebody else, which is exactly when a
   person should look.
4. **The address guard.** An address is taken from outside the referral
   sentence only when a token of its local part matches the referred name
   (§8.5). A `confirmed` candidate is sendable without a probe, so the failure
   a looser rule would have is not a missing address — it is a letter
   addressed to one person and delivered to another.

`tests/test_m9_warrant.py` asserts all four halves of this, including that the
*same* fact without the warrant is refused, which is what makes the exemption a
decision rather than a loosening.

## 5. Out-of-office correctly not counted — asserted four times

A *not* cannot be asserted once. §11.4's property is that an automatic reply
must fail to be a reply in every place a reply is counted, so M9 makes each
place read the same constant and then checks all of them:

| Where it could have counted | Why it does not |
| --- | --- |
| the thread state | `on_auto_reply` writes **nothing**. The thread stays `open`, because the person has not answered yet and the next step is still theirs. |
| `outreach_event` | no row. An auto-reply is not an event in a relationship. |
| `suppression` | no row. An out-of-office is not an opt-out, and §11.5's list is for people who asked. |
| §11.9's numerator | `classify.NOT_ENGAGEMENT` is one constant, read by `stats.reply_rate`, and `auto_reply` is in it. |

`ACTIONS` is a dictionary keyed by class, so completeness is assertable rather
than hoped for, and `apply` raises on a class it does not know — a tenth class
added without an action fails loudly instead of silently doing nothing.

Two related decisions, both of which cut against making the number look
better:

- **`unclear` is also excluded**, and reported on its own. Nobody has
  established it is engagement. Reporting it separately means a rising
  `unclear` count reads as a classifier problem rather than as a falling reply
  rate.
- **`rejection` is engagement.** Somebody read the letter and answered it. A
  metric that counted only the good news is the metric §11.9 warns about.

And §8.6's threshold is honoured in the *shape* of the return value, not in a
comment: `rate` is `None` until 200 letters have been sent, with
`why_not_earned` attached. `0.0` would be a measurement; `None` is "not
earned yet", and a screen cannot render it as a headline by accident.

## 6. UNRUN — no mailbox has been polled

§0.4 forbids a credential in this repository. There is no Google OAuth client,
no refresh token, and no way to reach Gmail from a clean checkout. So:

- `REPLY_INBOX=bag` is the shipped default. It reads `.eml` files from a
  directory, and it is a supported configuration rather than a test hook —
  for the reason `SEND_TRANSPORT=record` is one.
- `tests/test_m9_poll.py` drives the poll handler against an injected client:
  the cursor, the first-poll-sets-and-reads-nothing rule, `Expired` resetting
  the cursor and admitting the gap, `Unavailable` backing off through
  `work.fail`, the per-id match-and-drop, and the cursor advancing last. Every
  one of those is a claim about **our** code's reaction to a provider's
  response.
- What is **not** established: that Gmail's `historyId` behaves as documented,
  that an expired cursor arrives as a 404 rather than something else, that
  `labelId=INBOX` filters what the docs say it filters, or that a real
  mailbox's volume fits `MAX_PER_POLL`.

`tools/m9.py drill` reports `poll_exercised: false` with this reason in its own
output. The first real mailbox will find something here, and the honest
position is to say which stage it will be in.

## 7. UNRUN — G23 is open, and M9 does not close it

G23 asks for the classifier to be evaluated against roughly 200 labelled
replies. There are no labelled replies, because until this milestone there was
nowhere to put one.

**What M9 adds is the possibility, not the number.** Every classified row
stores `classifier`, `confidence` and `classified_at`. `POST
/thread/{id}/classify` stores a person's correction with `classifier =
'human'` — and that detail is the point: a corrected row that still named the
model which got it wrong would poison the very set it is meant to create.
After a few hundred real replies, the evaluation set is a query.

**No accuracy figure is claimed anywhere.** `tests/test_m9_classify.py` has 52
tests and every one of them asserts a rule's behaviour on a chosen sentence,
which is a statement about the rules and not about real mail.

## 8. The seven defects

### 8.1 No reply could match any letter

**This is the defect the drill existed to find, and nothing else would have.**

`render.message_id` is `email.utils.make_msgid`, which returns `<x@y>` with the
angle brackets, and `outbox.mark_sent` stores that verbatim. It is right to:
the column holds the literal `Message-ID` header that went out, and an audit
record of what was sent should be what was sent.

`Inbound.reply_ids` strips the brackets. It is right to as well: RFC 5322
brackets delimit a message id and are not part of it, and every mail library
strips them.

Both sides correct, in two different spellings, compared with `=`. **A real
reply to a real letter matched nothing, every time.** The loop would have
silently dropped every reply as other people's mail — which is the branch
designed to be invisible, so there would have been no error to notice.

The whole suite passed. `tests/replies.a_sent_letter` wrote the bare form, so
both sides of every test agreed on a spelling production never produced, and
the fixture's own docstring claimed it wrote "exactly what `mark_sent` writes".
The first thing to see it was `tools/m9.py drill`, on rows `mark_sent` had
actually written: three messages delivered, three `matched: false`.

Fixed by comparing against both spellings rather than normalising the column —
a data migration would rewrite the record of what was literally sent,
`ix_message_rfc_message_id` stays usable with an `IN` and would not under
`btrim()`, and rows now exist in each form. The fixture was corrected to
bracket the id, and `test_the_id_matches_in_either_spelling` asserts both
directions.

### 8.2 A conversation ordered by two clocks

`thread.store` wrote the inbound message's `Date` header into
`message.received_at`. `mark_sent` writes `now()` for outbound rows. So one
column held a sender's clock and our own, and `conversation()` ordered by it.

A reply from a machine whose clock is five minutes fast sorts **above the
letter it answers**. The thread detail view then shows the answer before the
question, and §5.5's whole purpose — reading a reply against what was claimed —
is inverted.

Fixed in the product, not the test: the column keeps the meaning its name
states, our receipt. The `Date` header is reported by the poll and stored
nowhere. Found by `test_the_conversation_reads_in_order`, which was written to
assert the ordering and did.

### 8.3 The north star rose with poll latency

`reply_rate` excluded `NOT_ENGAGEMENT` and `unclear`, and counted everything
else. A row whose `classification` is NULL is a message that has been stored
and not yet read — the window between `thread.store` and the `reply` work item
— and it fell into "everything else".

So every unread reply was a reply. An out-of-office is an out-of-office whether
or not the classifier has got to it, and the metric moved with queue depth.
Fixed: the numerator excludes the unclassified, and `unclassified` is reported
as what it is, a queue depth.

### 8.4 A 500 on the unfiltered thread list

`stats.threads` filtered with `(:state IS NULL OR t.state = :state)`. With the
same placeholder on both sides of the `OR`, Postgres resolves `$n IS NULL`
before unifying the arms and refuses the statement: `could not determine data
type of parameter $2`. `GET /threads` with no filter — the common case, the
first request the screen makes — was a 500.

Fixed with an explicit `CAST(:state AS text)`, and the comment in `stats.py`
now says to cast **every** nullable filter parameter in that module without
exception, because the earlier comment confidently explained why this one did
not need it.

### 8.5 `re.IGNORECASE` made `[A-Z]` match lowercase

The referral triggers were compiled with `re.IGNORECASE` so that "Talk to" and
"talk to" both matched. The name group is `[A-Z][\w'’\-]{1,24}`, and under that
flag it matched lowercase too — so `_NAME` over-captured trailing words and
`_plausible_name` then rejected the result.

"speak with Rohan Mehta about this", "contact Priya instead" and "cc'ing Kavya
here" all extracted **nothing**. Fixed by moving case-insensitivity into inline
`(?i:…)` groups on the trigger words only.

### 8.6 An address one sentence away was dropped

`_sentence_around` ends the evidence span at the sentence boundary, which is
correct: §7.3's span should be the words that justify the referral. But the
address search ran over that span only, and the common real phrasing splits
the two — "talk to Ananya Iyer, she runs platform. Her address is ananya@…".

The address of a referred founder, written down by a colleague, went to M2's
waterfall instead of straight into the ledger. Fixed with a guarded second
pass over the whole message, described in §4's fourth bound: a token of the
local part must match the referred name, so a signature block, a CC'd third
party and a company inbox are all refused. `address_from` records which
reading produced the candidate, because `confirmed` means something slightly
different in each.

### 8.7 The referral count ran backwards

`stats.threads` returns a `referrals` number per conversation, and the thread
list is the only place a user would see that a reply turned into something.
It counted `outreach_event` rows where `e.person_id = t.person_id`.

`referral.chain` writes that event against the person who was **referred** —
rightly, because that is who the new edge points at. So the subquery counted
the *arriving* edge, and on the thread where somebody actually referred a
colleague it was always zero. The signal read 0 on precisely the conversations
it exists to mark.

Found by running `tools/m9.py threads` against the drill's own data: Drill
Founder 03 had referred Ananya Iyer a minute earlier and the row said
`referrals: 0`. The referrer is in the event payload, so that is what the
subquery joins on now, and `test_the_thread_list_counts_the_referrals_it_produced`
asserts both directions — because a fix the wrong way round passes
half of any test that only checks one row.

## 9. The one thing the drill needed that did not exist

`tools/m9.py drill` cannot start without a sent letter to answer, and a sent
letter cannot exist without a `mailbox` row — the warmup ladder, the
per-domain bucket, the sending domain and the poll cursor all hang off one.
§0.4 forbids a credential here, so `POST /mailbox/connect/gmail` cannot
complete, and both M8's drill and M9's were therefore unrunnable from a clean
checkout.

**`python -m tools.m4 connect-local` writes that row, and refuses to run
anywhere the grant could be used.** It stores a placeholder string sealed by
the same `crypto.seal` as a real token, and it checks two conditions first:
`SEND_TRANSPORT` must not be `gmail` and `REPLY_INBOX` must not be `gmail`.
With `record` and `bag`, nothing will ever present the placeholder to a
provider, and if the guards were ever defeated the string would fail loudly
rather than quietly — which is the behaviour to want. The refusal is what makes
the command safe, so it is enforced in code and not left to the operator
remembering. It is not a mock: a real row, under the real unique constraint,
starting on day 1 of the real ladder, and `tools/m4.py mailboxes` labels it
`local placeholder`.

**M8's drill fixture also had to grow a company.** `_seed_recipient` created a
founder with no affiliation, on the stated grounds that the drill is about the
send path and a fact ledger would be measuring M1. The grounds are right and
an affiliation is not a fact — but §11.4 scopes a referral to the company the
referrer is at, so `referral.chain` correctly refused to write a referred
person with nowhere to attach them, and M9's first drill run classified a
referral and chained nothing. The fault was the fixture's premise: this corpus
cannot produce a founder affiliated with nothing, because every person in it
arrives through a company.

## 10. What M9 changed outside its own package

- **§9.7 gained a retention rule.** `message.body_text` is now nulled at 730
  days, like the other bodies. M9 is the first milestone to store inbound
  prose, so §9.7's table had to grow a row; it is argued in
  `handlers/retain.py` rather than added quietly.
- **`was_referred_by` is in `facts.MULTI_VALUED`**, and it is the first
  predicate in that set whose source is not the public web. Two colleagues can
  refer the same person and both referrals are true; `most_recent` is its
  survivorship rule.
- **Three work kinds, three priorities.** `poll` and `reply` at 2 (a reply the
  user has not seen is the most time-sensitive thing in the queue), `resurface`
  at 4. `poll` and `reply` are `USER_SCOPED`; `resurface` is not, and
  `work.py` says why.
- **A five-minute poll cadence**, bucketed so that two ticks in the same
  minute enqueue one item, and a nightly `resurface` at 20:10 UTC.
- **Five routes**, declared in Appendix C rather than left as implementation
  detail: `GET /threads`, `GET /thread/{id}`, `GET /replies/graph`, `POST
  /thread/{id}/classify`, `POST /replies/deliver`. The first three are the
  user's and are RLS-scoped; the last is the operator's, on `/tick`'s bearer
  token, because a reply arrives from an MTA.

## 11. What is specified and still not built

- **S5's thread view.** The data is here and nothing renders it. `GET
  /threads`, `GET /thread/{id}` and `GET /replies/graph` are the routes it
  would read, and the referral graph in particular is an asset with no
  picture of it.
- **The referral graph as a graph.** `stats.graph` returns edges with both
  endpoints named. §11.4 says "the graph is the asset; the list is not", and
  what ships is a list of edges.
- **A real `resurface` policy.** A snoozed thread returns to `open` after 90
  days with a `resurfaced` edge, and nothing composes a follow-up. §11.4's
  "check back in Q3" means the user does the checking.
