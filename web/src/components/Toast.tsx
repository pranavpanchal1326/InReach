/**
 * The undo affordance. One toast, one timer, no stack.
 *
 * The design thesis's send is "Sending in 10s · Undo", and a stack of toasts
 * would mean two pending undos with no way to say which `⌘Z` takes. So the
 * newest message replaces the oldest and the timer restarts: at most one
 * reversible action is ever outstanding.
 */

import { createContext, useCallback, useContext, useMemo, useRef, useState } from 'react';
import { Kbd } from './atoms';

interface Message {
  text: string;
  undo?: string;
}

const ToastContext = createContext<((text: string, undo?: string) => void) | null>(null);

export function ToastProvider({ children }: { children: React.ReactNode }): React.ReactNode {
  const [message, setMessage] = useState<Message | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const say = useCallback((text: string, undo?: string) => {
    setMessage(undo === undefined ? { text } : { text, undo });
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setMessage(null), 2600);
  }, []);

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
          <span className="u">
            <Kbd combo="Mod+z" />
            {message.undo}
          </span>
        ) : null}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): (text: string, undo?: string) => void {
  const say = useContext(ToastContext);
  if (say === null) throw new Error('useToast outside ToastProvider');
  return say;
}
