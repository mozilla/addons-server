import { beforeEach, describe, expect, it } from 'vitest';
import type { AddonManageHeader } from '../../src/components/addon-manage-header';
import '../../src/components/addon-manage-header';
import type { AddonActionsMenu } from '../../src/components/addon-actions-menu';
import type { Addon } from '../../src/data';
import { ADDON_STATUS } from '../../src/data';
import { mount, PROFILE, stubRequests } from '../helpers/fixture';

const base: Addon = {
  slug: 'ad-blocker',
  name: 'Ad Blocker',
  kind: 'extension',
  icon: 'extension',
  status: ADDON_STATUS.public,
  lastUpdated: 'Aug 18 2025',
  visibility: 'visible',
  canChangeVisibility: true,
  channels: ['listed'],
};

// The header's actions menu looks up the profile and the add-on's authors.
beforeEach(() => {
  stubRequests({
    '/api/v5/accounts/profile/': PROFILE,
    '/api/v5/addons/addon/ad-blocker/authors/': [],
  });
});

async function header(addon: Partial<Addon>) {
  const el = await mount<AddonManageHeader>('addon-manage-header', {
    addon: { ...base, ...addon },
  });
  return el.shadowRoot as ShadowRoot;
}

describe('addon-manage-header', () => {
  it('renders the name, the breadcrumb, and the status badge', async () => {
    const root = await header({ visibility: 'visible' });
    expect(root.querySelector('h1')?.textContent).toBe('Ad Blocker');
    // Breadcrumb: Dashboard › {name}. The Dashboard crumb is the only way
    // back now that the separate "Back to Dashboard" link is gone.
    const crumbs = [...root.querySelectorAll('moz-breadcrumb')];
    expect(crumbs.map((c) => c.textContent?.trim())).toEqual([
      'Dashboard',
      'Ad Blocker',
    ]);
    expect(crumbs[0].getAttribute('href')).toBe('/developers/');
    const badge = root.querySelector('listing-status-badge');
    expect(badge?.textContent?.trim()).toBe('Live');
    expect(badge?.getAttribute('type')).toBe('success');
  });

  // Deactivating the listing is the author's own doing, so it's what the
  // header reports — not the review status underneath it.
  it('shows the developer deactivation over the review status', async () => {
    const root = await header({ visibility: 'invisible' });
    const badge = root.querySelector('listing-status-badge');
    expect(badge?.textContent?.trim()).toBe('Deactivated by developer');
    expect(badge?.getAttribute('type')).toBe('ghost');
  });

  it('hands the add-on to the actions menu', async () => {
    const root = await header({ visibility: 'invisible' });
    const menu = root.querySelector('addon-actions-menu') as AddonActionsMenu;
    expect(menu?.addon.visibility).toBe('invisible');
  });

  it('renders rating, review count and a listing link when present', async () => {
    const root = await header({
      rating: 4,
      reviewCount: 198,
      listingUrl: 'https://amo.test/addon/ad-blocker',
    });
    expect(root.querySelector('moz-five-star')?.getAttribute('rating')).toBe(
      '4',
    );
    expect(root.querySelector('.stats')?.textContent).toContain('198 reviews');
    const links = [...root.querySelectorAll('.stats a')].map((a) =>
      a.textContent?.trim(),
    );
    expect(links).toContain('View listing page');
  });

  it('omits the rating when there is none', async () => {
    const root = await header({ rating: undefined });
    expect(root.querySelector('moz-five-star')).toBeNull();
  });

  it('uses the summary as the tagline', async () => {
    const root = await header({ summary: 'Hide the Shorts shelf.' });
    expect(root.querySelector('.tagline')?.textContent?.trim()).toBe(
      'Hide the Shorts shelf.',
    );
  });

  // The count is formatted in the site's display locale (<html lang>), not the
  // API data locale. That attribute is empty in the test env, and
  // toLocaleString('') throws RangeError, so the component must fall back to the
  // runtime default when it's unset.
  it('formats the user count and tolerates an empty <html lang>', async () => {
    expect(document.documentElement.lang).toBe('');
    const root = await header({ averageDailyUsers: 12345 });
    const expected = (12345).toLocaleString(
      document.documentElement.lang || undefined,
    );
    expect(root.querySelector('.stats')?.textContent).toContain(
      `${expected} users`,
    );
  });
  it('badges a live promoted add-on', async () => {
    const root = await header({ promoted: ['line', 'recommended'] });
    expect(
      [...root.querySelectorAll('promoted-badge')].map((b) =>
        b.getAttribute('category'),
      ),
    ).toEqual(['line', 'recommended']);
  });

  it.each([
    { status: ADDON_STATUS.nominated },
    { visibility: 'invisible' as const },
  ])('hides the promoted badge unless live: %o', async (state) => {
    const root = await header({ promoted: ['recommended'], ...state });
    expect(root.querySelector('promoted-badge')).toBeNull();
  });
});
