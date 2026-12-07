# 18 — Flow, keyboard & voice

Screens are the easy part. The loop between them is where a review tool is won, and the
words are where a trust argument is either upheld or quietly destroyed.

## The loop

Superhuman's real achievement is not its UI, it is its **loop**: every item gets one
decision, the next one arrives automatically, and the session has an end. The emotional
payoff is *completion*.

Job-hunting has no end, which is most of why it is demoralising. An unbounded list of 40
candidates is a thing to avoid rather than a thing to do. So the loop is designed around
two decisions: **bound the work**, and **end it visibly.**

### Two modes, deliberately separate

| | **Triage** | **Review** |
| --- | --- | --- |
| Shows | the list, all tiers | one draft, full width |
| Question | *is this person worth writing to?* | *is this email good enough to send?* |
| Pace | seconds per row | ~30 s per draft |
| Keys | `j/k` `d` `x` `l` | `j/k` `x` `r` `e` `⏎` |

Conflating them is the common mistake. Triage needs comparison, so it is a list. Review
needs focus and should show one thing, because comparing drafts is not a task anyone has.

### Bounded batches

The user never faces 40 drafts. They choose a batch:

```
   24 people ready to write to.

   Review 10        ⏎
   Review 5
   Review all 24
```

Ten drafts is ~5 minutes and ~₹1.50 of inference ([12](12-costs-scale.md)). Generation
starts on confirmation, so the choreography has something to do while the user settles.

Bounding the work is not a limitation dressed up as a feature — it is the difference
between a session someone completes and a backlog they abandon.

### Auto-advance, and the end state

Approve → the draft leaves → the next one is already there. No confirmation dialog, no
"are you sure", no toast that needs dismissing. The 10-second outbox window
([07](07-sending-replies.md)) is the confirmation, and it is non-blocking:

```
   ▌ Sending to aditi@jodo.in in 7s          undo ⌘Z
```

Then the end:

```
   Queue clear.

   10 reviewed · 7 approved · 2 skipped · 1 blocked
   The blocked one needs a fact we don't have.

   Review 10 more        ⏎
   Done for today
```

**`Done for today` is a real button.** A tool that only ever offers *more* is a tool that
makes an anxious task worse. Offering the exit is a design position: the product's job is
to make forty emails survivable, not to maximise session length.

The blocked count is reported plainly with its reason, never buried. One blocked draft out
of ten is the system working.

### Undo, everywhere

Every destructive action is reversible for 10 s via `⌘Z`: cut sentence, skip person,
approve-and-send. The outbox delay ([07](07-sending-replies.md)) means send-undo is real
rather than cosmetic — the email genuinely has not left. This is the architecture handing
the design a free affordance, and it is why nothing in this product needs a confirmation
dialog.

---

## First run

The first 90 seconds decide whether anything else gets used. One screen at a time, one
action each, no tour, no tooltips, no progress dots.

| | Screen | The one thing |
| --- | --- | --- |
| 0–15 s | upload | *"Drop your CV."* Nothing else on screen |
| 15–45 s | what we read | facts in situ on their own resume ([16](16-screens.md) §S1). **This is the aha** — not "AI read my CV" but "I can see exactly where each thing came from" |
| 45–60 s | voice | two writing samples, with the measurement shown back |
| 60–90 s | first list | tiers, reasons, signal strips — populated, not empty |

The aha is deliberately **not** the generated email. It is the provenance moment on
screen two, because that is the mechanism the entire product rests on, and a user who
understands it on their own data will trust it on a founder's. Leading with a generated
email would make this look like every other wrapper.

**Nothing is asked for that is not used immediately.** No account creation before value,
no preference wizard, no "tell us about your goals". Preferences appear later, in context,
when the user has a list to disagree with.

---

## Keyboard model

Full coverage, mnemonic rather than positional, no modifier for primary actions.

```
GLOBAL
  ⌘K    command palette            ?     keymap overlay
  ⌘Z    undo                       ⌥1/2/3  focus pane
  g l   go to list                 g t   go to track
  g s   go to settings             esc   leave mode / close

TRIAGE
  j k       next / previous row     ⇧J ⇧K  next / previous tier
  ⏎         open profile            d      draft to this person
  x         skip (a label, not a hide)
  l         mark for later          /      filter
  space     preview draft inline

REVIEW
  j k   next / previous sentence    x     cut sentence
  r     regenerate this sentence    ⇧R    regenerate with a different fact
  e     edit inline                 ⏎     approve and send
  ⌥R    redaction view (hold)       ⌥⇧R   pin redaction
  ⌥G    forensics                   [ ]   previous / next draft
```

Three rules behind it:

1. **Mnemonic, not positional.** `d` draft, `r` regenerate, `x` cut, `e` edit. A user who
   guesses is usually right.
2. **No modifier on the hot path.** The four keys used hundreds of times a session —
   `j k x ⏎` — are unmodified. Modifiers are for the occasional.
3. **`g`-prefixed navigation** keeps single letters free for actions, which is the only
   way a dense keymap stays extensible.

The **keymap is advertised, not hidden**: the 24px status bar shows the current mode's
keys at all times ([15](15-design-language.md) §grid). `?` opens the full overlay. A
power-user interface that requires reading documentation to discover is just an
undiscoverable interface.

Every keyboard action has a visible control too. The keyboard is the fast path, never the
only path.

---

## Interface voice

The product's own words must be as honest and specific as the emails it writes. If the UI
says *"Supercharge your outreach! 🚀"*, the trust argument collapses on sight — and
nothing in the backend can repair it.

### Rules

