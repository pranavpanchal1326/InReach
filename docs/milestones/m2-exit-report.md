# M2 — Founder emails: exit report

> M2 Founder emails — suppression → discovery → pattern → DNS → provider →
> catch-all probe → `RCPT TO` · 100 real founders through the full waterfall ·
> the six-status distribution committed to `eval/results/`, **broken down by
> mail provider** · one `confirmed` address traced back to the artefact it came
> from · both cost routes priced and dated
>
> — BLUEPRINT.md §10.2

**Verdict: the waterfall is built, 154 real founders went through it, all four
exit criteria pass, and the headline result is that the expensive half of
`docs/21` cannot pay for itself on this population.** Eighty-seven of the
cohort's 100 domains are behind a mail provider that returns the same answer
for a real mailbox and an invented one. Four are not. The `RCPT TO` stage —
the only stage in M2 with a cash price, an IP-reputation price and a
rate-limit price — is informative for **4% of the cohort's domains**.

Three limits, up front rather than in a footnote:

1. **No `RCPT TO` was performed.** Outbound port 25 is blocked on the machine
   this was built on, exactly as `docs/21` point 3 predicts for residential
   ISPs and for AWS, GCP and Azure. `--probe-smtp` is implemented, tested
   against a real in-process SMTP server, and opt-in; it has never run against
   a live mail server. Every `inferred` and `bounced` count in this report is
   therefore **0 by construction, not by measurement**, and the distribution
   below must not be read as evidence that those statuses are rare.
2. **One `confirmed` address, out of 1,172.** That satisfies the criterion as
   written and it is not a satisfying number. The cause is measured and stated
   in §3: the artefact routes that `docs/21` expects to carry the yield are
   rate-limited to 60 requests an hour, and the one that ran to completion
   found a single address.
3. **The cohort is YC's India subset, so it skews to YC's taste** — more B2B,
   more developer tools, more Bengaluru, more 2015-and-later — not to Indian
   startups at large. The provider mix is a real provider mix for *this*
   population.

What follows is what was built, what was measured, and what the measurement
does not cover. Ten findings changed the code rather than this report, and they
are the parts worth reading:

| Found | Where |
| --- | --- |
| The founder names were inside the corpus's own source all along; a mirror's omission had been read as the source's | §1 |
| A guard against `DATA` that broke `EHLO` | §2 |
| Two of the six statuses could not be reached, because the generator overwrote them | §4 |
| A confirmed address wearing a guess's confidence | §4 |
| "No GitHub org corroborated this domain" reported when GitHub had returned 403 | §3 |
| A stage name that reported DNS timeouts as discoveries | §3 |
| Seven artefacts discarded for want of an author name | §3 |
| The provenance chain broken at its last link | §5 |
| A budget control that could not fire, in front of the one rate-limited route | §8 |
| A bearer token that would follow a redirect to any host | §8 |

---

## 1. The cohort: 154 current founders at 100 companies

M2's exit test needs 100 real founders and nothing in the repository supplied
them. `margin.ingest.sources.yc` says so in its own words: the index it reads
"carries no founder names — not in the list file and not in the per-company
file". That note sent the search outward, and four routes were tried and
rejected:

| Route | Verdict |
| --- | --- |
| Wikidata `P112` | **Robots-disallowed.** `query.wikidata.org/robots.txt` is `Disallow: /sparql` and `Disallow: /bigdata`; `www.wikidata.org` is `Disallow: /w/` and `Disallow: /api/`. The data is CC0 and every query route is closed to a crawler. `fetch.safe_fetch` refused it — the control working, and worth recording as such. |
| DBpedia `dbo:foundedBy` | **Permitted but unusable.** `/sparql` is allowed with a 10 s crawl-delay. Unfiltered it returns Tata, Birla and Larsen & Toubro, whose founders are long dead. Filtered to `foundingYear >= 2005` it returns **2 rows**: Wikipedia's infoboxes do not carry founding years for modern Indian startups. |
| LinkedIn / Wellfound / AngelList | **Excluded on terms of service** by `docs/21` and `docs/11`. Not reopened. |
| GitHub `search/users?q=founder location:India` | **Works, and costs too much.** 5,221 self-declared founders. The search result is only a login, so the role claim has to be read from the profile: one API request per admitted person, against 60 an hour. A hundred founders is most of a day. Kept as `tools.m2 cohort --route profiles`, because it is the only route that reaches founders outside the YC spine and a `GITHUB_TOKEN` turns 60 into 5,000. |

