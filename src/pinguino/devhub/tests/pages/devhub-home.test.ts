import { describe, expect, it, vi } from 'vitest';
import type { AppInfiniteList } from '../../src/foundations/infinite-list';
import type { DevhubHome } from '../../src/pages/devhub-home';
import '../../src/pages/devhub-home';
import type { Addon, AddonKind, Update } from '../../src/data';
import { ADDON_STATUS, queryClient, queryKeys } from '../../src/data';
import { DEFAULT_VERSION, mount, seedAddons, settle } from '../helpers/fixture';

// Seeded cache data is fresh, so the query controllers read it on first paint
// without refetching.
const ext = (slug: string): Addon => ({
  slug,
  name: slug,
  type: 'extension',
  icon: 'extension',
  status: ADDON_STATUS.public,
  lastUpdated: 'Aug 18 2025',
  visibility: 'visible',
  canChangeVisibility: true,
  channels: ['listed'],
});
const theme = (slug: string): Addon => ({
  ...ext(slug),
  type: 'statictheme',
  icon: 'themes',
});

const update: Update = {
  id: 'u1',
  title: 'Approved',
  message: 'Congrats!',
  version: { ...DEFAULT_VERSION },
  addonName: 'Ad Blocker',
  date: 'Sep 2 2025',
  user: 'Kate',
  addonSlug: 'a',
};

function seed(
  addons: Addon[],
  updates: Update[],
  counts?: Partial<Record<AddonKind, number>>,
) {
  queryClient.setQueryData(queryKeys.profile, { name: 'Kate' });
  seedAddons(addons, counts);
  // The dashboard feed is the all-add-ons infinite activity query (no slug); its
  // cache holds an InfiniteData of ActivityPages.
  queryClient.setQueryData(['activity', 'infinite', null], {
    pages: [{ items: updates, total: updates.length }],
    pageParams: [1],
  });
}

const text = (el: Element | null) =>
  el?.textContent?.replace(/\s+/g, ' ').trim();

const lists = (root: ShadowRoot) => [
  ...root.querySelectorAll<AppInfiniteList>('app-infinite-list'),
];

async function rendered(el: DevhubHome, tag: string) {
  const root = el.shadowRoot as ShadowRoot;
  await Promise.all(lists(root).map((list) => list.updateComplete));
  return [
    ...root.querySelectorAll(tag),
    ...lists(root).flatMap((list) => [
      ...(list.shadowRoot?.querySelectorAll(tag) ?? []),
    ]),
  ];
}

const sections = (el: DevhubHome) => [
  ...(el.shadowRoot as ShadowRoot).querySelectorAll<HTMLElement>(
    'app-stack > section.section',
  ),
];

const groupList = (el: DevhubHome, n: number) =>
  sections(el)[n].querySelector<AppInfiniteList>('app-infinite-list');

async function cardsIn(el: DevhubHome, n: number) {
  const list = groupList(el, n);
  await list?.updateComplete;
  return (list?.shadowRoot ?? sections(el)[n]).querySelectorAll('addon-card');
}

const toggleOf = (el: DevhubHome, n: number) =>
  groupList(el, n)?.shadowRoot?.querySelector<HTMLElement>('.more moz-button');

async function showMore(el: DevhubHome, n: number) {
  toggleOf(el, n)?.click();
  await groupList(el, n)?.updateComplete;
}

const feedList = (root: ShadowRoot) =>
  root.querySelector<AppInfiniteList>('.feed app-infinite-list');

