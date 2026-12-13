/**
 * Every screen story, by id. Rules 2 and 5 both iterate this list.
 *
 * It is a file of its own, apart from `harness.tsx`, for one reason: the
 * Playwright spec that drives rule 5 needs only the ids and must not import
 * the application. It talks to a built bundle over HTTP, and importing the
 * source would make its own module graph — React, the router, the API client
 * — part of a test that never evaluates any of it. That graph reaches
 * `contract.json`, and Playwright's loader will not take a JSON import
 * without an attribute, so rule 5 failed with a module error about a file it
 * has no business reading.
 *
 * Duplicating the list in `visual/` would have fixed that and broken the
 * better property: a screen cannot be added to one gate and forgotten by the
 * other.
 */

import { DRAFT, PERSON } from './fixtures';

export const STORIES = [
  { id: 's2-list', name: 'S2 — the list', path: '/' },
  { id: 's3-profile', name: 'S3 — a founder', path: `/person/${PERSON.person.person_id}` },
  { id: 's4-review', name: 'S4 — draft review', path: `/draft/${DRAFT.draft_id}` },
  { id: 's4-queue', name: 'S4 — the review queue', path: '/review' },
  { id: 's5-outbox', name: 'S5 — the outbox', path: '/outbox' },
  // S0 signed in, because that is the state with something on it to read:
  // the mailbox, its cap and its warm-up day. The signed-out form is one
  // input and renders from no data at all, so a story of it would photograph
  // the fixture-independent half and prove the less.
  { id: 's1-intake', name: 'S1 — résumé intake', path: '/intake' },
  { id: 's0-connect', name: 'S0 — mailbox', path: '/connect' },
  { id: 's8-settings', name: 'S8 — settings', path: '/settings' },
] as const;

export type StoryId = (typeof STORIES)[number]['id'];
