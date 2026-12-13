/**
 * The two decisions in S1 and S8 that a screenshot cannot defend.
 *
 * Rule 2 proves these screens have no axe violations and rule 5 proves they
 * look the way they looked yesterday. Neither says anything about the two
 * pieces of logic that would do real damage if they were wrong:
 *
 * 1. **S8 sends a patch, not the object it read.** Every field at
 *    `PATCH /me/settings` is optional and absent means unchanged. If the
 *    screen echoed everything it loaded, a stale read would silently
 *    overwrite a value changed on another device — and the symptom would be a
 *    send window quietly reverting, which nobody would trace back to here.
 * 2. **S1 refuses a file it cannot read as text.** `POST /profile` takes
 *    `resume_text`. A PDF read as text is font tables and stream operators,
 *    and posting it would write a profile full of plausible nonsense that
 *    §7.7 would then rank against. A refusal is loud; a bad profile is not.
 *
 * Both are asserted against the real request, by stubbing `fetch` and reading
 * what the screen actually sent.
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Story } from '../src/stories/harness';

/** Every request the screen made, in order. */
interface Sent {
  method: string;
  url: string;
  body: unknown;
}

let sent: Sent[] = [];

beforeEach(() => {
  sent = [];
  document.cookie = 'margin_session_csrf=tok; path=/';
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init: RequestInit = {}) => {
      sent.push({
        method: String(init.method ?? 'GET'),
        url: String(url),
        body: init.body === undefined ? undefined : JSON.parse(String(init.body)),
      });
      return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true }) } as Response;
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

/** The one request that went to a path, or `undefined`. */
function to(path: string): Sent | undefined {
  return sent.find((r) => r.url.endsWith(path));
}

describe('S8 — settings', () => {
  it('sends only the field that was edited', async () => {
    render(<Story path="/settings" />);
    const target = await screen.findByLabelText(/Letters a day/);

    // ME's fixture has daily_target 10; nothing else is touched.
    fireEvent.change(target, { target: { value: '7' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(to('/me/settings')).toBeDefined());
    const patch = to('/me/settings')!.body as Record<string, unknown>;
    expect(patch).toEqual({ daily_target: 7 });
    // Said explicitly, because this is the assertion with the teeth in it:
    // a screen that echoed its whole read would pass the line above if it
    // happened to match, and fail these.
    expect(patch).not.toHaveProperty('send_window');
    expect(patch).not.toHaveProperty('signature');
    expect(patch).not.toHaveProperty('send_days');
  });

  it('sends two fields when two were edited, and still nothing else', async () => {
    render(<Story path="/settings" />);
    const target = await screen.findByLabelText(/Letters a day/);
    fireEvent.change(target, { target: { value: '3' } });
    // The window is two time inputs; the route still takes one `HH:MM-HH:MM`.
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '10:00' } });
    fireEvent.change(screen.getByLabelText('Until'), { target: { value: '16:00' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(to('/me/settings')).toBeDefined());
    expect(to('/me/settings')!.body).toEqual({
      daily_target: 3,
      send_window: '10:00-16:00',
    });
  });

  it('will not save a window that the route would refuse', async () => {
    render(<Story path="/settings" />);
    // A cleared time input is the one way left to type a window the route's
    // `HH:MM-HH:MM` pattern would 422; the screen says so instead of sending.
    fireEvent.change(await screen.findByLabelText('Until'), { target: { value: '' } });

    expect(await screen.findByRole('alert')).toHaveTextContent(/start and an end time/);
    const save = screen.getByRole('button', { name: /Save/ });
    expect(save).toBeDisabled();
    expect(to('/me/settings')).toBeUndefined();
  });

  it('will not save with no sending day selected', async () => {
    render(<Story path="/settings" />);
    // ME's fixture sends Monday to Friday; turn all five off.
    for (const day of ['Mon', 'Tue', 'Wed', 'Thu', 'Fri']) {
      fireEvent.click(await screen.findByRole('button', { name: day }));
    }
    expect(await screen.findByRole('alert')).toHaveTextContent(/at least one day/);
    expect(screen.getByRole('button', { name: /Save/ })).toBeDisabled();
    expect(to('/me/settings')).toBeUndefined();
  });

  it('offers nothing to save before anything is edited', async () => {
    render(<Story path="/settings" />);
    const save = await screen.findByRole('button', { name: 'Save changes' });
    expect(save).toBeDisabled();
  });
});

describe('S1 — intake', () => {
  it('refuses a PDF instead of posting its bytes as prose', async () => {
    render(<Story path="/intake" />);
    const picker = await screen.findByLabelText('Résumé file');

    const pdf = new File(['%PDF-1.7 … /Font /Helvetica'], 'resume.pdf', {
      type: 'application/pdf',
    });
    fireEvent.change(picker, { target: { files: [pdf] } });

    // The refusal is a toast, and nothing was sent.
    await waitFor(() => expect(screen.getByText(/is not a plain-text file/)).toBeInTheDocument());
    expect(to('/profile')).toBeUndefined();
    const textarea = screen.getByLabelText(/Résumé text/);
    expect(textarea).toHaveValue('');
  });

  it('posts the pasted text and the samples, trimmed to the route’s bounds', async () => {
    render(<Story path="/intake" />);
    const textarea = await screen.findByLabelText(/Résumé text/);
    fireEvent.change(textarea, { target: { value: '  Aarti Deshpande, Razorpay  ' } });
    // Six lines, one of them blank; the route reads five and the screen sends
    // five rather than letting four be discarded invisibly.
    fireEvent.change(screen.getByLabelText(/Writing samples/), {
      target: { value: 'one\ntwo\n\nthree\nfour\nfive\nsix' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Replace my résumé|Read my résumé/ }));

    await waitFor(() => expect(to('/profile')).toBeDefined());
    const body = to('/profile')!.body as { resume_text: string; samples: string[] };
    expect(body.resume_text).toBe('Aarti Deshpande, Razorpay');
    expect(body.samples).toEqual(['one', 'two', 'three', 'four', 'five']);
  });

  it('will not post an empty résumé', async () => {
    render(<Story path="/intake" />);
    await screen.findByLabelText(/Résumé text/);
    expect(
      screen.getByRole('button', { name: /Replace my résumé|Read my résumé/ }),
    ).toBeDisabled();
    expect(to('/profile')).toBeUndefined();
  });

  it('sends one correction, naming the claim it is about', async () => {
    render(<Story path="/intake" />);
    // PROFILE's unsure claim is the role, and it is listed first.
    await screen.findByRole('heading', { name: 'Please check these (1)' });
    const rights = screen.getAllByRole('button', { name: 'Right' });
    fireEvent.click(rights[0]!);
    fireEvent.click(screen.getByRole('button', { name: /Save 1 correction/ }));

    await waitFor(() => expect(to('/profile')).toBeDefined());
    expect(to('/profile')!.method).toBe('PATCH');
    expect(to('/profile')!.body).toEqual({
      corrections: [{ kind: 'role', value: 'Platform lead', status: 'confirmed' }],
    });
  });
});
