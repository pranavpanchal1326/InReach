/** §6.3's five rules, each as a test that fails if the rule is dropped. */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { Registry, canonical, isTextEntry, normalise } from '../src/lib/keyboard/registry';

function press(init: Partial<KeyboardEvent> & { key: string }, target?: EventTarget): KeyboardEvent {
  const event = new KeyboardEvent('keydown', { ...init, bubbles: true });
  if (target) Object.defineProperty(event, 'target', { value: target });
  return event;
}

describe('canonical', () => {
  it('folds ctrl and meta into one Mod, because the binding is one binding', () => {
    expect(canonical({ key: 'k', ctrlKey: true, metaKey: false, altKey: false, shiftKey: false })).toBe('Mod+k');
    expect(canonical({ key: 'k', ctrlKey: false, metaKey: true, altKey: false, shiftKey: false })).toBe('Mod+k');
  });

  it('keeps Shift only where the character does not already carry it', () => {
    expect(canonical({ key: 'J', ctrlKey: false, metaKey: false, altKey: false, shiftKey: true })).toBe('Shift+j');
    expect(canonical({ key: '?', ctrlKey: false, metaKey: false, altKey: false, shiftKey: true })).toBe('?');
  });

  it('normalises the spellings a human writes', () => {
    expect(normalise('Alt+R')).toBe('Alt+r');
    expect(normalise('cmd+k')).toBe('Mod+k');
    expect(normalise('ctrl+shift+J')).toBe('Mod+Shift+j');
  });
});

describe('the scope stack', () => {
  let registry: Registry;
  beforeEach(() => {
    registry = new Registry();
  });

  it('pops on unmount, so a screen cannot leave a binding behind', () => {
    const run = vi.fn();
    const pop = registry.push({ id: 'a', bindings: { j: { label: 'Next', run } } });
    expect(registry.dispatch(press({ key: 'j' }))).toBe(true);
    pop();
    expect(registry.dispatch(press({ key: 'j' }))).toBe(false);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it('gives the topmost scope the key', () => {
    const under = vi.fn();
    const over = vi.fn();
    registry.push({ id: 'under', bindings: { x: { label: 'Under', run: under } } });
    const pop = registry.push({ id: 'over', bindings: { x: { label: 'Over', run: over } } });
    registry.dispatch(press({ key: 'x' }));
    expect(over).toHaveBeenCalledOnce();
    expect(under).not.toHaveBeenCalled();
    pop();
    registry.dispatch(press({ key: 'x' }));
    expect(under).toHaveBeenCalledOnce();
  });

  it('refuses a scope that tries to shadow a reserved key', () => {
    expect(() =>
      registry.push({ id: 'greedy', bindings: { Escape: { label: 'Mine', run: () => {} } } }),
    ).toThrow(/reserves as global/);
    expect(() =>
      registry.push({ id: 'greedy', bindings: { 'Mod+k': { label: 'Mine', run: () => {} } } }),
    ).toThrow(/reserves as global/);
  });

  it('refuses a binding with no label, which is how "no shortcut is secret" holds', () => {
    expect(() =>
      registry.push({ id: 'quiet', bindings: { z: { label: '  ', run: () => {} } } }),
    ).toThrow(/no label/);
  });

  it('refuses a global that is not one of the two reserved keys', () => {
    expect(() => registry.setGlobals({ q: { label: 'Quit', run: () => {} } })).toThrow(
      /must be one of/,
    );
  });
});

describe('text fields', () => {
  let registry: Registry;
  beforeEach(() => {
    registry = new Registry();
  });

  it('swallows a plain key and lets a modified one through', () => {
    const plain = vi.fn();
    const withAlt = vi.fn();
    registry.push({
      id: 's4',
      bindings: { j: { label: 'Next', run: plain }, 'Alt+r': { label: 'Redact', run: withAlt } },
    });
    const input = document.createElement('input');
    expect(registry.dispatch(press({ key: 'j' }, input))).toBe(false);
    expect(registry.dispatch(press({ key: 'r', altKey: true }, input))).toBe(true);
    expect(plain).not.toHaveBeenCalled();
    expect(withAlt).toHaveBeenCalledOnce();
  });

  it('still delivers the reserved keys, or the palette could not be closed', () => {
    const escape = vi.fn();
    registry.setGlobals({ Escape: { label: 'Dismiss', run: escape } });
    const input = document.createElement('input');
    expect(registry.dispatch(press({ key: 'Escape' }, input))).toBe(true);
    expect(escape).toHaveBeenCalledOnce();
  });

  it('counts a role=textbox as a text field, because cmdk\u2019s input is one', () => {
    const box = document.createElement('div');
    box.setAttribute('role', 'textbox');
    expect(isTextEntry(box)).toBe(true);
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    expect(isTextEntry(checkbox)).toBe(false);
  });
});

describe('what the status bar and the palette read', () => {
  it('lists every reachable binding, topmost first, globals included', () => {
    const registry = new Registry();
    registry.setGlobals({ 'Mod+k': { label: 'Command palette', run: () => {} } });
    registry.push({ id: 'a', bindings: { j: { label: 'Next', run: () => {} } } });
    registry.push({ id: 'b', bindings: { j: { label: 'Next line', run: () => {} } } });
    const visible = registry.visible();
    expect(visible.find((entry) => entry.key === 'j')?.binding.label).toBe('Next line');
    expect(visible.map((entry) => entry.key)).toContain('Mod+k');
    // The rule this is really testing: nothing is reachable and unlisted.
    for (const entry of visible) expect(entry.binding.label.trim()).not.toBe('');
  });
});
