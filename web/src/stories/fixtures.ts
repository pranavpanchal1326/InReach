/**
 * The screen stories' data. Fixed, hand-built, and never fetched.
 *
 * §6.6's rule 2 is "axe-core on every screen story", so the stories are what
 * CI traverses — which makes their data part of the gate. Three properties
 * matter and each is deliberate:
 *
 * - **Deterministic.** Rule 5 diffs screenshots of these. A random name or a
 *   relative date would make every run a visual change.
 * - **Awkward on purpose.** One row with no address, one abstained axis, one
 *   retracted citation, one failing gate, one `uncertain` message. A story
 *   where everything is fine tests the layout nobody has a problem with.
 * - **Invented, not borrowed.** The people and companies are made up, and the
 *   domains are on `.example`, which RFC 2606 reserves, so no fact here can be
 *   read as a claim about a real company.
 * - **Shaped by the real types.** They are typed as the response interfaces,
 *   so a field the backend renames breaks the stories at compile time — the
 *   same tripwire `expect()` gives at runtime.
 */

import type {
  DocumentText,
  Draft,
  EditedDraft,
  ListResponse,
  ListRow,
  PersonResponse,
  MagicLink,
  Me,
  OutboxResponse,
  ProfileResponse,
  QueueResponse,
  ThreadsResponse,
  Tier,
} from '../lib/api/schema';

const ZERO = { value: 0.0, abstained: false, reasons: [], note: null };

function axis(value: number | null, reasons: { axis: string; text: string; id: string }[]) {
  return {
    value,
    abstained: value === null,
    reasons: reasons.map((r) => ({ axis: r.axis, text: r.text, fact_id: r.id, weight: 0.8 })),
    note: value === null ? 'no evidence in this corpus' : null,
  };
}

function row(
  person: string,
  partial: Partial<ListRow> & { tier: Tier; name: string },
): ListRow {
  return {
    person_id: person,
    role: 'CTO & co-founder',
    company: {
      company_id: `c-${person}`,
      name: 'Paylark',
      domain: 'paylark.example',
      sector: 'fintech.payments',
      city: 'Bengaluru',
      hiring: true,
    },
    axes: { fit: ZERO, warrant: ZERO, receptivity: ZERO },
    blended: 0.5,
    abstentions: [],
    signal: [0, 1, 2, 5, 8, 6, 3, 1],
    address_status: 'confirmed',
    has_address: true,
    sendable: true,
    draft: null,
    computed_at: '2026-03-10T06:00:00+00:00',
    ...partial,
    // `rank.Scored.reasons` is the concatenation of the three axes', in axis
    // order. Deriving it here rather than writing it twice is what keeps the
    // fixture honest: a story cannot show a reason no axis emitted.
    reasons:
      partial.reasons ??
      [
        ...(partial.axes?.fit.reasons ?? []),
        ...(partial.axes?.warrant.reasons ?? []),
        ...(partial.axes?.receptivity.reasons ?? []),
      ],
  };
}

