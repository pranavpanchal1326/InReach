/* InReach landing · entry
   Order matters. Smooth scroll and the page behaviour start at once, and the
   hero entrance runs as soon as the fonts are in. Three.js is most of the
   weight, so the skies and the field arrive in their own chunk after that;
   the scroll scenes are measured only once the field's pin exists, because
   a pin moves everything below it. */

import { initMotion } from './motion.js';
import { initApp } from './app.js';
import { mountFilm } from './film.js';

const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const motion = initMotion({ reduced });

initApp({ scrollTo: (y) => motion.scrollTo(y) });
mountFilm(document.querySelector('.film'), { reduced, scrollTo: motion.scrollTo });
motion.run();

/* gloss: a highlight that follows a fine pointer across glass */
if (window.matchMedia('(hover: hover) and (pointer: fine)').matches) {
  document.addEventListener('pointermove', (e) => {
    const el = e.target.closest && e.target.closest('[data-sheen], .film-play');
    if (!el) return;
    const r = el.getBoundingClientRect();
    el.style.setProperty('--mx', Math.round(e.clientX - r.left) + 'px');
    el.style.setProperty('--my', Math.round(e.clientY - r.top) + 'px');
  }, { passive: true });
}

Promise.all([import('./sky.js'), import('./field.js')])
  .then(([{ mountSky }, { mountField }]) => {
    /* hero sky: a strip of far cloud shows above the window, the copy stays on deep sky */
    const hero = document.querySelector('.hero');
    const heroCopy = hero.querySelector('.hero-copy');
    const heroStage = hero.querySelector('.stage');
    const heroSky = mountSky(hero.querySelector('.sky-gl'), {
      sky: 'day',
      host: hero,
      reduced,
      horizon: () => Math.max(heroCopy.offsetTop + heroCopy.offsetHeight + 64, heroStage.offsetTop - 96),
      // as the hero scrolls away the camera sinks toward the cloud tops
      onScroll: (u, P) => {
        const r = hero.getBoundingClientRect();
        const p = Math.min(1, Math.max(0, -r.top / (r.height * 0.75)));
        u.uCamY.value = P.camY - p * 0.24;
        u.uPitch.value = -p * 0.035;
      },
    });

    /* closing sky: golden hour, the sun on the horizon under the button */
    const close = document.querySelector('.close');
    const closeCopy = close.querySelector('.close-copy');
    const closeSky = mountSky(close.querySelector('.sky-gl'), {
      sky: 'dusk',
      host: close,
      reduced,
      horizon: () => closeCopy.offsetTop + closeCopy.offsetHeight + 96,
    });

    mountField(document.querySelector('.field'), { reduced });

    // fonts move the copy, and the copy places the horizon
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(() => { heroSky?.resize(); closeSky?.resize(); });
    }
  })
  .catch((err) => console.warn('3D layers unavailable', err))
  .finally(() => motion.scenes());
