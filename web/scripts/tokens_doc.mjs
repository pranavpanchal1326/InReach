/**
 * Appendix A must list exactly the tokens `prototype/tokens.css` defines.
 *
 * This is not one of §6.6's five rules. It is here because Appendix A is a
 * restatement of a file — the same shape of problem as `docs/22` F0, two
 * incompatible schemas in one repository — and §11.13's answer to that is a CI
 * job rather than a convention. Appendix B is generated; Appendix A is at least
 * checked, which costs forty lines and catches the drift that matters: a token
 * added, removed or renamed without the document following.
 *
 * It deliberately does **not** compare values. Appendix A groups and abbreviates
 * (`--text-xs 11` for `11px`, `.04` for `0.04`), and a checker strict enough to
 * compare those would have to re-implement the formatting — at which point it
 * should generate the appendix instead. Names are where renames and omissions
 * hide, and names are what this asserts.
 *
 *   node web/scripts/tokens_doc.mjs
 */

import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO = resolve(HERE, '../..');

const css = readFileSync(resolve(REPO, 'web/src/tokens/tokens.css'), 'utf8');
const doc = readFileSync(resolve(REPO, 'BLUEPRINT.md'), 'utf8');

// Not anchored to the start of a line: tokens.css packs the space scale four
// declarations to a line, and an anchored pattern saw only the first of each —
// which made the checker report --s-10..12 as undefined and miss --s-5 and
// --s-9 entirely. A `var(--x)` reference has no colon after it, so matching
// `--name:` anywhere is both sufficient and safe.
const defined = new Set([...css.matchAll(/(--[\w-]+)\s*:/g)].map((m) => m[1]));

const appendixA = doc.split('## Appendix A — Token reference')[1]?.split('```')[1];
if (!appendixA) {
  console.log('FAIL  Appendix A’s fenced token block was not found in BLUEPRINT.md');
  process.exit(1);
}
const documented = new Set([...appendixA.matchAll(/(--[\w-]+)/g)].map((m) => m[1]));

const missing = [...defined].filter((t) => !documented.has(t)).sort();
const phantom = [...documented].filter((t) => !defined.has(t)).sort();

for (const t of missing) {
  console.log(`FAIL  ${t} is defined in prototype/tokens.css and absent from Appendix A`);
}
for (const t of phantom) {
  console.log(`FAIL  ${t} is listed in Appendix A and not defined in prototype/tokens.css`);
}

if (missing.length === 0 && phantom.length === 0) {
  console.log(`PASS  Appendix A lists all ${defined.size} tokens, and no others`);
  process.exit(0);
}
process.exit(1);
