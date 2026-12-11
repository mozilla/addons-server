import type { ReactiveController, ReactiveControllerHost } from 'lit';

export type ThemePreference = 'auto' | 'light' | 'dark';

// addons-frontend's key. Both apps share the origin, so a choice made on either
// applies to both.
const STORAGE_KEY = 'amo_theme';
const PREFERENCES: readonly string[] = ['auto', 'light', 'dark'];

const changes = new EventTarget();

function read(): ThemePreference {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    return saved && PREFERENCES.includes(saved)
      ? (saved as ThemePreference)
      : 'auto';
  } catch {
    return 'auto';
  }
}

let current = read();

// moz-provider only themes the app inside it; the body behind it takes its
// colours from :root. app.css maps the attribute to color-scheme: an inline
// colorScheme would miss the light-dark() fallback the build emits for
// Firefox < 120, which only reacts to color-scheme set in a stylesheet.
function applyToRoot() {
  if (current === 'auto') {
    delete document.documentElement.dataset.theme;
  } else {
    document.documentElement.dataset.theme = current;
  }
}

function update(theme: ThemePreference) {
  current = theme;
  applyToRoot();
  changes.dispatchEvent(new Event('change'));
}

export function getTheme(): ThemePreference {
  return current;
}

export function setTheme(theme: ThemePreference) {
  try {
    localStorage.setItem(STORAGE_KEY, theme);
  } catch {
    // Private mode or a full quota: the choice still holds for this page.
  }
  update(theme);
}

addEventListener('storage', (e) => {
  if (e.key === STORAGE_KEY) update(read());
});
applyToRoot();

// Re-renders the host whenever the preference changes, here or in another tab.
export class ThemeController implements ReactiveController {
  #host: ReactiveControllerHost;
  #onChange = () => this.#host.requestUpdate();

  constructor(host: ReactiveControllerHost) {
    this.#host = host;
    host.addController(this);
  }

  get value(): ThemePreference {
    return current;
  }

  hostConnected() {
    changes.addEventListener('change', this.#onChange);
  }

  hostDisconnected() {
    changes.removeEventListener('change', this.#onChange);
  }
}