export const LIST: ListResponse = {
  tiers: { strong: 2, worth: 1, thin: 23 },
  rows: [
    row('p-1', {
      tier: 'strong',
      name: 'Aditi Rao',
      axes: {
        fit: axis(0.81, [{ axis: 'fit', text: 'same Go and Postgres stack', id: 'f-1' }]),
        warrant: axis(0.74, [{ axis: 'warrant', text: 'raised seed three weeks ago', id: 'f-2' }]),
        receptivity: axis(0.69, [
          { axis: 'receptivity', text: 'hiring a backend engineer', id: 'f-3' },
        ]),
      },
      blended: 0.75,
      draft: { draft_id: 'd-1', state: 'review' },
    }),
    row('p-2', {
      tier: 'strong',
      name: 'Karthik Menon',
      role: 'Founder',
      company: {
        company_id: 'c-2',
        name: 'Switchyard',
        domain: 'switchyard.example',
        sector: 'fintech.payments',
        city: 'Bengaluru',
        hiring: false,
      },
      axes: {
        fit: axis(0.66, [{ axis: 'fit', text: 'you both shipped UPI autopay', id: 'f-4' }]),
        warrant: axis(0.52, [{ axis: 'warrant', text: 'ex-Razorpay, 2019–21', id: 'f-5' }]),
        // The case the whole abstention rule exists for: not scored, not zero.
        receptivity: axis(null, []),
      },
      abstentions: ['receptivity'],
      blended: 0.59,
      signal: [0, 0, 0, 0, 0, 0, 0, 0],
    }),
    row('p-3', {
      tier: 'worth',
      name: 'Neha Sharma',
      role: 'Founder',
      company: {
        company_id: 'c-3',
        name: 'Tamarind Credit',
        domain: 'tamarind.example',
        sector: 'fintech.lending',
        city: 'Chennai',
        hiring: false,
      },
      axes: {
        fit: axis(0.41, [{ axis: 'fit', text: 'adjacent domain — payments to lending', id: 'f-6' }]),
        warrant: axis(0.3, []),
        receptivity: axis(0.22, []),
      },
      blended: 0.31,
      // The row that cannot be written to at all, shown rather than hidden.
      address_status: null,
      has_address: false,
      sendable: false,
    }),
  ],
  total: 3,
  scored: 26,
  scoring: false,
  capped: false,
  cap: 2000,
  profile_version: 3,
  signal_days: 90,
  weights: { fit: 0.3333, warrant: 0.3333, receptivity: 0.3333 },
  fitted: false,
  tier_floors: { strong: 0.55, worth: 0.3, min_reasons: 2 },
  trace_id: 'trace-list',
};

