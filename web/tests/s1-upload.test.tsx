/**
 * S1's file upload, asserted against the requests the screen actually sends.
 *
 * The property with teeth is the order of events: a PDF or Word file goes to
 * `POST /profile/document` as itself, the text that comes back lands in the
 * box, and **only** a press of "Read my résumé" posts anything to
 * `POST /profile` — as JSON text, never as the file. A screen that posted the
 * file straight to intake, or that posted the converted text without showing
 * it, would extract spans into words the person never saw.
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Story } from '../src/stories/harness';
import { DOCUMENT } from '../src/stories/fixtures';

interface Sent {
  method: string;
  url: string;
  headers: Record<string, string>;
  body: unknown;
}

let sent: Sent[] = [];
/** What `POST /profile/document` answers, per test. */
let answer: { status: number; body: unknown } = { status: 200, body: DOCUMENT };
/** Holds the converter's response back when a test wants the pending state. */
let hold: Promise<void> | null = null;

beforeEach(() => {
  sent = [];
  answer = { status: 200, body: DOCUMENT };
  hold = null;
  document.cookie = 'margin_session_csrf=tok; path=/';
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const isFile = init.body instanceof Blob;
      sent.push({
        method: String(init.method ?? 'GET'),
        url: String(url),
        headers: (init.headers ?? {}) as Record<string, string>,
        body:
          init.body === undefined ? undefined : isFile ? init.body : JSON.parse(String(init.body)),
      });
      if (String(url).endsWith('/profile/document')) {
        if (hold) await hold;
        return {
          ok: answer.status < 400,
          status: answer.status,
          statusText: '',
          text: async () => JSON.stringify(answer.body),
        } as Response;
      }
      return {
        ok: true,
        status: 201,
        text: async () =>
          JSON.stringify({ version: 2, profile_id: 'p', resume_ref: 'sha256:x', discarded: true }),
      } as Response;
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

/** The upload's own banner. The page has other live regions — the "read on"
 * banner, the toast — so the role alone is ambiguous. */
async function banner(text: string | RegExp): Promise<HTMLElement> {
  const hit = await screen.findByText(text, { exact: false });
  const region = hit.closest<HTMLElement>('[role="status"]');
  if (!region) throw new Error('not in a status region');
  return region;
}

/** POSTs to a path. A successful intake refetches `GET /profile`, which is
 * not what these tests are counting. */
function to(path: string): Sent[] {
  return sent.filter((r) => r.url.endsWith(path) && r.method === 'POST');
}

const pdf = (): File => new File(['%PDF-1.7 binary'], 'resume.pdf', { type: 'application/pdf' });

async function pick(file: File): Promise<void> {
  const picker = await screen.findByLabelText('Résumé file');
  fireEvent.change(picker, { target: { files: [file] } });
}

const READ = /Replace my résumé|Read my résumé/;

describe('S1 — uploading a résumé file', () => {
  it('converts a PDF, shows the text, and posts it only when asked', async () => {
    render(<Story path="/intake" />);
    await pick(pdf());

    await waitFor(() => expect(to('/profile/document')).toHaveLength(1));
    const upload = to('/profile/document')[0]!;
    expect(upload.method).toBe('POST');
    expect(upload.body).toBeInstanceOf(File);
    expect(upload.headers['Content-Type']).toBe('application/pdf');
    expect(upload.headers['X-CSRF-Token']).toBe('tok');

    const box = screen.getByLabelText(/Résumé text/);
    await waitFor(() => expect(box).toHaveValue(DOCUMENT.text));
    expect(await banner('Read 1 page from resume.pdf.')).toHaveTextContent(/Check the text below/);
    // Converted, shown, and not yet read into a profile.
    expect(to('/profile')).toHaveLength(0);

    fireEvent.click(screen.getByRole('button', { name: READ }));
    await waitFor(() => expect(to('/profile')).toHaveLength(1));
    expect(to('/profile')[0]!.body).toMatchObject({ resume_text: DOCUMENT.text });
  });

  it('says which pages were left out', async () => {
    answer = {
      status: 200,
      body: {
        ...DOCUMENT,
        pages: 10,
        pages_total: 14,
        warnings: ['Only the first 10 of 14 pages were read.'],
      },
    };
    render(<Story path="/intake" />);
    await pick(pdf());
    expect(await banner('Read 10 pages from resume.pdf.')).toHaveTextContent(
      'Only the first 10 of 14 pages were read.',
    );
  });

  it('shows the converter’s refusal in place and leaves the box alone', async () => {
    answer = {
      status: 422,
      body: {
        title: 'No text in that file',
        status: 422,
        detail: 'This PDF has no text in it, only pictures of text: it was probably scanned.',
      },
    };
    render(<Story path="/intake" />);
    const box = await screen.findByLabelText(/Résumé text/);
    fireEvent.change(box, { target: { value: 'what I had typed' } });
    await pick(pdf());

    expect(await screen.findByRole('alert')).toHaveTextContent(/probably scanned/);
    expect(box).toHaveValue('what I had typed');
    expect(to('/profile')).toHaveLength(0);
  });

  it('refuses a file over 5 MB without uploading it', async () => {
    render(<Story path="/intake" />);
    const big = new File([new Uint8Array(5 * 1024 * 1024 + 1)], 'scan.pdf', {
      type: 'application/pdf',
    });
    await pick(big);
    expect(await screen.findByRole('alert')).toHaveTextContent(/over 5 MB/);
    expect(sent).toHaveLength(0);
  });

  it('refuses a type it cannot read without uploading it', async () => {
    render(<Story path="/intake" />);
    await pick(new File(['x'], 'photo.png', { type: 'image/png' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      /not a PDF, Word \(\.docx\) or text file/,
    );
    expect(sent).toHaveLength(0);
  });

  it('accepts a Word file dropped on the target', async () => {
    render(<Story path="/intake" />);
    const zone = (await screen.findByText('Drop your résumé here')).closest('.dropzone')!;
    const docx = new File(['PK\x03\x04'], 'Aarti CV.docx', {
      type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    });
    fireEvent.dragEnter(zone, { dataTransfer: { files: [docx] } });
    expect(zone).toHaveAttribute('data-active', '1');
    fireEvent.drop(zone, { dataTransfer: { files: [docx] } });

    await waitFor(() => expect(to('/profile/document')).toHaveLength(1));
    expect(zone).not.toHaveAttribute('data-active');
    expect(to('/profile/document')[0]!.body).toBe(docx);
  });

  it('holds the read button while a file is being converted', async () => {
    let release!: () => void;
    hold = new Promise<void>((resolve) => {
      release = resolve;
    });
    render(<Story path="/intake" />);
    const box = await screen.findByLabelText(/Résumé text/);
    fireEvent.change(box, { target: { value: 'typed text' } });
    await pick(pdf());

    expect(await screen.findByText('Reading resume.pdf…')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: READ })).toBeDisabled();
    release();
    await waitFor(() => expect(box).toHaveValue(DOCUMENT.text));
    expect(screen.getByRole('button', { name: READ })).toBeEnabled();
  });

  it('still reads a plain-text file in the browser, with no upload', async () => {
    render(<Story path="/intake" />);
    await pick(new File(['Aarti Deshpande\nJodo'], 'resume.txt', { type: 'text/plain' }));
    await waitFor(() =>
      expect(screen.getByLabelText(/Résumé text/)).toHaveValue('Aarti Deshpande\nJodo'),
    );
    expect(sent).toHaveLength(0);
  });
});
