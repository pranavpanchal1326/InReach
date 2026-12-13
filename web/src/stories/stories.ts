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
  { id: 's1-intake', name: 'S1 — résumé intake', path: '/intake' },
  { id: 's0-connect', name: 'S0 — mailbox', path: '/connect' },
  { id: 's8-settings', name: 'S8 — settings', path: '/settings' },
  // Signed out, the shell is replaced by the sign-in page on every route: the
  // first screen anyone sees, so it is held to the same two gates.
  { id: 's0-signin', name: 'S0 — signing in', path: '/', signedOut: true },
] as const;

/** The element that says a story has rendered: the shell's nav, or the sign-in form. */
export function readyRole(story: (typeof STORIES)[number]): {
  role: 'navigation' | 'form';
  name: string;
} {
  return 'signedOut' in story
    ? { role: 'form', name: 'Sign in' }
    : { role: 'navigation', name: 'Screens' };
}

export type StoryId = (typeof STORIES)[number]['id'];
