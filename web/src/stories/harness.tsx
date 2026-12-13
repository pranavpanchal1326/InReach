/**
 * One screen, fixture data, real providers, real route.
 *
 * Used twice: by `tests/a11y.test.tsx` (rule 2) in jsdom, and by
 * `stories.html` (rule 5) in a browser. That is on purpose — a story that
 * axe traverses but Playwright does not photograph, or the other way round,
 * is two stories that drift.
 *
 * The query cache is seeded rather than mocked at the network. Seeding is the
 * stronger of the two: it goes through the same `queryKey`s the screens use,
 * so a screen that changed its key renders its loading state in the story and
 * the test fails loudly, where an intercepted `fetch` would keep answering.
 */

import { QueryClient, QueryClientProvider, type QueryState } from '@tanstack/react-query';
import { RouterProvider, createMemoryHistory, type RouterHistory } from '@tanstack/react-router';
import { ToastProvider } from '../components/Toast';
import { ApiError } from '../lib/api/client';
import { KeymapProvider } from '../lib/keyboard/useKeymap';
import { createAppRouter } from '../router';
import { DRAFT, LIST, ME, OUTBOX, PERSON, PROFILE, QUEUE, THREADS } from './fixtures';
import type { ListResponse } from '../lib/api/schema';

export interface StorySeed {
  list?: ListResponse;
  /** Answer `GET /me` with a 401, so the shell shows the sign-in page. */
  signedOut?: boolean;
}

function seeded(seed: StorySeed): QueryClient {
  const client = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
        retryOnMount: false,
        staleTime: Infinity,
        gcTime: Infinity,
        refetchOnMount: false,
      },
    },
  });
  // The shell's three, on every story.
  if (seed.signedOut) {
    // Seeded as the answer the API gives, not left unanswered: a story with
    // no server would otherwise photograph the "cannot reach InReach" page.
    client
      .getQueryCache()
      .build(client, { queryKey: ['me'] })
      .setState({
        status: 'error',
        fetchStatus: 'idle',
        error: new ApiError(401, { title: 'Not signed in' }),
      } as Partial<QueryState> as QueryState);
  } else {
    client.setQueryData(['me'], ME);
  }
  client.setQueryData(['queue', null], QUEUE);
  client.setQueryData(['outbox', undefined], OUTBOX);
  client.setQueryData(['threads'], THREADS);
  // The screens'.
  client.setQueryData(['queue', 'review'], QUEUE);
  client.setQueryData(['profile'], PROFILE);
  client.setQueryData(['draft', DRAFT.draft_id], DRAFT);
  client.setQueryData(['person', PERSON.person.person_id], PERSON);
  client.setQueryData(['list', {}], {
    pages: [seed.list ?? LIST],
    pageParams: [0],
  });
  return client;
}

export function Story({
  path,
  seed = {},
  history,
}: {
  path: string;
  seed?: StorySeed;
  /** For a test that asserts what a screen did to the address. Starts at `path` otherwise. */
  history?: RouterHistory;
}): React.ReactNode {
  const client = seeded(seed);
  const router = createAppRouter(history ?? createMemoryHistory({ initialEntries: [path] }));
  return (
    <QueryClientProvider client={client}>
      <KeymapProvider>
        <ToastProvider>
          <RouterProvider router={router} />
        </ToastProvider>
      </KeymapProvider>
    </QueryClientProvider>
  );
}

// Re-exported so the two gate rules and `main.tsx` keep one import path.
// The list itself lives in `stories.ts`; see that file for why.
export { STORIES, readyRole } from './stories';
export type { StoryId } from './stories';
