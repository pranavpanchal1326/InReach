# M1 — Data: exit report

> M1 Data — 150k companies, ≥3 facts each, refreshed weekly · DPIIT, YC, MCA
> stream filter, RSS with watermarks · ER with `er_decision` and a review queue
>
> — BLUEPRINT.md §10.2

**Verdict: everything §10.2 asks for is built and runs, three of the five exit
tests pass unconditionally, and two pass only with a limit stated in full.**
§10.3 had reduced M1 to "DPIIT + YC + RSS" and listed the full MCA import as
specified-but-not-built. MCA is in: not the full import, which ADR-0003 prices
at about 53 days of polling, but the stream filter §10.3 itself names as the
mitigation for exceeding the free tier.

The two limits, up front rather than in a footnote:

1. **The 150,000-company figure is a synthetic corpus. The four live sources
   yield 1,091.** Those numbers answer different questions — one is whether the
   pipeline holds at that size, the other is what the registries give today —
   and they are never added, here or in the tool that produces them.
2. **Two of the four sources are not refreshed weekly, and cannot be.** MCA
   serves 10 rows a page, which prices a full refresh at about 53 days; DPIIT
   publishes no machine-readable list, so its refresh rate is the rate at which
   a person supplies a file. Both are measured in ADR-0003.

Two further constraints fall out of the measurements rather than the criteria:
the 150,000-company corpus is **625.7 MB against a 500 MB free tier** before
the resolver stores anything, and §7.5's review band turns out to be reachable
only through a domain match or a shared founder — so a duplicate known by name
and city alone is rejected by arithmetic.

What follows is what was built, what was measured, and what the measurement
does not cover. Six findings changed the code rather than the report, and they
are the parts worth reading:

| Found | Where |
| --- | --- |
| A `robots.txt` matcher that permitted a path the site disallows | Exit test 1 |
| A conflict between two sources resolved by a hash | Exit test 2 |
| A legal suffix generating the blocking key it should have been removed before | Finding |
| §7.5's decisive signal is unreachable, and correctly so | Exit test 3 |
| A source's authority decided by its transport | Exit test 4 |
| A resolve pass overrunning its budget by an order of magnitude | Exit test 5 |

Each sits in the section that makes the claim it affects, with the measurement
that found it.

Date: 2026-12-07. Postgres 16 with `pgvector`, `ltree`, `pg_trgm`.

---

## 0 — One gap had to close first, and one closed on the way

§10.2's M1 row assumes the Indian registries can be downloaded. Appendix F
listed G4 (careers-page extraction undesigned) as **blocking M1**. Neither
assumption survived contact, and both are now decisions on the record rather
than absences.

| | Decision | Record |
| --- | --- | --- |
| G26 | What the registries actually serve, endpoint by endpoint. The portal is `Disallow: /` and is never fetched; MCA is a 10-row page, not a bulk file; DPIIT publishes no machine-readable list; turnover is **absent rather than approximated**. | [ADR-0003](../adr/0003-registry-access-and-the-eligibility-proxy.md) |
| G4 | Careers-page extraction runs *behind* M2's ranking, for the companies it surfaces — not ahead of it, across the corpus. | [ADR-0004](../adr/0004-careers-page-extraction-is-demand-driven.md) |

ADR-0003's reasoning in one line: `www.data.gov.in/robots.txt` is `Disallow: /`
for every agent, so the portal is never crawled; `api.data.gov.in` carries no
`robots.txt` and serves MCA master data, which measured at 10 rows a page and
about 2 s a page with the published sample key. That is 2.3 M rows at roughly
53 days of continuous polling — which is not a bulk path, and is why the stream
filter is the design and not a compromise.

ADR-0004's reasoning in one line: the politeness budget allows about 2,900
fetches a day across the whole corpus, a careers page yields a usable opening
only sometimes, and an opening decays in weeks — so extraction ahead of demand
spends the entire budget producing facts that expire before anything reads them.

---

## Exit test 1 — four sources, with watermarks

**What was built.** `api/margin/ingest/` — a fetch-and-land path shared by four
adapters, each declaring a `SourceSpec` the scheduler reads:

| Adapter | Kind | Tier | What it lands |
| --- | --- | --- | --- |
| `dpiit.py` | `operator_file` | registry | DPIIT recognition, from a file an operator supplies — ADR-0003 |
| `yc.py` | `json_api` | aggregator | YC batch, status, website, one-line description |
| `mca.py` | `json_api` | aggregator | the MCA master-data stream, filtered — CIN, status, office, activity, capital, last return |
| `rss.py` | `rss` | press | funding rounds and news, from three measured-working feeds |

**Measured, against the live sources** (not fixtures):

