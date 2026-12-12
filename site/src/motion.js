/* Motion: one smooth scroll, one ticker, a few deliberate moves.
   Lenis eases the scroll and GSAP's ticker drives it, so scrubbed scenes and
   the scroll share a frame. Reveals happen once. Nothing moves for reduced
   motion: the page is already in its final state. */

import { gsap } from 'gsap';
import { ScrollTrigger } from 'gsap/ScrollTrigger';
import { SplitText } from 'gsap/SplitText';
import Lenis from 'lenis';

gsap.registerPlugin(ScrollTrigger, SplitText);

const NAV_OFFSET = 88;

export function initMotion({ reduced }) {
  const root = document.documentElement;
  let lenis = null;

  if (!reduced) {
    lenis = new Lenis({ autoRaf: false, lerp: 0.09, wheelMultiplier: 0.9, touchMultiplier: 1.2 });
    lenis.on('scroll', ScrollTrigger.update);
    gsap.ticker.add((t) => lenis.raf(t * 1000));
    gsap.ticker.lagSmoothing(0);

    // in-page links glide instead of jumping
    document.addEventListener('click', (e) => {
      const a = e.target.closest('a[href^="#"]');
      if (!a || a.hasAttribute('data-film-play')) return;
      const id = a.getAttribute('href');
      if (id === '#') return;
      const el = id === '#top' ? 0 : document.querySelector(id);
      if (el === null) return;
      e.preventDefault();
      lenis.scrollTo(el, { offset: el === 0 ? 0 : -NAV_OFFSET, duration: 1.5 });
      history.replaceState(null, '', id);
    });
  }

  function scrollTo(target, opts = {}) {
    if (lenis) return lenis.scrollTo(target, { duration: 1.4, ...opts });
    if (typeof target === 'number') window.scrollTo({ top: target });
    else target.scrollIntoView({ block: 'center' });
    opts.onComplete?.();
  }

  function landed() { window.dispatchEvent(new Event('inreach:landed')); }

  const fontsReady = () => (document.fonts && document.fonts.ready ? document.fonts.ready : Promise.resolve());

  // the entrance: as soon as the type is in
  function run() {
    root.classList.add('motion-ready');
    if (reduced) { landed(); return; }
    fontsReady().then(() => { heroEntrance(); heroScroll(); });
  }

  // everything scroll-linked below the fold, once the field's pin exists
  function scenes() {
    if (reduced) { fontsReady().then(navOverField); return; }
    fontsReady().then(() => {
      reveals();
      filmScrub();
      navOverField();
      ScrollTrigger.refresh();
    });
  }

  /* hero: the headline rises line by line through a mask, then the window
     settles out of a slight tilt, as if set down on the clouds */
  function heroEntrance() {
    const title = document.querySelector('.hero-title');
    const split = SplitText.create(title, { type: 'lines', mask: 'lines', linesClass: 'ln' });
    gsap.set(title, { autoAlpha: 1 });

    const tl = gsap.timeline({ defaults: { ease: 'expo.out' } });
    tl.from(split.lines, { yPercent: 108, duration: 1.35, stagger: 0.085 }, 0.1)
      .fromTo('.hero-sub', { y: 22, autoAlpha: 0 }, { y: 0, autoAlpha: 1, duration: 1.2 }, 0.42)
      .fromTo('.hero-actions > *', { y: 16, autoAlpha: 0 }, { y: 0, autoAlpha: 1, duration: 1.1, stagger: 0.08 }, 0.55)
      .fromTo('.nav', { y: -18, autoAlpha: 0 }, { y: 0, autoAlpha: 1, duration: 1.1, ease: 'power3.out' }, 0.2)
      .fromTo('.stage',
        { autoAlpha: 0, y: 110, rotateX: 18, scale: 0.955, transformPerspective: 1800, transformOrigin: '50% 0%' },
        { autoAlpha: 1, y: 0, rotateX: 0, scale: 1, duration: 2.0,
          onComplete: () => { gsap.set('.stage', { clearProps: 'transform,transformPerspective' }); landed(); } }, 0.5)
      .add(() => split.revert(), '>-0.2');
  }

  /* as the hero leaves, the copy recedes and the sky lags behind it */
  function heroScroll() {
    const hero = document.querySelector('.hero');
    // the sky's own camera sinks toward the clouds as you scroll (sky.js onScroll); no CSS parallax,
    // which would push the canvas's soft lower edge out of the hero
    gsap.to('.hero-copy', {
      y: -56, autoAlpha: 0.15, ease: 'none',
      scrollTrigger: { trigger: hero, start: 'top top', end: '+=520', scrub: true },
    });
  }

  /* headings rise through a mask; supporting blocks fade up once */
  function reveals() {
    document.querySelectorAll('[data-split]').forEach((el) => {
      const split = SplitText.create(el, { type: 'lines', mask: 'lines', linesClass: 'ln', autoSplit: true,
        onSplit: (self) => gsap.from(self.lines, {
          yPercent: 106, duration: 1.2, ease: 'expo.out', stagger: 0.08,
          scrollTrigger: { trigger: el, start: 'top 86%', once: true },
        }),
      });
      el.style.visibility = 'visible';
      return split;
    });

    gsap.utils.toArray('[data-reveal]').forEach((el) => {
      gsap.fromTo(el, { y: 34, autoAlpha: 0 }, {
        y: 0, autoAlpha: 1, duration: 1.15, ease: 'power3.out',
        scrollTrigger: { trigger: el, start: 'top 88%', once: true },
      });
    });

    ScrollTrigger.batch('[data-reveal-item]', {
      start: 'top 90%', once: true,
      onEnter: (els) => gsap.fromTo(els, { y: 26, autoAlpha: 0 }, { y: 0, autoAlpha: 1, duration: 1, ease: 'power3.out', stagger: 0.07 }),
    });
  }

  /* the bar turns to dark glass while the night section is under it */
  function navOverField() {
    const field = document.querySelector('.field');
    if (!field) return;
    // the section is not pinned (its child is), and its 300px blue bands sit either side of the night
    ScrollTrigger.create({
      trigger: field, start: 'top+=260 72px', end: 'bottom-=260 72px',
      toggleClass: { targets: '.nav', className: 'is-dark' },
    });
  }

  /* the film frame opens toward you as it arrives */
  function filmScrub() {
    const frame = document.querySelector('.film-frame');
    if (!frame) return;
    gsap.fromTo(frame, { scale: 0.86, '--r': '44px', y: 40 }, {
      scale: 1, '--r': '26px', y: 0, ease: 'none',
      scrollTrigger: { trigger: frame, start: 'top 96%', end: 'top 22%', scrub: true },
    });
  }

  return { lenis, scrollTo, run, scenes };
}
