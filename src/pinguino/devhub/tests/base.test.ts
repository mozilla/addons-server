import { afterEach, describe, expect, it, vi } from 'vitest';
import { resolveMount, toViteBasePath } from '../src/base';

// `LOCALE` is frozen at module load from `location.pathname`, so exercising a
// non-default locale means re-importing base.ts under a stubbed URL.
async function importBaseAt(pathname: string) {
  vi.resetModules();
  vi.stubGlobal('location', {
    pathname,
    origin: 'https://addons.mozilla.org',
  });
  return import('../src/base');
}

describe('resolveMount', () => {
  it('resolves the unprefixed mount', () => {
    expect(resolveMount('/developers/')).toEqual({
      base: '/developers',
      locale: null,
    });
    expect(resolveMount('/developers/addon/x')).toEqual({
      base: '/developers',
      locale: null,
    });
  });

  it('captures a locale prefix', () => {
    expect(resolveMount('/en-US/developers/')).toEqual({
      base: '/en-US/developers',
      locale: 'en-US',
    });
    expect(resolveMount('/fr/developers/addon/x')).toEqual({
      base: '/fr/developers',
      locale: 'fr',
    });
  });

  it('falls back for paths outside the SPA', () => {
    expect(resolveMount('/')).toEqual({ base: '/developers', locale: null });
    expect(resolveMount('/en-US/firefox/addon/x')).toEqual({
      base: '/developers',
      locale: null,
    });
  });

  it('does not match a longer word starting with the segment', () => {
    expect(resolveMount('/developersblog')).toEqual({
      base: '/developers',
      locale: null,
    });
  });
});

describe('LOCALE', () => {
  afterEach(() => {
    vi.resetModules();
    vi.unstubAllGlobals();
  });

  it('is the locale prefixed on the loaded URL', async () => {
    const { LOCALE } = await importBaseAt('/de-DE/developers/addon/x');
    expect(LOCALE).toBe('de-DE');
  });

  it('falls back to DEFAULT_LOCALE when the URL has no locale prefix', async () => {
    const { LOCALE, DEFAULT_LOCALE } = await importBaseAt('/developers/');
    expect(DEFAULT_LOCALE).toBe('en-US');
    expect(LOCALE).toBe(DEFAULT_LOCALE);
  });

  it('falls back to DEFAULT_LOCALE for paths outside the SPA', async () => {
    const { LOCALE, DEFAULT_LOCALE } = await importBaseAt(
      '/de-DE/firefox/addon/x',
    );
    expect(LOCALE).toBe(DEFAULT_LOCALE);
  });
});

describe('toViteBasePath', () => {
  it('strips a locale prefix to the unprefixed base', () => {
    expect(toViteBasePath('/en-US/developers/src/main.ts')).toBe(
      '/developers/src/main.ts',
    );
  });

  it('leaves an unprefixed path unchanged', () => {
    expect(toViteBasePath('/developers/@vite/client')).toBe(
      '/developers/@vite/client',
    );
  });

  it('preserves query strings', () => {
    expect(toViteBasePath('/fr/developers/src/main.ts?t=1')).toBe(
      '/developers/src/main.ts?t=1',
    );
  });
});
