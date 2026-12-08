/**
 * What jsdom does not have that the application needs.
 *
 * Two shims, both narrow and both named for what they stand in for. A test
 * environment that quietly provides more than the browser does is a test
 * environment that passes things the browser will not.
 */

import '@testing-library/jest-dom/vitest';
import { afterEach, vi } from 'vitest';
import { cleanup } from '@testing-library/react';

/**
 * TanStack Virtual observes its scroll element. jsdom has no
 * `ResizeObserver`, so the virtualiser would throw on mount.
 *
 * The stub fires **once, on observe**, with no `borderBoxSize` — which is
 * what makes `virtual-core` fall back to `getBoundingClientRect()`, the one
 * thing `withViewport` below can control. A stub that never fired would leave
 * the viewport at jsdom's zero height and the list would render no rows: the
 * virtualisation test would then pass by rendering nothing, which is the
 * wrong reason for a green test about virtualisation.
 */
class FiresOnceResizeObserver implements ResizeObserver {
  constructor(private readonly callback: ResizeObserverCallback) {}
  observe(target: Element): void {
    this.callback([{ target } as unknown as ResizeObserverEntry], this);
  }
  unobserve(): void {}
  disconnect(): void {}
}
globalThis.ResizeObserver ??= FiresOnceResizeObserver as unknown as typeof ResizeObserver;

/** cmdk and the router both ask. jsdom answers nothing. */
globalThis.matchMedia ??= ((query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addListener: () => {},
  removeListener: () => {},
  addEventListener: () => {},
  removeEventListener: () => {},
  dispatchEvent: () => false,
})) as unknown as typeof globalThis.matchMedia;

/**
 * jsdom defines these and throws "Not implemented" from them, so `??=` does
 * not help: they have to be replaced. cmdk calls `scrollIntoView` on the
 * highlighted item and the virtualiser calls `scrollTo` on its container —
 * both are real browser APIs doing real work, and in jsdom both are no-ops
 * with nothing to observe.
 */
globalThis.scrollTo = (() => {}) as unknown as typeof globalThis.scrollTo;
Element.prototype.scrollIntoView = function scrollIntoView(): void {};

/**
 * Give the list a layout, because jsdom has none.
 *
 * `virtual-core` reads `clientHeight` for the viewport and `offsetHeight` for
 * each measured row (`dist/esm/index.js`, `elementRect` and
 * `measureElement`). jsdom returns 0 for both, and a virtualiser whose rows
 * are 0px tall renders either nothing or everything — neither of which says
 * anything about the component.
 *
 * So the two properties are patched, by class, to the heights the stylesheet
 * gives them. The numbers are the same ones `flatten.ts` estimates with; if
 * the design changes them, this shim is wrong in the harmless direction (the
 * count of rendered rows shifts, the assertion is a range).
 */
export function withViewport(height: number, rowHeight = 56, headHeight = 36): () => void {
  const target = window.HTMLElement.prototype;
  const client = Object.getOwnPropertyDescriptor(target, 'clientHeight');
  const offset = Object.getOwnPropertyDescriptor(target, 'offsetHeight');
  const width = Object.getOwnPropertyDescriptor(target, 'clientWidth');

  Object.defineProperty(target, 'clientHeight', {
    configurable: true,
    get(this: HTMLElement) {
      return this.classList.contains('rows') ? height : 0;
    },
  });
  Object.defineProperty(target, 'clientWidth', {
    configurable: true,
    get(this: HTMLElement) {
      return this.classList.contains('rows') ? 900 : 0;
    },
  });
  Object.defineProperty(target, 'offsetHeight', {
    configurable: true,
    get(this: HTMLElement) {
      if (!this.classList.contains('virtual-row')) return 0;
      return this.querySelector('.tierhead') ? headHeight : rowHeight;
    },
  });

  return () => {
    const restore = (key: string, descriptor: PropertyDescriptor | undefined) => {
      if (descriptor) Object.defineProperty(target, key, descriptor);
      else delete (target as unknown as Record<string, unknown>)[key];
    };
    restore('clientHeight', client);
    restore('clientWidth', width);
    restore('offsetHeight', offset);
  };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
