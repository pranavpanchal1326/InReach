/**
 * The undo affordance. One toast, one timer, no stack.
 *
 * The design thesis's send is "Sending in 10s · Undo", and a stack of toasts
 * would mean two pending undos with no way to say which `⌘Z` takes. So the
 * newest message replaces the oldest and the timer restarts: at most one
 * reversible action is ever outstanding.
 *
 * **An undo is a function, not a label.** This component used to take the
 * word "Undo" and draw `⌘Z` beside it — and nothing anywhere bound `⌘Z`. The
 * prompt appeared after approving a letter, the one action in the product a
 * person most wants to take back, and pressing it did nothing. So a toast
 * offers undo only when the caller hands over the code that performs it, and
 * then the offer is real twice over: the keystroke is bound for as long as
 * the toast is up, and the words are a button for anyone not on a keyboard.
 */

import { createContext, useCallback, useContext, useMemo, useRef, useState } from 'react';
import { useKeymap } from '../lib/keyboard/useKeymap';
import { Kbd } from './atoms';

interface Message {
  text: string;
  undo?: () => void;
}

type Say = (text: string, undo?: () => void) => void;

const ToastContext = createContext<Say | null>(null);

/** How long a plain confirmation stays up. */
const PLAIN_MS = 2600;

/** Longer when there is something to take back: reading, then deciding. */
const UNDO_MS = 6000;

export function ToastProvider({ children }: { children: React.ReactNode }): React.ReactNode {
  const [message, setMessage] = useState<Message | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const say = useCallback<Say>((text, undo) => {
    setMessage(undo === undefined ? { text } : { text, undo });
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setMessage(null), undo ? UNDO_MS : PLAIN_MS);
  }, []);

  const undo = useCallback(() => {
    const pending = message?.undo;
    if (!pending) return;
    clearTimeout(timer.current);
    setMessage(null);
    pending();
  }, [message]);

  // Bound only while there is something to undo, so `⌘Z` is never a
  // shortcut that silently does nothing, and the status bar never lists one.
  useKeymap('toast', message?.undo ? { 'Mod+z': { label: 'Undo', run: undo } } : {});

  const value = useMemo(() => say, [say]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      {/* `aria-live="polite"` and not `assertive`: the toast confirms what the
          user just did, so interrupting them mid-sentence to read it back is
          worse than waiting for a pause. */}
      <div className="toast" data-on={message ? '1' : '0'} role="status" aria-live="polite">
        <span>{message?.text ?? ''}</span>
        {message?.undo ? (
          <button type="button" className="u" onClick={undo}>
            <Kbd combo="Mod+z" />
            Undo
          </button>
        ) : null}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): Say {
  const say = useContext(ToastContext);
  if (say === null) throw new Error('useToast outside ToastProvider');
  return say;
}