```
source kind     companies   live facts   retracted
registry_api          839        8,188         232     MCA master data
json_api              232        2,286           0     the YC index
rss                    22           43           0     three funding feeds
                    -----
real companies      1,091
```

The MCA run read 987 rows over 99 pages of 10 in 202 s and kept 839 companies.
That filter is ADR-0003's eligibility proxy doing its work: `PTC`/`OPC` class, a
ten-year incorporation window, and a live status. The three conditions are the
ones the register can actually answer; the fourth that §10.2 implies —
turnover — it cannot, and paid-up capital is not revenue, so no fact asserts it.

**The 232 retracted facts are survivorship running on real data**, not an
error: the MCA stream describes one company on more than one page, the values
differ, and §7.3's rules retracted the losers rather than overwriting them.
They are spread over six predicates — `paidup_capital` 29, `principal_activity`
28, `located_in` 23, `focus_sector` 22, `last_filed_annual_return` 19,
`registered_in_state` 1 — and all 232 are still in the table with a timestamp,
because a retraction adds rather than removes.

RSS landed 20 `raised_round` and 23 `in_the_news` facts. Twenty of its 22
companies exist *only* because a funding story named them; the news items
attached to companies the register already knew, which is `corpus.find_by_name`
refusing to invent an entity from a headline. In the collection run two outlets
reported the same round and the rounded week key made the second arrival the
same claim rather than a second one.

RSS's two collapsed duplicates are the week-key in doc 04 earning its place:
Inc42 and Entrackr reported the same round, and the content-addressed
`fact_id` plus a rounded week key made the second arrival the same row rather
than a second claim.

**What the measurement does not cover.** DPIIT has never run against a real
file, because no machine-readable recognised-startup list exists to supply one
(ADR-0003). The adapter is tested against a fixture and a hand-made file; its
first real input will be an operator's download.

### The `robots.txt` matcher permitted a path the site disallows

This was found by a test written to confirm the opposite, and it is the one
defect in M1 with a live consequence.

`urllib.robotparser` implements the 1996 draft, in which the **first** matching
rule wins. RFC 9309 §2.2.2 requires the **longest** match to win, with `Allow`
breaking a tie. Inc42's real `robots.txt` opens with `Allow: /` and lists
`Disallow: /wp-admin/` below it — so under first-match semantics the standard
library reported that we were permitted to fetch a path the site disallows.

`Policy.allows` is now written out against the RFC and verified on eight of its
examples, including `$` anchoring and prefix-vs-directory precedence.
`Crawl-delay` is still read through the stdlib parser, which is the one thing it
is reliable for, because RFC 9309 does not define it.

---

## Exit test 2 — the fact ledger

**What was built.** `api/margin/facts.py` — §7.3's ledger, with nothing updated
except `retracted_at`:

- `fact_id = sha256(predicate|subject|object|source_url)`, so the same claim
  from the same source is the same row however many times it is read. This is
  what makes a re-ingest free and a backfill idempotent.
- Bitemporal: `valid_from`/`valid_to` for when the claim was true in the world,
  `asserted_at`/`retracted_at` for when we believed it.
- Every fact carries the `evidence_span` it was derived from, and the RSS
  grammar reads the **headline only** because of it: every part of the object
  has to be derivable from the stored span, and an object assembled from
  article prose that the span does not contain is not evidence.
- Survivorship per predicate, from `survivorship_rule` — 24 rows seeded by
  migration 0002, one per predicate the module can emit, checked in CI rather
  than discovered by a conflict in production.

### A conflict was being resolved by a hash

`has_status` is a `most_recent` predicate, and three adapters emit it at two
different tiers — DPIIT at `registry`, MCA and YC at `aggregator`. Two sources
that disagree with the same `valid_from`, read in the same tick, are equally
recent, and the ranking then fell through to `fact_id`: the hash of the claim's
own bytes. Deterministic, and arbitrary in every sense that matters. §7.3 calls
a conflict "resolved per field and recorded, never a silent overwrite"; a
winner with no reason for winning is that overwrite.

It surfaced as a test that passed or failed with the random seed, because the
subject's `uuid4` is one of the four parts the hash feeds on. `pytest-randomly`
found it; a fixed test order would have hidden it indefinitely.

`facts.DEFAULT_TIER_ORDER` now breaks the tie — registry, company_site,
aggregator, press, unknown, the most common order among the seeded rules — and
is applied as the last tiebreak in all three strategies, before `fact_id`.
Among claims a strategy cannot separate, the better-sourced one wins.

---

## Finding — a legal suffix was generating the blocking key

This is the finding worth the most, because nothing failed. Every test passed,
the sweep completed, and the numbers were quietly wrong.