export const DRAFT: Draft = {
  draft_id: 'd-1',
  user_id: 'u-1',
  state: 'review',
  model: 'local/qwen2.5-7b-instruct',
  subject: 'the Razorpay migration',
  created_at: '2026-03-10T05:00:00+00:00',
  regenerations: 1,
  recipient: {
    person_id: 'p-1',
    name: 'Aditi Rao',
    role: 'CTO & co-founder',
    company_id: 'c-1',
    company: 'Paylark',
    domain: 'paylark.example',
    address: {
      address: 'aditi@paylark.example',
      status: 'confirmed',
      confidence: 0.97,
      pattern: 'first',
      found_via: 'discovery',
      sendable: true,
    },
  },
  profile_id: 'pr-3',
  sentences: [
    {
      ordinal: 0,
      edited: false,
      text: 'Hi Aditi — saw you moved billing off Stripe to Razorpay in March.',
      bindings: [
        {
          fact_id: 'f-1',
          span: [17, 64],
          predicate: 'migrated_payments',
          object_text: 'Moved billing from Stripe to Razorpay',
          source_url: 'https://paylark.example/changelog',
          source_kind: 'changelog',
          observed: '2026-03-09',
          fetched_at: '2026-03-09T20:00:00+00:00',
          confidence: 0.88,
          retracted: false,
          valid_to: null,
        },
      ],
    },
    {
      ordinal: 1,
      edited: false,
      text: 'I did the same migration last year; the webhook replay was the painful part.',
      bindings: [
        {
          fact_id: 'f-2',
          span: [6, 34],
          predicate: 'overlapped_at',
          object_text: 'You overlapped at Paylark for 18 months',
          source_url: null,
          source_kind: 'affiliation',
          observed: '2025-01-01',
          fetched_at: '2026-03-01T00:00:00+00:00',
          confidence: 0.64,
          retracted: false,
          valid_to: null,
        },
      ],
    },
    {
      // No binding at all: §5.4 draws this with the danger hairline, because
      // an unsourced claim is the one thing the screen must not let past.
      ordinal: 2,
      edited: false,
      text: 'Congrats on the Series A.',
      bindings: [],
    },
    {
      ordinal: 3,
      edited: false,
      text: 'You are hiring a backend engineer — I write Go and Postgres.',
      bindings: [
        {
          fact_id: 'f-3',
          span: [13, 36],
          predicate: 'hiring',
          object_text: 'Hiring a backend engineer, posted 6d ago',
          source_url: 'https://paylark.example/careers',
          source_kind: 'careers',
          observed: '2026-03-04',
          fetched_at: '2026-03-10T01:00:00+00:00',
          confidence: 0.76,
          retracted: false,
          valid_to: null,
        },
        {
          // Overlapping with the one above by one character, which is what
          // `segments.cut` merges rather than nests.
          fact_id: 'f-7',
          span: [36, 59],
          predicate: 'writes',
          object_text: 'Go and Postgres, 7 repositories',
          source_url: 'https://github.com/aditi',
          source_kind: 'repo',
          observed: '2026-02-20',
          fetched_at: '2026-03-02T00:00:00+00:00',
          confidence: 0.7,
          // A retracted citation, still shown (store.py: "a citation that
          // vanished would leave a sentence looking unsourced").
          retracted: true,
          valid_to: '2026-03-08',
        },
      ],
    },
    {
      // Rewritten by the author (`e`): their own words, asserting nothing, so
      // it needs no citation and passes. Drawn with the "your words" mark.
      ordinal: 4,
      text: 'Would a short call next week work?',
      bindings: [],
      edited: true,
    },
  ],
  body: '',
  provenance_map: {},
  // `gates.GATE_ORDER` is ('G1','G2','G5','G6','G7','G8') and `TELEMETRY` is
  // ('G3','G4'). Both are here, because the screen must draw the second pair
  // as recorded numbers and not as verdicts.
  gates: [
    { gate: 'G1', outcome: 'pass', score: null, threshold: null, duration_ms: 2, detail: {} },
    { gate: 'G2', outcome: 'pass', score: null, threshold: null, duration_ms: 1, detail: {} },
    { gate: 'G3', outcome: 'telemetry', score: 0.62, threshold: null, duration_ms: 3, detail: {} },
    { gate: 'G4', outcome: 'telemetry', score: 0.14, threshold: null, duration_ms: 3, detail: {} },
    { gate: 'G5', outcome: 'pass', score: null, threshold: null, duration_ms: 1, detail: {} },
    { gate: 'G6', outcome: 'reject', score: 0.41, threshold: 0.7, duration_ms: 240, detail: { provider: 'deberta' } },
    { gate: 'G7', outcome: 'pass', score: 0.42, threshold: 0.3, duration_ms: 90, detail: { only_for_them: 0.42 } },
    { gate: 'G8', outcome: 'abstain', score: null, threshold: null, duration_ms: 0, detail: { why: 'no independent scorer configured' } },
  ],
  only_for_them: 0.42,
  evidence: {
    chosen: [
      {
        fact_id: 'f-1',
        predicate: 'migrated_payments',
        text: 'Moved billing from Stripe to Razorpay',
        source: 'https://paylark.example/changelog',
        source_kind: 'changelog',
        observed: '2026-03-09',
        age_days: 1,
        relevance: 0.88,
        specificity: 0.91,
        recency: 0.99,
        provenance: 0.9,
        score: 0.903,
        strong: true,
        selected: true,
        dropped_for: null,
        reason: null,
      },
      {
        fact_id: 'f-3',
        predicate: 'hiring',
        text: 'Hiring a backend engineer, posted 6d ago',
        source: 'https://paylark.example/careers',
        source_kind: 'careers',
        observed: '2026-03-04',
        age_days: 6,
        relevance: 0.76,
        specificity: 0.6,
        recency: 0.94,
        provenance: 0.9,
        score: 0.79,
        strong: true,
        selected: true,
        dropped_for: null,
        reason: null,
      },
    ],
    considered: [
      {
        fact_id: 'f-9',
        predicate: 'raised',
        text: 'Raised a $4M seed',
        source: 'https://example.invalid/news',
        source_kind: 'news',
        observed: '2026-02-17',
        age_days: 21,
        relevance: 0.55,
        specificity: 0.2,
        recency: 0.8,
        provenance: 0.5,
        score: 0.41,
        strong: false,
        selected: false,
        dropped_for: 'max_per_predicate',
        reason: 'two funding facts already chosen',
      },
    ],
    sendable: true,
    refusal: null,
    specificity_median: 0.755,
    strong_count: 2,
    corpus_size: 220347,
    specificity_measurable: true,
    thresholds: { min_strong_facts: 2, strong_relevance: 0.6, max_facts: 6, max_per_predicate: 1 },
  },
  retracted_citations: 1,
  trace_id: 'trace-draft',
};