### The finding: the names were one level down

The yc-oss JSON mirror genuinely carries no founders. But YC's **company
page** embeds the props its own React view renders from, and
`props.company.founders` is YC's roster — `full_name`, `title`, `is_active`,
`founder_bio` — together with `github_url`. One HTTP fetch per company, on a
host with a crawl delay and no API ceiling.

**Measured: 121 founders from 65 company pages in 2 minutes 7 seconds.** The
GitHub route would have taken about six hours for the same hundred.

A mirror's omission had been read as a property of the source, and that
reading sent a day's work at Wikidata and at a rate-limited search API. The
lesson is cheap to state and was not cheap to learn: when a derived dataset
says a field does not exist, check the thing it was derived from.

### What the cohort is

```
current founders                      154
former founders (YC marks inactive)    46   → affiliation.valid_to = today
companies                             100
companies publishing a GitHub org      20
companies with no founder roster        1   (Betterhalf — a domain, no people)
```

The role claim is sourced rather than inferred: a company told its investor who
founded it, the investor published the roster, and a `declares_role` fact
carries the title and the page. `person.public_role` is `founder`. That is
stronger provenance than any rejected route offered, and much stronger than the
`--route commits` fallback, whose people are committers and whose
`public_role` says `committer` because that is what a commit evidences.

A founder YC marks inactive gets `affiliation.valid_to = today` and the enrich
handler skips them. Today rather than a guessed date: we know the claim is no
longer current, not when it stopped being so.

---

## 2. The ladder, and the guard that broke the conversation

