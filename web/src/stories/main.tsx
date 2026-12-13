/**
 * `stories.html` — the screens, on fixture data, in a real browser.
 *
 * Rule 5 screenshots `?story=<id>&theme=<dark|light>` and diffs it. Rule 2
 * runs axe over the same `STORIES` list in jsdom. The page is a second Vite
 * entry rather than a route inside the application, because a route would
 * ship the fixtures in the app's own bundle and §6.4's budget would then be
 * measuring the test data.
 */

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '../tokens/tokens.css';
import '../app.css';
import { STORIES, Story } from './harness';

const params = new URLSearchParams(location.search);
const wanted = params.get('story');
const theme = params.get('theme');
if (theme === 'light' || theme === 'dark') {
  document.documentElement.dataset.theme = theme;
}

const host = document.getElementById('root');
if (!host) throw new Error('#root is missing from stories.html');

const story = STORIES.find((candidate) => candidate.id === wanted);

createRoot(host).render(
  <StrictMode>
    {story ? (
      <Story path={story.path} seed={{ signedOut: 'signedOut' in story }} />
    ) : (
      <nav className="empty">
        <h2>Screen stories</h2>
        <p>Fixture data, no network. Rule 2 runs axe over these; rule 5 photographs them.</p>
        <ul>
          {STORIES.map((candidate) => (
            <li key={candidate.id}>
              <a href={`?story=${candidate.id}`}>{candidate.name}</a>
            </li>
          ))}
        </ul>
      </nav>
    )}
  </StrictMode>,
);
