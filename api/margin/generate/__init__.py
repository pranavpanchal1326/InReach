"""M6 — generation. docs/06's five stages, §7.8's contract, §7.9's stack.

```
candidate (from M5, carrying reasons bound to fact ids)
      │
      ▼
 ① evidence      pick ≤8 facts: relevant, specific, fresh, non-obvious
      │
      ▼
 ② G0 ───────────▶ DON'T SEND   (fewer than two strong facts)
      │
      ▼
 ③ compose       constrained JSON: sentences each citing facts by quote
      │
      ▼
 ④ gates         G1 G2 G5 G6 G7 G8, cheap → expensive, short-circuiting
      │          ├─ fail → regenerate (max 2) with targeted feedback
      │          └─ fail again → rejected, stored with the gate and the reason
      ▼
 ⑤ persist       draft, sentences, bindings, verdicts, the evidence report
```

Four modules, split by what each is allowed to decide:

- `evidence` — ① and ②. The only module that reads the corpus-wide fact
  counts, because specificity is a count and not an opinion.
- `compose` — ③. Three providers behind one protocol, and `parse()`, which is
  where §7.8's contract is actually enforced.
- `gates` — ④. Six gates that decide, two statistics that only report, and
  two provider-backed gates that say which implementation judged.
- `store` — ⑤ and the read paths §5.4 and §5.6 need.

Two more since M11, each owning one thing the gates read:

- `sender` — what a letter may say about the person sending it: the
  profile's live fields, and the check that holds a first-person sentence to
  them the way a recipient sentence is held to its facts.
- `gpt2` — G8's scorer: GPT-2 small in numpy, the same function §8.11
  measured through torch, so the gate runs without torch in the image.

**What M6 deliberately did not do, and M8 since did.**
`POST /draft/{id}/approve` moved a draft to `approved` and wrote the audit
row; it did **not** write `outbox`, because §7.10's transactional outbox was
M8's and a queue of outbox rows with no handler to drain them would have been
worse than none. M8 implemented the `send` handler, so approval now enqueues
the outbox row and the work item in the same transaction as the state change
(see `margin.deliver.outbox`). The boundary was recorded in
`docs/milestones/m6-exit-report.md` while it stood, rather than left for a
reader to discover.
"""

from __future__ import annotations

from margin.generate.compose import (
    MAX_SENTENCES,
    MAX_WORDS,
    Binding,
    Brief,
    Composer,
    Composition,
    Sentence,
    Unusable,
    composer,
    parse,
    reset_composer,
)
from margin.generate.evidence import (
    MAX_FACTS,
    MIN_STRONG_FACTS,
    Candidate,
    Selection,
    select,
)
from margin.generate.gates import (
    BLOCKLIST,
    BLOCKLIST_VERSION,
    ENTAILMENT_FLOOR,
    GATE_ORDER,
    TELEMETRY,
    GateReport,
    Verdict,
    makes_claim,
    providers,
    redact,
    reset_entailer,
    reset_scorer,
    run,
)
from margin.generate.store import (
    DONT_SEND,
    provenance_map,
    queue,
    read_draft,
    write_draft,
    write_refusal,
)

__all__ = [
    "BLOCKLIST",
    "BLOCKLIST_VERSION",
    "DONT_SEND",
    "ENTAILMENT_FLOOR",
    "GATE_ORDER",
    "MAX_FACTS",
    "MAX_SENTENCES",
    "MAX_WORDS",
    "MIN_STRONG_FACTS",
    "TELEMETRY",
    "Binding",
    "Brief",
    "Candidate",
    "Composer",
    "Composition",
    "GateReport",
    "Selection",
    "Sentence",
    "Unusable",
    "Verdict",
    "composer",
    "makes_claim",
    "parse",
    "provenance_map",
    "providers",
    "queue",
    "read_draft",
    "redact",
    "reset_composer",
    "reset_entailer",
    "reset_scorer",
    "run",
    "select",
    "write_draft",
    "write_refusal",
]
