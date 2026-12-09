/**
 * S8 — §11.6's settings, which decide when and how much this account sends.
 *
 * **These were set by `PATCH /me/settings` and by nothing a person could
 * reach.** That is not a cosmetic gap: `send_days` and `send_window` are what
 * §7.3's window check reads before a tick sends anything, and
 * `daily_target` is the number the warm-up ladder is measured against. A
 * deployment where those cannot be changed is one that sends on whatever
 * defaults the migration happened to insert.
 *
 * Three decisions worth stating:
 *
 * 1. **It sends a patch, not the object it read.** Every field is optional at
 *    the route and absent means unchanged, so only what was edited is sent.
 *    Echoing the whole object back would make a stale read silently overwrite
 *    a value changed on another device — the classic last-write-wins bug, and
 *    the reason the route was built to take a patch at all.
 * 2. **The window is shown with the timezone beside it.** §11.6: "a send
 *    window of 9-18 is meaningless without knowing whose 9". The timezone is
 *    `app_user.timezone` and it is editable here for the same reason.
 * 3. **`never_mention` is a list of strings, edited as lines.** A textarea of
 *    one-per-line rather than a tag widget: the things a founder does not want
 *    written about are phrases, sometimes long ones, and a chip input
 *    truncates exactly the ones that matter.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { useToast } from '../../components/Toast';
import { ApiError, api } from '../../lib/api/client';
import type { SettingsPatch } from '../../lib/api/schema';

/** ISO weekday numbers, which is what the route validates against (1–7). */
const DAYS: readonly { n: number; label: string }[] = [
  { n: 1, label: 'Mon' },
  { n: 2, label: 'Tue' },
  { n: 3, label: 'Wed' },
  { n: 4, label: 'Thu' },
  { n: 5, label: 'Fri' },
  { n: 6, label: 'Sat' },
  { n: 7, label: 'Sun' },
];

/** The route's own bound on `daily_target`. */
const TARGET_MAX = 100;

/** What the form holds. Strings, because that is what inputs hold. */
interface Form {
  days: number[];
  window: string;
  target: string;
  signature: string;
  neverMention: string;
  timezone: string;
}

/**
 * Only what changed, in the route's shape.
 *
 * Comparing against what was loaded is what makes this a patch. `target` is
 * compared as a number so that "10" and "10" do not differ by their spacing,
 * and `days` as a sorted list so that clicking a day twice is not a change.
 */
function diff(now: Form, was: Form): SettingsPatch {
  const patch: SettingsPatch = {};
  const sameDays =
    now.days.length === was.days.length &&
    [...now.days].sort((a, b) => a - b).every((d, i) => d === [...was.days].sort((a, b) => a - b)[i]);
  if (!sameDays) patch.send_days = [...now.days].sort((a, b) => a - b);
  if (now.window !== was.window) patch.send_window = now.window;
  if (Number(now.target) !== Number(was.target)) patch.daily_target = Number(now.target);
  if (now.signature !== was.signature) patch.signature = now.signature;
  if (now.timezone !== was.timezone) patch.timezone = now.timezone;
  const lines = (text: string): string[] =>
    text
      .split('\n')
      .map((line) => line.trim())
      .filter((line) => line.length > 0);
  const nowLines = lines(now.neverMention);
  const wasLines = lines(was.neverMention);
  if (nowLines.length !== wasLines.length || nowLines.some((l, i) => l !== wasLines[i])) {
    patch.never_mention = nowLines;
  }
  return patch;
}

