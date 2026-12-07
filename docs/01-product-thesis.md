# 01 — Product thesis

## What Mapped actually is

Read from its own pages (homepage, `/pricing`, Dec 2026):

- Positioning: *"AI-Powered Outreach for Investment Banking Recruiting."*
- Mechanism: *"finds bankers relevant to you and drafts personalized outreach based on
  what you have in common."*
- Three steps: add background (resume + hometown + high school + outside interests) →
  ranked list with a `Connection` column → review and send.
- Scale claim: 20,000+ profiles; demo shows "24,478 ranked for you".
- Price: $49.99/mo for **1,000 drafts**, max 250 in any 7 days.
- Send: from the user's own Gmail/Outlook, scheduled at random times inside chosen
  windows.
- Tracking: pipeline from first email to coffee chat, notes, reply/meeting analytics.
- Ranking method: never explained beyond "what you have in common."

The `Connection` values in their own demo are *"Men's Lacrosse"*, *"NYU Stern"*,
*"Lacrosse"*. That is the whole model: **biographical coincidence**.

## Why that model is correct for them and wrong for us

It works in IB recruiting because of a structural quirk of that market:

1. The ask is **information** — a 20-minute call. Cheap to grant.
2. The recipient was, two years ago, the sender. The norm of taking the call is a debt
   repaid down the chain.
3. Affiliation is dense and legible. Twenty-seven target schools, nine target firms.
   Everyone is tagged.

For Indian startup outreach, all three break:

1. The ask is **a job**, or attention from someone with none. Expensive to grant.
2. There is no repayment norm. A founder owes you nothing.
3. Affiliation is sparse and illegible. There is no dense alumni ritual to exploit, and
   the useful signal — *can this person do work we need* — is not an affiliation at all.

A shared hometown does not earn a founder's reply. Demonstrable capability plus good
timing does.

## The three axes

| Axis | Signal | Where it comes from |
| --- | --- | --- |
| **Capability fit** | does your stack/domain/stage match their actual work and need | their GitHub repo languages, job posts, product text, your resume |
| **Warrant** | why you and not a stranger | shared employer, city, school, open-source contribution, prior domain |
| **Receptivity** | is this person reachable now | funding event recency, job-post freshness, hiring velocity, commit activity |

**Receptivity is the alpha.** A founder who closed a seed three weeks ago and posted a
backend role six days ago is an order of magnitude more likely to reply than a randomly
drawn founder. Inc42, Entrackr and YourStory publish funding events in public RSS;
careers pages publish role freshness. Both are free. Mapped models neither.

## Differentiation, stated as mechanisms not adjectives

| Mapped gap | Mechanism we build | Doc |
| --- | --- | --- |
| no capability model | typed skill extraction + `stack_fit` from observed repo languages | [05](05-matching-ranking.md) |
| no timing model | funding/job/commit recency as first-class ranking features | [04](04-ingestion.md), [05](05-matching-ranking.md) |
| ungrounded personalisation | fact-bound sentences + NLI entailment gate | [06](06-email-engine.md) |
| genericness unmeasured | swap test, burstiness gate, perplexity gate, fact-IDF | [06](06-email-engine.md) |
| voice is the model's, not yours | measured style features from the user's own writing | [06](06-email-engine.md) |
| always produces N drafts | **Don't-Send gate** — refuses on thin evidence | [06](06-email-engine.md) |
| fire-and-forget | reply classification + **referral chaining** into the graph | [07](07-sending-replies.md) |
| deliverability unaddressed | warmup, windows, SPF/DKIM/DMARC, bounce→verifier feedback loop | [07](07-sending-replies.md) |
| no learning loop | per-user learned prior over *which evidence types* earn your replies | [05](05-matching-ranking.md) |
| volume is the unit | **replies** are the unit; drafts are a cost, not a feature | this doc |

## The unit-of-value argument

"1,000 drafts for $49.99" frames the product as a mail-merge with a language model
attached. It optimises the metric that is easy to sell and easy to fake.

Forty emails and twelve replies beats a thousand emails and eight. Every design decision
here follows from taking that seriously:

- the Don't-Send gate exists because refusing to write is sometimes correct
- the swap test exists because volume personalisation is detectable
- receptivity ranking exists because *when* dominates *what* in reply rate
- the bounce→verifier loop exists because a wasted send is a data point, not just a loss

## Scope

**In scope** (the brief's five screens, plus what makes them honest):

1. Background intake — resume upload, fact extraction with a user-correctable
   "what we read" panel, preference weights, 2–3 writing samples for voice capture.
2. Ranked people — with a per-row reason string generated from the scoring features.
3. Profile view — experience, affiliations over time, the evidence set with sources.
4. Review & send — draft with inline provenance, gate results visible, edit, approve,
   send to self only.
5. Track — send/bounce/reply/meeting timeline per person, plus reply classification.

**Explicitly out of scope** (named so the cut is a decision, not an omission):

- multi-user teams, shared inboxes, seat management
- a real sending reputation (we never send to real founders, so there is nothing to warm)
- LinkedIn data of any kind
- mobile layout beyond "does not break"
- paid enrichment vendors
- CRM integrations

## Non-goals, and why

- **Not a database-size contest.** The brief says a working approach on a real sample
  beats a big database. 300 deeply-enriched companies with founder names, repo languages
  and funding dates beats 20,000 thin rows, and makes `stack_fit` computable instead of
  theoretical.
- **Not a sending platform.** Deliverability is designed and documented but deliberately
  unexercised; the allowlist guard is the point.
- **Not an agent.** No autonomous loop. Every send is a human decision. This is a
  judgment call about where automation belongs in a system that writes in someone else's
  name, and it is defensible on both ethics and reply-rate grounds.
