/* InReach site: the landing and the pages around it.

   The subpages share one head, one nav and one footer, injected from
   partials/ so a change is made once. The four legal pages are rendered from
   docs/legal/*.md at build time: those files are the policy, and their README
   says nothing may hold a second copy of them.

   Three settings, all read at build time and all optional (README, "The site"):
     SITE_URL              where the site is served; canonical links, Open Graph
                           and the sitemap need an absolute address, so without
                           it they are left out rather than guessed
     VITE_APP_URL          the app's origin; every "Sign in", "Get started" and
                           "Write your first letter" goes there. Without it they
                           fall back to the early-access page and the sign-in
                           page says sign-in is not open yet. `vite` (dev) uses
                           the app's own dev server, http://localhost:5173, so
                           the two halves link to each other out of the box
     VITE_ACCESS_ENDPOINT  where an early-access request is POSTed as JSON;
                           without it the form says so and sends nothing */

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { defineConfig, loadEnv } from 'vite';
import { Marked } from 'marked';

const here = import.meta.dirname;
const LEGAL_DIR = resolve(here, '../docs/legal');
const LEGAL = [
  ['privacy', 'Privacy policy'],
  ['terms', 'Terms of use'],
  ['acceptable-use', 'Acceptable use'],
  ['data-processing', 'If you received a letter'],
];

const slugify = (t) => t.toLowerCase().replace(/<[^>]+>/g, '').replace(/&[a-z]+;/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
const escapeHtml = (t) => t.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

/* "[OPERATOR: legal name]" is a gap the operator must fill. Shown, never hidden. */
const operatorGaps = (html) => html.replace(/\[OPERATOR:\s*([^\]]+?)\]/gs, (_, what) =>
  `<span class="op-gap" title="To be filled in by the operator before launch">${what.replace(/\s+/g, ' ').trim()}</span>`);