`norm_name` removes a statutory suffix so that "JODO EDUCATION SERVICES PRIVATE
LIMITED" and "Jodo Education Services Pvt. Ltd." reach one string. It removes a
*trailing* suffix, and the MCA register does not always leave one: filers lose
the space. Measured over the 1,091 companies read from the API, **324 carry a
run-together statutory suffix**:

```
companylimited    135
producercompany    96
privatelimited     93
```

`norm_name` left `companylimited` intact, and `trigram_bands` hashes the
normalised name — so the suffix contributed the trigrams the blocking key was
then built from. The band-0 MinHash picked `imi`, out of l**imi**ted, for
**198 of 879 companies**: 22% of the corpus in one block, against a
`BLOCK_CAP` of 200. The suffix was generating the key it was supposed to be
removed before.

The repair went through two wrong answers before the right one, and both are
instructive:

1. **A naive glued strip corrupts real names.** `eco`, `nico` and `anemco` end
   in "co"; `sirsa` and `dhimsa` in "sa"; `vizag` in "ag" — all live rows in
   the same register. The rule therefore fires only on suffixes of seven
   characters or more, and only when it leaves at least three characters
   behind, which is also what keeps "unlimited" from becoming "un".
2. **A residue floor must not apply to a whole-token match.** Refusing
   `privatelimited` for leaving nothing behind made the shorter `limited` match
   instead, which left a dangling "private" — exactly the failure `_SUFFIXES`'
   longest-first ordering exists to prevent, reintroduced through the new path.
   A residue of zero is the unambiguous case and is allowed.

With both right, the glued and spaced spellings of a name converge, and the
dominant block moved rather than vanished: `tg:imi` (198) became `tg:uce`
(**206** — now *over* the cap), out of prod**uce**r. Which exposed the real
cause.

### "Producer Company" is a statutory class, not a name

Chapter XXIA of the Companies Act 2013 (§378A–378ZU, inserted by the Companies
(Amendment) Act 2020, previously Part IXA of the 1956 Act) requires the words
"Producer Company" at the end of such a company's name. It is a legal form
exactly like "Private Limited", and this register is full of them: leaving it in
put **275 of 879** companies on the token "producer".

Adding it to `_SUFFIXES` is the same argument as "private limited", for the same
reason, on a class that happens to dominate this corpus.

**Measured, over the 1,091 real companies, after both fixes:**

| Key | Blocks | Largest | Over cap |
| --- | --- | --- | --- |
| `cin:` | 879 | 1 | 0 |
| `dom:` | 283 | 1 | 0 |
| `ph:` | 1,089 | 2 | 0 |
| `tok:` | 964 | 37 | 0 |
| `tg:` | 765 | **149** | 0 |
| `yc:` | 232 | 1 | 0 |

No block exceeds the cap. `tg:far` at 149 is the residue, and it is not a
defect: "farmers" and "farmer" are genuinely shared words in the names of a
register full of Farmer Producer Companies, and a blocking key that groups them
is a blocking key doing its job.

`norm_name` stays idempotent — checked over all 1,091 — and no name is emptied
or reduced below four characters except `QUA`, which was three to begin with.

### Fixing it was inert until the keys could be rebuilt

`land_many` writes blocking keys with `ON CONFLICT DO NOTHING`, which makes
`entity_block` append-only. That is right for landing the same company twice
and wrong the first time `normalize` changes: the old keys stay. `tg:imi` was
still in the table with its 198 members after the fix, and a stale key is not a
harmless extra — a block over `BLOCK_CAP` is **skipped whole**, so a dead key
costs recall on the live keys beside it.

`corpus.reblock` recomputes the derived keys and deletes the ones that no longer
apply, scoped to the five prefixes it can derive from the `company` row
(`cin: dom: ph: tok: tg:`) so that a source-native key survives — all 232 `yc:`
slugs are still there, and only a re-ingest of YC could have put them back.
It is resumable by `entity_id` and exposed as `tools/m1.py reblock`.

Measured on the real corpus: **684 keys removed, 512 added, 1,091 companies,
9.1 s**, largest block 198 → 149, over-cap blocks 0 → 0. A second pass removes
and adds nothing.

It is an operator command rather than an automatic rebuild because it rewrites
every company's keys, and that is a decision somebody should make on purpose.
The cost of that choice is that it can be forgotten; Appendix F G27 is the
reminder.

---

## Exit test 3 — ER with `er_decision` and a review queue

**What was built.** `api/margin/er.py` — §7.5's scorer, with every pair kept:

- **Blocking** on six keys, cheapest first, capped at 200 members a block. A
  block over the cap is skipped, counted, and reported as a recall limit rather
  than silently dropped.
- **Seven weighted signals**, `WEIGHTS` exactly as §7.5's table, pinned by a
  test. `signals` stores the **raw measurement** beside the weighted
  contribution, because §7.5's justification for keeping every pair is
  re-weighting, and re-weighting from a stored total is not possible.
