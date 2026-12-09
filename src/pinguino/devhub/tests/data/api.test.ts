import { describe, expect, it, vi } from 'vitest';
import {
  clearTranslations,
  DEFAULT_PAGE_SIZE,
  deleteAddon,
  fetchActivity,
  fetchAddons,
  fetchAgreement,
  fetchCategories,
  fetchEulaPolicy,
  fetchNavAddons,
  fetchProfile,
  fetchSiteStatus,
  fetchUpload,
  fetchVersions,
  formatDate,
  localized,
  mapActivity,
  mapAddon,
  patchAddon,
  patchEulaPolicy,
  patchPreview,
  patchVersion,
  postAddon,
  postAgreement,
  postSupport,
  postUpload,
  postVersion,
} from '../../src/data/api';
import { ADDON_STATUS } from '../../src/data/statuses';
import { DEFAULT_VERSION } from '../helpers/fixture';

function mockJson(payload: unknown) {
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockResolvedValue({ ok: true, status: 200, json: async () => payload }),
  );
}

const lastCall = () => vi.mocked(fetch).mock.calls[0];

describe('mapAddon', () => {
  it('maps a public static theme to a live theme', () => {
    const addon = mapAddon({
      slug: 'sunset',
      name: { 'en-US': 'Sunset', de: 'Sonnenuntergang' },
      type: 'statictheme',
      status: 'public',
      last_updated: '2025-05-14T10:00:00Z',
      current_version: { ...DEFAULT_VERSION, version: '3.2.1' },
      previews: [{ image_url: 'https://cdn/preview.png' }],
      channels: ['listed'],
    });

    expect(addon).toMatchObject({
      slug: 'sunset',
      name: 'Sunset', // en-US preferred out of the localized map
      type: 'statictheme',
      icon: 'themes',
      status: ADDON_STATUS.public,
      visibility: 'visible',
      lastUpdated: 'May 14 2025',
      previewUrl: 'https://cdn/preview.png',
    });
  });

  it('carries the per-channel submission warning through unchanged', () => {
    const addon = mapAddon({
      slug: 'x',
      name: { 'en-US': 'X' },
      type: 'extension',
      status: 'public',
      channels: ['listed'],
      submit_notification_warning: { listed: 'Listed submissions are paused.' },
    });
    expect(addon.submissionNotice).toEqual({
      listed: 'Listed submissions are paused.',
    });
  });

  it('reports whether the author may still hide the listing', () => {
    const live = mapAddon({
      slug: 'a',
      name: { 'en-US': 'A' },
      type: 'extension',
      status: 'public',
      channels: ['listed'],
    });
    const byMozilla = mapAddon({
      slug: 'b',
      name: { 'en-US': 'B' },
      type: 'extension',
      status: 'disabled',
      is_disabled: true,
      channels: ['listed'],
    });

    expect(live.canChangeVisibility).toBe(true);
    // Both read back as invisible; only the status tells them apart.
    expect(byMozilla.visibility).toBe('invisible');
    expect(byMozilla.canChangeVisibility).toBe(false);
  });

  it('keeps only the badged promoted groups', () => {
    const addon = mapAddon({
      slug: 'a',
      name: { 'en-US': 'A' },
      type: 'extension',
      channels: ['listed'],
      promoted: [
        { category: 'notable' },
        { category: 'line' },
        { category: 'recommended' },
      ],
    });
    expect(addon.promoted).toEqual(['line', 'recommended']);
  });

  it('decodes HTML entities in the plain-text fields (name, summary)', () => {
    const addon = mapAddon({
      slug: 'x',
      name: { 'en-US': 'Tom &amp; Jerry' },
      type: 'extension',
      status: 'public',
      summary: { 'en-US': 'A &amp; B &lt; C' },
      channels: ['listed'],
    });
    expect(addon.name).toBe('Tom & Jerry');
    expect(addon.summary).toBe('A & B < C');
  });

  it('treats an author-disabled add-on as invisible and surfaces the raw status label', () => {
    const addon = mapAddon({
      slug: 'grammarly',
      name: { 'en-US': 'Grammarly' },
      type: 'extension',
      status: 'nominated',
      is_disabled: true,
      channels: ['listed'],
    });

    expect(addon).toMatchObject({
      type: 'extension',
      visibility: 'invisible',
      status: ADDON_STATUS.nominated,
    });
  });

  it('maps the listing-detail fields, resolving outgoing URLs and slugs', () => {
    const addon = mapAddon({
      slug: 'tab-organizer',
      guid: '{tab-organizer-guid}',
      name: { 'en-US': 'Tab Organizer' },
      type: 'extension',
      status: 'public',
      url: 'https://amo.test/addon/tab-organizer',
      summary: { 'en-US': 'Organize tabs' },
      description: null,
      developer_comments: { 'en-US': 'Pure content script.' },
      homepage: {
        url: { 'en-US': 'https://tabs.example' },
        outgoing: { 'en-US': 'https://outgoing.example' },
      },
      support_email: { 'en-US': 'help@tabs.example' },
      average_daily_users: 1597,
      ratings: { average: 3, count: 5 },
      categories: ['alerts-updates', 'tabs'],
      has_eula: true,
      is_experimental: false,
      current_version: {
        ...DEFAULT_VERSION,
        id: 7,
        version: '1.0',
        license: {
          slug: 'MPL-2.0',
          is_custom: false,
          name: { 'en-US': 'MPL 2.0' },
        },
      },
      channels: ['listed'],
    });

    expect(addon).toMatchObject({
      rating: 3,
      reviewCount: 5,
      averageDailyUsers: 1597,
      listingUrl: 'https://amo.test/addon/tab-organizer',
      summary: 'Organize tabs',
      developerComments: 'Pure content script.',
      homepageUrl: 'https://tabs.example',
      supportEmail: 'help@tabs.example',
      categories: ['alerts-updates', 'tabs'],
      flags: { hasEula: true, hasPrivacyPolicy: false, experimental: false },
      license: 'MPL 2.0',
      currentVersion: { id: 7, version: '1.0' },
      uuid: '{tab-organizer-guid}',
    });
    // Null/absent fields stay undefined rather than empty strings.
    expect(addon.description).toBeUndefined();
    expect(addon.supportUrl).toBeUndefined();
  });
});

