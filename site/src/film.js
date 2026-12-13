/* The film, self-hosted.
   In view, a silent seven-second loop plays in the frame. Play swaps in the
   full 81-second film with sound and a minimal player; chapters seek. When it
   ends, the frame goes back to the loop. */

const fmt = (s) => {
  s = Math.max(0, Math.floor(s || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
};

export function mountFilm(root, { reduced = false, scrollTo = null } = {}) {
  const frame = root.querySelector('.film-frame');
  const video = root.querySelector('video');
  const playBtn = root.querySelector('.film-play');
  const toggle = root.querySelector('.film-toggle');
  const muteBtn = root.querySelector('.film-mute');
  const fsBtn = root.querySelector('.film-fs');
  const bar = root.querySelector('.film-bar');
  const fill = root.querySelector('.film-fill');
  const timeEl = root.querySelector('.film-time');
  const chapters = Array.from(root.querySelectorAll('[data-t]'));
  const ccBtn = root.querySelector('.film-cc');
  const TEASER = video.dataset.teaser;
  const FILM = video.dataset.film;
  let full = false;
  let inView = false;
  let cc = true;
  let arriving = false;

  // captions belong to the full film only; the teaser is silent
  function syncTrack() {
    const t = video.textTracks && video.textTracks[0];
    if (t) t.mode = full && cc ? 'showing' : 'disabled';
    ccBtn.setAttribute('aria-pressed', String(cc));
  }

  function teaser() {
    full = false;
    root.classList.remove('is-playing', 'is-paused');
    video.loop = true; video.muted = true; video.controls = false;
    video.src = TEASER;
    syncTrack();
    if (inView && !reduced) video.play().catch(() => {});
  }

  function startFilm(at = 0) {
    if (!full) {
      full = true;
      video.loop = false;
      video.muted = false;
      video.src = FILM;
      root.classList.add('is-playing');
      syncTrack();
    }
    const go = () => { video.currentTime = at; if (!arriving) video.play().catch(() => {}); };
    if (video.readyState >= 1) go(); else video.addEventListener('loadedmetadata', go, { once: true });
    toggle.focus({ preventScroll: true });
  }

  playBtn.addEventListener('click', () => startFilm(0));
  toggle.addEventListener('click', () => { if (video.paused) video.play(); else video.pause(); });
  video.addEventListener('click', () => { if (full) { if (video.paused) video.play(); else video.pause(); } });
  muteBtn.addEventListener('click', () => {
    video.muted = !video.muted;
    muteBtn.setAttribute('aria-pressed', String(video.muted));
    muteBtn.setAttribute('aria-label', video.muted ? 'Unmute' : 'Mute');
  });
  ccBtn.addEventListener('click', () => { cc = !cc; syncTrack(); });
  fsBtn.addEventListener('click', () => {
    if (document.fullscreenElement) document.exitFullscreen();
    else (frame.requestFullscreen || frame.webkitRequestFullscreen)?.call(frame);
  });

  video.addEventListener('play', () => { root.classList.remove('is-paused'); toggle.setAttribute('aria-label', 'Pause'); });
  video.addEventListener('pause', () => { if (full && !arriving) root.classList.add('is-paused'); toggle.setAttribute('aria-label', 'Play'); });
  video.addEventListener('ended', () => { if (full) teaser(); });
  video.addEventListener('timeupdate', () => {
    if (!full || !video.duration) return;
    const p = video.currentTime / video.duration;
    fill.style.transform = `scaleX(${p.toFixed(4)})`;
    bar.setAttribute('aria-valuenow', String(Math.round(p * 100)));
    bar.setAttribute('aria-valuetext', `${fmt(video.currentTime)} of ${fmt(video.duration)}`);
    timeEl.textContent = `${fmt(video.currentTime)} / ${fmt(video.duration)}`;
    let on = -1;
    chapters.forEach((c, i) => { if (video.currentTime >= Number(c.dataset.t) - 0.2) on = i; });
    chapters.forEach((c, i) => c.classList.toggle('is-on', i === on));
  });

  // scrub: click or drag along the bar, arrow keys step five seconds, and
  // Home/End go to either end — the keys a role="slider" promises
  const seekTo = (clientX) => {
    if (!full || !video.duration) return;
    const r = bar.getBoundingClientRect();
    video.currentTime = Math.min(1, Math.max(0, (clientX - r.left) / r.width)) * video.duration;
  };
  bar.addEventListener('pointerdown', (e) => {
    seekTo(e.clientX);
    bar.setPointerCapture(e.pointerId);
    const move = (ev) => seekTo(ev.clientX);
    bar.addEventListener('pointermove', move);
    bar.addEventListener('pointerup', () => bar.removeEventListener('pointermove', move), { once: true });
  });
  bar.addEventListener('keydown', (e) => {
    if (!full) return;
    const to = {
      ArrowRight: video.currentTime + 5, ArrowUp: video.currentTime + 5,
      ArrowLeft: video.currentTime - 5, ArrowDown: video.currentTime - 5,
      Home: 0, End: video.duration,
    }[e.key];
    if (to === undefined || !Number.isFinite(to)) return;
    video.currentTime = Math.min(video.duration || 0, Math.max(0, to));
    e.preventDefault();
  });
  root.addEventListener('keydown', (e) => {
    if (!full || e.target === bar) return;
    if (e.key === 'k' || (e.key === ' ' && e.target === frame)) { e.preventDefault(); if (video.paused) video.play(); else video.pause(); }
  });

  chapters.forEach((c) => c.addEventListener('click', () => startFilm(Number(c.dataset.t))));

  /* anything marked data-film-play elsewhere (the hero button) brings you
     here, then starts at 0:00 once the frame has arrived. Sound is unlocked
     inside the click, which is the only moment every browser allows it. */
  document.querySelectorAll('[data-film-play]').forEach((a) => a.addEventListener('click', (e) => {
    e.preventDefault();
    if (!scrollTo) { frame.scrollIntoView({ block: 'center' }); startFilm(0); return; }
    arriving = true;
    startFilm(0);
    video.pause();
    scrollTo(frame, {
      offset: -Math.max(80, (window.innerHeight - frame.offsetHeight) / 2),
      onComplete: () => { arriving = false; video.currentTime = 0; video.play().catch(() => {}); },
    });
  }));

  new IntersectionObserver(([e]) => {
    inView = e.isIntersecting;
    if (full) { if (!inView && !video.paused) video.pause(); return; }
    if (inView && !reduced) video.play().catch(() => {}); else video.pause();
  }, { threshold: 0.35 }).observe(frame);

  teaser();
}
