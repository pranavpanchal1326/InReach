/**
 * docs/16: "24px, always present: a contextual keymap on the left, pipeline
 * state on the right".
 *
 * **It is 30px, not 24.** `prototype/draft-review.html` resolved it to 30 when
 * the bar was actually drawn with `--text-sm` in it, and 24 clips the
 * descenders of the key caps. docs/16 predates the built prototype; the
 * prototype is the design record rule 5 diffs against, so it wins, and the
 * difference is written here rather than left for someone to find with a
 * ruler.
 *
 * **The left side is generated, not written.** It reads the keymap registry,
 * so §6.3's "every binding appears in the status bar or the command palette"
 * is a property of the code rather than a promise about it: a binding that
 * exists and is not `quiet` is here, and a screen cannot add one without it
 * appearing.
 *
 * **When they do not fit, the keymap gives way, never the pipeline state.**
 * The bindings sit in their own clipping row and the state on the right
 * keeps its full width: every binding is also in the command palette, and
 * the queue counts are nowhere else. S2 gained `P Open profile` and the
 * single row clipped the counts to "generating 3 · r…" at 1440px.
 */

import { useBindings } from '../lib/keyboard/useKeymap';
import { Kbd } from './atoms';

export function StatusBar({ right }: { right: string }): React.ReactNode {
  const bindings = useBindings();
  const shown = bindings.filter(({ binding }) => !binding.quiet);

  return (
    <div className="statusbar">
      <div className="keys">
        {shown.map(({ key, binding }) => (
          <div className="g" key={key}>
            <Kbd combo={key} />
            {binding.label}
          </div>
        ))}
      </div>
      <div className="right">{right}</div>
    </div>
  );
}
