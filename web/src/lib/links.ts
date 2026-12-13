/**
 * Where the public site lives, so the app can link back to it: the brand on
 * the sign-in page, and the privacy and terms pages beside the form.
 *
 * `VITE_SITE_URL` at build time. In development it falls back to the site's
 * own dev server (`site/package.json`, port 4321), so the two halves link to
 * each other out of the box; in a production build with no setting the links
 * are left out rather than pointed at a guess.
 */

const RAW =
  (import.meta.env?.VITE_SITE_URL as string | undefined) ??
  (import.meta.env?.DEV ? 'http://localhost:4321' : '');

export const SITE_URL = RAW.replace(/\/+$/, '');

/** An absolute link to a page of the public site, or `null` when it is not known. */
export function siteHref(path = '/'): string | null {
  return SITE_URL ? `${SITE_URL}${path}` : null;
}
