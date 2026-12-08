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
 */

import { useBindings } from '../lib/keyboard/useKeymap';
import { Kbd } from './atoms';

export function StatusBar({ right }: { right: string }): React.ReactNode {
  const bindings = useBindings();
  const shown = bindings.filter(({ binding }) => !binding.quiet);

  return (
    <div className="statusbar">
      {shown.map(({ key, binding }) => (
        <div className="g" key={key}>
          <Kbd combo={key} />
          {binding.label}
        </div>
      ))}
      <div className="right">{right}</div>
    </div>
  );
}