- **Three bands**: ≥0.90 auto-merge, 0.55–0.90 review, below rejected. All
  three write an `er_decision` row. Nothing is discarded.
- **Reversible merges**, through `entity_canonical` — a recursive view with a
  depth bound. A merge is an *assertion resolved at read time*, never an edit:
  no fact is ever re-pointed at a new subject, which is what makes a split free
  and keeps `fact_id` stable. Re-pointing would change the content hash and
  duplicate the ledger on the next re-ingest.
- **A review queue** — `GET /er/review`, `POST /er/review/{pair_id}` — which
  requires `decided_by` and takes only `human_merge` or `human_split`. An
  unattributed label is not training data; it is a row whose provenance was
  lost when it was created.

**Measured, over the 1,091 real companies:**

```
23,162 pairs scored      0 auto-merged      0 pending      23,162 rejected
21,664 vetoed on a conflicting CIN
     0 blocks skipped                              sweep complete in 36.3 s
```

Before the normalisation fixes the same sweep scored **47,005** pairs in 74 s and
reached the same verdict. Better keys halved the work and changed no answer —
which is the expected shape of a blocking fix, and worth stating because the
opposite would have meant the old keys were finding something.

### §7.5's decisive signal is unreachable, and that is correct

§7.5 weights a CIN match at 1.00 and calls it decisive. Between two company
rows it cannot happen. `ix_company_cin` is a partial **unique** index — "CIN is
the registrar's identifier. Where we have it, it is unique" — and `land_many`
resolves on CIN before it inserts anything. A CIN duplicate is prevented a
layer below the resolver, which is a stronger guarantee than resolving it.

So of the two things a CIN can do in `score_pair`, only the **conflicting**-CIN
veto is reachable from real data. That is the whole explanation for 21,664
vetoes and no CIN-driven merge, and it is why the scale harness has no "same
CIN" grade: the first version tried to plant that pair and died on the unique
violation, which was the schema being right. Both facts are now pinned by
tests, because a weight table that says otherwise will invite the question
again. Appendix F G28 records that §7.5's prose should say so.

### The veto has not yet been needed, and the measurement says so

A safeguard nobody has exercised is a safeguard nobody has measured, so the
20,000-pair sample was re-scored with the CIN removed from both sides to see
what the veto is actually preventing. Every pair would have been rejected
anyway:

```
score 0.0   9,964      0.1   9,157      0.2   867      0.3   12     max 0.30
```

**The veto is doing no work on this corpus.** The case it exists for — sibling
entities of one group sharing name, city, year and domain — is not present in
the MCA sample. It is kept because the case is real and the cost is one
comparison, but it is a safeguard awaiting its first load, not a load-bearing
part of the 21,664 figure. Reporting it as the latter would have been the
easiest overstatement in this document to make.

### A discrepancy left unresolved on purpose

§7.5's prose calls a domain match "decisive with any second signal". Its own
table weights `domain` at 0.60 and an identical name at 0.25, and 0.85 is below
the 0.90 auto-merge line — so the prose and the table disagree, and the table is
the normative part. `er.WEIGHTS` implements the table; the arithmetic is pinned
as a test so the disagreement cannot be resolved by accident.

Fixing it means either `domain` → 0.65 or the threshold → 0.85. That choice
should be made by whoever reads the first real score distribution, and this
corpus does not produce one: there are no domain-plus-name pairs in it at all.
Guessing now would be choosing a threshold from arithmetic rather than from
data. Appendix F G29.

### The review queue is reachable only through a domain or a founder

This follows from §7.5's own table, and it is worth stating as a number because
it decides what the review queue is *for*. Taking the weights and assuming a
**perfect** name match:

| Evidence shared by two rows | Highest reachable score | Band |
| --- | --- | --- |
| name only | 0.25 | rejected |
| name + city + incorporation year | 0.45 | rejected |
| name + city + year + sector | 0.50 | rejected |
| …and a shared founder | 0.70 | **review** |
| …and a matching domain | 1.00 | **auto-merge** |

So a duplicate that shares nothing but its name, its city and its founding year
is rejected by **arithmetic**, not by evidence: 0.45 cannot reach 0.55 however
good the name match is. The review band needs `domain` (0.60) or `founders`
(0.20) to be reachable at all.

That is a defensible design — a human's time is the scarcest thing in the
system, and queueing every name-and-city coincidence in a register of 2.3 M
companies would spend it badly. But it has a consequence that should be said
out loud rather than discovered later: **a press mention that gives a name and
a city, and no domain and no founder, cannot be resolved against the register
by this scorer.** That is the commonest shape of an RSS item. Closing it needs
either person-level ER, so `founders` can fire (Appendix F G7, open), or a
re-weighting — and the planted-duplicate grades below are chosen so that this
shows up as a measured zero rather than as an absence.

