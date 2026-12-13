/**
 * S1 — the résumé in, and what was read out of it.
 *
 * **This is the screen whose absence kept a new user out of the pipeline.**
 * §7.7 ranks a candidate against *the sender's own history*: the warrant on a
 * draft is a shared employer, a shared institution, an artefact in common. All
 * of that comes from `profile`, and `profile` is written by `POST /profile`
 * and by nothing else. With no intake screen, a new account has an empty
 * profile, every axis scores against nothing, and the product's one
 * differentiator is inert. S0 let somebody in; this is what makes being in
 * worth anything.
 *
 * Four decisions:
 *
 * 1. **Text, not a file.** The route takes `resume_text` and
 *    `margin/profile/routes.py` explains why at length. A file picker is
 *    offered anyway for the formats a browser can read as text without a
 *    parser — and it refuses PDFs out loud rather than posting their bytes as
 *    if they were prose, which would extract a profile full of font names.
 * 2. **It shows what was read, with the quote.** Every claim is rendered next
 *    to the slice of the résumé it came from (`span`, `quote`). §5.1's
 *    argument is that a profile a person corrected is worth more than one
 *    they were shown, and you cannot correct what you cannot locate.
 * 3. **"Unsure" is its own group.** The extractor marks low-confidence claims
 *    `unsure`, and §5.1 lists them separately. Mixing them into the rest
 *    would make confirming everything the fast path, which defeats the
 *    purpose of marking them.
 * 4. **Re-upload is stated as what it is.** Every intake writes version *n+1*
 *    and stales the drafts that were built on the old one. That is said before
 *    the button, not discovered afterwards.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useRef, useState } from 'react';
import { Pill } from '../../components/atoms';
import { Refusal } from '../../components/Refusal';
import { useToast } from '../../components/Toast';
import { ApiError, api } from '../../lib/api/client';
import type { Correction, ProfileField } from '../../lib/api/schema';
import { longDate } from '../../lib/format';

/** Extensions a browser can read as text without a parser of our own. */
const READABLE = ['.txt', '.md', '.markdown', '.text'];

/**
 * The route's own bounds, so the counters mean something and the form cannot
 * build a request the API will answer 422 to.
 *
 * `MAX_RESUME_CHARS`, `MAX_SAMPLES` and `MAX_SAMPLE_CHARS` in
 * `margin/profile/routes.py`. Copied rather than fetched because they are not
 * in any response; if they change, this is the second place.
 */
const MAX_CHARS = 200_000;
const MAX_SAMPLES = 5;
const MAX_SAMPLE_CHARS = 20_000;

/**
 * How sure the reading is, in a word, and only when it is not sure: a badge
 * on every line saying "92%" is noise, and the lines that need a second look
 * are the ones §5.1 asks to be shown apart.
 */
function doubt(value: number): { tone: 'quiet' | 'warn'; label: string } | null {
  if (value >= 0.8) return null;
  if (value >= 0.5) return { tone: 'quiet', label: 'Fairly sure' };
  return { tone: 'warn', label: 'Not sure' };
}

/** `previous_employer` → "Previous employer". */
function kindLabel(kind: string): string {
  const words = kind.replace(/_/g, ' ');
  return words ? words[0]!.toUpperCase() + words.slice(1) : words;
}

function FieldRow({
  field,
  verdict,
  onVerdict,
}: {
  field: ProfileField;
  verdict: Correction | undefined;
  onVerdict: (next: Correction | undefined) => void;
}): React.ReactNode {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(field.value);
  const unsure = doubt(field.confidence);

  return (
    <li className="claim" data-settled={verdict ? '1' : '0'}>
      <div className="claim__head">
        <Pill tone="quiet">{kindLabel(field.kind)}</Pill>
        <strong className="grow">{verdict?.value ?? field.value}</strong>
        {unsure ? <Pill tone={unsure.tone}>{unsure.label}</Pill> : null}
      </div>

      {/* The provenance. Without it a correction is a guess about a guess. */}
      {field.quote ? (
        <blockquote className="claim__quote">
          &ldquo;{field.quote}&rdquo;
          {field.section ? <span className="quiet"> · from {field.section}</span> : null}
        </blockquote>
      ) : null}

      {editing ? (
        <div className="claim__edit">
          <label htmlFor={`fix-${field.kind}-${field.span[0]}`} className="visually-hidden">
            Corrected value for {kindLabel(field.kind)}
          </label>
          <input
            id={`fix-${field.kind}-${field.span[0]}`}
            type="text"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
          />
          <button
            type="button"
            className="btn btn--secondary"
            disabled={!draft.trim()}
            onClick={() => {
              onVerdict({ kind: field.kind, value: draft.trim(), status: 'corrected' });
              setEditing(false);
            }}
          >
            Save correction
          </button>
          <button
            type="button"
            className="btn btn--ghost"
            onClick={() => {
              setDraft(verdict?.value ?? field.value);
              setEditing(false);
            }}
          >
            Cancel
          </button>
        </div>
      ) : (
        // Seventeen rows of "Right / Fix / Not me" are seventeen identical
        // buttons to a screen reader; the group names the line they judge.
        <div
          className="claim__acts"
          role="group"
          aria-label={`${kindLabel(field.kind)}: ${verdict?.value ?? field.value}`}
        >
          <button
            type="button"
            className="chip"
            aria-pressed={verdict?.status === 'confirmed'}
            onClick={() =>
              onVerdict(
                verdict?.status === 'confirmed'
                  ? undefined
                  : { kind: field.kind, value: field.value, status: 'confirmed' },
              )
            }
          >
            Right
          </button>
          <button
            type="button"
            className="chip"
            aria-pressed={verdict?.status === 'corrected'}
            onClick={() => setEditing(true)}
          >
            Fix
          </button>
          <button
            type="button"
            className="chip"
            aria-pressed={verdict?.status === 'removed'}
            onClick={() =>
              onVerdict(
                verdict?.status === 'removed'
                  ? undefined
                  : { kind: field.kind, value: field.value, status: 'removed' },
              )
            }
          >
            Not me
          </button>
        </div>
      )}
    </li>
  );
}

