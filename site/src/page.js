/* InReach subpages · entry (sign in, early access, the legal pages)
   The same sky and the same glass as the landing, with less to do: an
   entrance, a nav that turns solid over the page, the two forms, and on the
   long legal pages a smooth scroll and a contents list that follows you. */

import { gsap } from 'gsap';
import Lenis from 'lenis';

const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const root = document.documentElement;
const legal = document.body.classList.contains('pg-legal');

/* ---------------------------------------------------------------- scroll */

let lenis = null;
if (!reduced && legal) {
  lenis = new Lenis({ autoRaf: false, lerp: 0.1, wheelMultiplier: 0.9 });
  gsap.ticker.add((t) => lenis.raf(t * 1000));
  gsap.ticker.lagSmoothing(0);
  root.classList.add('lenis');
}
document.addEventListener('click', (e) => {
  const a = e.target.closest && e.target.closest('a[href^="#"]');
  if (!a || a.getAttribute('href').length < 2) return;
  const el = document.getElementById(decodeURIComponent(a.getAttribute('href').slice(1)));
  if (!el) return;
  e.preventDefault();
  if (lenis) lenis.scrollTo(el, { offset: -104, duration: 1.2 });
  else el.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth' });
  history.replaceState(null, '', a.getAttribute('href'));
});

/* ---------------------------------------------------------------- nav: glass over the sky, solid over the page */

const nav = document.querySelector('.nav');
const sky = document.querySelector('.pg-band, .auth');
function syncNav() {
  const edge = sky ? sky.offsetTop + sky.offsetHeight - 88 : 0;
  nav.classList.toggle('is-solid', window.scrollY > edge);
}
window.addEventListener('scroll', syncNav, { passive: true });
window.addEventListener('resize', syncNav);
syncNav();

/* ---------------------------------------------------------------- entrance */

// pg-ready is set when the entrance has finished, not when it starts, so the
// three-second failsafe in the head also catches an entrance that stalls on a
// starved main thread.
function enter() {
  if (reduced) { root.classList.add('pg-ready'); return; }
  gsap.fromTo(nav, { autoAlpha: 0, y: -10 }, { autoAlpha: 1, y: 0, duration: 0.9, ease: 'expo.out', clearProps: 'transform' });
  gsap.fromTo('.rise', { autoAlpha: 0, y: 26 }, {
    autoAlpha: 1, y: 0, duration: 1.2, ease: 'expo.out', stagger: 0.07, delay: 0.08, clearProps: 'transform',
    onComplete: () => root.classList.add('pg-ready'),
  });
}
(document.fonts && document.fonts.ready ? document.fonts.ready : Promise.resolve()).then(enter);

/* ---------------------------------------------------------------- gloss: a highlight that follows a fine pointer */

if (window.matchMedia('(hover: hover) and (pointer: fine)').matches) {
  document.addEventListener('pointermove', (e) => {
    const el = e.target.closest && e.target.closest('[data-sheen]');
    if (!el) return;
    const r = el.getBoundingClientRect();
    el.style.setProperty('--mx', Math.round(e.clientX - r.left) + 'px');
    el.style.setProperty('--my', Math.round(e.clientY - r.top) + 'px');
  }, { passive: true });
}

/* ---------------------------------------------------------------- forms
   These are the design of the two forms, not their wiring: nothing is sent.
   In the product, sign-in posts to the API's POST /auth/magic-link (see
   web/src/lib/api/client.ts); early access has no endpoint yet. */

function swap(from, to) {
  const done = () => {
    from.hidden = true;
    to.hidden = false;
    to.classList.add('is-in');
    const h = to.querySelector('[tabindex="-1"]');
    if (h) h.focus({ preventScroll: true });
    if (!reduced) gsap.fromTo(to, { autoAlpha: 0, y: 10 }, { autoAlpha: 1, y: 0, duration: 0.6, ease: 'expo.out', clearProps: 'all' });
  };
  from.classList.remove('is-in');
  if (reduced) return done();
  gsap.to(from, { autoAlpha: 0, y: -8, duration: 0.25, ease: 'power2.in', onComplete: () => { gsap.set(from, { clearProps: 'all' }); done(); } });
}