describe('mapActivity', () => {
  it('reads status and channel off the version, not the title text', () => {
    const update = mapActivity({
      id: 42,
      addon: { slug: 'my-addon', name: { 'en-US': 'My Add-on' } },
      title: 'Your version is approved.',
      comments: 'Congrats!',
      date: '2025-09-02T00:00:00Z',
      user: { name: 'Add-ons Review Team' },
      versions: [{ ...DEFAULT_VERSION, version: '3.2.1' }],
    });

    expect(update).toMatchObject({
      id: '42',
      version: {
        channel: 'listed',
        version: '3.2.1',
        is_disabled: false,
        file: {
          status: 'public',
        },
      },
      date: 'Sep 2 2025',
      user: 'Add-ons Review Team',
      addonName: 'My Add-on',
      addonSlug: 'my-addon',
    });
  });

  it('leaves the user unset when the action had none', () => {
    expect(mapActivity({ id: 8, addon: {}, user: null }).user).toBeUndefined();
  });
});

describe('localized / formatDate', () => {
  it('falls back across localized shapes', () => {
    expect(localized({ 'en-US': 'Hello' })).toBe('Hello');
    expect(localized({ fr: 'Bonjour', 'en-US': null })).toBe('Bonjour'); // first value, en-US is null
    expect(
      localized({
        de: 'Guten Tag',
        fr: 'Bonjour',
        'en-US': null,
        _default: 'fr',
      }),
    ).toBe('Bonjour'); // value from _default, en-US is null
    expect(localized(undefined)).toBe('');
  });

  it('returns empty string for missing or invalid dates', () => {
    expect(formatDate(undefined)).toBe('');
    expect(formatDate('not-a-date')).toBe('');
  });

  // The month is rendered in the site's display locale (<html lang>), not the
  // API data locale, and the attribute is unset in the test env.
  it('formats the month in the site locale and tolerates an empty <html lang>', () => {
    const iso = '2025-05-14T10:00:00Z';
    expect(document.documentElement.lang).toBe('');
    expect(formatDate(iso)).toBe('May 14 2025'); // empty lang => default, no throw

    const original = document.documentElement.lang;
    try {
      document.documentElement.lang = 'de-DE';
      const month = new Date(iso).toLocaleString('de-DE', { month: 'short' });
      expect(formatDate(iso)).toBe(`${month} 14 2025`);
    } finally {
      document.documentElement.lang = original;
    }
  });
});

