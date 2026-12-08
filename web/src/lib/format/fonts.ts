/**
 * §6.4: "the serif is loaded on the review route only — the list screen never
 * needs it".
 *
 * So it is not in `index.html`. S4 calls `loadSerif()` on mount, which
 * appends one stylesheet link the first time and does nothing after. The
 * budget script counts the two families the document requests; this one is
 * the route's own cost and `scripts/budgets.mjs` says so.
 */

const SERIF =
  'https://fonts.googleapis.com/css2?family=Source+Serif+4:opsz,wght@8..60,400;8..60,600&display=swap';

let requested = false;

export function loadSerif(): void {
  if (requested || typeof document === 'undefined') return;
  requested = true;
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = SERIF;
  link.dataset.font = 'serif';
  document.head.append(link);
}
