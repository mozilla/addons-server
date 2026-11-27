import { afterEach, describe, expect, it, vi } from 'vitest';

// api.ts reads LOCALE from base.ts, which is frozen at import time from
// location.pathname. The rest of the suite runs on an unprefixed URL, so LOCALE
// is always 'en-US' there and the non-default-locale behaviour (the whole point
// of this branch) goes unexercised. Re-import api.ts under a stubbed,
// locale-prefixed URL so a non-default locale actually flows through.
async function importApiAt(pathname: string) {
  vi.resetModules();
  vi.stubGlobal('location', {
    pathname,
    origin: 'https://addons.mozilla.org',
  });
  return import('../../src/data/api');
}

function mockJson(payload: unknown) {
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockResolvedValue({ ok: true, status: 200, json: async () => payload }),
  );
}

afterEach(() => {
  vi.resetModules();
  vi.unstubAllGlobals();
});

describe('localized honours the active (URL) locale', () => {
  it('prefers the active locale over en-US', async () => {
    const { localized } = await importApiAt('/de-DE/developers/');
    expect(localized({ 'de-DE': 'Hallo', 'en-US': 'Hello' })).toBe('Hallo');
  });

  it('falls back off the active locale when it is missing or null', async () => {
    const { localized } = await importApiAt('/de-DE/developers/');
    expect(localized({ 'en-US': 'Hello' })).toBe('Hello');
    // active locale present but null => first non-null value (by key order).
    expect(localized({ fr: 'Bonjour', 'de-DE': null })).toBe('Bonjour');
  });

  it('maps an add-on name into the active locale', async () => {
    const { mapAddon } = await importApiAt('/de-DE/developers/');
    const addon = mapAddon({
      slug: 'sunset',
      name: { 'en-US': 'Sunset', 'de-DE': 'Sonnenuntergang' },
      type: 'statictheme',
      status: 'public',
      channels: ['listed'],
    });
    expect(addon.name).toBe('Sonnenuntergang');
  });
});

describe('requests carry the active (URL) locale as ?lang=', () => {
  it('fetchAddon targets the active locale in the path', async () => {
    const { fetchAddon } = await importApiAt('/de-DE/developers/');
    mockJson({
      slug: 'x',
      name: { 'de-DE': 'X' },
      type: 'extension',
      status: 'public',
      channels: ['listed'],
    });
    await fetchAddon('x');
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe(
      '/api/v5/addons/addon/x/?lang=de-DE',
    );
  });

  it('fetchAddons passes the active locale in the query params', async () => {
    const { fetchAddons } = await importApiAt('/de-DE/developers/');
    mockJson({ results: [], count: 0 });
    await fetchAddons('extension');
    expect(String(vi.mocked(fetch).mock.calls[0][0])).toContain('lang=de-DE');
  });

  it('fetchActivity passes the active locale in the query params', async () => {
    const { fetchActivity } = await importApiAt('/de-DE/developers/');
    mockJson({ results: [], count: 0 });
    await fetchActivity('x', 1);
    expect(String(vi.mocked(fetch).mock.calls[0][0])).toContain('lang=de-DE');
  });

  it('patchAddon targets the active locale and keys translated fields by it', async () => {
    const { patchAddon } = await importApiAt('/de-DE/developers/');
    mockJson({
      slug: 'x',
      name: { 'de-DE': 'Neu' },
      type: 'extension',
      status: 'public',
      channels: ['listed'],
    });
    await patchAddon('x', { name: 'Neu' });
    const [url, init] = vi.mocked(fetch).mock.calls[0];
    expect(url).toBe('/api/v5/addons/addon/x/?lang=de-DE');
    expect(JSON.parse(String(init?.body))).toEqual({
      name: { 'de-DE': 'Neu' },
    });
  });
});
