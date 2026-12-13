/**
 * §6.3's keyboard model: one registry, no scattered listeners.
 *
 * The rules, restated, each with the line that enforces it:
 *
 * - *"a scope is pushed on mount and popped on unmount"* — `push`/`pop`,
 *   called from `useKeymap`'s effect.
 * - *"the topmost scope wins"* — `resolve` walks the stack backwards.
 * - *"nothing fires while focus is in a text field unless the binding carries
 *   a modifier"* — `isTextEntry` plus the `modified` test in `dispatch`.
 * - *"`⌘K` and `Esc` are global and cannot be shadowed"* — `RESERVED`, which
 *   `push` refuses to let a scope bind. Refusing is the point: a rule that
 *   merely loses a race is a rule that holds until someone reorders two
 *   components.
 * - *"no shortcut is secret"* — the keys bound at all are the conventional
 *   ones (the arrows, Enter on a focused list, Escape, ⌘K, ⌘Z while an undo is
 *   offered), and every action they reach is also a visible button. The
 *   letter shortcuts and the status bar that advertised them were removed:
 *   a row of key caps under every screen read as a developer tool, and a
 *   single-letter key that queued a draft could be pressed by accident. A
 *   binding is still `{ label, run }` rather than a bare function, so each
 *   one says what it does; `tests/keymap.test.ts` asserts it.
 *
 * There is no React in this file. The store is plain so that the dispatch
 * path from keypress to handler is a map lookup — §6.4 budgets 16 ms from
 * keypress to paint for line selection, and a context re-render on every
 * keystroke would spend most of it before the handler ran.
 */

export interface Binding {
  /** What the key does, in words. Required; see the docstring. */
  label: string;
  run: () => void;
  /** A key so conventional it needs no mention (the arrows, ⌘Z). */
  quiet?: boolean;
}

export type Keymap = Record<string, Binding>;

export interface Scope {
  id: string;
  bindings: Keymap;
}

/** Cannot be bound by a scope. §6.3. */
export const RESERVED = ['Mod+k', 'Escape'] as const;

/** Combos a text field owns. A scope may bind them, but never inside a field. */
const NATIVE_EDITING: ReadonlySet<string> = new Set([
  'Mod+z',
  'Mod+Shift+z',
  'Mod+y',
  'Mod+a',
  'Mod+c',
  'Mod+v',
  'Mod+x',
]);

/**
 * `event` -> canonical key string.
 *
 * `Mod` is ⌘ on Apple platforms and Ctrl elsewhere, which is the only place
 * this app asks what platform it is on. Single characters are lower-cased so
 * that `Shift+J` and `shift+j` are one binding; named keys keep their DOM
 * spelling (`Enter`, `Escape`, `ArrowDown`) because that is what a reader
 * checking this against the DOM spec will type.
 */
export function canonical(event: {
  key: string;
  altKey: boolean;
  shiftKey: boolean;
  ctrlKey: boolean;
  metaKey: boolean;
}): string {
  const parts: string[] = [];
  if (event.metaKey || event.ctrlKey) parts.push('Mod');
  if (event.altKey) parts.push('Alt');
  const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
  // Shift is part of the binding only for keys where it is not already
  // encoded in the character: `Shift+j` is a binding, `Shift+?` is `?`.
  if (event.shiftKey && (event.key.length > 1 || /[a-z]/i.test(event.key))) parts.push('Shift');
  parts.push(key);
  return parts.join('+');
}

export function normalise(spec: string): string {
  const parts = spec.split('+');
  const key = parts.pop() ?? '';
  const mods = new Set(parts.map((p) => p.toLowerCase()));
  const out: string[] = [];
  if (mods.has('mod') || mods.has('cmd') || mods.has('ctrl') || mods.has('meta')) out.push('Mod');
  if (mods.has('alt') || mods.has('option')) out.push('Alt');
  if (mods.has('shift')) out.push('Shift');
  out.push(key.length === 1 ? key.toLowerCase() : key);
  return out.join('+');
}

/** Does this key combination carry a modifier? §6.3's text-field exemption. */
export function modified(canonicalKey: string): boolean {
  return canonicalKey.includes('Mod+') || canonicalKey.includes('Alt+');
}

