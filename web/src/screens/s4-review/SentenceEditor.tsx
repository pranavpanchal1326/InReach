/**
 * S4's in-place edit of one sentence — "Edit line" on the active line.
 *
 * **The preview is the server's rule, read ahead.** Under the field, each
 * citation the sentence carries says whether it will survive: a citation
 * stays only where the words it covered are still in the sentence, verbatim
 * or differing only in case (`margin/generate/revise.py::reanchor`, mirrored
 * by `stillCited`). It is a preview and not the decision — the server
 * re-anchors, re-runs every gate, and its answer replaces the draft on screen
 * — but a person rewriting a sentence should see, before saving, that cutting
 * "in March" cuts the source with it.
 *
 * **Why it is drawn below the letter and not inside the line.** The lines are
 * `role="option"` in a listbox, and an option's children are presentational:
 * a text field inside one is announced as nothing at all. The edited line is
 * dimmed in place, and the field sits directly under the letter, labelled
 * with the line it replaces.
 *
 * Save and Cancel are buttons beside the field. Enter also saves, because a
 * sentence is one line and the server folds newlines into spaces anyway, and
 * Escape also cancels through the app's Escape stack (`useEscape`) — both are
 * what a text field already does, so neither needs to be taught.
 */

import { useEffect, useRef, useState } from 'react';
import type { Sentence } from '../../lib/api/schema';

/** The server's re-anchoring test: is `cited` still in `text`? */
export function stillCited(text: string, cited: string): boolean {
  if (!cited) return false;
  if (text.includes(cited)) return true;
  const low = text.toLowerCase();
  // Case-insensitive only where lowering moves no character, as on the server.
  if (low.length !== text.length || cited.toLowerCase().length !== cited.length) return false;
  return low.includes(cited.toLowerCase());
}

export function SentenceEditor({
  sentence,
  line,
  saving,
  onSave,
  onCancel,
}: {
  sentence: Sentence;
  /** 1-based, as the letter numbers its lines. */
  line: number;
  saving: boolean;
  onSave: (text: string) => void;
  onCancel: () => void;
}): React.ReactNode {
  const [value, setValue] = useState(sentence.text);
  const field = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    const el = field.current;
    if (!el) return;
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
  }, []);

  const hint = `edit-${sentence.ordinal}-hint`;
  const citations = sentence.bindings.map((binding) => ({
    binding,
    cited: sentence.text.slice(binding.span[0], binding.span[1]),
  }));

  return (
    <div className="edit">
      <label className="edit-label" htmlFor={`edit-${sentence.ordinal}`}>
        Line {line}, as you want it
      </label>
      <textarea
        id={`edit-${sentence.ordinal}`}
        ref={field}
        className="edit-field"
        rows={2}
        value={value}
        readOnly={saving}
        aria-describedby={hint}
        onChange={(event) => setValue(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault();
            if (!saving) onSave(value);
          }
        }}
      />
      <ul className="edit-cites" id={hint}>
        {citations.length === 0 ? (
          <li>
            No citation. Fine for your own words; a claim about them, with nothing to cite,
            will be refused.
          </li>
        ) : (
          citations.map(({ binding, cited }) => {
            const kept = stillCited(value, cited);
            return (
              <li key={binding.fact_id} data-kept={kept ? '1' : '0'}>
                {kept ? 'Keeps' : 'Drops'} the citation for “{cited}”
                {kept ? '' : ', because those words are gone'}
              </li>
            );
          })
        )}
      </ul>
      <div className="edit-actions">
        <button
          type="button"
          className="btn btn--primary"
          disabled={saving || value.trim() === ''}
          onClick={() => onSave(value)}
        >
          {saving ? 'Saving and re-checking…' : 'Save line'}
        </button>
        <button type="button" className="btn btn--ghost" disabled={saving} onClick={onCancel}>
          Cancel
        </button>
        <span className="edit-note">Saving re-runs every check.</span>
      </div>
    </div>
  );
}
