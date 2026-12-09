/**
 * The entry point. Three providers, in the order they depend on each other:
 * Query (data), Keymap (the single listener), Toast (what actions say).
 *
 * `tokens.css` is imported before `app.css` because every rule in the second
 * reads a custom property from the first, and a stylesheet that arrived after
 * its variables would flash unstyled on a cold load.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { RouterProvider } from '@tanstack/react-router';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import './tokens/tokens.css';
import './app.css';
import { ToastProvider } from './components/Toast';
import { shouldRetry } from './lib/api/client';
import { KeymapProvider } from './lib/keyboard/useKeymap';
import { router } from './router';

const client = new QueryClient({
  defaultOptions: {
    queries: {
      // A refetch on every window focus would re-score the candidate set
      // (§listing: two queries over the whole scored set) every time the user
      // alt-tabs. The queue and the outbox poll on their own terms instead.
      refetchOnWindowFocus: false,
      // Never a 4xx — see `shouldRetry`.
      retry: shouldRetry,
      staleTime: 10_000,
    },
  },
});

const host = document.getElementById('root');
if (!host) throw new Error('#root is missing from index.html');

createRoot(host).render(
  <StrictMode>
    <QueryClientProvider client={client}>
      <KeymapProvider>
        <ToastProvider>
          <RouterProvider router={router} />
        </ToastProvider>
      </KeymapProvider>
    </QueryClientProvider>
  </StrictMode>,
);
