import { describe, expect, it } from 'vitest';
import {
  arrange,
  buildCommands,
  currentAddonSlug,
  RECENT_GROUP,
  score,
} from '../src/commands';
import { ADDON_STATUS, type Addon } from '../src/data';

function makeAddon(overrides: Partial<Addon> = {}): Addon {
  return {
    slug: 'ad-blocker',
    name: 'Ad Blocker',
    type: 'extension',
    icon: 'extension',
    status: ADDON_STATUS.public,
    lastUpdated: 'Aug 18 2025',
    visibility: 'visible',
    canChangeVisibility: true,
    ...overrides,
  };
}

const labels = (groups: ReturnType<typeof arrange>) =>
  groups.flatMap((g) => g.commands.map((c) => c.label));

describe('currentAddonSlug', () => {
  it('reads the slug from add-on pages', () => {
    expect(currentAddonSlug('/developers/addon/ad-blocker/edit')).toBe(
      'ad-blocker',
    );
    expect(currentAddonSlug('/developers/addon/ad-blocker')).toBe('ad-blocker');
  });

  it('ignores pages that live under /addon/ but are not add-ons', () => {
    expect(currentAddonSlug('/developers/addon/submit/agreement')).toBe(
      undefined,
    );
    expect(currentAddonSlug('/developers/addon/validate')).toBe(undefined);
    expect(currentAddonSlug('/developers/')).toBe(undefined);
  });
});

describe('buildCommands', () => {
  it('lists add-ons by name', () => {
    const commands = buildCommands({
      addons: [makeAddon({ slug: 'z', name: 'Zebra' }), makeAddon()],
    });
    const mine = commands.filter((c) => c.group === 'My Add-ons');
    expect(mine.map((c) => c.label)).toEqual(['Ad Blocker', 'Zebra']);
    expect(mine[0].href).toBe('/developers/addon/ad-blocker');
  });

  it('leads with the current add-on’s pages, grouped under its name', () => {
    const [first] = buildCommands({
      current: makeAddon({ listingUrl: 'https://amo.test/ad-blocker' }),
    });
    expect(first.group).toBe('Ad Blocker');
    const pages = buildCommands({
      current: makeAddon({ listingUrl: 'https://amo.test/ad-blocker' }),
    }).filter((c) => c.group === 'Ad Blocker');
    expect(pages.map((c) => c.href)).toContain(
      '/developers/addon/ad-blocker/edit/graphics',
    );
    expect(pages.find((c) => c.external)?.href).toBe(
      'https://amo.test/ad-blocker',
    );
  });

  it('only offers the sections a theme has', () => {
    const hrefs = buildCommands({
      current: makeAddon({ type: 'statictheme' }),
    }).map((c) => c.href);
    expect(hrefs).not.toContain('/developers/addon/ad-blocker/edit/graphics');
    expect(hrefs).toContain('/developers/addon/ad-blocker/edit/authors');
  });
});

describe('score', () => {
  const command = {
    id: 'x',
    label: 'Über Tabs',
    group: 'My Add-ons',
    href: '/',
    keywords: 'uber-tabs',
  };

  it('ignores case and accents', () => {
    expect(score(command, 'uber')).toBeGreaterThan(0);
  });

  it('needs every word to match', () => {
    expect(score(command, 'tabs uber')).toBeGreaterThan(0);
    expect(score(command, 'tabs nope')).toBe(0);
  });

  it('ranks a label prefix over a match in keywords', () => {
    expect(score(command, 'über')).toBeGreaterThan(score(command, 'add-ons'));
  });
});

describe('arrange', () => {
  const commands = buildCommands({ addons: [makeAddon()] });

  it('puts recent commands first when nothing is typed', () => {
    const groups = arrange(commands, '', ['addon:ad-blocker']);
    expect(groups[0].label).toBe(RECENT_GROUP);
    expect(labels([groups[0]])).toEqual(['Ad Blocker']);
    expect(labels(groups.slice(1))).not.toContain('Ad Blocker');
  });

  it('drops recents that no longer exist', () => {
    const groups = arrange(commands, '', ['addon:gone']);
    expect(groups[0].label).not.toBe(RECENT_GROUP);
  });

  it('orders groups by their best match', () => {
    const groups = arrange(commands, 'theme');
    expect(groups[0].commands[0].label).toBe('Themes');
    expect(labels(groups)).toContain('Submit a New Theme');
  });

  it('returns nothing when nothing matches', () => {
    expect(arrange(commands, 'qwertyuiop')).toEqual([]);
  });
});

describe('fuzzy matching', () => {
  const commands = buildCommands({
    addons: [makeAddon()],
    current: makeAddon(),
  });
  const top = (query: string) =>
    arrange(commands, query)[0]?.commands[0]?.label;

  it('forgives a typo', () => {
    expect(top('verisons')).toBe('Versions');
    expect(top('valdiator')).toBe('Add-on Validator');
  });

  it('forgives a typo while the word is still being typed', () => {
    expect(top('verison')).toBe('Versions');
  });

  it('matches letters in order from the start of a word', () => {
    expect(top('pubgd')).toBe('Publishing Guide');
  });

  it('finds pages by keyword', () => {
    expect(top('screenshots')).toBe('Graphical assets');
    expect(top('lint')).toBe('Add-on Validator');
    expect(top('invite')).toBe('Authors');
  });

  it('ranks an exact label match over a fuzzy one', () => {
    const versions = commands.find((c) => c.label === 'Versions');
    if (!versions) throw new Error('expected a Versions command');
    expect(score(versions, 'versions')).toBeGreaterThan(
      score(versions, 'verisons'),
    );
  });

  it('leaves short words exact, so they don’t match everything', () => {
    expect(arrange(commands, 'xq')).toEqual([]);
  });
});