export function SettingsScreen(): React.ReactNode {
  const say = useToast();
  const client = useQueryClient();
  const me = useQuery({ queryKey: ['me'], queryFn: () => api.me(), retry: false });

  // `loaded` is the comparison basis, so `diff` has something to be a patch
  // against. Held separately from the form rather than re-read from `me.data`
  // on every keystroke, because a refetch mid-edit would otherwise make an
  // edited field look unchanged.
  const [form, setForm] = useState<Form | null>(null);
  const [loaded, setLoaded] = useState<Form | null>(null);

  useEffect(() => {
    if (!me.data || form !== null) return;
    const s = me.data.settings;
    const next: Form = {
      days: s?.send_days ?? [1, 2, 3, 4, 5],
      window: s?.send_window ?? '09:00-18:00',
      target: String(s?.daily_target ?? 10),
      signature: s?.signature ?? '',
      neverMention: (s?.never_mention ?? []).join('\n'),
      timezone: me.data.timezone,
    };
    setForm(next);
    setLoaded(next);
  }, [me.data, form]);

  const save = useMutation({
    mutationFn: (patch: SettingsPatch) =>
      // The key is derived from the patch, so a double-submit of the same
      // edit is one write and a genuinely different edit is a new one.
      api.saveSettings(patch, `settings:${JSON.stringify(patch)}`),
    onSuccess: (_result, patch) => {
      const fields = Object.keys(patch).length;
      say(`Saved ${fields} setting${fields === 1 ? '' : 's'}.`);
      if (form) setLoaded(form);
      void client.invalidateQueries({ queryKey: ['me'] });
    },
    onError: (error) =>
      say(error instanceof ApiError ? error.detail || error.title : String(error)),
  });

  if (me.isLoading || (me.data && !form)) {
    return (
      <div className="empty">
        <h2>Reading your settings</h2>
      </div>
    );
  }

  if (!me.data || !form || !loaded) {
    return (
      <div className="empty">
        <h2>Sign in to change your settings</h2>
        <p>These decide when this account sends, so they are per person.</p>
      </div>
    );
  }

  const patch = diff(form, loaded);
  const dirty = Object.keys(patch).length > 0;
  const targetNumber = Number(form.target);
  const targetBad =
    form.target.trim() === '' ||
    Number.isNaN(targetNumber) ||
    targetNumber < 0 ||
    targetNumber > TARGET_MAX;
  const windowBad = !/^\d{2}:\d{2}-\d{2}:\d{2}$/.test(form.window);
  const daysBad = form.days.length === 0;

  const set = <K extends keyof Form>(key: K, value: Form[K]): void =>
    setForm((was) => (was ? { ...was, [key]: value } : was));

  return (
    <div className="settings">
      <div className="settings__card">
        <h1>Settings</h1>
        <p className="quiet">
          When this account sends, how much, and what the letters may not say. Changing them
          takes effect at the next tick — nothing already queued is rewritten.
        </p>

        <section>
          <h2>Sending days</h2>
          <p className="quiet">
            No day selected means nothing sends at all, which the form will not let you save by
            accident.
          </p>
          <div className="chips">
            {DAYS.map((day) => (
              <button
                key={day.n}
                type="button"
                className="chip"
                aria-pressed={form.days.includes(day.n)}
                onClick={() =>
                  set(
                    'days',
                    form.days.includes(day.n)
                      ? form.days.filter((d) => d !== day.n)
                      : [...form.days, day.n],
                  )
                }
              >
                {day.label}
              </button>
            ))}
          </div>
          {daysBad ? (
            <p className="settings__bad" role="alert">
              Pick at least one day.
            </p>
          ) : null}
        </section>

        <section>
          <h2>Sending window</h2>
          <div className="settings__pair">
            <span>
              <label htmlFor="settings-window">Window (HH:MM-HH:MM)</label>
              <input
                id="settings-window"
                type="text"
                inputMode="numeric"
                value={form.window}
                aria-invalid={windowBad}
                onChange={(event) => set('window', event.target.value)}
              />
            </span>
            <span>
              <label htmlFor="settings-tz">Read in this timezone</label>
              <input
                id="settings-tz"
                type="text"
                value={form.timezone}
                onChange={(event) => set('timezone', event.target.value)}
              />
            </span>
          </div>
          {windowBad ? (
            <p className="settings__bad" role="alert">
              Two times separated by a hyphen, each `HH:MM` — for example `09:00-18:00`.
            </p>
          ) : null}
        </section>

        <section>
          <h2>Daily target</h2>
          <p className="quiet">
            What you are aiming for, not a licence to exceed the mailbox cap: §11.7's warm-up
            ladder is the ceiling and it wins.
          </p>
          <label htmlFor="settings-target">Letters a day (0–{TARGET_MAX})</label>
          <input
            id="settings-target"
            type="number"
            min={0}
            max={TARGET_MAX}
            value={form.target}
            aria-invalid={targetBad}
            onChange={(event) => set('target', event.target.value)}
          />
          {targetBad ? (
            <p className="settings__bad" role="alert">
              A whole number between 0 and {TARGET_MAX}.
            </p>
          ) : null}
        </section>

        <section>
          <h2>Signature</h2>
          <label htmlFor="settings-signature">Appended to every letter</label>
          <textarea
            id="settings-signature"
            rows={4}
            maxLength={2000}
            value={form.signature}
            onChange={(event) => set('signature', event.target.value)}
          />
        </section>

        <section>
          <h2>Never mention</h2>
          <p className="quiet">
            One phrase a line. A draft that would say any of these is held rather than quietly
            reworded, so you see what was going to be said.
          </p>
          <label htmlFor="settings-never">Phrases to keep out of every letter</label>
          <textarea
            id="settings-never"
            rows={4}
            value={form.neverMention}
            onChange={(event) => set('neverMention', event.target.value)}
          />
        </section>

        <div className="settings__foot">
          <button
            type="button"
            className="btn btn--primary"
            disabled={!dirty || save.isPending || targetBad || windowBad || daysBad}
            onClick={() => save.mutate(patch)}
          >
            {save.isPending ? 'Saving…' : dirty ? `Save ${Object.keys(patch).length} change(s)` : 'Saved'}
          </button>
          <button
            type="button"
            className="btn btn--secondary"
            disabled={!dirty || save.isPending}
            onClick={() => setForm(loaded)}
          >
            Discard
          </button>
        </div>
      </div>
    </div>
  );
}