DRAFT.body = DRAFT.sentences.map((s) => s.text).join('\n\n');

/** `PATCH /draft/{id}/sentences/4`'s answer for the ask above: the author's own
 *  words, nothing kept or dropped because nothing was cited, still passing. */
export const EDITED: EditedDraft = {
  ...DRAFT,
  edit: { ordinal: 4, changed: true, kept: [], dropped: [], passed: true, failed_gate: null },
};
DRAFT.provenance_map = Object.fromEntries(
  DRAFT.sentences.filter((s) => s.bindings.length > 0).map((s) => [String(s.ordinal), s.bindings]),
);

export const QUEUE: QueueResponse = {
  state: 'review',
  drafts: [
    {
      draft_id: 'd-1',
      state: 'review',
      subject: 'the Razorpay migration',
      model: 'local/qwen2.5-7b-instruct',
      created_at: '2026-03-10T05:00:00+00:00',
      regenerations: 1,
      recipient: 'Aditi Rao',
      company: 'Paylark',
      bindings: 4,
      only_for_them: 0.42,
      failed_gate: 'G6',
    },
    {
      draft_id: 'd-2',
      state: 'review',
      subject: 'UPI autopay',
      model: 'local/qwen2.5-7b-instruct',
      created_at: '2026-03-09T05:00:00+00:00',
      regenerations: 0,
      recipient: 'Karthik Menon',
      company: 'Switchyard',
      bindings: 3,
      only_for_them: 0.61,
      failed_gate: null,
    },
  ],
  counts: { review: 2, sent: 12, held: 1, rejected: 4, generating: 3 },
  queue_clear: false,
  trace_id: 'trace-queue',
};

export const OUTBOX: OutboxResponse = {
  state: null,
  messages: [
    {
      outbox_id: 'o-1',
      draft_id: 'd-9',
      state: 'sent',
      recipient: 'founder@m8drill01.invalid',
      domain: 'm8drill01.invalid',
      subject: 'the billing migration',
      person: 'Aditi Rao',
      company: 'Paylark',
      attempts: 1,
      created_at: '2026-03-09T05:00:00+00:00',
      sent_at: '2026-03-09T06:30:00+00:00',
      not_before: null,
      bounce_class: null,
      dsn_status: null,
      last_error: null,
      provider_msg_id: 'rec-0001',
      rfc_message_id: '<original-0001@example.invalid>',
      thread_id: 't-1',
    },
    {
      outbox_id: 'o-2',
      draft_id: 'd-8',
      state: 'bounced',
      recipient: 'nobody@m8drill02.invalid',
      domain: 'm8drill02.invalid',
      subject: 'the webhook replay',
      person: 'Karthik Menon',
      company: 'Switchyard',
      attempts: 1,
      created_at: '2026-03-08T05:00:00+00:00',
      sent_at: '2026-03-08T06:30:00+00:00',
      not_before: null,
      bounce_class: 'hard_user',
      dsn_status: '5.1.1',
      last_error: null,
      provider_msg_id: 'rec-0002',
      rfc_message_id: '<original-0002@example.invalid>',
      thread_id: 't-2',
    },
    {
      // §9.3's number 6. The row the screen exists to make actionable.
      outbox_id: 'o-3',
      draft_id: 'd-7',
      state: 'uncertain',
      recipient: 'maybe@m8drill03.invalid',
      domain: 'm8drill03.invalid',
      subject: 'the ledger rewrite',
      person: 'Neha Sharma',
      company: 'Tamarind Credit',
      attempts: 1,
      created_at: '2026-03-07T05:00:00+00:00',
      sent_at: null,
      not_before: null,
      bounce_class: null,
      dsn_status: null,
      last_error: 'transport returned no message id',
      provider_msg_id: null,
      rfc_message_id: '<original-0003@example.invalid>',
      thread_id: null,
    },
    {
      // Approved, not yet claimed: the one state a letter can be withdrawn
      // from, so the story shows the action where it exists.
      outbox_id: 'o-4',
      draft_id: 'd-9',
      state: 'queued',
      recipient: 'founder@m8drill04.invalid',
      domain: 'm8drill04.invalid',
      subject: 'the onboarding funnel',
      person: 'Ishaan Verma',
      company: 'Kettlebook',
      attempts: 0,
      created_at: '2026-03-10T04:30:00+00:00',
      sent_at: null,
      not_before: '2026-03-10T04:30:00+00:00',
      bounce_class: null,
      dsn_status: null,
      last_error: null,
      provider_msg_id: null,
      rfc_message_id: '<original-0004@example.invalid>',
      thread_id: null,
    },
  ],
  counts: { sent: 12, bounced: 1, uncertain: 1, queued: 2 },
  needs_adjudication: 1,
  trace_id: 'trace-outbox',
};

