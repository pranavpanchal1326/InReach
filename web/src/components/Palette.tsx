/**
 * `⌘K`. docs/16: "A palette that only navigates wastes the affordance."
 *
 * So it has three groups: go somewhere, do something here, and inspect. The
 * middle group is **the keymap registry rendered as a list** — the same
 * source the status bar reads — which is what makes §6.3's promise hold for
 * bindings the status bar hides as `quiet`. Nothing in this file enumerates
 * actions; enumerating them is how the two lists drift.
 */

import { Command } from 'cmdk';
import { useNavigate } from '@tanstack/react-router';
import { useBindings, usePalette } from '../lib/keyboard/useKeymap';
import { Kbd } from './atoms';

export function Palette(): React.ReactNode {
  const { open, setOpen } = usePalette();
  const bindings = useBindings();
  const navigate = useNavigate();

  if (!open) return null;

  const go = (to: string) => () => {
    setOpen(false);
    void navigate({ to });
  };

  return (
    // The scrim is a plain div and not a `<dialog>`: Escape is owned by the
    // registry (§6.3), and a native dialog closes itself on Escape before the
    // registry sees the key — two dismissals, one of them invisible.
    <div className="scrim" onPointerDown={() => setOpen(false)}>
      <div
        className="palette"
        role="dialog"
        aria-modal="true"
        aria-label="Command palette"
        onPointerDown={(event) => event.stopPropagation()}
      >
        <Command loop>
          <Command.Input autoFocus placeholder="Jump to, run, or inspect…" />
          <Command.List>
            <Command.Empty>Nothing matches.</Command.Empty>

            <Command.Group heading="Go">
              <Command.Item onSelect={go('/')}>People</Command.Item>
              <Command.Item onSelect={go('/review')}>Review queue</Command.Item>
              <Command.Item onSelect={go('/outbox')}>Sent</Command.Item>
              {/* The sidebar's other three. A palette that can reach fewer
                  screens than the nav is a second, worse nav. */}
              <Command.Item onSelect={go('/intake')}>Résumé</Command.Item>
              <Command.Item onSelect={go('/connect')}>Mailbox</Command.Item>
              <Command.Item onSelect={go('/settings')}>Settings</Command.Item>
            </Command.Group>

            <Command.Group heading="Here">
              {bindings.map(({ key, binding }) => (
                <Command.Item
                  key={key}
                  onSelect={() => {
                    setOpen(false);
                    binding.run();
                  }}
                >
                  {binding.label}
                  <Kbd combo={key} />
                </Command.Item>
              ))}
            </Command.Group>
          </Command.List>
        </Command>
      </div>
    </div>
  );
}
