import { describe, expect, it, vi } from 'vitest';

// Stub logout so the sign-out flow can be asserted without a request.
const { logoutMock } = vi.hoisted(() => ({ logoutMock: vi.fn() }));

vi.mock('../../src/data', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../src/data')>();
  return { ...actual, logout: logoutMock };
});

import { FEEDBACK_SURVEY_URL } from '../../src/base';
import type { DevhubAccountMenu } from '../../src/components/devhub-account-menu';
import '../../src/components/devhub-account-menu';
import type { Developer } from '../../src/data';
import { setTheme } from '../../src/theme';
import { mount } from '../helpers/fixture';

const healthySiteStatus = {
  readOnly: false,
  siteNotice: null,
  submissionNotice: null,
};

const baseProfile: Developer = {
  id: '1234',
  name: 'Kate',
  pictureUrl: 'https://cdn.test/avatar.png',
  siteStatus: healthySiteStatus,
};

async function menu(profile: Developer = baseProfile) {
  return await mount<DevhubAccountMenu>('devhub-account-menu', { profile });
}

describe('devhub-account-menu', () => {
  it('points the avatar trigger at the panel list it opens', async () => {
    // Opening, dismissing and keyboard handling belong to acorn's
    // moz-button/moz-panel-list pair; we only assert they're wired together.
    const root = (await menu()).shadowRoot as ShadowRoot;

    const trigger = root.querySelector('moz-button.trigger');
    const panel = root.querySelector('moz-panel-list');
    expect(trigger?.getAttribute('menu-id')).toBe('account-menu');
    expect(panel?.id).toBe('account-menu');
    expect(trigger?.getAttribute('icon-end')).toBe('chevron-down');
  });

  it('renders the profile picture as the circular avatar', async () => {
    const root = (
      await menu({ ...baseProfile, pictureUrl: 'https://cdn.test/me.png' })
    ).shadowRoot as ShadowRoot;

    const avatar = root.querySelector<HTMLImageElement>('.trigger img.avatar');
    expect(avatar?.getAttribute('src')).toBe('https://cdn.test/me.png');
  });

  it('falls back to an initial when there is no profile picture', async () => {
    // The field is genuinely absent (the API may omit it), not defaulted.
    const root = (
      await menu({ id: '1', name: 'Zoe', siteStatus: healthySiteStatus })
    ).shadowRoot as ShadowRoot;

    expect(root.querySelector('img.avatar')).toBeNull();
    expect(root.querySelector('.avatar--fallback')?.textContent?.trim()).toBe(
      'Z',
    );
  });

  it('shows who is signed in, with a link to their profile', async () => {
    const root = (await menu({ ...baseProfile, email: 'kate@example.com' }))
      .shadowRoot as ShadowRoot;

    expect(root.querySelector('.profile .name')?.textContent).toBe('Kate');
    expect(root.querySelector('.profile .email')?.textContent).toBe(
      'kate@example.com',
    );
    const view = root.querySelector('.profile moz-button');
    expect(view?.textContent?.trim()).toBe('Manage profile');
    // Frontend profile page; no locale in the test URL => default locale prefix.
    expect(view?.getAttribute('href')).toBe('/en-US/firefox/user/1234/');
  });

  it('leaves the email out when the profile has none', async () => {
    const root = (await menu()).shadowRoot as ShadowRoot;
    expect(root.querySelector('.profile .email')).toBeNull();
  });

  it('offers API keys, feedback and log-out items in the panel', async () => {
    const root = (await menu()).shadowRoot as ShadowRoot;

    const apiKeys = root.querySelector('moz-panel-item.api-keys');
    expect(apiKeys?.getAttribute('href')).toBe('/developers/addon/api/key');
    const feedback = root.querySelector('moz-panel-item.feedback');
    expect(feedback?.getAttribute('href')).toBe(FEEDBACK_SURVEY_URL);
    expect(feedback?.getAttribute('target')).toBe('_blank');
    expect(
      [...root.querySelectorAll('moz-panel-item')].map((item) =>
        item.textContent?.trim(),
      ),
    ).toEqual(['Manage API keys', 'Leave us feedback', 'Log out']);
  });

  it('logs out via the session endpoint then reloads', async () => {
    logoutMock.mockResolvedValue(undefined);
    const reload = vi.fn();
    vi.stubGlobal('location', {
      pathname: '/',
      search: '',
      href: '',
      reload,
    });

    const root = (await menu()).shadowRoot as ShadowRoot;
    root.querySelector<HTMLElement>('moz-panel-item.logout')?.click();

    await vi.waitFor(() => expect(reload).toHaveBeenCalledOnce());
    expect(logoutMock).toHaveBeenCalledOnce();
  });

  it('shows the saved theme and saves a new choice where AMO reads it', async () => {
    setTheme('dark');
    const root = (await menu()).shadowRoot as ShadowRoot;
    const control = root.querySelector('.theme moz-segmented-control');
    expect(control?.getAttribute('value')).toBe('dark');
    expect(
      [...root.querySelectorAll('moz-segmented-control-item')].map((i) =>
        i.getAttribute('label'),
      ),
    ).toEqual(['Light', 'Dark', 'System']);
    expect(
      [...root.querySelectorAll('moz-segmented-control-item')].every((i) =>
        i.hasAttribute('icon-only'),
      ),
    ).toBe(true);

    control?.dispatchEvent(
      new CustomEvent('moz-segmented-control:change', {
        detail: { value: 'auto' },
      }),
    );
    expect(localStorage.getItem('amo_theme')).toBe('auto');
    localStorage.clear();
  });
});