/**
 * `GET /threads` — S5's replies. Ordered as the server orders them: the reply
 * nobody could classify first, because it is the one that needs a person.
 * Below the rate threshold on purpose, so the story draws the caveat rather
 * than a percentage computed over twelve letters.
 */
export const THREADS: ThreadsResponse = {
  threads: [
    {
      thread_id: 't-3',
      state: 'replied',
      person_id: 'p-9',
      person_name: 'Rohan Iyer',
      company_name: 'Ferncast',
      inbound: 1,
      last_class: 'unclear',
      referrals: 0,
      last_event_at: '2026-03-09T16:20:00+00:00',
      snooze_until: null,
    },
    {
      thread_id: 't-1',
      state: 'replied',
      person_id: 'p-1',
      person_name: 'Aditi Rao',
      company_name: 'Paylark',
      inbound: 2,
      last_class: 'referral',
      referrals: 1,
      last_event_at: '2026-03-08T10:05:00+00:00',
      snooze_until: null,
    },
    {
      thread_id: 't-2',
      state: 'open',
      person_id: 'p-4',
      person_name: 'Meera Pillai',
      company_name: 'Lumen Ledger',
      inbound: 0,
      last_class: null,
      referrals: 0,
      last_event_at: '2026-03-05T07:40:00+00:00',
      snooze_until: null,
    },
  ],
  counts: { replied: 2, open: 9, bounced: 1 },
  reply_rate: {
    sent: 12,
    replies: 2,
    by_class: { auto_reply: 1, referral: 1, unclear: 1 },
    excluded_from_numerator: { auto_reply: 1 },
    unclear: 1,
    unclassified: 0,
    rate: null,
    earned: false,
    threshold: 200,
    why_not_earned:
      'A reply rate is reported once 200 letters have been sent; 12 have. The counts are real; a ratio over so few is not.',
  },
};

/**
 * `GET /profile`, with one claim the extractor was unsure about.
 *
 * The unsure one is the point of the fixture: §5.1 lists those separately and
 * S1's whole argument is that correcting them is the work. A fixture of
 * uniformly confident claims would photograph the screen with its reason for
 * existing switched off.
 */
export const PROFILE: ProfileResponse = {
  profile_id: 'pr-1',
  version: 2,
  resume_ref: 'sha256:9f2c…',
  updated_at: '2026-03-01T11:30:00+05:30',
  fields: [
    {
      kind: 'name',
      value: 'Aarti Deshpande',
      span: [0, 15],
      quote: 'Aarti Deshpande',
      confidence: 0.99,
      section: null,
      status: 'extracted',
    },
    {
      kind: 'employer',
      value: 'Razorpay',
      span: [142, 150],
      quote: 'Senior Engineer, Razorpay (2021–2024)',
      confidence: 0.94,
      section: 'experience',
      status: 'extracted',
    },
    {
      kind: 'institution',
      value: 'COEP Pune',
      span: [318, 327],
      quote: 'B.Tech, COEP Pune',
      confidence: 0.91,
      section: 'education',
      status: 'extracted',
    },
    {
      kind: 'artefact',
      value: 'github.com/aartid/ledger',
      span: [402, 426],
      quote: 'github.com/aartid/ledger — double-entry ledger in Rust',
      confidence: 0.88,
      section: 'projects',
      status: 'extracted',
    },
    {
      kind: 'role',
      value: 'Platform lead',
      span: [201, 214],
      quote: 'led the platform group',
      confidence: 0.42,
      section: 'experience',
      status: 'unsure',
    },
  ],
  unsure: [],
  removed: [],
  sections: [
    { name: 'experience', span: [120, 300] },
    { name: 'education', span: [300, 380] },
    { name: 'projects', span: [380, 460] },
  ],
  layout_warning: null,
  extractor: 'margin.profile.extract@1',
  preferences: {},
  constraints: {},
  voice: {},
  staleness: {},
  field_kinds: [
    'name',
    'email',
    'phone',
    'link',
    'skill',
    'employer',
    'role',
    'employment_period',
    'institution',
    'degree',
    'artefact',
  ],
  statuses: ['extracted', 'unsure', 'confirmed', 'corrected', 'removed'],
  trace_id: 't-profile-1',
};