describe('clearTranslations', () => {
  it('nulls every locale the field is translated into', () => {
    expect(clearTranslations({ 'en-US': 'Terms', fr: 'Conditions' })).toEqual({
      'en-US': null,
      fr: null,
    });
  });

  it('always nulls en-US, even for an absent or fallback-only field', () => {
    expect(clearTranslations(undefined)).toEqual({ 'en-US': null });
    expect(clearTranslations({ fr: 'Conditions' })).toEqual({
      fr: null,
      'en-US': null,
    });
  });

  it('ignores the `_default` marker of a single-translation response', () => {
    expect(clearTranslations({ fr: 'Conditions', _default: 'fr' })).toEqual({
      fr: null,
      'en-US': null,
    });
  });
});

describe('endpoints', () => {
  it('fetchAddons maps the paginated envelope through mapAddon', async () => {
    mockJson({
      count: 2,
      results: [
        { slug: 'a', name: 'A', type: 'extension', status: 'public' },
        { slug: 'b', name: 'B', type: 'dictionary', status: 'public' },
      ],
    });

    const page = await fetchAddons('extension');
    expect(page.results.map((a) => a.type)).toEqual([
      'extension',
      'dictionary',
    ]);
    expect(page.count).toBe(2);
  });

  it('fetchAddons asks for one kind at a time', async () => {
    mockJson({});
    await fetchAddons('extension');
    expect(lastCall()[0]).toContain('type=extension%2Cdictionary%2Clanguage');

    mockJson({});
    await fetchAddons('theme');
    expect(lastCall()[0]).toContain('type=statictheme');
  });

  // The header renders on every page, so this is paid on every navigation.
  it('fetchNavAddons asks for only as many as the menu shows', async () => {
    mockJson({ results: [] });
    await fetchNavAddons(8);
    expect(lastCall()[0]).toContain('page_size=8');
    expect(lastCall()[0]).not.toContain('type=');
  });

  it('fetchNavAddons maps results through mapAddon', async () => {
    mockJson({
      results: [
        { slug: 'a', name: 'A', type: 'statictheme', status: 'public' },
      ],
    });
    expect((await fetchNavAddons(8)).map((a) => a.type)).toEqual([
      'statictheme',
    ]);
  });

  // The API sorts ascending unless asked otherwise, so a dropped `-` silently
  // serves the developer their stalest add-ons.
  it('fetchAddons asks for the most recently updated first', async () => {
    mockJson({});
    await fetchAddons('extension');
    expect(lastCall()[0]).toContain('sort=-last_updated%2C-id');
  });

  it('fetchAddons falls back to the page size when count is missing', async () => {
    mockJson({});
    expect(await fetchAddons('theme')).toEqual({ results: [], count: 0 });
  });

  it('fetchActivity maps the activity feed through mapActivity', async () => {
    mockJson({
      results: [
        {
          id: 1,
          title: 'Approved!',
          versions: [{ file: { status: 'public' } }],
        },
      ],
    });
    const page = await fetchActivity(undefined, 1);
    expect(page.items).toHaveLength(1);
    expect(page.items[0]).toMatchObject({
      id: '1',
      version: { file: { status: 'public' } },
    });
  });

  it('fetchActivity omits the addon param when no slug is given', async () => {
    mockJson({ results: [], count: 0 });

    await fetchActivity(undefined, 1);

    const [url] = vi.mocked(fetch).mock.calls[0];
    expect(String(url)).not.toContain('addon=');
  });

  it('fetchActivity filters by add-on and pages, reporting the total', async () => {
    mockJson({ results: [{ id: 1, addon: {} }], count: 42 });

    const page = await fetchActivity('my-addon', 3);

    const [url] = vi.mocked(fetch).mock.calls[0];
    expect(String(url)).toContain('addon=my-addon');
    expect(String(url)).toContain('page=3');
    // The total is the count across all pages, not this page's length.
    expect(page).toMatchObject({ total: 42 });
    expect(page.items).toHaveLength(1);
  });

  it('fetchVersions paginates the version list, reporting the total', async () => {
    mockJson({ results: [DEFAULT_VERSION], count: 58 });

    const page = await fetchVersions('my-addon', 'en-US', 2);

    const [url] = vi.mocked(fetch).mock.calls[0];
    expect(String(url)).toContain('/addons/addon/my-addon/versions/');
    expect(String(url)).toContain('page=2');
    expect(String(url)).toContain(`page_size=${DEFAULT_PAGE_SIZE}`);
    expect(page).toEqual({ items: [DEFAULT_VERSION], total: 58 });
  });

  it('fetchProfile maps the id, name, email, picture url and site status', async () => {
    mockJson({
      id: 99,
      name: 'Kate',
      email: 'kate@example.com',
      picture_url: 'https://cdn/a.png',
      site_status: {
        read_only: true,
        notice: 'Scheduled maintenance tonight.',
        submit_notification_warning: 'Submissions are paused.',
      },
    });
    expect(await fetchProfile()).toEqual({
      id: '99',
      name: 'Kate',
      email: 'kate@example.com',
      pictureUrl: 'https://cdn/a.png',
      siteStatus: {
        readOnly: true,
        siteNotice: 'Scheduled maintenance tonight.',
        submissionNotice: 'Submissions are paused.',
      },
    });
  });

  it('fetchProfile defaults missing site-status fields to a safe shape', async () => {
    mockJson({
      id: 99,
      name: 'Kate',
      picture_url: 'https://cdn/a.png',
      site_status: {
        read_only: false,
        notice: null,
        submit_notification_warning: null,
      },
    });
    expect((await fetchProfile()).siteStatus).toEqual({
      readOnly: false,
      siteNotice: null,
      submissionNotice: null,
    });
  });

  it('fetchProfile tolerates an entirely absent site_status', async () => {
    mockJson({ id: 99, name: 'Kate', picture_url: 'https://cdn/a.png' });
    expect((await fetchProfile()).siteStatus).toEqual({
      readOnly: false,
      siteNotice: null,
      submissionNotice: null,
    });
  });

  it('fetchSiteStatus translates the standalone site-status endpoint', async () => {
    mockJson({
      read_only: true,
      notice: 'We are in read-only mode.',
      submit_notification_warning: null,
    });

    const status = await fetchSiteStatus();

    const [url] = lastCall();
    expect(url).toBe('/api/v5/site/');
    expect(status).toEqual({
      readOnly: true,
      siteNotice: 'We are in read-only mode.',
      submissionNotice: null,
    });
  });

  it('fetchSiteStatus coerces absent flags to defaults', async () => {
    mockJson({});
    expect(await fetchSiteStatus()).toEqual({
      readOnly: false,
      siteNotice: null,
      submissionNotice: null,
    });
  });

  it('patchAddon maps domain edit fields to the API body and PATCHes', async () => {
    mockJson({ slug: 'x', name: 'New', type: 'extension', status: 'public' });
    await patchAddon('x', {
      name: 'New',
      homepage: 'https://h.example',
      is_experimental: true,
    });

    const [url, init] = vi.mocked(fetch).mock.calls[0];
    expect(url).toBe('/api/v5/addons/addon/x/?lang=en-US');
    expect(init?.method).toBe('PATCH');
    expect(JSON.parse(String(init?.body))).toEqual({
      name: { 'en-US': 'New' },
      homepage: { 'en-US': 'https://h.example' },
      is_experimental: true,
    });
  });

  it('patchAddon sends categories as a bare slug array (not localized)', async () => {
    mockJson({ slug: 'x', name: 'X', type: 'extension', status: 'public' });
    await patchAddon('x', { categories: ['bookmarks', 'tabs'] });
    const [, init] = vi.mocked(fetch).mock.calls[0];
    expect(JSON.parse(String(init?.body))).toEqual({
      categories: ['bookmarks', 'tabs'],
    });
  });

  it('fetchCategories returns slug/name/type triples', async () => {
    mockJson([
      { id: 1, name: 'Bookmarks', slug: 'bookmarks', type: 'extension' },
    ]);
    expect(await fetchCategories()).toEqual([
      { slug: 'bookmarks', name: 'Bookmarks', type: 'extension' },
    ]);
  });

  it('fetchEulaPolicy localizes the eula and privacy text', async () => {
    mockJson({ eula: { 'en-US': 'Terms' }, privacy_policy: null });
    expect(await fetchEulaPolicy('x')).toEqual({
      eula: 'Terms',
      privacyPolicy: '',
    });
  });

  it('patchEulaPolicy PATCHes the localized policy fields', async () => {
    mockJson({});
    await patchEulaPolicy('x', { eula: 'New terms', privacyPolicy: '' });
    const [url, init] = vi.mocked(fetch).mock.calls[0];
    expect(url).toBe('/api/v5/addons/addon/x/eula_policy/?lang=en-US');
    expect(init?.method).toBe('PATCH');
    expect(JSON.parse(String(init?.body))).toEqual({
      eula: { 'en-US': 'New terms' },
      privacy_policy: { 'en-US': '' },
    });
  });

  it('patchEulaPolicy clears a policy by nulling every existing locale', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce({
          ok: true,
          status: 200,
          json: async () => ({
            eula: { 'en-US': 'Terms', fr: 'Conditions' },
            privacy_policy: null,
          }),
        })
        .mockResolvedValueOnce({
          ok: true,
          status: 200,
          json: async () => ({}),
        }),
    );

    await patchEulaPolicy('x', { eula: null, privacyPolicy: 'Kept' });

    // One lookup, unscoped by `lang` so it sees every locale.
    expect(vi.mocked(fetch).mock.calls).toHaveLength(2);
    const [lookupUrl] = vi.mocked(fetch).mock.calls[0];
    expect(lookupUrl).toBe('/api/v5/addons/addon/x/eula_policy/');
    const [, init] = vi.mocked(fetch).mock.calls[1];
    expect(JSON.parse(String(init?.body))).toEqual({
      eula: { 'en-US': null, fr: null },
      privacy_policy: { 'en-US': 'Kept' },
    });
  });

  it('deleteAddon spends a freshly fetched confirmation token', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce({
          ok: true,
          status: 200,
          json: async () => ({ delete_confirm: 'tok en/1' }),
        })
        .mockResolvedValueOnce({
          ok: true,
          status: 204,
          json: async () => ({}),
        }),
    );

    await deleteAddon('x');

    const [tokenUrl] = vi.mocked(fetch).mock.calls[0];
    expect(tokenUrl).toBe('/api/v5/addons/addon/x/delete_confirm/');
    const [deleteUrl, init] = vi.mocked(fetch).mock.calls[1];
    expect(deleteUrl).toBe(
      '/api/v5/addons/addon/x/?delete_confirm=tok%20en%2F1',
    );
    expect(init?.method).toBe('DELETE');
  });

  it('fetchAgreement returns the agreement state as it was fetched', async () => {
    const state = {
      display_name: 'my_display_name',
      last_developer_agreement_change: '2020-01-10T12:00:00',
    };
    mockJson(state);
    expect(await fetchAgreement()).toEqual(state);
  });

  it('postAgreement POSTs to the agreement endpoint', async () => {
    mockJson({});
    const payload = { last_developer_agreement_change: '2020-01-10T12:00:00' };

    await postAgreement(payload);
    const [url, init] = lastCall();
    expect(url).toBe('/api/v5/developers/agreement/');
    expect(init).toMatchObject({
      method: 'POST',
      body: JSON.stringify(payload),
    });
  });

  it('patchPreview wraps the caption in the active locale and targets it', async () => {
    mockJson({});
    await patchPreview('x', 9, 'A screenshot');

    const [url, init] = lastCall();
    expect(url).toBe('/api/v5/addons/addon/x/previews/9/?lang=en-US');
    expect(init?.method).toBe('PATCH');
    expect(JSON.parse(String(init?.body))).toEqual({
      caption: { 'en-US': 'A screenshot' },
    });
  });
});