| Rule | Why |
| --- | --- |
| **No exclamation marks.** Ever | the only tool that needs them is one with nothing to say |
| **No "Oops!" / "Something went wrong"** | say what happened and what to do |
| No emoji in interface copy | |
| **Never congratulate the user for using the product** | "Nice work!" is a tell |
| **Numbers over adjectives** | *"14 considered"*, not *"several considered"* |
| **Name the actor, use active voice** | *"Gmail rejected this address"*, not *"an error occurred"* |
| **"we" for the system, "you" for the user** | never *"the system"*, never *"the AI"* |
| **Decline in the first clause** | *"Not enough to write honestly."* then the detail |
| **No marketing verbs** | unlock, supercharge, elevate, streamline, leverage, empower, seamless |
| **Never apologise for a correct refusal** | the Don't-Send gate is the product working |

### Before / after

| Generic | Ours |
| --- | --- |
| "Oops! Something went wrong generating your email." | "Generation failed — the model timed out. Retrying in 20s." |
| "No matches found!" | "No one left after your filters. `city: Bengaluru` excluded 31. ⌘Z to undo." |
| "We couldn't verify this email address." | "Jodo's mail server accepts any address, so we can't check this one. Pattern + valid MX — probable, not verified." |
| "Your email is ready! 🎉" | "Ready. 7 checks passed." |
| "AI-powered personalisation" | "Every sentence cites a source." |
| "Upgrade to send more" | "Gmail caps you at ~500 sends a day. Nothing we can change." |
| "Insufficient data" | "We found 1 usable fact about Acme. Not enough to write honestly." |

The verification row is the one worth studying. The generic version implies our failure;
the real one names the cause (catch-all domain), states what we *do* know, and gives the
honest status. Same event, and the second builds trust where the first erodes it.

### Naming

Naming is design. Every CRM word imports a worldview this product rejects.

| Rejected | Used | Why |
| --- | --- | --- |
| leads, prospects, contacts | **people** | they are people. "Lead" is the sales worldview |
| campaign | **batch** / **session** | this is not bulk |
| sequence, cadence | **follow-up** | and only one, with a new fact |
| insights | **evidence** | "insights" is the AI-slop noun |
| data points | **facts** | a fact has a source; a data point does not |
| generated email | **draft** | drafts are things humans edit |
| gates *(internal)* | **checks** *(user-facing)* | |
| match score | **reasons** / **tier** | no percentages ([15](15-design-language.md)) |

### The word "AI" never appears in the interface

Not in a label, not in a tooltip, not in a settings page. A deliberate, defensible
position.

Mapped leads with *"AI-Powered Outreach"* because it is **selling**. Inside a tool, the
announcement is actively harmful: the product's promise is that **you** did the research
and can defend every sentence. Branding the mechanism as AI hands the user's standing to
the machine and makes the email feel authored by it.

So the interface describes **what is true** instead: *"every sentence cites a source"*,
*"7 checks passed"*, *"14 facts considered"*. Those are claims a user can verify and
repeat. "AI-powered" is a claim they can only believe.

The methodology doc and the README name the models precisely
([08](08-llm-engineering.md)) — that is engineering disclosure, and it belongs there. The
interface is a different audience with a different need.

---

## Visual signature

One recognisable thing, so a screenshot is identifiable without a logo: **the
connector** — a claim, a hairline, its source.

```
   ▌ Saw you moved billing to Razorpay ─────┐
                                            └── changelog · 9 Mar
```

It is the product's thesis rendered as a mark, it appears on the screen users spend most
of their time on, and it is the one thing no competitor's screenshot contains.

The wordmark is the same gesture reduced: a 1px rule with a terminal dot, set in
`--mono`. No glyph, no gradient, no roundel. The mark is a *citation*, which is what the
product is.

### The name, decided

**InReach.** Decided by the product owner; this section records it rather than argues it.

It was previously **Margin**, proposed here on the strength of a double meaning — margin
notes, where citations live, and a margin as an edge. Two things are worth recording
about the change, because all three affect work downstream:

1. **The margin is still the interface metaphor, and it no longer doubles as the name.**
   [19](19-art-direction.md) §M2 builds the draft screen around a literal margin column
   carrying both evidence and proofreader's marks, and §M3 takes the whole edit
   vocabulary from copy-editing. None of that depended on the name, and none of it
   changes. What is lost is only the pun; the five-hundred-year-old convention it drew on
   is the part that was load-bearing.
2. **The internal identifiers stay `margin`, permanently.** Decided with the rename,
   not deferred. The Python package is `api/margin/`, the databases are `margin*`, the
   web package is `margin-web`, and none of them will be renamed: `MANIFEST.sha256` and
   `appendix_b.lock.json` pin shipped migrations and the reflected schema, and §0.4's
   forward-only rule means a cosmetic rename is the one kind of change that cannot pay
   for itself. **A product name and an import path are allowed to differ** — this is a
   recorded decision, so it is not a defect to be tidied up later.
3. **The wordmark brief above is unchanged** — a 1px rule with a terminal dot, set in
   `--mono`, no glyph and no roundel, because the mark is a *citation*. That still holds
   for "InReach", and the prototype's placeholder initial is a placeholder, not a brief.

Two things to check before the name is used outside this repository, neither of them a
design question: Garmin ships a satellite communicator called **inReach**, so the name is
in use in an unrelated category and the capitalisation differs by one letter; and there
is a YC company called **Margin** sitting in our own ingested YC data (`eval/_cache/`,
untracked and re-fetchable), which is a mild argument that the old name was taken too.

---

## Density and preference

Two densities — `comfortable` (default) and `compact` (28px rows, 11px mono) — because
the admin surfaces want compact and the draft never does. Persisted per user.

Everything else that could be a setting is not one. Theme follows the system with a
manual override; that is the entire settings surface besides account, mailbox and
preference weights. A tool that needs a preferences panel to be usable has unresolved
design decisions, and shipping them as options makes them the user's problem.