/**
 * `POST /auth/magic-link`'s 202, as S0 receives it on a real deployment.
 *
 * **No `link` and no `warning`.** Those two keys appear only when
 * `AUTH_LINK_IN_RESPONSE` is set, which is a development setting, and a
 * fixture that carried them would make the screen's development-only banner
 * the one every visual baseline and axe run sees — proving the warning path
 * and never the normal one.
 */
/** `POST /profile/document` for a one-page PDF. */
export const DOCUMENT: DocumentText = {
  text: 'Aarti Deshpande\naarti.deshpande@example.invalid\n\nEXPERIENCE\nBackend Engineer | Jodo | Mar 2023 - Present',
  format: 'pdf',
  pages: 1,
  pages_total: 1,
  characters: 101,
  truncated: false,
  warnings: [],
  discarded: true,
  trace_id: 't-document-1',
};

export const MAGIC_LINK: MagicLink = {
  issued: true,
  expires_at: '2026-03-02T09:20:00+05:30',
  delivery: 'none',
  trace_id: 't-magic-1',
};

export const ME: Me = {
  user_id: 'u-1',
  email: 'aarti@example.invalid',
  role: 'user',
  timezone: 'Asia/Kolkata',
  settings: {
    send_days: [1, 2, 3, 4, 5],
    send_window: '09:00-18:00',
    daily_target: 10,
    signature: 'Aarti',
    never_mention: [],
  },
  active_sessions: 1,
  mailboxes: [
    {
      mailbox_id: 'm-1',
      provider: 'gmail',
      address: 'aarti@example.invalid',
      display_name: 'Aarti Deshpande',
      scopes: ['gmail.send'],
      status: 'connected',
      daily_cap: 100,
      warmup_day: 21,
      holds_grant: true,
      history_id: 4242,
      last_polled_at: '2026-03-10T06:00:00+00:00',
    },
  ],
  quota_remaining: { smtp_sends: 93 },
  trace_id: 'trace-me',
};

/** A list with `n` synthetic rows, for the virtualiser's own measurement. */
export function manyRows(n: number): ListResponse {
  const rows: ListRow[] = [];
  for (let i = 0; i < n; i += 1) {
    rows.push(
      row(`p-${i}`, {
        tier: i % 9 === 0 ? 'strong' : i % 3 === 0 ? 'worth' : 'thin',
        name: `Founder ${i}`,
        axes: {
          fit: axis(0.5, [{ axis: 'fit', text: `reason ${i}`, id: `f-${i}` }]),
          warrant: ZERO,
          receptivity: ZERO,
        },
      }),
    );
  }
  const tiers = { strong: 0, worth: 0, thin: 0 };
  for (const r of rows) tiers[r.tier] += 1;
  return { ...LIST, rows, tiers, total: n, scored: n };
}

/**
 * S3's founder: the list's first row, opened. Awkward on purpose in the three
 * ways the screen exists for — an ended affiliation, a résumé line with no
 * dates, and an abstained axis — plus one retracted fact and one fact that
 * is no longer true. `as_of` is pinned so the bars are the same every run.
 */
