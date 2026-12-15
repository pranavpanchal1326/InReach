/**
 * The response shapes the screens read, and why they are written here.
 *
 * §6.2 says `lib/api/` holds a "generated client from the OpenAPI contract",
 * and §6.1 is emphatic about why: "Hand-written Zod would be a second source
 * of truth that drifts silently". That reasoning is right and this file is
 * the exception to it, stated rather than hidden.
 *
 * **Generating these types today would produce `unknown`.** Every route in
 * the API returns `fastapi.responses.JSONResponse` and declares no
 * `response_model` — the bodies are assembled as dicts in
 * `margin/listing.py`, `margin/generate/store.py` and
 * `margin/deliver/outbox.py`, which is deliberate (`read_draft`'s docstring:
 * the same dict is what `eval/e3_golden.py` diffs). FastAPI therefore
 * publishes those operations with no response schema at all, so
 * `openapi-typescript` emits an empty object for each and a generated client
 * would type every field `unknown`. A generator that produces nothing is not
 * a source of truth; it is a build step that looks like one.
 *
 * **So the drift is caught at runtime instead, not by eye.** `expect()` in
 * `client.ts` asserts the top-level keys each screen depends on and throws
 * naming the route and the missing key. That turns a backend rename from a
 * blank screen into one legible error, which is the property the generated
 * client was wanted for. It does not check nested fields, and this comment is
 * the honest limit of it.
 *
 * **What would remove the exception**, recorded in `docs/00-open-gaps.md`:
 * add `response_model=` to the eleven routes the frontend reads and run
 * `openapi-typescript` in the same CI step as the gate. That is a backend
 * change with its own exit criteria, and inventing it inside M7's frontend
 * would have made two half-contracts instead of one.
 */

/** §7.7's three axes. `null` is an abstention; 0 is a measurement. */
export interface Axis {
  value: number | null;
  abstained: boolean;
  reasons: Reason[];
  note: string | null;
}

export interface Reason {
  axis: string;
  text: string;
  fact_id: string;
  weight: number;
}

export type Tier = 'strong' | 'worth' | 'thin';

export interface ListRow {
  person_id: string;
  name: string;
  role: string | null;
  company: {
    company_id: string | null;
    name: string | null;
    domain: string | null;
    sector: string | null;
    city: string | null;
    hiring: boolean;
  };
  tier: Tier;
  axes: { fit: Axis; warrant: Axis; receptivity: Axis };
  blended: number;
  abstentions: string[];
  reasons: Reason[];
  /** One count per bucket, oldest first. §5.2's signal strip. */
  signal: number[];
  address_status: string | null;
  /** An address a letter can be drafted to — confirmed, inferred, or a guess. */
  has_address: boolean;
  /** Whether the outbox would accept the letter. A guess has an address and is not sendable. */
  sendable: boolean;
  draft: { draft_id: string; state: string } | null;
  computed_at: string | null;
}

export interface ListResponse {
  tiers: Record<Tier, number>;
  rows: ListRow[];
  total: number;
  scored: number;
  /**
   * Whether a `score` sweep for this user is still queued or running. With
   * `scored: 0` it is the difference between "not finished" (keep looking)
   * and "finished and found nobody" (offer to look again).
   */
  scoring: boolean;
  capped: boolean;
  cap: number;
  profile_version: number;
  signal_days: number;
  weights: Record<string, number>;
  fitted: boolean;
  tier_floors: { strong: number; worth: number; min_reasons: number };
  trace_id: string;
}

/** `POST /profile/rescore`. `enqueued: false` means one was already queued this minute. */
export interface Rescore {
  enqueued: boolean;
  version: number;
  detail: string;
  trace_id: string;
}

export interface Binding {
  fact_id: string;
  /** `[start, end]` character offsets into the sentence text. */
  span: [number, number];
  predicate: string | null;
  object_text: string | null;
  source_url: string | null;
  source_kind: string | null;
  observed: string | null;
  fetched_at: string | null;
  confidence: number | null;
  retracted: boolean;
  valid_to: string | null;
}

export interface Sentence {
  ordinal: number;
  text: string;
  bindings: Binding[];
  /** Rewritten by its author. With no bindings, the author's own words. */
  edited: boolean;
}

