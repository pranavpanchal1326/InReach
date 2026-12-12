/* InReach site: the landing and the pages around it.

   The subpages share one head, one nav and one footer, injected from
   partials/ so a change is made once. The four legal pages are rendered from
   docs/legal/*.md at build time: those files are the policy, and their README
   says nothing may hold a second copy of them. */

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { defineConfig } from 'vite';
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
  const metaHtml = operatorGaps(new Marked().parseInline(meta.replace(/\n/g, ' ')));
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

function pages() {
  const partial = (name) => readFileSync(resolve(here, 'partials', `${name}.html`), 'utf8');
  return {
    name: 'inreach-pages',
    transformIndexHtml: {
      order: 'pre',
      handler: (html) => html
        .replace(/<!--@legal:([\w-]+)-->/g, (_, slug) => renderLegal(slug))
        .replace(/<!--@(\w+)-->/g, (_, name) => partial(name)),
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

export default defineConfig({
  input: {
    main: resolve(here, 'index.html'),
    signin: resolve(here, 'signin/index.html'),
    access: resolve(here, 'access/index.html'),
    ...Object.fromEntries(LEGAL.map(([slug]) => [slug, resolve(here, `${slug}/index.html`)])),
  },
  plugins: [pages()],
  build: {
    // three.js is its own chunk and loads after first paint; it is the only one past 500 kB
    chunkSizeWarningLimit: 560,
  },
});