/* Where sign-in and early-access requests go. Both are build-time settings
   (vite.config.js); unset, the page says what will not happen rather than
   pretending it did. */
const APP_URL = import.meta.env.VITE_APP_URL || '';
const ACCESS_ENDPOINT = import.meta.env.VITE_ACCESS_ENDPOINT || '';

document.querySelectorAll('a[data-app-link]').forEach((a) => {
  if (!APP_URL) return;
  a.href = new URL(a.dataset.appLink, APP_URL).href;
  a.hidden = false;
  const closed = a.parentElement.querySelector('[data-app-closed]');
  if (closed) closed.hidden = true;
});

document.querySelectorAll('form[data-form]').forEach((form) => {
  const card = form.closest('.auth-card');
  const ask = card.querySelector('[data-step="ask"]');
  const sent = card.querySelector('[data-step="sent"]');
  const email = form.elements.namedItem('email');
  const error = form.querySelector('.fm-error');
  const failed = form.querySelector('[data-submit-error]');
  const submit = form.querySelector('button[type="submit"]');

  // No endpoint means nothing would be sent, so the button says so by not
  // working, and the note says why.
  if (!ACCESS_ENDPOINT) {
    submit.disabled = true;
    const closed = form.querySelector('[data-access-closed]');
    if (closed) closed.hidden = false;
  }

  const valid = () => email.value.trim() !== '' && email.checkValidity();
  email.addEventListener('input', () => {
    if (email.getAttribute('aria-invalid') === 'true' && valid()) { email.setAttribute('aria-invalid', 'false'); error.hidden = true; }
  });

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!ACCESS_ENDPOINT || submit.disabled) return;
    if (!valid()) {
      email.setAttribute('aria-invalid', 'true');
      error.hidden = false;
      email.focus();
      return;
    }
    const field = (name) => (form.elements.namedItem(name)?.value || '').trim() || null;
    failed.hidden = true;
    submit.disabled = true;
    form.setAttribute('aria-busy', 'true');
    try {
      const res = await fetch(ACCESS_ENDPOINT, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ email: email.value.trim(), role: field('role'), city: field('city'), note: field('note') }),
      });
      // "You're on the list" only once something has said so.
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      sent.querySelector('[data-echo]').textContent = email.value.trim();
      swap(ask, sent);
    } catch {
      failed.hidden = false;
    } finally {
      submit.disabled = false;
      form.removeAttribute('aria-busy');
    }
  });

  const back = sent.querySelector('[data-back]');
  if (back) back.addEventListener('click', () => { swap(sent, ask); setTimeout(() => email.focus(), reduced ? 0 : 320); });
});

/* ---------------------------------------------------------------- legal: the contents list follows the reading */

const toc = Array.from(document.querySelectorAll('.lg-toc a'));
if (toc.length) {
  const heads = toc.map((a) => document.getElementById(a.getAttribute('href').slice(1))).filter(Boolean);
  const mark = () => {
    const current = heads.filter((h) => h.getBoundingClientRect().top < window.innerHeight * 0.35).pop() || heads[0];
    toc.forEach((a) => a.toggleAttribute('aria-current', a.getAttribute('href') === '#' + current.id));
  };
  const io = new IntersectionObserver(mark, { rootMargin: '-10% 0px -55% 0px' });
  heads.forEach((h) => io.observe(h));
  mark();
}

/* ---------------------------------------------------------------- the sky
   One canvas per page. On sign-in and early access the cloud sea sits low,
   so the card floats on deep sky; on the legal pages it is a strip at the
   foot of the band that thins into the page. */

const canvas = document.querySelector('.sky-gl');
if (canvas) {
  import('./sky.js')
    .then(({ mountSky }) => {
      const host = canvas.parentElement;
      const auth = host.classList.contains('auth');
      const s = mountSky(canvas, {
        sky: 'day',
        host,
        reduced,
        // the fine print under the sign-in card must stay on deep sky, so the sea sits lower there
        horizon: () => (auth ? Math.round(host.clientHeight * (host.classList.contains('auth-split') ? 0.8 : 0.86)) : host.clientHeight - 118),
      });
      if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => s?.resize());
    })
    .catch((err) => console.warn('3D sky unavailable', err));
}
