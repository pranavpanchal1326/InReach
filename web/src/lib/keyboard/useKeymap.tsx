/**
 * The React surface of §6.3's registry: one listener, declared bindings.
 *
 * `KeymapProvider` installs the only `keydown` listener in the application
 * and owns the two reserved keys. Everything else calls `useKeymap`.
 *
 * **Why Escape is a stack and not a binding.** §6.3 says Escape is global and
 * cannot be shadowed, but what it closes depends on what is open — the
 * palette, then a dialog, then nothing. A component that bound Escape
 * directly would be shadowing it, which is the thing the rule forbids. So the
 * provider owns Escape and `useEscape` registers a dismissal onto a stack it
 * pops from. The key stays global; the meaning is contributed.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { registry, type Binding, type Keymap } from './registry';

interface KeymapContextValue {
  paletteOpen: boolean;
  setPaletteOpen: (open: boolean) => void;
  pushEscape: (handler: () => void) => () => void;
  /** Bumped whenever the scope stack changes, so readers re-render. */
  revision: number;
}

const KeymapContext = createContext<KeymapContextValue | null>(null);

export function KeymapProvider({ children }: { children: ReactNode }): ReactNode {
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [revision, setRevision] = useState(0);
  const escapes = useRef<(() => void)[]>([]);
  const openRef = useRef(paletteOpen);
  openRef.current = paletteOpen;

  const pushEscape = useCallback((handler: () => void) => {
    escapes.current.push(handler);
    return () => {
      const at = escapes.current.indexOf(handler);
      if (at !== -1) escapes.current.splice(at, 1);
    };
  }, []);

  useEffect(() => registry.subscribe(() => setRevision((r) => r + 1)), []);

  useEffect(() => {
    registry.setGlobals({
      'Mod+k': {
        label: 'Command palette',
        run: () => setPaletteOpen(!openRef.current),
      },
      Escape: {
        label: 'Dismiss',
        run: () => {
          if (openRef.current) {
            setPaletteOpen(false);
            return;
          }
          escapes.current.at(-1)?.();
        },
      },
    });
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent): void => {
      // A key the user is still composing (IME) is not a shortcut.
      if (event.isComposing) return;
      if (registry.dispatch(event)) event.preventDefault();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const value = useMemo<KeymapContextValue>(
    () => ({ paletteOpen, setPaletteOpen, pushEscape, revision }),
    [paletteOpen, pushEscape, revision],
  );

  return <KeymapContext.Provider value={value}>{children}</KeymapContext.Provider>;
}

function useKeymapContext(): KeymapContextValue {
  const value = useContext(KeymapContext);
  if (value === null) {
    throw new Error('useKeymap outside KeymapProvider: there would be no listener to dispatch.');
  }
  return value;
}

/**
 * Declare a scope. Pushed on mount, popped on unmount, topmost wins.
 *
 * The bindings object is read through a ref, so a handler closing over fresh
 * state does not re-push the scope on every render — re-pushing would reorder
 * the stack under a nested scope and silently change which one wins.
 */
export function useKeymap(id: string, bindings: Keymap): void {
  const latest = useRef(bindings);
  latest.current = bindings;
  // The set of keys, not their handlers, is what the scope's identity depends
  // on: a scope that gained a binding must be re-pushed, one whose handler
  // closed over a new value must not.
  const shape = Object.keys(bindings).sort().join('|');
  useEffect(() => {
    const stable: Keymap = {};
    for (const key of Object.keys(latest.current)) {
      stable[key] = {
        get label() {
          return latest.current[key]?.label ?? '';
        },
        get quiet() {
          return latest.current[key]?.quiet ?? false;
        },
        run: () => latest.current[key]?.run(),
      } as Binding;
    }
    return registry.push({ id, bindings: stable });
  }, [id, shape]);
}

/** Register a dismissal for the global Escape. Topmost registration wins. */
export function useEscape(handler: () => void, active = true): void {
  const { pushEscape } = useKeymapContext();
  const latest = useRef(handler);
  latest.current = handler;
  useEffect(() => {
    if (!active) return;
    return pushEscape(() => latest.current());
  }, [active, pushEscape]);
}

/** Every binding currently reachable. The status bar and palette read this. */
export function useBindings(): { key: string; binding: Binding; scope: string }[] {
  const { revision } = useKeymapContext();
  return useMemo(() => registry.visible(), [revision]);
}

export function usePalette(): { open: boolean; setOpen: (open: boolean) => void } {
  const { paletteOpen, setPaletteOpen } = useKeymapContext();
  return { open: paletteOpen, setOpen: setPaletteOpen };
}