function renderLegal(slug) {
  const entry = LEGAL.find(([s]) => s === slug);
  if (!entry) throw new Error(`no legal document called ${slug}`);
  const md = readFileSync(resolve(LEGAL_DIR, `${slug}.md`), 'utf8').replace(/\r\n/g, '\n');

  // the title and the version line are set in the header, not in the body
  const [, title = entry[1], meta = '', body = md] = md.match(/^#\s+(.+?)\n+(\*\*Version\*\*[\s\S]+?)\n\n([\s\S]*)$/) || [];

  const toc = [];
  const marked = new Marked({
    gfm: true,
    renderer: {
      heading({ tokens, depth }) {
        const text = this.parser.parseInline(tokens);
        const id = slugify(text);
        if (depth === 2) toc.push([id, text]);
        return `<h${depth} id="${id}">${text}</h${depth}>\n`;
      },
      link({ href, tokens }) {
        const text = this.parser.parseInline(tokens);
        const local = href.match(/^([\w-]+)\.md(#.*)?$/);
        if (local) return `<a href="/${local[1]}/${local[2] || ''}">${text}</a>`;
        return `<a href="${href}" rel="noopener">${text}</a>`;
      },
      table(token) {
        const head = token.header.map((c) => `<th>${this.parser.parseInline(c.tokens)}</th>`).join('');
        const rows = token.rows.map((r) => `<tr>${r.map((c) => `<td>${this.parser.parseInline(c.tokens)}</td>`).join('')}</tr>`).join('\n');
        return `<div class="lg-table"><table><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table></div>\n`;
      },
    },
  });

  const article = operatorGaps(marked.parse(body));
  // the same instance as the body, so a `terms.md` link in the version line
  // is rewritten to /terms/ like every other cross-document link
  const metaHtml = operatorGaps(marked.parseInline(meta.replace(/\n/g, ' ')));
  const docs = LEGAL.map(([s, t]) =>
    `<li><a href="/${s}/"${s === slug ? ' aria-current="page"' : ''}>${t}</a></li>`).join('');
  const onPage = toc.map(([id, t]) => `<li><a href="#${id}">${t}</a></li>`).join('');

  return `
<header class="pg-band">
  <div class="sky" aria-hidden="true"></div>
  <canvas class="sky-gl" aria-hidden="true"></canvas>
  <div class="pg-band-copy container rise">
    <p class="pg-kicker mono">Legal · ${escapeHtml(entry[1])}</p>
    <h1 class="pg-title">${title}</h1>
    <p class="lg-meta">${metaHtml}</p>
  </div>
</header>
<main class="lg container" id="main">
  <aside class="lg-side rise">
    <nav aria-label="Legal documents"><p class="lg-side-h">Documents</p><ul class="lg-docs">${docs}</ul></nav>
    <nav aria-label="On this page"><p class="lg-side-h">On this page</p><ol class="lg-toc">${onPage}</ol></nav>
  </aside>
  <article class="lg-doc glass rise">
    <p class="lg-note"><b>Draft for review.</b> These pages describe what the code does. No lawyer has read them yet, and the highlighted gaps are filled in by the operator before launch.</p>
    ${article}
  </article>
</main>`;
}

const attr = (t) => t.replace(/&(?![a-z#0-9]+;)/gi, '&amp;').replace(/"/g, '&quot;');

/* The way into the app, settled at build time so no page flashes the wrong
   button first. Three markers, all in the page source:
     <a data-app-link="/intake" href="/access/">  points at the app when its
                                                  address is known; the href
                                                  is the fallback when not
     data-app-open                                shown only when it is known
     data-app-closed                              shown only when it is not
   and data-app-labelledby="id" swaps an aria-labelledby for the open state.
   Hiding is the `hidden` attribute, so the markup nests freely. */
function appLinks(html, appUrl) {
  const open = Boolean(appUrl);
  const hide = (attrs, on) => {
    const bare = attrs.replace(/\s+hidden(?=\s|$)/g, '');
    return on ? `${bare} hidden` : bare;
  };
  return html
    .replace(/<a\b([^>]*\sdata-app-link="([^"]*)"[^>]*)>/g, (tag, attrs, path) => {
      if (!open) return tag;
      const href = ` href="${attr(appUrl + path)}"`;
      const moved = /\shref="[^"]*"/.test(attrs) ? attrs.replace(/\shref="[^"]*"/, href) : attrs + href;
      return `<a${/\sdata-app-(?:open|closed)\b/.test(moved) ? moved : hide(moved, false)}>`;
    })
    .replace(/<([a-z][\w-]*)\b([^>]*\sdata-app-(open|closed)\b[^>]*)>/g, (tag, name, attrs, which) =>
      `<${name}${hide(attrs, (which === 'open') !== open)}>`)
    .replace(/\saria-labelledby="[^"]*"([^>]*)\sdata-app-labelledby="([^"]*)"/g, (all, between, id) =>
      open ? ` aria-labelledby="${id}"${between}` : all.replace(/\sdata-app-labelledby="[^"]*"/, ''));
}

/* Open Graph and Twitter card tags, from each page's own <title> and
   description so they cannot drift from it. The card image is the film's
   poster, which shows no names. */
function social(html, path, siteUrl) {
  const title = (html.match(/<title>([^<]*)<\/title>/) || [])[1] || 'InReach';
  const description = (html.match(/<meta name="description" content="([^"]*)">/) || [])[1];
  const tags = [
    '<meta property="og:site_name" content="InReach">',
    '<meta property="og:type" content="website">',
    `<meta property="og:title" content="${attr(title)}">`,
    description && `<meta property="og:description" content="${attr(description)}">`,
  ];
  if (siteUrl) {
    const url = siteUrl + path.replace(/index\.html$/, '');
    tags.push(
      `<link rel="canonical" href="${attr(url)}">`,
      `<meta property="og:url" content="${attr(url)}">`,
      `<meta property="og:image" content="${attr(siteUrl)}/film/poster.jpg">`,
      '<meta property="og:image:width" content="1920">',
      '<meta property="og:image:height" content="1080">',
      '<meta property="og:image:alt" content="The InReach app open on its résumé screen, where you paste the résumé every founder is ranked against.">',
      '<meta name="twitter:card" content="summary_large_image">',
      `<meta name="twitter:image" content="${attr(siteUrl)}/film/poster.jpg">`,
    );
  } else {
    tags.push('<meta name="twitter:card" content="summary">');
  }
  return html.replace('</head>', `${tags.filter(Boolean).join('\n')}\n</head>`);
}

const PAGES = ['/', '/signin/', '/access/', ...LEGAL.map(([slug]) => `/${slug}/`)];

function pages(siteUrl, appUrl) {
  const partial = (name) => readFileSync(resolve(here, 'partials', `${name}.html`), 'utf8');
  return {
    name: 'inreach-pages',
    transformIndexHtml: {
      order: 'pre',
      handler: (html, ctx) => social(
        appLinks(
          html
            .replace(/<!--@legal:([\w-]+)-->/g, (_, slug) => renderLegal(slug))
            .replace(/<!--@(\w+)-->/g, (_, name) => partial(name)),
          appUrl,
        ),
        ctx.path,
        siteUrl,
      ),
    },
    generateBundle() {
      // A sitemap is a list of absolute addresses, so it exists only when the
      // address is known; robots.txt points at it when it does.
      const robots = ['User-agent: *', 'Allow: /'];
      if (siteUrl) {
        robots.push(`Sitemap: ${siteUrl}/sitemap.xml`);
        const urls = PAGES.map((p) => `  <url><loc>${siteUrl}${p}</loc></url>`).join('\n');
        this.emitFile({
          type: 'asset',
          fileName: 'sitemap.xml',
          source: `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls}\n</urlset>\n`,
        });
      }
      this.emitFile({ type: 'asset', fileName: 'robots.txt', source: `${robots.join('\n')}\n` });
    },
    configureServer(server) {
      // the policy and the partials are not modules, so tell the page when they change
      server.watcher.add([LEGAL_DIR, resolve(here, 'partials')]);
      server.watcher.on('change', (file) => {
        if (/[\\/](legal|partials)[\\/]/.test(file)) server.ws.send({ type: 'full-reload' });
      });
    },
  };
}

export default defineConfig(({ mode, command }) => {
  const env = loadEnv(mode, here, '');
  const trim = (url) => (url || '').replace(/\/+$/, '');
  const appUrl = trim(env.VITE_APP_URL) || (command === 'serve' ? 'http://localhost:5173' : '');
  return {
  input: {
    main: resolve(here, 'index.html'),
    signin: resolve(here, 'signin/index.html'),
    access: resolve(here, 'access/index.html'),
    ...Object.fromEntries(LEGAL.map(([slug]) => [slug, resolve(here, `${slug}/index.html`)])),
  },
  plugins: [pages(trim(env.SITE_URL), appUrl)],
  // Polling only in a container, where edits on the host raise no events.
  server: process.env.VITE_POLL ? { watch: { usePolling: true, interval: 300 } } : {},
  build: {
    // three.js is its own chunk and loads after first paint; it is the only one past 500 kB
    chunkSizeWarningLimit: 560,
  },
  };
});