describe('submission endpoints', () => {
  it('postSupport POSTs the request as JSON and returns the echoed data', async () => {
    const payload = {
      category: 'policy' as const,
      summary: 'Login broken',
      body: 'I cannot sign in.',
    };
    mockJson(payload);

    const result = await postSupport(payload);

    const [url, init] = lastCall();
    expect(url).toBe('/api/v5/developers/support/');
    expect(init).toMatchObject({
      method: 'POST',
      body: JSON.stringify(payload),
    });
    // The endpoint echoes the submitted data back on success.
    expect(result).toEqual(payload);
  });

  it('postUpload POSTs the file and channel as FormData', async () => {
    mockJson({ uuid: 'foo' });
    const file = new File(['zip'], 'addon.zip');

    await postUpload(file, 'unlisted');

    const [url, init] = lastCall();
    expect(url).toBe('/api/v5/addons/upload/');
    const body = init?.body as FormData;
    expect(body.get('channel')).toBe('unlisted');
    expect((body.get('upload') as File).name).toBe('addon.zip');
  });

  it('fetchUpload asks for the full check, as a version of an add-on if given', async () => {
    mockJson({ uuid: 'foo' });
    await fetchUpload('foo');
    expect(lastCall()[0]).toBe('/api/v5/addons/upload/foo/?full_check=true');

    mockJson({ uuid: 'foo' });
    await fetchUpload('foo', 'my-addon');
    expect(lastCall()[0]).toBe(
      '/api/v5/addons/upload/foo/?full_check=true&addon=my-addon',
    );
  });

  it('postVersion POSTs the upload uuid to the versions list', async () => {
    mockJson({ id: 1 });
    await postVersion('my addon', 'foo');

    const [url, init] = lastCall();
    expect(url).toBe('/api/v5/addons/addon/my%20addon/versions/');
    expect(init).toMatchObject({
      method: 'POST',
      body: JSON.stringify({ upload: 'foo' }),
    });
  });

  it('patchVersion PATCHes the version detail', async () => {
    mockJson({ id: 1 });
    await patchVersion('slug', 1, { is_disabled: true });

    const [url, init] = lastCall();
    expect(url).toBe('/api/v5/addons/addon/slug/versions/1/');
    expect(init).toMatchObject({
      method: 'PATCH',
      body: JSON.stringify({ is_disabled: true }),
    });
  });

  it('postAddon wraps a custom license name/text in the active locale', async () => {
    mockJson({
      slug: 'x',
      name: { 'en-US': 'X' },
      type: 'extension',
      status: 'public',
      channels: ['listed'],
      version: { id: 1 },
    });
    await postAddon({
      version: {
        upload: 'up-1',
        custom_license: { name: 'My License', text: 'Foo' },
      },
    });

    const [url, init] = lastCall();
    expect(url).toBe('/api/v5/addons/addon/?lang=en-US');
    expect(init?.method).toBe('POST');
    const body = JSON.parse(String(init?.body));
    expect(body.version.custom_license).toEqual({
      name: { 'en-US': 'My License' },
      text: { 'en-US': 'Foo' },
    });
  });
});