export function IntakeScreen(): React.ReactNode {
  const say = useToast();
  const client = useQueryClient();
  const file = useRef<HTMLInputElement>(null);
  const page = useRef<HTMLDivElement>(null);
  const [text, setText] = useState('');
  const [samples, setSamples] = useState('');
  const [verdicts, setVerdicts] = useState<Record<string, Correction>>({});

  const profile = useQuery({ queryKey: ['profile'], queryFn: () => api.profile(), retry: false });

  const upload = useMutation({
    mutationFn: (input: { text: string; samples: string[] }) =>
      api.intake(input.text, input.samples, `intake:${input.text.length}:${input.text.slice(0, 64)}`),
    onSuccess: (result) => {
      say(
        result.version > 1
          ? 'Résumé replaced. Everyone is being ranked against it again.'
          : 'Résumé read. Everyone is being ranked against it now.',
      );
      setText('');
      setSamples('');
      setVerdicts({});
      void client.invalidateQueries({ queryKey: ['profile'] });
      void client.invalidateQueries({ queryKey: ['list'] });
      // Back to the top, where the banner now offers the matches.
      page.current?.scrollTo?.({ top: 0, behavior: 'smooth' });
    },
    onError: (error) =>
      say(error instanceof ApiError ? error.detail || error.title : String(error)),
  });

  const correct = useMutation({
    mutationFn: (corrections: Correction[]) =>
      api.correctProfile(corrections, `correct:${JSON.stringify(corrections)}`),
    onSuccess: (_r, corrections) => {
      say(
        `${corrections.length === 1 ? 'Correction' : `${corrections.length} corrections`} saved. ` +
          'Drafts written from the old version are marked out of date.',
      );
      setVerdicts({});
      void client.invalidateQueries({ queryKey: ['profile'] });
    },
    onError: (error) =>
      say(error instanceof ApiError ? error.detail || error.title : String(error)),
  });

  /**
   * Reads a dropped or picked file as text, and refuses what it cannot.
   *
   * A PDF read as text is a page of font tables and stream operators. Posting
   * that would produce a profile full of plausible-looking nonsense, which is
   * worse than a refusal because nothing downstream can tell.
   */
  const take = (picked: File | undefined): void => {
    if (!picked) return;
    const name = picked.name.toLowerCase();
    if (!READABLE.some((ext) => name.endsWith(ext))) {
      say(
        `${picked.name} is not a plain-text file. Open it, copy the words, and paste them ` +
          'into the box instead.',
      );
      return;
    }
    void picked.text().then((body) => setText(body.slice(0, MAX_CHARS)));
  };

  // Signed out, the form below could only ever fail on submit — after the
  // person had pasted a whole résumé into it. Say so before they start.
  if (profile.error instanceof ApiError && profile.error.status === 401) {
    return <Refusal error={profile.error} noun="résumé" />;
  }

  const pending = Object.values(verdicts);
  const data = profile.data;
  const fields = data?.fields ?? [];
  const unsure = fields.filter((f) => f.status === 'unsure');
  const rest = fields.filter((f) => f.status !== 'unsure' && f.status !== 'removed');

  const key = (f: ProfileField): string => `${f.kind}:${f.span[0]}:${f.span[1]}`;
  const setVerdict = (f: ProfileField, next: Correction | undefined): void =>
    setVerdicts((was) => {
      const copy = { ...was };
      if (next === undefined) delete copy[key(f)];
      else copy[key(f)] = next;
      return copy;
    });

  return (
    <div className="intake" ref={page}>
      <div className="intake__card">
        <h1>Your résumé</h1>
        <p className="quiet">
          InReach ranks every founder against your own experience: where you have worked, what
          you studied, what you have built. The more of it you include, the more it finds to
          write about.
        </p>

        {data?.version ? (
          <div className="banner banner--ok" role="status">
            <span className="grow">
              {data.updated_at
                ? `Your résumé was read on ${longDate(data.updated_at)}.`
                : 'Your résumé is in place.'}{' '}
              Replacing it ranks everyone again, and marks drafts written from this one as out of
              date.
            </span>
            <Link to="/" className="btn btn--secondary">
              See your matches
            </Link>
          </div>
        ) : null}

        {data?.layout_warning ? (
          <div className="banner" role="status">
            <span className="grow">{data.layout_warning}</span>
          </div>
        ) : null}

        <section>
          <h2>{data?.version ? 'Replace it' : 'Paste it'}</h2>
          <label htmlFor="intake-text">Résumé text</label>
          <textarea
            id="intake-text"
            rows={12}
            maxLength={MAX_CHARS}
            value={text}
            placeholder="Paste the words. Formatting is not needed."
            onChange={(event) => setText(event.target.value)}
          />
          <div className="intake__file">
            <input
              ref={file}
              id="intake-file"
              className="visually-hidden"
              type="file"
              aria-label="Résumé file"
              tabIndex={-1}
              accept={READABLE.join(',')}
              onChange={(event) => {
                take(event.target.files?.[0]);
                // So picking the same file again still reads it.
                event.target.value = '';
              }}
            />
            <button
              type="button"
              className="btn btn--secondary"
              onClick={() => file.current?.click()}
            >
              Choose a file
            </button>
            <span className="quiet">A .txt or .md file. For a PDF or Word file, copy the text in.</span>
            {text.length > MAX_CHARS * 0.8 ? (
              <span className="quiet">
                {text.length.toLocaleString()} of {MAX_CHARS.toLocaleString()} characters
              </span>
            ) : null}
          </div>
        </section>

        <section>
          <h2>How you write <span className="quiet">(optional)</span></h2>
          <p className="quiet">
            A few things you have written yourself, such as a post or an email, so the letters
            sound like you. They are measured and then thrown away. Up to {MAX_SAMPLES}.
          </p>
          <label htmlFor="intake-samples">Writing samples, one per line</label>
          <textarea
            id="intake-samples"
            rows={4}
            value={samples}
            onChange={(event) => setSamples(event.target.value)}
          />
        </section>

        <div className="intake__foot">
          <button
            type="button"
            className="btn btn--primary"
            disabled={!text.trim() || upload.isPending}
            onClick={() =>
              upload.mutate({
                text: text.trim(),
                // Trimmed to the route's bounds here rather than sent and
                // refused: the route takes the first five and truncates
                // each, so sending more is a silent discard either way —
                // better to do it where the person can see the count.
                samples: samples
                  .split('\n')
                  .map((line) => line.trim().slice(0, MAX_SAMPLE_CHARS))
                  .filter((line) => line.length > 0)
                  .slice(0, MAX_SAMPLES),
              })
            }
          >
            {upload.isPending ? 'Reading…' : data?.version ? 'Replace my résumé' : 'Read my résumé'}
          </button>
          <span className="quiet">The text is read and then thrown away. Only what is read out of it is kept.</span>
        </div>

        {fields.length > 0 ? (
          <>
            <hr />
            <h2>What InReach read</h2>
            <p className="quiet">
              Each line shows the words it came from. Mark anything wrong: the ranking and the
              letters only use what is here.
            </p>

            {unsure.length > 0 ? (
              <section>
                <h3>Please check these ({unsure.length})</h3>
                <ul className="claims">
                  {unsure.map((f) => (
                    <FieldRow
                      key={key(f)}
                      field={f}
                      verdict={verdicts[key(f)]}
                      onVerdict={(next) => setVerdict(f, next)}
                    />
                  ))}
                </ul>
              </section>
            ) : null}

            <section>
              <h3>Read with confidence ({rest.length})</h3>
              <ul className="claims">
                {rest.map((f) => (
                  <FieldRow
                    key={key(f)}
                    field={f}
                    verdict={verdicts[key(f)]}
                    onVerdict={(next) => setVerdict(f, next)}
                  />
                ))}
              </ul>
            </section>

            <div className="intake__foot">
              <button
                type="button"
                className="btn btn--primary"
                disabled={pending.length === 0 || correct.isPending}
                onClick={() => correct.mutate(pending)}
              >
                {correct.isPending
                  ? 'Saving…'
                  : pending.length === 0
                    ? 'Save corrections'
                    : pending.length === 1
                      ? 'Save 1 correction'
                      : `Save ${pending.length} corrections`}
              </button>
              <button
                type="button"
                className="btn btn--secondary"
                disabled={pending.length === 0 || correct.isPending}
                onClick={() => setVerdicts({})}
              >
                Discard
              </button>
            </div>
          </>
        ) : profile.isLoading ? (
          <p className="quiet">Opening your résumé…</p>
        ) : null}
      </div>
    </div>
  );
}