/** What `PATCH /draft/{id}/sentences/{n}` did. `margin/generate/revise.py`. */
export interface EditOutcome {
  ordinal: number;
  /** False when the text sent was the text already there. */
  changed: boolean;
  /** Fact ids whose cited words are still in the sentence, re-anchored. */
  kept: string[];
  /** Fact ids whose cited words are gone. Putting them back restores them. */
  dropped: string[];
  /** Whether the whole letter still passes every gate after the edit. */
  passed: boolean;
  failed_gate: string | null;
}

export type EditedDraft = Draft & { edit: EditOutcome };

export interface GateResult {
  gate: string;
  outcome: string;
  score: number | null;
  threshold: number | null;
  duration_ms: number;
  detail: Record<string, unknown>;
}

/** One fact the selector weighed. `margin/generate/evidence.py::Candidate`. */
export interface EvidenceCandidate {
  fact_id: string;
  predicate: string | null;
  text: string | null;
  source: string | null;
  source_kind: string | null;
  observed: string | null;
  age_days: number | null;
  relevance: number;
  specificity: number;
  recency: number;
  provenance: number;
  score: number;
  strong: boolean;
  selected: boolean;
  /** Why it lost: the cap it hit, or null if it simply scored lower. */
  dropped_for: string | null;
  reason: string | null;
}

/** The whole selection, stored on the draft. docs/06's "considered, not used". */
export interface EvidenceSelection {
  chosen: EvidenceCandidate[];
  considered: EvidenceCandidate[];
  sendable: boolean;
  refusal: string | null;
  specificity_median: number;
  strong_count: number;
  corpus_size: number;
  specificity_measurable: boolean;
  thresholds: Record<string, number>;
}

export interface Draft {
  draft_id: string;
  user_id: string;
  state: string;
  model: string | null;
  subject: string | null;
  created_at: string | null;
  regenerations: number;
  recipient: {
    person_id: string;
    name: string;
    role: string | null;
    company_id: string | null;
    company: string | null;
    domain: string | null;
    /** The address approval would use, or null when none was found. */
    address: RecipientAddress | null;
  };
  profile_id: string;
  sentences: Sentence[];
  body: string;
  provenance_map: Record<string, Binding[]>;
  gates: GateResult[];
  only_for_them: number | null;
  /** Partial because an older draft predates fields the selector now stores. */
  evidence: Partial<EvidenceSelection>;
  retracted_citations: number;
  gate_providers?: Record<string, unknown>;
  trace_id: string;
}

export interface RecipientAddress {
  address: string;
  status: 'confirmed' | 'inferred' | 'guessed';
  confidence: number;
  pattern: string | null;
  found_via: string;
  /** False for a guess: drafted to, never sent to, until something confirms it. */
  sendable: boolean;
}

/** `GET /person/{id}` — S3. One of the recipient's affiliations, ended or not. */
export interface Affiliation {
  company_id: string;
  company: string | null;
  role: string | null;
  /** ISO date. */
  from: string | null;
  /** ISO date, or null while it is current. */
  to: string | null;
  current: boolean;
  /**
   * False when `from` is only the day the source was read: the source named
   * the role and not when it began. Absent from older responses, read as true.
   */
  from_known?: boolean;
}

/** One line of the sender's résumé experience, paired as the warrant axis pairs it. */
export interface Employment {
  employer: string;
  /** The period as the résumé wrote it. */
  period: string | null;
  /** Year precision: `YYYY-01-01`. Null when the line carried no dates. */
  from: string | null;
  /** Year precision, or null for "present" (and for no dates at all). */
  to: string | null;
}

export interface TimelineFact {
  fact_id: string;
  predicate: string;
  object: unknown;
  text: string | null;
  valid_from: string | null;
  valid_to: string | null;
  asserted_at: string | null;
  retracted: boolean;
  live: boolean;
  confidence: number;
  extractor: string;
  source_url: string | null;
  source_kind: string | null;
  fetched_at: string | null;
}

export interface PersonScore {
  person_id: string;
  company_id: string | null;
  fit: Axis;
  warrant: Axis;
  receptivity: Axis;
  blended: number;
  abstentions: string[];
  weights: Record<string, number>;
  fitted: boolean;
}

export interface PersonResponse {
  person: { person_id: string; name: string; role: string | null };
  company: {
    company_id: string;
    name: string | null;
    domain: string | null;
    sector: string | null;
    hq_city: string | null;
    description: string | null;
    tech: string | null;
  } | null;
  /** Null before intake: there is nobody to score them against. */
  score: PersonScore | null;
  address: RecipientAddress | null;
  affiliations: Affiliation[];
  yours: Employment[];
  overlaps: { company: string; months: number }[];
  draft: { draft_id: string; state: string } | null;
  timeline: TimelineFact[];
  /** The server's date. S3 draws "now" here, not at the browser's clock. */
  as_of: string;
  trace_id: string;
}