`margin/emails/` is seven modules, ordered by what each stage costs:
`names` (pure, no I/O) → `patterns` (one query) → `dnsq` (one UDP round trip) →
`providers` (pure) → `discover` (HTTP, budgeted) → `smtp_probe` (a TCP
connection to a stranger's mail server) → `waterfall` (the adjudication).

`docs/04`'s order is implemented exactly: suppression first, discovery before
generation, DNS before any socket, **catch-all probe before any candidate
probe**, and `RCPT TO` without ever reaching `DATA`.

### The finding: forbidding `DATA` forbade `EHLO`

`_NoDataSmtp` subclasses `smtplib.SMTP` so that a delivery is impossible by
construction rather than by discipline. The first version overrode `send`.
`smtplib` uses `send` internally for `EHLO`, `MAIL`, `RCPT` and `QUIT`, so
eleven tests failed with "DATA is forbidden" before a single probe reached a
server — a guard that made the thing it guarded unusable.

The final form forbids the three public delivery methods and blocks the verb
at the wire:

```python
def _forbidden(self, *_a, **_k) -> None:
    raise RuntimeError("margin.emails.smtp_probe never delivers: DATA is forbidden here")
data = _forbidden; sendmail = _forbidden; send_message = _forbidden

def putcmd(self, cmd: str, args: str = "") -> None:
    if str(cmd).strip().upper().split()[:1] in (["DATA"], ["BDAT"]):
        self._forbidden()
    super().putcmd(cmd, args)
```

`BDAT` is in there because `CHUNKING` is a real extension and a guard that
only knows the verb from the specification is a guard against the
specification. There is a regression test named for the failure
(`test_the_guard_does_not_break_the_conversation`), because the obvious fix to
a future reader is the one that broke it.

### The six statuses

`docs/04` names five statuses in prose (`confirmed|verified|probable|
unverifiable|invalid`); migration 0001's CHECK constraint names six
(`confirmed|inferred|guessed|unverifiable|suppressed|bounced`). The conflict is
resolved in the migration's favour — Appendix B is generated from migrations,
and §10.2 says "the six-status distribution". The full mapping table is in
`waterfall.py`'s module docstring so the next reader does not have to
re-derive it.

---

## 3. The expensive half, and what it actually yields

### Exit criterion: provider mix (the headline)

```
provider of the cohort's 100 domains        RCPT TO signal
  google_workspace   82                      opaque      87
  microsoft_365       3                      no MX        8
  zoho                3                      usable       4
  namecheap           1                      forwarder    1
  godaddy             1
  (no MX)             8
  unknown             2
```

**82% of the cohort is Google Workspace, and 87 of 100 domains are opaque** —
a `250` from `aspmx.l.google.com` means "Google will take it", not "the mailbox
exists", so an accept there cannot promote a candidate past `unverifiable`.
`providers.classify` treats an unknown MX chain as opaque by default and
treats a chain with any opaque hop as opaque, so the failure mode of an
unmapped provider is "we learn nothing" rather than "we believe a lie".

This is the number that governs M2 and it is stronger than `docs/21`'s own
phrasing. A verification stage that costs a VPS, an IP reputation and a 1-second
pace between `RCPT`s is informative for four domains in a hundred here.

### Three findings in the discovery collectors

**"No GitHub org corroborated this domain", when GitHub had returned 403.**
`collect_github` discarded `_get_json`'s note on every failure path and
reported one summary line. The first full pass exhausted GitHub's
unauthenticated hour and then said "no org corroborated" for twenty orgs whose
logins the companies had **published**. The note read as a finding about the
route when it was a finding about the budget. It now carries the last failure,
stops on a 403 or 429 instead of spending the remaining guesses learning the
same thing, and returns `ran=False` so a `found: 0` is not read as evidence. A
collector that cannot tell "nobody matched" from "we were refused" has a zero
that means nothing.

**A published org beats a guessed one.** `github_org_guesses` derives logins
from the domain label, and `collect_github` made each admissible by checking
that the org's `blog` field points back at the domain. Sound, and where the
route lost its yield: **measured, the `blog` check admitted about 2 orgs in
15**, because an org's website field is usually empty or points at a docs site.
YC prints the company's GitHub URL on its own page — **measured, 20 of the
cohort's 100 pages carry one** — and a login a company gave its investor is not
a guess, so it needs no corroboration. It needed a predicate
(`has_github_org`, migration 0005) so the cohort pass lands it once and every
later run reads it back.

**Seven artefacts discarded for want of an author name.** `collect_hn` and
`collect_security_txt` find addresses at the company's own domain carrying no
author at all, and `_observations_for` correctly refuses to attribute an
authorless artefact *by name*. That is right for `security@` and plainly wrong
for `arjun@zyro.in` at a company with one founder called Arjun Mehta.
`attach_by_address` is the one route from an authorless artefact to a person,
and it goes through the address rather than through a guess: the address is
matched against the candidate set `names.expand` generates for that person, so
a match means the published address *is* one of the renderings of that person's
own name at that domain. Three guards — role addresses never attributed, an
address matching two people goes to neither, the company's own domain only —
and they are tested one per failure mode.

That change produced the cohort's one confirmation.

Its sibling: the candidate set is generated **uncapped** there.
`names.CANDIDATE_CAP` is 8 because eight is how many addresses are worth a
`RCPT TO`; it is a budget on probing, and recognising costs nothing. With the
cap applied, `arjunm@zyro.in` failed to match Arjun Mehta because `firstl`
ranks ninth by prior — a real published address unrecognised for want of a
probe budget that was never going to be spent.

### A stage name that reported DNS timeouts as discoveries

`STAGE_DISCOVERY` was doing two jobs, and the first measured run reported "4
founders ended at discovery" for four domains whose MX lookup had simply timed
out. A stage name is read by somebody deciding what to fix, and "we found an
artefact" and "ask the resolver again" have nothing to do with each other. Now
`dns_inconclusive` and `not_probed`, each named for what happened.

### Collector yield, as measured

```
collector        found  attempted  could_not_run
git_commit           0        100            100   ← GitHub 403: the hour was spent
security_txt         1        116             83   ← 83 domains serve no security.txt
hn_comment           6        100              0
mca_filing           0        100              0   ← sample redacted at collection
```

`mca_filing`'s zero is a property of the committed sample, not of the code: the
MCA fixture carries `email_domain` and not `email_addr`, so the route finds
addresses only on a keyed live run. `mca_filed_addresses` reads only
`registered_email` and never `registered_email_domain` — a domain is not an
address, and the one thing worse than finding no address is manufacturing one
from the half of the fact that survived redaction.

---

## 4. Exit criterion: the six-status distribution

Committed at `eval/results/m2_exit_test_20261207T125504Z.json`, with the
per-provider breakdown §10.2 asks for.

| Status | Candidates | Founders (best reached) |
| --- | --- | --- |
| `confirmed` | 1 | 1 |
| `inferred` | 0 | 0 |
| `guessed` | 1,161 | 147 |
| `unverifiable` | 10 | 0 |
| `suppressed` | 0 | 0 |
| `bounced` | 0 | 0 |

The two numbers answer different questions — one counts addresses, the other
counts people — and the tool that produces them never adds them. `inferred` and
`bounced` are 0 **because no `RCPT TO` ran**, and `suppressed` is 0 because
nobody has opted out of a system that has sent nothing.

### Two findings in the upsert

**Two statuses could not be reached.** The `ON CONFLICT` clause protected
`confirmed` and `suppressed` and let anything overwrite `unverifiable`. On
every run the generator proposed the same address a moment after a collector
had recorded it, so eleven artefact-derived `unverifiable` rows per run were
rewritten to `guessed`: the status that records a **failed check** was
reported as **no check**. "We looked and could not tell" now outranks "we
never looked", while a confirmation still promotes it and a bounce still
demotes it.

**A confirmed address wearing a guess's confidence.** `confidence` was the one
column the status CASE did not guard, justified in a docstring as "a ranking
aid rather than a finding". The cohort's only confirmed address,
`ishan@cardboard.ai`, kept `status = confirmed` and took the colliding guess's
confidence of **0.33** — so on a review surface ordered by confidence, the one
traced, evidenced address in the corpus sorted below a thousand guesses.
Confidence now follows whichever status survives, with the values bound from
`CONFIDENCE` rather than written as SQL literals.

Both are pinned in `tests/test_emails_upsert.py`, one class per rule, each
naming the run that found it.

A related trap avoided: `BEST_FIRST` (how useful an address is to send to) is
deliberately **not** the order the upsert resolves a collision with (which of
two observations we believe). Unifying them would have to put `bounced` first,
and this report would then describe a founder whose only address hard-bounced
as the best-resolved founder in the cohort.

---

## 5. Exit criterion: one confirmation, traced to its artefact

`python -m tools.m2 trace ishan@cardboard.ai`:

```
address      ishan@cardboard.ai
status       confirmed          confidence 0.97      pattern first
person       Ishan Sharma  ·  public_role founder
  role claim "Founder/CTO", from https://www.ycombinator.com/companies/cardboard
             fetched 2026-12-07T09:09:10Z
company      Cardboard  ·  cardboard.ai
artefact     found_via security_txt
             https://cardboard.ai/.well-known/security.txt
             source kind crawl · fetched 2026-12-07T12:33:50Z · robots_ok true
             excerpt: "Contact: mailto:ishan@cardboard.ai"
             landed as a public_email fact by margin.handlers.emails
taught       email_pattern(cardboard.ai, first) weight 1.0
```

Every link is a row: the candidate, the person, the role claim with the page it
came from, the company, the `source` row with its fetch time and robots
verdict, the artefact text, and the pattern the confirmation taught the domain.

### The finding: the chain was broken at its last link

The first trace stopped at the URL. `email_candidate` carries an
`evidence_url`, and nothing in the ledger said when that URL was fetched, under
what robots verdict, or what text was read there — so the trace returned a
link, not a provenance. The module docstring's claim that "discovery writes
facts and the waterfall reads them back" was true only of the cohort builder;
the handler's collectors wrote nothing.

`_land_artefacts` now records every **confirming** artefact as a `source` row
and a `public_email` fact before the waterfall adjudicates it. Only the
confirming ones: a DMARC `rua=` is a reporting mailbox and a Gravatar hit
proves an address was registered, not by whom, so landing either as a
`public_email` fact would put a reporting mailbox into the ledger as a person's
address. `discover.SOURCE_KIND` maps each `found_via` to a `source.kind` so the
artefact lands in the right survivorship tier — spelled out per route rather
than defaulted, because the default is `UNKNOWN_TIER` and an unknown tier
quietly never wins.

Six predicates were added to make this possible, each with a `survivorship_rule`
row in the same migration (`margin.facts` rejects a predicate that has no rule,
and §7.3 says a predicate with no rule is one nobody decided about):
`public_email`, `registered_email`, `commits_to` (multi-valued),
`github_login`, `declares_role`, `has_github_org` (single-valued).

A schema error worth recording, since it was found by a test written
specifically to catch it before a live pass: `fact.subject_id` references
`entity`, not `person`. Two collectors keyed their lookups on `person_id`,
which matches nothing and reads as "this person has no published address" — a
silent zero, the one failure mode a discovery module must not have.

---

## 6. Exit criterion: both cost routes priced and dated

Priced 2026-12-07, per 1,000 founders.

| Self-built | INR |
| --- | --- |
| MCA / DPIIT / data.gov bulk | 0 |
| YC company pages (the cohort source) | 0 |
| GitHub, npm, PyPI, crt.sh, HN | 0 |
| DNS (MX, SPF, DMARC) | 0 |
| Gravatar probes | 0 |
| SMTP probe VPS (Hetzner CX22, ~EUR 3.79/mo, ~50k probes/mo) | 7 |
| Local LLM normalisation | 0 |
| **Steady state** | **7** |
| Including the first month's VPS | 370 |

| Commercial | INR |
| --- | --- |
| Apollo Basic (USD 49/seat/mo annual, 30,000 credits) | ~140 |
| Apollo free (900 credits/mo, 25-record selection limit) | 0 |
| Hunter / Snov / Findymail / Prospeo | 1,700–6,000 |
| Verification only (NeverBounce, ZeroBounce) | 350–700 |

**The conclusion is not that ours is cheaper.** Apollo at about INR 140 per
1,000 is cheaper than the engineering time this took. The argument for building
it is in §5: a bought address arrives as a string with no provenance, and this
one arrives with the `security.txt` line it was read from, the fetch time, the
robots verdict and the page that says Ishan Sharma is a founder of Cardboard —
the same object the email engine has to cite in `docs/06`.

And the cash figures are the least interesting column. The real prices are a
rate limit (60 GitHub requests an hour unauthenticated, exhausted twice during
this milestone) and an IP reputation, which `docs/04` says nobody prices.

---

## 7. What this does not cover

- **No `RCPT TO` against a live mail server.** Port 25 is blocked here.
  `--probe-smtp` is tested against a real in-process SMTP listener —
  greylisting, catch-all adjudication, policy rejections, the one-connection
  rule, the 1-second pace — and has never spoken to a stranger's server. The
  catch-all column in the committed artefact is `unknown` for all 79 probed
  domains for this reason.
- **Still no `GITHUB_TOKEN` in this deployment**, so the `git_commit` route
  has never completed a pass over the cohort and its yield is unmeasured. What
  *was* fixed is the budget control in front of it: see §8.
- **One confirmation is one confirmation.** `pattern_evidence` shows a single
  `email_pattern` row, so `collapse()` — `docs/21`'s "one confirmed address
  turns twelve guesses into one" — has been exercised once against real data
  and extensively against fixtures. The Dirichlet posterior is not yet
  measured on a domain with competing evidence.
- **`enrich` is not user-scoped**, and `work.USER_SCOPED` carries the reason:
  `email_candidate`, `email_pattern` and `person` are shared corpus
  (Appendix B / §11.1), and a per-user enrich would probe one founder's mailbox
  once per user — multiplying the IP-reputation cost that `docs/04` says
  nobody prices.
- **582 tests pass**, 296 of them added by M2, against a real Postgres. The
  network is faked and the database never is.

## Reproducing

```bash
python -m tools.m2 cohort --route yc-founders --limit 120   # ~2 min
python -m tools.m2 cohort --route yc-orgs                   # ~3 min
python -m tools.m2 run                                      # ~6 min, no port 25
python -m tools.m2 report                                   # → eval/results/
python -m tools.m2 trace ishan@cardboard.ai
```

`run` does not probe by default and `--probe-smtp` is opt-in, because a default
that tried anyway would spend ten seconds per domain timing out and would then
be tempted to call the result a finding about the domain.

---

## 8. Afterwards: the budget control that could not fire

Written after the exit test passed, because the defect it fixes is the reason
the `git_commit` route's numbers above are all zeroes.

`quota.LIMITS["github_api"]` held **5,000 an hour — the authenticated
ceiling** — unconditionally. No token is configured here, so the real ceiling
is 60. The consequence was not a wrong number in a table: it was that
`consume("github_api", 1)` never returned `False`, so the ledger admitted
every request and GitHub refused them with a 403 instead. §7.11's budget
control was inert in front of the only rate-limited route in the system, and
the route reported `found: 0` for twenty organisations whose logins the
companies had published.

`quota.limit_for` now reads a `GITHUB_TOKEN` setting and reports 60 or 5,000
accordingly. Three decisions in it are worth stating, because each is the
cautious side of a choice:

- **An unreadable configuration gives the lower limit.** `limit_for` runs
  inside `_ensure`, which every `consume` and `remaining` passes through, so a
  missing `DATABASE_URL` would otherwise surface as a crash in the quota
  ledger. Failing towards the smaller budget cannot cause an over-spend.
- **The ledger's stored `limit_val` is corrected downwards only.** `_ENSURE`
  was `DO NOTHING`, which was right while a resource's limit was a constant
  and wrong once it could change: a row created while a token was present
  would keep admitting 5,000 for the rest of that hour. It is now
  `least(stored, computed)` — not an overwrite, because the column is
  documented as lowerable without a deploy and overwriting would undo an
  operator's decision. So a token newly added takes effect at the next window
  rather than immediately, which is the only one of the two directions that
  cannot over-spend against somebody else's rate limit.
- **The token is sent to `api.github.com` and `github.com`, by a literal host
  set rather than a suffix test.** `api.github.com.example.com` ends in
  nothing that matches.

### And a credential leak, found while wiring it

`safe_fetch` forwards the caller's `headers` verbatim down a redirect chain.
That is correct for `Accept` and wrong for anything that authenticates: a
caller that decides "this URL is on api.github.com, so the token may go" has
decided about a host that a `302` can change. One redirect is enough to put a
bearer token in a stranger's access log.

Every check `safe_fetch` performs on a redirect — fresh DNS resolution, the IP
pin, the robots lookup for the name the path actually belongs to — is about
*reaching* the new host safely. None was about what we hand it on arrival.
`CREDENTIAL_HEADERS` now drops `Authorization`, `Proxy-Authorization`,
`Cookie`, `X-Api-Key` and `API-Key` when a redirect leaves the host the caller
chose, and keeps them on a same-host hop, which is the ordinary case
(`http`→`https`, a canonical path) and where dropping them would break
authenticated fetches for no gain.

The leak was unreachable in practice — nothing sent a credential through
`safe_fetch` until this change did — so this is a defect introduced and fixed
in the same hour. It is recorded because the next caller to pass a credential
would not have found it.

Both are pinned in `tests/test_github_token.py`: the ceiling, the ledger's
downward correction, the host allowlist including lookalikes and a `userinfo`
prefix, and the redirect.