---

## Exit test 4 — refreshed weekly, and two sources that are not

**What was built.** `margin/schedule.py` derives the ingest cadences from the
source registry rather than from a list, so a new adapter is scheduled by
existing it. Each source carries a watermark (`ingest_watermark`) holding its
cursor, its failure count and its backoff, and `due()` offsets the sources from
each other so four of them do not wake in the same tick.

**Measured, from the registry:**

| Source | Cadence | Freshness SLA |
| --- | --- | --- |
| `rss_funding` | 1 h | — |
| `yc` | 24 h | — |
| `mca` | 30 d | 45 d |
| `dpiit` | 30 d | 45 d |

**Two of the four are not refreshed weekly, and the exit test says they should
be.** This is a deviation, not an oversight, and the measurement is the reason:

- **MCA** serves 10 rows a page at about 2 s a page (ADR-0003). The full
  register is 2.3 M rows — roughly 53 days of continuous polling. A weekly
  *full* refresh is not available at any cadence setting; what is available is
  a watermarked stream that advances a little each month, which is what the
  30-day cadence drives. Setting it to 7 days would not refresh the register
  weekly, it would just poll a stream four times as often.
- **DPIIT** has no machine-readable list at all, so its refresh rate is the
  rate at which a human supplies a file. Scheduling it weekly would schedule a
  human weekly, and `runnable` is `False` without the file, so a weekly
  cadence would produce a weekly skip.

The sources that *can* be refreshed weekly are refreshed far more often than
weekly. The honest statement of this exit test is therefore: **the mechanism is
built and runs, two sources exceed the requirement, and two cannot meet it for
reasons measured in ADR-0003.**

### A source's tier was being decided by its transport

`SOURCE_TIER` maps a source kind to one of §7.3's authority tiers, and it did it
by proxy for transport — which works until two sources share a transport and not
an authority. MCA master data and the YC index are both JSON over HTTPS. One is
the register; one is a list somebody else keeps. Both were `json_api`, so both
were tiered `aggregator`.

`incorporated_on`, `registered_as`, `principal_activity`, `registered_office`
and `registered_in_state` are all `highest_tier` with `registry` first. Filing
the register as an aggregator meant the register could not outrank an
aggregator on any of them — the survivorship rule was correct and the input to
it was wrong.

There is now a `registry_api` kind, tiered `registry`, and MCA records it. The
99 source rows already landed were re-tiered in place. No live fact changed
value, because no company in this corpus is described by two sources at once
yet: the resolver merged nothing, so no subject has a contested predicate. The
bug would have surfaced on the first merge, which is a bad place to find it.

---

## What the ledger costs, measured per row

Taken after `VACUUM FULL`, because the first attempt at this measurement read
26.9 MB for `er_decision` and that was dead tuples from a delete:

| Table | Bytes/row |
| --- | --- |
| `company` | 683 |
| `fact` | 609 |
| `er_decision` | 506 |
| `entity` | 240 |
| `entity_block` | 132 |

`er_decision` at 506 B/row is the number that governs how far §7.5's "keep
every pair" can be taken, and it is why the scale section below reports pairs
scored as a storage figure and not only as a count.

---

## Exit test 5 — 150,000 companies with ≥3 facts each

**This is the test that passes on a synthetic corpus, and the number must not
be read as anything else.** Four live sources yield **1,091** companies. The
150,000 figure is a corpus this repository generated, and what it demonstrates
is that the pipeline — landing, blocking, the ledger, the resolver — holds at
that size. `tools/m1.py exit-test` reports the two figures on separate lines and
has no field that adds them, which is deliberate: a single "measured" number
there would be the sum, and the sum is the one figure that would let generated
rows stand in for found ones.

**Measured, `tools/m1.py scale --companies 150000 --duplicates 2000`:**

```
150,000 companies created          600,000 facts        890,226 blocking keys
  2,000 planted duplicate pairs    755 s                four facts per company
```

Four predicates a company, so every synthetic company clears §10.2's bar of
three on its own evidence, the same way a registry row does. The planted pairs
are in addition: 2,000 second arrivals of companies already in the corpus,
divided equally between three grades of evidence.

### The corpus does not fit the tier the project assumes

```
database total        625.7 MB        free-tier ceiling   500 MB
  fact                344.6 MB        574 B/row
  entity_block        134.0 MB        158 B/row
  company              92.4 MB
  entity               29.9 MB
```

**625.7 MB before the resolver has scored a single pair**, against the 500 MB
the tool reports as the Supabase free-tier ceiling — and `er_decision` grows on
top of that at 506 B/row for every pair §7.5 says to keep.

