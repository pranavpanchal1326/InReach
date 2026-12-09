/**
 * The defects found by driving the composed stack in a real browser, each
 * pinned so it cannot come back.
 *
 * Every one of these was green in the suites that existed: jsdom's `fetch`
 * never fails to connect, no fixture returns an HTML 502, no test signed out,
 * and no test pressed the `⌘Z` the toast was advertising.
 */
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider, useToast } from '../src/components/Toast';
import { ApiError, UNREACHABLE, api, shouldRetry } from '../src/lib/api/client';
import { Registry } from '../src/lib/keyboard/registry';
import { KeymapProvider } from '../src/lib/keyboard/useKeymap';

afterEach(() => {
  vi.unstubAllGlobals();
});

function respond(status: number, body: string, statusText = ''): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({ ok: status < 400, status, statusText, text: async () => body }) as Response),
  );
}

describe('the client, when the answer is not a problem document', () => {
  it('turns a failed connection into a sentence a person can act on', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new TypeError('Failed to fetch');
      }),
    );
    const error = await api.me().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(UNREACHABLE);
    expect((error as ApiError).title).toBe('Cannot reach InReach');
  });

  it('reports an HTML 502 as a 502, not as a SyntaxError about "<"', async () => {
    respond(502, '<html><body>Bad Gateway</body></html>', 'Bad Gateway');
    const error = await api.me().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(502);
    expect((error as ApiError).title).toBe('Bad Gateway');
  });

  it('still prefers the problem document when there is one', async () => {
    respond(409, JSON.stringify({ title: 'Your résumé first', detail: 'No profile.' }), 'Conflict');
    const error = (await api.me().catch((e: unknown) => e)) as ApiError;
    expect(error.title).toBe('Your résumé first');
    expect(error.detail).toBe('No profile.');
  });
});

describe('shouldRetry', () => {
  it('never retries an answer', () => {
    for (const status of [400, 401, 403, 404, 409, 422, 429]) {
      expect(shouldRetry(0, new ApiError(status, {}))).toBe(false);
    }
  });

  it('retries a fault once, and only once', () => {
    expect(shouldRetry(0, new ApiError(503, {}))).toBe(true);
    expect(shouldRetry(0, new ApiError(UNREACHABLE, {}))).toBe(true);
    expect(shouldRetry(1, new ApiError(503, {}))).toBe(false);
  });
});

describe('the registry leaves a text field its own editing keys', () => {
  it('does not take ⌘Z from a textarea, but does take it elsewhere', () => {
    const registry = new Registry();
    const run = vi.fn();
    registry.push({ id: 't', bindings: { 'Mod+z': { label: 'Undo', run } } });
    const area = document.createElement('textarea');
    const inField = new KeyboardEvent('keydown', { key: 'z', ctrlKey: true });
    Object.defineProperty(inField, 'target', { value: area });
    expect(registry.dispatch(inField)).toBe(false);
    expect(run).not.toHaveBeenCalled();

    const onPage = new KeyboardEvent('keydown', { key: 'z', ctrlKey: true });
    Object.defineProperty(onPage, 'target', { value: document.body });
    expect(registry.dispatch(onPage)).toBe(true);
    expect(run).toHaveBeenCalledOnce();
  });
});

function Speaker({ undo }: { undo?: () => void }): React.ReactNode {
  const say = useToast();
  return (
    <button type="button" onClick={() => say('Line 2 marked', undo)}>
      speak
    </button>
  );
}

function mount(undo?: () => void): void {
  render(
    <KeymapProvider>
      <ToastProvider>
        <Speaker {...(undo ? { undo } : {})} />
      </ToastProvider>
    </KeymapProvider>,
  );
  fireEvent.click(screen.getByText('speak'));
}

describe('the toast offers an undo only when it can perform one', () => {
  it('runs the undo from ⌘Z, once, and then stops offering it', () => {
    const undo = vi.fn();
    mount(undo);
    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', ctrlKey: true }));
    });
    expect(undo).toHaveBeenCalledOnce();
    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', ctrlKey: true }));
    });
    expect(undo).toHaveBeenCalledOnce();
  });

  it('runs the undo from a click, for anyone not on a keyboard', () => {
    const undo = vi.fn();
    mount(undo);
    fireEvent.click(screen.getByRole('button', { name: /undo/i }));
    expect(undo).toHaveBeenCalledOnce();
  });

  it('draws no undo at all for a plain confirmation', () => {
    mount();
    expect(screen.queryByRole('button', { name: /undo/i })).toBeNull();
  });
});