export const PERSON: PersonResponse = {
  person: { person_id: 'p-1', name: 'Aditi Rao', role: 'CTO & co-founder' },
  company: {
    company_id: 'c-1',
    name: 'Paylark',
    domain: 'paylark.example',
    sector: 'fintech.payments',
    hq_city: 'Bengaluru',
    description: 'Recurring payments for Indian SaaS: UPI autopay, mandates and retries.',
    tech: 'Go,Postgres,Kubernetes',
  },
  score: {
    person_id: 'p-1',
    company_id: 'c-1',
    fit: axis(0.81, [{ axis: 'fit', text: 'same Go and Postgres stack', id: 'f-1' }]),
    warrant: axis(0.74, [
      { axis: 'warrant', text: 'You were at Paylark (2023 – Present), and so is Aditi Rao.', id: 'profile:120' },
    ]),
    receptivity: {
      value: null,
      abstained: true,
      reasons: [],
      note: 'no careers page, so no stated need to read',
    },
    blended: 0.75,
    abstentions: ['receptivity'],
    weights: { fit: 0.3333, warrant: 0.3333, receptivity: 0.3333 },
    fitted: false,
  },
  address: {
    address: 'aditi@paylark.example',
    status: 'confirmed',
    confidence: 0.97,
    pattern: 'first',
    found_via: 'discovery',
    sendable: true,
  },
  affiliations: [
    {
      company_id: 'c-9',
      company: 'Ledgerline',
      role: 'Senior Engineer',
      from: '2017-07-01',
      to: '2020-12-31',
      current: false,
    },
    {
      company_id: 'c-1',
      company: 'Paylark',
      role: 'CTO & co-founder',
      from: '2021-04-01',
      to: null,
      current: true,
    },
  ],
  yours: [
    { employer: 'Paylark', period: 'Mar 2023 - Present', from: '2023-01-01', to: null },
    { employer: 'Tallyfold', period: 'Jun 2022 - Aug 2022', from: '2022-01-01', to: '2022-12-31' },
    { employer: 'Open-source maintainer', period: null, from: null, to: null },
  ],
  overlaps: [{ company: 'Paylark', months: 39 }],
  draft: { draft_id: 'd-1', state: 'review' },
  timeline: [
    {
      fact_id: 'f-3',
      predicate: 'has_open_role',
      object: { value: 'Backend Engineer' },
      text: 'Hiring a backend engineer (Go, Postgres)',
      valid_from: '2026-03-04',
      valid_to: null,
      asserted_at: '2026-03-04T09:00:00+00:00',
      retracted: false,
      live: true,
      confidence: 0.9,
      extractor: 'careers@1',
      source_url: 'https://paylark.example/careers',
      source_kind: 'crawl',
      fetched_at: '2026-03-04T09:00:00+00:00',
    },
    {
      fact_id: 'f-1',
      predicate: 'shipped',
      object: { value: 'Moved billing from Stripe to Razorpay' },
      text: 'Moved billing from Stripe to Razorpay',
      valid_from: '2026-03-01',
      valid_to: null,
      asserted_at: '2026-03-02T09:00:00+00:00',
      retracted: false,
      live: true,
      confidence: 0.85,
      extractor: 'changelog@1',
      source_url: 'https://paylark.example/changelog',
      source_kind: 'crawl',
      fetched_at: '2026-03-02T09:00:00+00:00',
    },
    {
      fact_id: 'f-7',
      predicate: 'raised_round',
      object: { value: 'Seed, $4M' },
      text: 'Raised a $4M seed round',
      valid_from: '2026-02-15',
      valid_to: null,
      asserted_at: '2026-02-16T09:00:00+00:00',
      retracted: true,
      live: false,
      confidence: 0.6,
      extractor: 'rss_funding@1',
      source_url: 'https://news.example/paylark-seed',
      source_kind: 'rss',
      fetched_at: '2026-02-16T09:00:00+00:00',
    },
    {
      fact_id: 'f-8',
      predicate: 'team_size',
      object: { value: 12 },
      text: null,
      valid_from: '2025-06-01',
      valid_to: '2026-01-01',
      asserted_at: '2025-06-02T09:00:00+00:00',
      retracted: false,
      live: false,
      confidence: 0.8,
      extractor: 'yc_oss@1',
      source_url: 'https://directory.example/paylark',
      source_kind: 'json_api',
      fetched_at: '2025-06-02T09:00:00+00:00',
    },
  ],
  as_of: '2026-03-10',
  trace_id: 'trace-person',
};