**§10.3 predicted this.** Its risk table lists "Supabase 500 MB exceeded" at
medium likelihood and high impact, with `halfvec`, the MCA stream filter and a
retention policy as the mitigations. The measurement confirms the risk at
150,000 companies and locates it precisely: it is `fact` at 344.6 MB, not
vectors and not `er_decision`. Four facts a company is 600,000 rows, and §10.2's
"≥3 facts each" is a floor rather than a target — the number only goes up.

Two of the three named mitigations are already in place, and neither helps
here: `halfvec` is storing nothing yet (embeddings are M3), and the MCA stream
filter is precisely why the *real* corpus is 1,091 companies rather than
150,000. The third, retention, is the one with headroom left.

So the choice this forces is between a paid tier, a corpus smaller than
150,000, and storing rejected pairs more cheaply than their full signal JSONB.
The last of those changes §7.5's re-weighting contract, which is why it is
recorded as Appendix F G30 rather than done quietly here. §10.2 asked for
150,000 companies and §12 assumed the free tier; the two assumptions have now
met, and the arithmetic says they do not both hold.

### Postgres died mid-measurement, and the committed data was intact

Worth one line because it was an unplanned durability test. `margin-pg` exited
255 while a second project's containers started on the same machine, about
seven minutes after the load finished. On restart: 153,091 companies, 615,417
facts, 903,793 blocking keys — the load's own reported totals plus the real
corpus, with nothing missing. The load commits per batch of 1,000, so a crash
costs at most one batch, and this one landed between batches.

### Blocking at 150,000, key by key

```
key   blocks    largest   members   over cap   members in      pairs under
                                                over-cap        the cap
cin  150,839          1   150,839          0            0                0
dom  150,283          1   150,283          0            0                0
ph    74,690         29   153,091          0            0          192,974
tg     1,568     12,927   296,290        310      260,269        1,728,775
tok    7,592         37   153,058          0            0        1,795,079
yc       232          1       232          0            0                0
                                                        candidate pairs
                                                        under cap: 3,716,828
```

Three things in that table are worth reading carefully.

**`cin:` and `dom:` are entirely singletons — 301,122 blocks, every one of size
1, zero pairs.** This is the CIN finding above appearing as data rather than
as an argument: `land_many` resolves on CIN and on domain before inserting, and
`ix_company_cin` is unique, so a shared identifier cannot survive to blocking
time. The two strongest keys in §7.5's list produce no candidate pairs at all,
because the duplicates they would catch were prevented.

**`tg:` degenerates: 310 blocks over the cap, holding 260,269 of its 296,290
memberships — 88%.** The resolver skips an over-cap block whole, so at this
size the trigram band contributes almost nothing, and it reports that as a
counted limit rather than losing it silently.

**I cannot cleanly separate how much of that is the resolver's problem and how
much is the generator's**, and the honest answer is that it is mostly the
generator's. The synthetic names are drawn from 6,144 composed heads against
**30 real tail words**, so "Technologies" appears in roughly one name in thirty
and `tec` is the band-0 minimum for 12,927 of them. Real company names are far
more diverse in their second word: on the 1,091 real companies, after the
normalisation fixes, `tg:` had a largest block of 149 and **zero** over the cap. The 150,000
figure is therefore an upper bound on how bad trigram blocking gets, not a
measurement of how bad it is. Measuring it properly needs 150,000 real names,
which ADR-0003 says take about 53 days to fetch.

**`tok:` and `ph:` behave**, with largest blocks of 37 and 29 and nothing over
the cap, and between them they supply 1.99 M of the 3.7 M candidate pairs. The
cheap keys are carrying the sweep.

### A resolve pass could overrun its budget by an order of magnitude

Found by reading the sweep code to explain why a measurement with a 60-second
deadline was still running after twenty minutes.

`er.resolve` took its deadline seriously but checked it in the wrong unit. It
processed blocks in sub-batches of **200 blocks** and tested the clock once
before each, so the granule between two checks was however much work 200
blocks happened to be. On the real 1,091-company corpus that is small. On the
150,000-company corpus, 200 `tok:` blocks of up to 37 members is **133,200
pairs** — minutes of scoring. A pass given 25 seconds by
`handlers.data.RESOLVE_SECONDS` would return when it was finished, not when its
budget ran out, and the `expired` flag it returned would say the budget had not
expired.

That is a direct violation of §7.2's one real promise: *a tick returns inside
its budget whether or not the queue is empty*. M0's exit test measured that
promise for the queue; this is the first handler whose per-item cost grows with
the corpus, and it broke it.