describe('devhub-home', () => {
  it('groups add-ons by kind with per-group counts and a submit card each', async () => {
    seed([ext('a'), ext('b'), theme('t')], []);
    const el = await mount<DevhubHome>('devhub-home');
    await settle(el);
    const root = el.shadowRoot as ShadowRoot;

    const counts = [...root.querySelectorAll('.count')].map(text);
    expect(counts).toContain('2 Extensions');
    expect(counts).toContain('1 Themes');

    expect(await rendered(el, 'addon-card')).toHaveLength(3);
    // One per group.
    expect(await rendered(el, 'submit-card')).toHaveLength(2);
  });

  it('counts every add-on the developer owns, not just the page it holds', async () => {
    seed([ext('a'), ext('b'), theme('t')], [], { extension: 71, theme: 12 });
    const el = await mount<DevhubHome>('devhub-home');
    await settle(el);
    const root = el.shadowRoot as ShadowRoot;

    const counts = [...root.querySelectorAll('.count')].map(text);
    expect(counts).toContain('71 Extensions');
    expect(counts).toContain('12 Themes');
    expect(await rendered(el, 'addon-card')).toHaveLength(3);
  });

  it('shows the empty-updates illustration when the feed is empty', async () => {
    seed([ext('a')], []);
    const el = await mount<DevhubHome>('devhub-home');
    await settle(el);
    const root = el.shadowRoot as ShadowRoot;

    expect(
      root.querySelector('.empty-updates moz-illustration'),
    ).not.toBeNull();
    expect(await rendered(el, 'update-card')).toHaveLength(0);
  });

  it('renders an update-card per feed entry when the feed is populated', async () => {
    seed([ext('a')], [update, { ...update, id: 'u2' }]);
    const el = await mount<DevhubHome>('devhub-home');
    await settle(el);
    const root = el.shadowRoot as ShadowRoot;
    const list = feedList(root);
    await list?.updateComplete;

    expect(list?.shadowRoot?.querySelectorAll('update-card')).toHaveLength(2);
    expect(root.querySelector('.empty-updates')).toBeNull();
  });

  it('counts the server total, not just the rows loaded so far', async () => {
    // Two rows loaded, but the server reports 50 in total.
    queryClient.setQueryData(queryKeys.profile, { name: 'Kate' });
    seedAddons([ext('a')]);
    queryClient.setQueryData(['activity', 'infinite', null], {
      pages: [{ items: [update, { ...update, id: 'u2' }], total: 50 }],
      pageParams: [1],
    });
    const el = await mount<DevhubHome>('devhub-home');
    await settle(el);
    const root = el.shadowRoot as ShadowRoot;

    expect(text(root.querySelector('.feed .count'))).toBe('50 Updates');
  });

  // The feed is an app-infinite-list, which asks for more as its last loaded
  // rows come into view (covered by its own tests); the page fetches it.
  it('fetches the next page when the list asks for more', async () => {
    // One page loaded, but the server reports more rows than are loaded.
    queryClient.setQueryData(queryKeys.profile, { name: 'Kate' });
    seedAddons([ext('a')]);
    queryClient.setQueryData(['activity', 'infinite', null], {
      pages: [{ items: [update], total: 2 }],
      pageParams: [1],
    });
    const fetchMock = vi
      .fn()
      .mockResolvedValue({ ok: true, status: 200, json: async () => ({}) });
    vi.stubGlobal('fetch', fetchMock);

    const el = await mount<DevhubHome>('devhub-home');
    await settle(el);
    const root = el.shadowRoot as ShadowRoot;

    const list = feedList(root);
    expect(list?.hasMore).toBe(true);
    list?.dispatchEvent(new Event('load-more'));

    await settle(el);
    const fetchedPage2 = fetchMock.mock.calls.some(([url]) =>
      String(url).includes('page=2'),
    );
    expect(fetchedPage2).toBe(true);
  });

  it('does not page past the last entry', async () => {
    // Everything the server has is already loaded: total matches the row count.
    queryClient.setQueryData(queryKeys.profile, { name: 'Kate' });
    seedAddons([ext('a')]);
    queryClient.setQueryData(['activity', 'infinite', null], {
      pages: [{ items: [update], total: 1 }],
      pageParams: [1],
    });
    const fetchMock = vi
      .fn()
      .mockResolvedValue({ ok: true, status: 200, json: async () => ({}) });
    vi.stubGlobal('fetch', fetchMock);

    const el = await mount<DevhubHome>('devhub-home');
    await settle(el);
    const root = el.shadowRoot as ShadowRoot;

    expect(feedList(root)?.hasMore).toBe(false);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('renders the home banner at the top of the dashboard', async () => {
    seed([ext('a')], []);
    const el = await mount<DevhubHome>('devhub-home');
    await settle(el);
    const root = el.shadowRoot as ShadowRoot;

    expect(root.querySelector('devhub-home-banner')).not.toBeNull();
  });

  it('fetches the next page of add-ons as the opened list reaches its end', async () => {
    queryClient.setQueryData(queryKeys.profile, { name: 'Kate' });
    seedAddons([ext('a'), ext('b')], { extension: 7 });
    queryClient.setQueryData(['activity', 'infinite', null], {
      pages: [{ items: [], total: 0 }],
      pageParams: [1],
    });
    const fetchMock = vi
      .fn()
      .mockResolvedValue({ ok: true, status: 200, json: async () => ({}) });
    vi.stubGlobal('fetch', fetchMock);

    const el = await mount<DevhubHome>('devhub-home');
    await settle(el);

    await showMore(el, 0);
    const list = groupList(el, 0);
    expect(list?.hasMore).toBe(true);
    list?.dispatchEvent(new Event('load-more'));
    await settle(el);

    const asked = fetchMock.mock.calls.map(([url]) => String(url));
    expect(
      asked.some((url) => url.includes('page=2') && url.includes('extension')),
    ).toBe(true);
  });

  it('shows up to four cards as a plain grid', async () => {
    seed(['a', 'b', 'c'].map(ext), []);
    const underEl = await mount<DevhubHome>('devhub-home');
    await settle(underEl);
    const [underExtensions] = sections(underEl);

    expect(underExtensions.querySelectorAll('addon-card')).toHaveLength(3);
    expect(underExtensions.querySelector('app-infinite-list')).toBeNull();
    expect(underExtensions.querySelector('.more')).toBeNull();
    // Under 3, shows the additional submit card
    expect(underExtensions.querySelector('submit-card')).not.toBeNull();

    seed(['a', 'b', 'c', 'd'].map(ext), []);
    const el = await mount<DevhubHome>('devhub-home');
    await settle(el);
    const [atExtensions] = sections(el);

    expect(atExtensions.querySelectorAll('addon-card')).toHaveLength(4);
    expect(atExtensions.querySelector('app-infinite-list')).toBeNull();
    expect(atExtensions.querySelector('.more')).toBeNull();
    // Otherwise, doesn't.
    expect(atExtensions.querySelector('submit-card')).toBeNull();
  });

  it('previews the first four of a larger group of addons', async () => {
    seed(['a', 'b', 'c', 'd', 'e', 'f'].map(ext), []);
    const el = await mount<DevhubHome>('devhub-home');
    await settle(el);

    expect(await cardsIn(el, 0)).toHaveLength(4);
    expect(text(toggleOf(el, 0) ?? null)).toBe('Show more');

    await showMore(el, 0);
    expect(groupList(el, 0)?.expanded).toBe(true);
    expect(await cardsIn(el, 0)).toHaveLength(6);
    expect(text(toggleOf(el, 0) ?? null)).toBe('Show less');

    await showMore(el, 0);
    expect(groupList(el, 0)?.expanded).toBe(false);
    expect(await cardsIn(el, 0)).toHaveLength(4);
  });

  it('shows only the submit card in an empty group', async () => {
    seed([], []);
    const el = await mount<DevhubHome>('devhub-home');
    await settle(el);
    const root = el.shadowRoot as ShadowRoot;

    const counts = [...root.querySelectorAll('.count')].map(text);
    expect(counts).toContain('0 Extensions');
    expect(counts).toContain('0 Themes');
    expect(await rendered(el, 'addon-card')).toHaveLength(0);
    expect(await rendered(el, 'submit-card')).toHaveLength(2);
  });
});