export interface QueueRow {
  draft_id: string;
  state: string;
  subject: string | null;
  model: string | null;
  created_at: string | null;
  regenerations: number;
  recipient: string;
  company: string | null;
  bindings: number;
  only_for_them: number | null;
  failed_gate: string | null;
}

export interface QueueResponse {
  state: string | null;
  drafts: QueueRow[];
  counts: Record<string, number>;
  queue_clear: boolean;
  trace_id: string;
}

export type OutboxState =
  | 'queued'
  | 'leased'
  | 'sent'
  | 'bounced'
  | 'suppressed'
  | 'uncertain'
  | 'failed'
  /** Taken back by the sender while still queued (migration 0013). */
  | 'withdrawn';

export interface OutboxRow {
  outbox_id: string;
  draft_id: string;
  state: OutboxState;
  recipient: string;
  domain: string | null;
  subject: string | null;
  person: string | null;
  company: string | null;
  attempts: number;
  created_at: string | null;
  sent_at: string | null;
  not_before: string | null;
  bounce_class: string | null;
  dsn_status: string | null;
  last_error: string | null;
  provider_msg_id: string | null;
  rfc_message_id: string | null;
  thread_id: string | null;
}

export interface OutboxResponse {
  state: string | null;
  messages: OutboxRow[];
  counts: Record<string, number>;
  /** §9.3's number 6. Must be zero, and is surfaced on its own for that reason. */
  needs_adjudication: number;
  trace_id: string;
}

export interface ApproveResponse {
  draft_id: string;
  state: string;
  idempotency_key: string | null;
  outbox: {
    outbox_id: string;
    /** §7.10's `sha256(draft_id || recipient || body_hash)`. Not the header. */
    idempotency_key: string;
    recipient: string;
    mailbox_id: string;
    state: string;
    created: boolean;
    work_id: number | null;
  };
  detail: string;
  trace_id: string;
}

export interface Mailbox {
  mailbox_id: string;
  provider: string;
  address: string;
  display_name: string | null;
  scopes: string[];
  status: string;
  /** §7.6's warmup ladder, already applied: today's ceiling for this mailbox. */
  daily_cap: number;
  warmup_day: number;
  holds_grant: boolean;
  history_id: number | null;
  last_polled_at: string | null;
}

export interface Me {
  user_id: string;
  email: string;
  role: string;
  timezone: string;
  settings: {
    send_days: number[];
    send_window: string;
    daily_target: number;
    signature: string | null;
    never_mention: string[];
  } | null;
  active_sessions: number;
  mailboxes: Mailbox[];
  /** Keyed by resource. `smtp_sends` is the per-user one (§11.3's correction 2). */
  quota_remaining: Record<string, number>;
  trace_id: string;
}

/**
 * `POST /auth/magic-link`'s 202. Identical whether or not the address has an
 * account — §11.2 refuses to be an enumeration oracle, so S0 cannot tell the
 * person "no such account" and must not pretend to.
 */
export interface MagicLink {
  issued: boolean;
  expires_at: string;
  /**
   * How the link reaches the person. `none`: it does not — no deployment
   * emails sign-in links yet, and S0 must not say it did. `in_response`: the
   * development setting below.
   */
  delivery: 'in_response' | 'none';
  /**
   * Present only when `AUTH_LINK_IN_RESPONSE` is set, which is a development
   * setting: on a reachable deployment it would let anybody sign in as
   * anybody. S0 renders it as the warning it is, never as a normal button.
   */
  link?: string;
  warning?: string;
  trace_id: string;
}

/**
 * One claim the extractor made about the résumé (§5.1).
 *
 * `quote` and `span` are the provenance, and they are the reason S1 can show
 * *where* a claim came from rather than asking the person to trust a value:
 * the span indexes the résumé text they pasted, and the quote is that slice.
 * §5.1's whole argument is that a profile a person corrected is worth more
 * than one they were shown.
 */
export interface ProfileField {
  kind: string;
  value: string;
  /** `[start, end]` into the submitted résumé text. */
  span: [number, number];
  quote: string;
  confidence: number;
  section: string | null;
  /** One of `GET /profile`'s `statuses`. */
  status: string;
}

