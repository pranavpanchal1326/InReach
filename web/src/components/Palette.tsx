/**
 * Search: find a person, or go to a page.
 *
 * Opened from the topbar's Search button (and Ctrl/⌘K for anyone who reaches
 * for it). It used to list the current screen's key bindings with their key
 * caps beside them; those bindings are gone, and a palette whose middle
 * section was a cheat sheet was a second status bar. What is left is what a
 * person opens a search box for: a name, a company, or a page.
 */

import { Command } from 'cmdk';
import { useNavigate } from '@tanstack/react-router';
import { useState } from 'react';
import { usePalette } from '../lib/keyboard/useKeymap';

const PAGES: readonly { to: string; label: string; words: string }[] = [
  { to: '/', label: 'People', words: 'founders list ranked candidates' },
  { to: '/review', label: 'Review', words: 'drafts letters queue' },
  { to: '/outbox', label: 'Sent', words: 'outbox replies delivered' },
  { to: '/intake', label: 'Résumé', words: 'resume profile cv' },
  { to: '/connect', label: 'Mailbox', words: 'gmail connect email account' },
  { to: '/settings', label: 'Settings', words: 'sending days window signature' },
];

export function Palette(): React.ReactNode {
  const { open, setOpen } = usePalette();
  const navigate = useNavigate();
  const [text, setText] = useState('');

  if (!open) return null;

  const close = (): void => {
    setOpen(false);
    setText('');
  };

  const go = (to: string) => () => {
    close();
    void navigate({ to });
  };

  const query = text.trim();

  return (
    // The scrim is a plain div and not a `<dialog>`: Escape is owned by the
    // registry (§6.3), and a native dialog closes itself on Escape before the
    // registry sees the key — two dismissals, one of them invisible.
    <div className="scrim" onPointerDown={close}>
      <div
        className="palette"
        role="dialog"
        aria-modal="true"
        aria-label="Search"
        onPointerDown={(event) => event.stopPropagation()}
      >
        <Command loop>
          <Command.Input
            autoFocus
            value={text}
            onValueChange={setText}
            placeholder="Search people, or go to a page…"
          />
          <Command.List>
            <Command.Empty>Nothing matches.</Command.Empty>

            {query ? (
              <Command.Group heading="People">
                <Command.Item
                  value={`search people ${query}`}
                  onSelect={() => {
                    close();
                    void navigate({ to: '/', search: { q: query } });
                  }}
                >
                  Search people for “{query}”
                </Command.Item>
              </Command.Group>
            ) : null}

            <Command.Group heading="Go to">
              {PAGES.map((page) => (
                <Command.Item
                  key={page.to}
                  value={`${page.label} ${page.words}`}
                  onSelect={go(page.to)}
                >
                  {page.label}
                </Command.Item>
              ))}
            </Command.Group>
          </Command.List>
        </Command>
      </div>
    </div>
  );
}