A block count is not a unit of work. The granule is now bounded by **pair
count** — `er.PAIRS_PER_GRANULE = 2_000`, about ten seconds at the rate
measured below — which bounds the overrun to one granule's worth whatever the
blocks look like. A block over the cap contributes nothing to the estimate
because it is skipped rather than scored, and a single block larger than the
granule is still processed whole rather than split, because a block is the unit
the cursor advances over and half a block cannot be resumed.

### What a sweep costs at 150,000, and what a full one would cost

Measured per block-key region, with the cursor positioned at each one. A sweep
from the start would spend its whole budget on the 301,122 singleton
`cin:`/`dom:` blocks, which contribute no pairs by construction, so measuring
"a pass" from the beginning would have measured nothing.

```
region                     pairs   elapsed   pairs/s   budget expired
tok: (200 blocks)          1,950      4.8 s       409   yes, after one granule
tg:  (400 blocks)          4,288      7.6 s       562   yes
tg:  at an over-cap block    781      1.6 s       488   yes
```

The granule bound holds: the `tok:` pass scored 1,950 pairs against a
`PAIRS_PER_GRANULE` of 2,000 and then stopped and said so. Positioned at
`tg:tea`, 40 blocks in, the pass **skipped 4 blocks holding 16,104 entities**
and reported both numbers — which is the behaviour that matters about the cap.
A resolver that silently dropped those would look identical in every other
figure in this report.

**A full sweep, extrapolated** — and labelled as extrapolation, because it was
not run: 3,716,828 candidate pairs at the measured ~500 pairs/s is about **two
hours**, and at 506 B a decision about **1.8 GB** in `er_decision` alone. On
top of a database already at 625.7 MB against a 500 MB tier. That is the
practical content of §7.5's "keep every pair": it is affordable on the real
1,091-company corpus, where the whole sweep is 23,162 pairs and 36 seconds, and
it is not affordable at the milestone's target size without a paid tier.

One honest caveat on the storage figure: `er_decision` measured 506 B/row after
`VACUUM FULL` on the real corpus, and **1,035 B/row as written here**, because
fresh index and TOAST growth has not been compacted and `signals` now carries
the `blocked_on` key list. The smaller number is the steady state; the larger
is what the disk does during a sweep. Neither changes the conclusion.

### Planted-duplicate recall, with blocking and scoring measured apart

2,000 duplicates were planted with known answers, divided between three grades
of evidence. The grades are the measurement: a single recall number averages
the easy case with the hard one and hides which of them failed.

Recall is reported as **two** numbers per grade, because a duplicate can be
lost in two different places and one figure cannot say which:

- **blocking recall** — does the pair share a block the resolver would actually
  read? Measured from shared under-cap blocks, directly, not inferred from
  `er_decision`. An over-cap block counts for nothing: `er.resolve` skips it
  whole, so a pair whose only shared key is a block of 12,927 is unreachable
  however long the sweep runs.
- **scorer recall** — given the pair, does §7.5's weight table put it in the
  auto-merge or review band? Measured by scoring all 2,000 pairs directly,
  which deliberately bypasses blocking so that the two failures stay separable.

A third figure, what the budgeted sweep has actually recorded, is reported
alongside and is **not** a recall number: at 3.7 M candidate pairs a partial
sweep has not reached most of them, and reading "not swept yet" as "missed"
would be measuring the budget.
**Measured, 2,000 planted pairs:**

```
grade            planted  blocking recall  scorer recall  what the scorer did
one_sided_cin        667      0.883 (589)          0.000  667 rejected
domain               667      0.889 (593)          1.000  667 auto-merged at 1.00
name_only            666      0.892 (594)          0.000  666 rejected
```

**Blocking loses about 11% of duplicates, evenly across all three grades.**
That is `BLOCK_CAP` doing its job and charging for it: the pairs that vanish are
the ones whose only shared key was one of the 310 over-cap `tg:` blocks. The
evenness is the tell — the loss is a property of the key, not of the evidence,
so no grade is favoured. It is also an upper bound on the real figure for the
reason given above: on real names `tg:` had nothing over the cap at all.

**The scorer finds every domain-grade duplicate and none of the other two.**
667 of 667 at exactly 1.00, and 1,333 of 1,333 rejected. This is not a
regression and not a surprise — it is the ceiling computed from §7.5's own
weights, confirmed by measurement. Across the 176,665 pairs the budgeted sweep
has scored (115 auto-merge, 176,550 rejected, 0 pending) the whole rejected
band runs **0.00 to 0.45**, and 0.45 is precisely
`name_jw + city + founded_year`. Nothing in this corpus can reach 0.55 without
a domain.

So §7.5's resolver, as specified, recovers a duplicate when the two rows share
a registered domain and does not recover one otherwise. For M1 that is a
complete and honest answer to "ER with `er_decision` and a review queue": the
machinery works, every pair is recorded with the signals that produced it, the
review queue exists and is attributable — and the queue is **empty**, because
nothing in 176,665 scored pairs landed between 0.55 and 0.90.