/** `GET /profile`. `profile` is absent until the first intake. */
export interface ProfileResponse {
  profile_id?: string;
  version?: number;
  resume_ref?: string | null;
  updated_at?: string | null;
  fields?: ProfileField[];
  /** The claims the extractor was unsure about — §5.1 lists them separately. */
  unsure?: ProfileField[];
  removed?: ProfileField[];
  sections?: { name: string; span: [number, number] }[];
  layout_warning?: string | null;
  extractor?: string | null;
  preferences?: Record<string, unknown>;
  constraints?: Record<string, unknown>;
  voice?: Record<string, unknown>;
  staleness?: Record<string, unknown>;
  /** The kinds a correction may name. Taken from the API, never hard-coded. */
  field_kinds: string[];
  statuses?: string[];
  profile?: null;
  detail?: string;
  trace_id: string;
}

/**
 * `POST /profile/document`'s answer: a résumé file, as text. Nothing was
 * extracted yet and nothing was kept; `warnings` are sentences for the
 * person (pages skipped, characters dropped), already written.
 */
export interface DocumentText {
  text: string;
  format: 'pdf' | 'docx';
  /** PDF pages read; `null` for Word, which has no fixed pages. */
  pages: number | null;
  pages_total: number | null;
  characters: number;
  truncated: boolean;
  warnings: string[];
  discarded: boolean;
  trace_id: string;
}

/** `POST /profile`'s answer. `discarded` is the promise §5.1 makes. */
export interface IntakeResult {
  profile_id: string;
  version: number;
  resume_ref: string;
  /** The raw text is measured and thrown away; only the claims are kept. */
  discarded: boolean;
  read: Record<string, unknown>;
  voice: Record<string, unknown>;
  staleness: Record<string, unknown>;
  enqueued: string;
  trace_id: string;
}

/** One correction, as `PATCH /profile` takes it. */
export interface Correction {
  kind: string;
  value: string;
  status: 'confirmed' | 'corrected' | 'removed';
}

/**
 * `PATCH /me/settings`'s body (§11.6). Every field optional, and the route
 * reads absent as unchanged — so this is a patch and not a replacement.
 *
 * The bounds are the route's own (`SettingsPatch` in
 * `margin/account/routes.py`): `send_days` are ISO weekdays 1–7,
 * `daily_target` is 0–100, `send_window` is `HH:MM-HH:MM`, and the timezone
 * it is read in is the user's — §11.6's "a send window of 9-18 is
 * meaningless without knowing whose 9".
 */
export interface SettingsPatch {
  send_days?: number[];
  send_window?: string;
  daily_target?: number;
  signature?: string;
  never_mention?: string[];
  timezone?: string;
}

/** `POST /mailbox/connect/{provider}`: where to send the person to consent. */
export interface MailboxConsent {
  url: string;
  trace_id?: string;
}

/** RFC 9457. Every refusal in this API has this shape — see `margin/problem.py`. */
export interface Problem {
  type: string;
  title: string;
  status: number;
  detail: string;
  trace_id?: string;
}

/** One conversation on S5. `margin/replies/stats.py::threads`. */
export interface ThreadRow {
  thread_id: string;
  state: 'open' | 'replied' | 'snoozed' | 'closed' | 'bounced';
  person_id: string;
  person_name: string;
  company_name: string | null;
  /** Replies received. */
  inbound: number;
  /** The classifier's (or a person's) label on the latest reply, if any. */
  last_class: string | null;
  /** Colleagues this conversation referred the sender to. */
  referrals: number;
  last_event_at: string | null;
  snooze_until: string | null;
}

/** The reply rate, and why it is not a rate yet. `stats.reply_rate`. */
export interface ReplyRate {
  sent: number;
  replies: number;
  by_class: Record<string, number>;
  excluded_from_numerator: Record<string, number>;
  unclear: number;
  unclassified: number;
  /** `null` until `earned`: a ratio over a handful of letters is noise. */
  rate: number | null;
  earned: boolean;
  threshold: number;
  why_not_earned: string | null;
}

export interface ThreadsResponse {
  threads: ThreadRow[];
  counts: Record<string, number>;
  reply_rate: ReplyRate;
}

/** `POST /outbox/{id}/withdraw` — an approval taken back while still queued. */
export interface Withdrawn {
  outbox_id: string;
  draft_id: string;
  recipient: string;
  state: 'withdrawn';
  draft_state: 'review' | null;
  trace_id: string;
}