/**
 * Is focus somewhere that swallows plain keys?
 *
 * `role="textbox"` is included because cmdk's input is one, and a palette
 * whose `j` jumped a list row behind it would be unusable.
 */
export function isTextEntry(node: EventTarget | null): boolean {
  if (!(node instanceof HTMLElement)) return false;
  if (node.isContentEditable) return true;
  if (node.getAttribute('role') === 'textbox') return true;
  const tag = node.tagName;
  if (tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (tag === 'INPUT') {
    const type = (node as HTMLInputElement).type;
    return !['checkbox', 'radio', 'button', 'submit', 'reset', 'range', 'color'].includes(type);
  }
  return false;
}

export class Registry {
  private stack: Scope[] = [];
  private globals: Keymap = {};
  private listeners = new Set<() => void>();

  /** The provider's own bindings. The only place `RESERVED` may be bound. */
  setGlobals(bindings: Keymap): void {
    const stray = Object.keys(bindings)
      .map(normalise)
      .filter((k) => !(RESERVED as readonly string[]).includes(k));
    if (stray.length > 0) {
      throw new Error(
        `Global bindings must be one of ${RESERVED.join(', ')}; got ${stray.join(', ')}. ` +
          'A global that is not reserved is a shortcut no scope can see.',
      );
    }
    this.globals = Object.fromEntries(
      Object.entries(bindings).map(([k, v]) => [normalise(k), v]),
    );
    this.announce();
  }

  push(scope: Scope): () => void {
    const bindings: Keymap = {};
    for (const [spec, binding] of Object.entries(scope.bindings)) {
      const key = normalise(spec);
      if ((RESERVED as readonly string[]).includes(key)) {
        throw new Error(
          `Scope "${scope.id}" tried to bind ${key}, which §6.3 reserves as global. ` +
            'Shadowing it would make Escape mean two things.',
        );
      }
      if (!binding.label.trim()) {
        throw new Error(
          `Scope "${scope.id}" bound ${key} with no label. §6.3: every binding appears ` +
            'says what it does, so no shortcut is secret.',
        );
      }
      bindings[key] = binding;
    }
    const entry: Scope = { id: scope.id, bindings };
    this.stack.push(entry);
    this.announce();
    return () => {
      const at = this.stack.indexOf(entry);
      if (at !== -1) this.stack.splice(at, 1);
      this.announce();
    };
  }

  /** Topmost scope wins; globals win over everything. */
  resolve(key: string): Binding | undefined {
    const global = this.globals[key];
    if (global) return global;
    for (let i = this.stack.length - 1; i >= 0; i -= 1) {
      const found = this.stack[i]?.bindings[key];
      if (found) return found;
    }
    return undefined;
  }

  /** What a status bar or palette should show: topmost wins, globals last. */
  visible(): { key: string; binding: Binding; scope: string }[] {
    const seen = new Map<string, { key: string; binding: Binding; scope: string }>();
    for (let i = this.stack.length - 1; i >= 0; i -= 1) {
      const scope = this.stack[i];
      if (!scope) continue;
      for (const [key, binding] of Object.entries(scope.bindings)) {
        if (!seen.has(key)) seen.set(key, { key, binding, scope: scope.id });
      }
    }
    for (const [key, binding] of Object.entries(this.globals)) {
      seen.set(key, { key, binding, scope: 'global' });
    }
    return [...seen.values()];
  }

  /** Returns true when a binding ran, so the caller can `preventDefault`. */
  dispatch(event: KeyboardEvent): boolean {
    const key = canonical(event);
    const binding = this.resolve(key);
    if (!binding) return false;
    const isGlobal = key in this.globals;
    if (!isGlobal && isTextEntry(event.target) && !modified(key)) return false;
    // A modified key normally passes the text-field exemption — that is what
    // lets `Alt+r` work from a field. The editing combos are the exception:
    // `⌘Z` in a textarea is the textarea's undo, and an app binding that took
    // it would throw away the person's typing to undo something else.
    if (!isGlobal && isTextEntry(event.target) && NATIVE_EDITING.has(key)) return false;
    binding.run();
    return true;
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  private announce(): void {
    for (const listener of this.listeners) listener();
  }
}

export const registry = new Registry();