An empty review queue is the thing most worth not glossing. It does not mean
the resolver is confident; it means the weight table has no band where this
corpus lands. The two choices are to re-weight once real score distributions
exist, or to make `founders` fire by building person-level ER — and the second
is the one that addresses the actual missing evidence rather than moving a
threshold until the queue fills up.

### Why 20 real companies and 666 twins fall below three facts

```
companies with >= 3 live predicates    real sources     1,071 of 1,091
                                       scale run      151,334 of 152,000
mean predicates per company 4.02        min 1      max 11
```

Both shortfalls are the system refusing to pad. The 20 real companies are the
ones RSS created from a funding headline and nothing else has described yet: a
funding round and a date is two predicates, not three, and §10.2's bar is three
*distinct live predicates* rather than three fact rows — because three outlets
covering one round is one thing known about a company. The 666 twins are the
`name_only` grade, which carries a single claim by construction; giving them a
third would have meant giving them evidence their grade says they do not have.

The synthetic figure clears 150,000 on companies that each hold four predicates
of their own.

---

## What M1 leaves behind

| | |
| --- | --- |
| `api/margin/ingest/` | the shared fetch path, four adapters, watermarks, robots (RFC 9309), the per-host token bucket and the schema-drift contracts |
| `api/margin/facts.py` | §7.3's ledger — content-addressed, bitemporal, append-only; 24 survivorship rules with a default tier order |
| `api/margin/corpus.py` | landing, blocking-key derivation, and `reblock` for when normalisation changes |
| `api/margin/er.py` | §7.5 — blocking, seven signals, three bands, reversible merges through `entity_canonical`, the review queue |
| `api/margin/handlers/data.py` | `ingest`, `extract`, `resolve`, `backfill` as `work_item` kinds |
| `api/tools/m1.py` | the operator CLI: `sources`, `ingest`, `resolve`, `reblock`, `scale`, `exit-test`, `report` |
| `docs/adr/` | ADR-0003 (registry access and the eligibility proxy), ADR-0004 (demand-driven extraction) |

Three OPS routes are new in Appendix C: `GET /ingest/status`,
`GET /er/review`, `POST /er/review/{pair_id}`.

No key is in the repository. The data.gov.in sample key is passed through the
environment for a measured run and is committed nowhere; `margin/config.py`
still refuses to start without `DATABASE_URL` and `TICK_TOKEN`. The MCA fixture
was redacted at collection: no mailbox is stored from the register, only
non-freemail domains survive, and no evidence span quotes an address.

**Current state, all four gates green**, re-measured after the last code change
in this report (the `_granules` budget fix, the default tier order and
`reblock`):

```
286 passed                                                    (pytest)
No new upgrade operations detected.                           (alembic check)
ok  Appendix B and appendix_b.lock.json match
    `alembic upgrade head` (34 tables)                        (schema_summary)
ok  3 migration(s) unchanged since they were frozen           (freeze_migrations)
```

M0 left 77 tests. M1 adds 209, and the gate that matters most is the one that
did not move: `alembic check` and the Appendix B diff still agree on 34 tables
across revisions `0002` and `0003`, because M1's schema shipped before this
report rather than during it. The suite runs in 122 s against a real Postgres,
with `pytest-randomly` reordering it on every run — which is how the
hash-resolved conflict in Exit test 2 was found at all.

## Carried into M2

1. **The review queue is empty, and that is a weights problem rather than a
   confidence one.** Nothing in 176,665 scored pairs landed between 0.55 and
   0.90. Both open discrepancies — the prose-versus-table one (G29) and the
   review band being reachable only through a domain or a founder — are
   decisions that should be made from a real score distribution, which this
   corpus cannot produce and M2's ranking can.
2. **Person-level ER is still open** (Appendix F G7), and it is now the thing
   that limits duplicate recall: `founders` is the only signal that can lift a
   name-and-city match into the review band, and nothing fires it yet.
3. **DPIIT has never run against a real file.** Its first real input will be an
   operator's download; everything measured here used a fixture.
4. **`reblock` must be run after any change to `margin.normalize`.** It is an
   operator command on purpose, which means it can be forgotten. Appendix F
   G27 is the reminder, and a normalisation change that skips it leaves stale
   keys that cost recall silently.
5. **Careers-page extraction**, as ADR-0004 scoped it: behind M2's ranking,
   for the companies it surfaces.
6. **Every handler whose per-item cost grows with the corpus needs its budget
   re-checked at corpus scale.** `resolve` was the first, and it overran by an
   order of magnitude because its granule was counted in blocks rather than in
   work. `extract` will be the next one, and M3's embedding pass after that.
