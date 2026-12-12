/* InReach landing · behaviour
   Every animation here explains something: a claim binding to its source,
   a list narrowing, a draft being approved. Reduced motion gets the final
   state of each, statically.
   The 2D cloud painter stays as the fallback sky: it paints at once, and the
   WebGL sky (sky.js) fades in over it when it is ready. */
export function initApp({ scrollTo } = {}) {
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)');
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

  /* ---------------------------------------------------------------- clouds
     Painted once into a canvas twice the strip width, with every puff drawn
     at x and x + W so the strip tiles. One CSS keyframe drifts it by -50%.
     No per-frame JavaScript. */

  function rng(seed) {
    let a = seed >>> 0;
    return () => {
      a = (a + 0x6D2B79F5) >>> 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function puff(ctx, x, y, r, a, tint, stretch) {
    ctx.save();
    ctx.translate(x, y);
    ctx.scale(stretch, 1);
    const g = ctx.createRadialGradient(0, -r * 0.28, r * 0.04, 0, 0, r);
    const [R, G, B] = tint;
    g.addColorStop(0, `rgba(${R},${G},${B},${a})`);
    g.addColorStop(0.5, `rgba(${R},${G},${B},${a * 0.62})`);
    g.addColorStop(0.8, `rgba(${R},${G},${B},${a * 0.2})`);
    g.addColorStop(1, `rgba(${R},${G},${B},0)`);
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(0, 0, r, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  // Bands are in CSS px. `at` resolves them against the live layout.
  // `ceil` keeps cloud tops out of the copy, so white text never sits on white.
  const PRESETS = {
    'hero-far':  { seed: 7,  count: 9,  size: [14, 30],  alpha: 0.22, stretch: 4.2, drift: 260, tile: true,
                   tint: [255, 255, 255], wisps: true, band: (h, s, top) => [64, Math.max(80, top - 24)] },
    'hero-near': { seed: 23, count: 16, size: [46, 104], alpha: 0.92, stretch: 1.7, drift: 170, tile: true,
                   tint: [255, 255, 255], band: (h, s) => [s + 30, s + 150], ceil: (s, top, bottom) => bottom + 28 },
    'close':     { seed: 5,  count: 15, size: [20, 44],  alpha: 0.58, stretch: 2.6, drift: 220, tile: true, fit: true,
                   tint: [255, 226, 200], band: (h, s) => [s - 68, s + 4], ceil: (s, top, bottom) => bottom + 70 },
    'stage':     { seed: 11, count: 7,  size: [70, 150], alpha: 0.75, stretch: 1.6, tile: false,
                   tint: [255, 255, 255], band: (h) => [h * 0.62, h * 0.98] },
  };

  function paintClouds(canvas) {
    const p = PRESETS[canvas.dataset.clouds];
    if (!p) return;
    const host = canvas.parentElement;
    const hostRect = host.getBoundingClientRect();
    const H = Math.round(canvas.dataset.clouds === 'stage' ? hostRect.height : host.offsetHeight);
    const W = p.tile ? Math.max(1280, window.innerWidth) : Math.round(hostRect.width);
    const span = p.tile ? W * 2 : W;
    const scale = Math.min(window.devicePixelRatio || 1, 2) * 0.5;   // half resolution, then blurred

    // anchor: for the hero, the band hangs off the window's top edge,
    // and the copy block sets the ceiling
    let anchor = 0, copyTop = 0, copyBottom = 0;
    if (canvas.dataset.clouds.startsWith('hero')) {
      const stage = $('.stage');
      const copy = $('.hero-copy');
      anchor = stage ? stage.offsetTop : H * 0.5;
      copyTop = copy ? copy.offsetTop : 0;
      copyBottom = copy ? copy.offsetTop + copy.offsetHeight : 0;
    } else if (canvas.dataset.clouds === 'close') {
      // anchor: the sun line the CSS sky draws, --hz up from the bottom
      const copy = $('.close-copy');
      anchor = H - (parseFloat(getComputedStyle(host).getPropertyValue('--hz')) || 200);
      copyTop = copy ? copy.offsetTop : 0;
      copyBottom = copy ? copy.offsetTop + copy.offsetHeight : 0;
    }
    // the strip is never narrower than 1280, so on a phone the clouds
    // would read three times too big: shrink them with the viewport
    const fit = p.fit ? clamp(window.innerWidth / 1100, 0.55, 1) : 1;
    const [y0, y1] = p.band(H, anchor, copyTop);
    const ceil = p.ceil ? p.ceil(anchor, copyTop, copyBottom) : -Infinity;

    canvas.width = Math.max(1, Math.round(span * scale));
    canvas.height = Math.max(1, Math.round(H * scale));
    canvas.style.width = span + 'px';
    canvas.style.height = H + 'px';
    const ctx = canvas.getContext('2d');
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    ctx.clearRect(0, 0, span, H);

    const rand = rng(p.seed);
    const offsets = p.tile ? [-W, 0, W, 2 * W] : [0];

    for (let c = 0; c < p.count; c++) {
      const cx = (c + rand() * 0.9) * (W / p.count);
      const base = y0 + rand() * (y1 - y0);
      const size = (p.size[0] + rand() * (p.size[1] - p.size[0])) * fit;

      if (p.wisps) {
        // long thin streaks: a few stretched puffs along one line
        const n = 3 + Math.floor(rand() * 3);
        for (let k = 0; k < n; k++) {
          const x = cx + (k - n / 2) * size * 1.6 + rand() * size;
          const y = base + (rand() - 0.5) * size * 0.25;
          const r = size * (0.5 + rand() * 0.5);
          for (const o of offsets) {
            if (x + o + r * p.stretch < 0 || x + o - r * p.stretch > span) continue;
            puff(ctx, x + o, y, r, p.alpha * (0.6 + rand() * 0.4), p.tint, p.stretch);
          }
        }
        continue;
      }

      // cumulus: puffs sit on a flat base and pile upward
      const n = 9 + Math.floor(rand() * 10);
      const width = size * (2.2 + rand() * 1.6);
      for (let k = 0; k < n; k++) {
        const t = (k / (n - 1)) - 0.5;
        const x = cx + t * width + (rand() - 0.5) * size * 0.4;
        const lift = (1 - Math.abs(t) * 1.7) * size * (0.45 + rand() * 0.4);
        const y = base - Math.max(0, lift) - size * 0.08;
        const r = Math.min(size * (0.42 + rand() * 0.38) * (1 - Math.abs(t) * 0.55), y - ceil);
        if (r < 6 * fit) continue;
        for (const o of offsets) {
          if (x + o + r * p.stretch < 0 || x + o - r * p.stretch > span) continue;
          puff(ctx, x + o, y, r, p.alpha, p.tint, p.stretch);
        }
      }
      // a soft flat underside so the cloud reads as sitting on air
      for (const o of offsets) {
        const x = cx + o;
        if (x + width < 0 || x - width > span) continue;
        puff(ctx, x, base - size * 0.12, size * 0.55, p.alpha * 0.7, p.tint, (width / size) * 1.1);
      }
    }

    if (p.tile) {
      canvas.style.setProperty('--drift', p.drift + 's');
      canvas.style.setProperty('--drift-at', -(rand() * p.drift).toFixed(1) + 's');
    }
    canvas.classList.add('is-painted');
  }

  const cloudCanvases = $$('canvas[data-clouds]');
  const paintAll = () => cloudCanvases.forEach(paintClouds);

  /* ---------------------------------------------------------------- nav */

  const nav = $('.nav');
  const stageEl = $('.stage');
  function syncNav() {
    const threshold = stageEl ? stageEl.offsetTop - 40 : 400;
    nav.classList.toggle('is-solid', window.scrollY > threshold);
  }

  /* ---------------------------------------------------------------- hero: the sentence that proves itself */

  const proof = $('#proof');
  const body = $('.window-body', proof);
  const lines = $$('.line', proof);
  const srcs = $$('.src', proof);
  const thread = $('.thread', proof);
  const tPath = $('path', thread);
  const tDot = $('circle', thread);
  const seal = $('.letter .seal', proof);
  const dots = $$('.cr-dots li', proof);
  const crCount = $('.cr-count', proof);
  const approveBtn = $('.wf-actions .approve', proof);
  const narrow = window.matchMedia('(max-width: 720px)');

  const srcFor = (line) => srcs.find((s) => s.dataset.src === line.dataset.src) || null;
  const lineFor = (src) => lines.find((l) => l.dataset.src === src.dataset.src) || null;

  let threadLine = null;
  let threadTone = 'bind';

  function placeThread(line, tone) {
    const card = srcFor(line);
    const span = $('.span', line);
    if (!card || !span || narrow.matches) return false;
    const rects = span.getClientRects();
    if (!rects.length) return false;
    const r = rects[rects.length - 1];
    const b = body.getBoundingClientRect();
    const c = card.getBoundingClientRect();
    // Run level under the sentence until clear of its widest line, then
    // curve to the card, so the thread never crosses words.
    const textRight = Math.max(...Array.from($('.claim', line).getClientRects(), (q) => q.right)) - b.left;
    const ax = r.right - b.left + 12;
    const ay = r.bottom - b.top - 5;
    const hx = Math.max(ax, textRight + 14);
    const cx = c.left - b.left - 2;
    const cy = c.top - b.top + 22;
    const dx = Math.max(28, (cx - hx) * 0.5);
    const f = (n) => n.toFixed(1);
    tPath.setAttribute('d', `M${f(ax)},${f(ay)} H${f(hx)} C${f(hx + dx)},${f(ay)} ${f(cx - dx)},${f(cy)} ${f(cx)},${f(cy)}`);
    tDot.setAttribute('cx', cx.toFixed(1));
    tDot.setAttribute('cy', cy.toFixed(1));
    thread.dataset.tone = tone;
    return true;
  }

  function showThread(line, tone = 'bind') {
    threadLine = line; threadTone = tone;
    thread.classList.remove('is-on');
    if (!placeThread(line, tone)) return;
    void tPath.getBoundingClientRect();       // restart the draw
    thread.classList.add('is-on');
  }
  function hideThread() { threadLine = null; thread.classList.remove('is-on'); }

  // On a phone the rail shows one card: the one the active line points at.
  function showCard(src) {
    srcs.forEach((s) => s.classList.toggle('is-show', s === src));
  }

  let gen = 0;            // bumping this cancels a running sequence
  let inView = false;
  let hovering = false;
  let mode = 'auto';
  let resumeTimer = 0;

  function wait(ms, token) {
    return new Promise((resolve, reject) => {
      let left = ms;
      const tick = () => {
        if (token !== gen) return reject(new Error('cancelled'));
        if (inView && !hovering && !document.hidden) left -= 50;
        if (left <= 0) return resolve();
        setTimeout(tick, 50);
      };
      setTimeout(tick, 50);
    });
  }

  function resetProof() {
    lines.forEach((l) => l.classList.remove('is-active', 'is-bound', 'is-query', 'is-was'));
    lines.forEach((l) => { if (l.hasAttribute('data-query')) l.classList.add('is-was'); });
    srcs.forEach((s) => s.classList.remove('is-used', 'is-lit', 'is-q'));
    showCard(srcs[0]);
    hideThread();
    seal.classList.remove('is-on');
    dots.forEach((d) => d.classList.remove('is-done', 'is-now'));
    crCount.textContent = 'waiting';
    approveBtn.classList.remove('is-pressed', 'is-done');
  }

  function finalProof() {
    lines.forEach((l) => { l.classList.remove('is-active', 'is-query', 'is-was'); l.classList.add('is-bound'); });
    srcs.forEach((s) => { s.classList.remove('is-lit', 'is-q'); s.classList.add('is-used'); });
    dots.forEach((d) => { d.classList.remove('is-now'); d.classList.add('is-done'); });
    crCount.textContent = '8 of 8 passed';
    seal.classList.add('is-on');
    approveBtn.classList.add('is-done');
    hideThread();
  }

  function activate(line) {
    lines.forEach((l) => l.classList.toggle('is-active', l === line));
    srcs.forEach((s) => s.classList.remove('is-lit'));
  }
  function bind(line) {
    line.classList.remove('is-active');
    line.classList.add('is-bound');
    const s = srcFor(line);
    if (s) { s.classList.remove('is-lit', 'is-q'); s.classList.add('is-used'); }
    hideThread();
  }

  async function playLine(line, token) {
    activate(line);
    const card = srcFor(line);
    if (!card) {                              // the ask: nothing to source
      await wait(1300, token);
      bind(line);
      return;
    }
    showCard(card);
    if (line.hasAttribute('data-query')) {
      line.classList.add('is-query');
      card.classList.add('is-lit', 'is-q');
      showThread(line, 'query');
      await wait(2000, token);
      line.classList.remove('is-was');        // rewrite this line only
      await wait(500, token);
      line.classList.remove('is-query');
      card.classList.remove('is-q');
      showThread(line, 'bind');
      await wait(1300, token);
      bind(line);
      return;
    }
    card.classList.add('is-lit');
    showThread(line, 'bind');
    await wait(1550, token);
    bind(line);
  }

  async function play() {
    const token = ++gen;
    mode = 'auto';
    try {
      for (;;) {
        resetProof();
        await wait(800, token);
        for (const line of lines) await playLine(line, token);
        crCount.textContent = 'reading';
        for (let i = 0; i < dots.length; i++) {
          dots[i].classList.add('is-now');
          await wait(140, token);
          dots[i].classList.remove('is-now');
          dots[i].classList.add('is-done');
          crCount.textContent = `${i + 1} of 8`;
        }
        crCount.textContent = '8 of 8 passed';
        await wait(450, token);
        approveBtn.classList.add('is-pressed');
        await wait(220, token);
        approveBtn.classList.remove('is-pressed');
        approveBtn.classList.add('is-done');
        await wait(260, token);
        seal.classList.add('is-on');
        await wait(4200, token);
        proof.classList.add('is-fading');
        await wait(520, token);
        proof.classList.remove('is-fading');
      }
    } catch (_) { /* cancelled */ }
  }

  // Hover, focus or tap a line, or a source, to see the binding yourself.
  function inspect(line) {
    clearTimeout(resumeTimer);
    if (mode !== 'inspect') { gen++; mode = 'inspect'; proof.classList.remove('is-fading'); finalProof(); }
    lines.forEach((l) => l.classList.toggle('is-active', l === line));
    const card = srcFor(line);
    srcs.forEach((s) => s.classList.toggle('is-lit', s === card));
    if (card) { showCard(card); showThread(line, 'bind'); } else { hideThread(); }
  }

  function scheduleResume() {
    clearTimeout(resumeTimer);
    if (reduce.matches) return;
    resumeTimer = setTimeout(() => { if (mode === 'inspect') play(); }, 3200);
  }

  lines.forEach((line) => {
    const btn = $('.claim', line);
    btn.addEventListener('pointerenter', () => inspect(line));
    btn.addEventListener('focus', () => inspect(line));
    btn.addEventListener('click', () => inspect(line));
  });
  srcs.forEach((src) => {
    src.addEventListener('pointerenter', () => { const l = lineFor(src); if (l) inspect(l); });
  });
  proof.addEventListener('pointerenter', () => { hovering = true; clearTimeout(resumeTimer); });
  proof.addEventListener('pointerleave', () => { hovering = false; if (mode === 'inspect') scheduleResume(); });
  proof.addEventListener('focusout', (e) => { if (!proof.contains(e.relatedTarget) && mode === 'inspect') scheduleResume(); });

  // Start once the window has landed (motion.js announces it) and is in view.
  let started = false;
  let landed = reduce.matches || !document.documentElement.classList.contains('motion');
  const maybeStart = () => {
    if (inView && landed && !started && !reduce.matches) { started = true; play(); }
  };
  window.addEventListener('inreach:landed', () => { landed = true; maybeStart(); }, { once: true });
  new IntersectionObserver(([entry]) => {
    inView = entry.isIntersecting;
    maybeStart();
  }, { threshold: 0.3 }).observe(proof);

  /* ---------------------------------------------------------------- how it works: the scroll player */

  const track = $('.how-track');
  const steps = $$('.step');
  const scenes = $$('.scene');
  const railFill = $('.rail-fill');
  const howStage = $('.how-stage');
  let scene = -1;

  function setScene(i) {
    if (i === scene) return;
    scene = i;
    steps.forEach((s, k) => s.classList.toggle('is-on', k === i));
    scenes.forEach((s, k) => {
      s.classList.toggle('is-on', k === i);
      s.setAttribute('aria-hidden', String(k !== i));
    });
  }

  function syncHow() {
    const r = track.getBoundingClientRect();
    const total = Math.max(1, r.height - window.innerHeight);
    const p = clamp(-r.top / total, 0, 1);
    railFill.style.setProperty('--p', p.toFixed(4));
    setScene(Math.min(2, Math.floor(p * 3)));
  }

  function fitScenes() {
    const W = howStage.clientWidth;
    const H = howStage.clientHeight;
    const cs = getComputedStyle(scenes[0]);
    const cw = parseFloat(cs.getPropertyValue('--cw')) || 640;
    const ch = parseFloat(cs.getPropertyValue('--ch')) || 500;
    const pad = W < 600 ? 20 : 48;
    const s = Math.min(1, (W - pad) / cw, (H - pad) / ch);
    howStage.style.setProperty('--s', Math.max(0.4, s).toFixed(3));
  }

  steps.forEach((step, i) => {
    step.addEventListener('click', () => {
      const r = track.getBoundingClientRect();
      const total = r.height - window.innerHeight;
      const top = window.scrollY + r.top + total * ((i + 0.5) / 3);
      if (scrollTo) scrollTo(top);
      else window.scrollTo({ top, behavior: reduce.matches ? 'auto' : 'smooth' });
    });
  });

  // stagger the reading: marks, then the facts list, then the ranked rows
  $$('.scene-read .paper mark').forEach((m, i) => m.style.setProperty('--d', (0.15 + i * 0.12) + 's'));
  $$('.scene-read .read-panel li').forEach((li, i) => li.style.setProperty('--d', (0.35 + i * 0.1) + 's'));
  $$('.scene-rank .row').forEach((row, i) => row.style.setProperty('--d', (0.1 + i * 0.14) + 's'));

  // signal strips: ninety days of activity, the recent weeks in the binding colour
  $$('.strip[data-strip]').forEach((el) => {
    const vals = el.dataset.strip.split(',').map(Number);
    el.innerHTML = vals.map((v, i) => `<i class="${i >= vals.length - 3 && v > 0 ? 'hot' : ''}" style="--h:${v}"></i>`).join('');
  });

  /* ---------------------------------------------------------------- redaction test */

  const redact = $('#redact');
  const redactBtn = $('#redact-btn');
  const bodies = $$('.rl-body', redact);
  const words = (t) => (t.match(/[\p{L}\p{N}$’']+/gu) || []).length;

  bodies.forEach((b) => $$('.own', b).forEach((o, i) => o.style.setProperty('--d', (i * 0.08) + 's')));

  function syncCounts(on) {
    bodies.forEach((b) => {
      const total = words(b.textContent);
      const own = $$('.own', b).reduce((n, o) => n + words(o.textContent), 0);
      const label = $(`[data-count-for="${b.dataset.letter}"]`, redact);
      label.textContent = on ? `${total - own} of ${total} words survive` : `${total} words`;
    });
  }
  syncCounts(false);

  redactBtn.addEventListener('click', () => {
    const on = redactBtn.getAttribute('aria-pressed') !== 'true';
    redactBtn.setAttribute('aria-pressed', String(on));
    redact.classList.toggle('is-redacted', on);
    redactBtn.textContent = on ? 'Show the words again' : 'Run the redaction test';
    syncCounts(on);
  });

  /* ---------------------------------------------------------------- wiring */

  let ticking = false;
  function onScroll() {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(() => { ticking = false; syncNav(); syncHow(); });
  }

  let lastW = window.innerWidth;
  let resizeTimer = 0;
  function onResize() {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      fitScenes();
      syncHow();
      syncNav();
      if (threadLine) { placeThread(threadLine, threadTone); }
      if (Math.abs(window.innerWidth - lastW) > 60) { lastW = window.innerWidth; paintAll(); }
      else { paintClouds($('canvas[data-clouds="stage"]')); }
    }, 140);
  }

  window.addEventListener('scroll', onScroll, { passive: true });
  window.addEventListener('resize', onResize);

  fitScenes();
  syncHow();
  syncNav();
  paintAll();

  // Fonts change line breaks: repaint and re-aim once they land.
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(() => {
      paintAll();
      fitScenes();
      if (threadLine) placeThread(threadLine, threadTone);
    });
  }
}
