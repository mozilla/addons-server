import type { IconName } from '@mozilla/lit-web-components';
import { BASE, LOCALE } from './base';
import {
  SECTIONS_BY_TYPE,
  type SectionId,
} from './components/addon-listing/sections';
import { type Addon, addonKind } from './data';
import {
  CREATE_LINKS,
  DOCUMENTATION_LINKS,
  type NavItem,
  TOOL_LINKS,
} from './nav';

export interface Command {
  id: string;
  label: string;
  group: string;
  href: string;
  icon?: IconName;
  external?: boolean;
  // Extra text a query can match that isn't shown.
  keywords?: string;
}

export interface CommandGroup {
  label: string;
  commands: Command[];
}

export const RECENT_GROUP = 'Recent';

// Segments under /addon/ that are pages of their own, not add-on slugs.
const NOT_SLUGS = new Set(['submit', 'api', 'validate']);

export function currentAddonSlug(
  pathname: string,
  base: string = BASE,
): string | undefined {
  const prefix = `${base}/addon/`;
  if (!pathname.startsWith(prefix)) return undefined;
  const slug = decodeURIComponent(pathname.slice(prefix.length).split('/')[0]);
  return slug && !NOT_SLUGS.has(slug) ? slug : undefined;
}

const fromNav = (group: string, items: NavItem[], icon?: IconName) =>
  items.map(
    (item): Command => ({
      id: `nav:${item.href}`,
      label: item.label,
      group,
      href: item.href,
      icon: item.icon ?? (item.external ? 'book' : icon),
      external: item.external,
      keywords: item.keywords,
    }),
  );

const SECTION_KEYWORDS: Record<SectionId, string> = {
  details: 'name summary description categories homepage support email',
  graphics: 'icon screenshots images previews',
  authors: 'developers owners collaborators invite permissions',
  'technical-details': 'notes license source code privacy policy eula',
};

function addonCommands(addon: Addon): Command[] {
  const url = `${BASE}/addon/${addon.slug}`;
  const group = addon.name;
  const command = (
    id: string,
    label: string,
    href: string,
    icon: IconName,
    keywords?: string,
  ): Command => ({
    id: `addon:${addon.slug}:${id}`,
    label,
    group,
    href,
    icon,
    keywords,
  });
  const sections = SECTIONS_BY_TYPE[addonKind(addon.type)].map((section) =>
    command(
      `edit/${section.id}`,
      section.title,
      `${url}/edit/${section.id}`,
      section.icon,
      `edit listing ${SECTION_KEYWORDS[section.id]}`,
    ),
  );
  const commands = [
    command(
      'versions',
      'Versions',
      `${url}/versions`,
      'history',
      'releases files history',
    ),
    command(
      'upload',
      'Upload a new version',
      `${url}/versions/submit/`,
      'update',
      'submit release publish update xpi',
    ),
    command(
      'feed',
      'Activity & Notification',
      `${url}/feed`,
      'activity',
      'feed review reviewer messages notifications history',
    ),
    ...sections,
  ];
  if (addon.listingUrl) {
    commands.push({
      ...command(
        'listing',
        'View public listing',
        addon.listingUrl,
        'globe',
        'amo page store detail',
      ),
      external: true,
    });
  }
  return commands;
}

// Ordered as they appear when nothing has been typed.
export function buildCommands({
  addons = [],
  current,
}: {
  addons?: Addon[];
  current?: Addon;
} = {}): Command[] {
  const mine = [...addons]
    .sort((a, b) => a.name.localeCompare(b.name, LOCALE))
    .map(
      (addon): Command => ({
        id: `addon:${addon.slug}`,
        label: addon.name,
        group: 'My Add-ons',
        href: `${BASE}/addon/${addon.slug}`,
        icon: addon.type === 'statictheme' ? 'themes' : 'extension',
        keywords: addon.slug,
      }),
    );
  return [
    ...(current ? addonCommands(current) : []),
    {
      id: 'nav:dashboard',
      label: 'Dashboard',
      group: 'Go to',
      href: `${BASE}/`,
      icon: 'home',
      keywords: 'home my add-ons extensions themes overview',
    },
    ...fromNav('Go to', TOOL_LINKS, 'wrench'),
    ...mine,
    ...fromNav('Create', CREATE_LINKS, 'add'),
    ...fromNav('Documentation & Support', DOCUMENTATION_LINKS, 'help'),
  ];
}

// Case- and accent-insensitive, so "uber" finds "Über".
function normalize(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').toLocaleLowerCase(LOCALE);
}

const words = (text: string) => text.split(/[^\p{L}\p{N}]+/u).filter(Boolean);

// One insertion, deletion, substitution, or swap of neighbouring letters.
function withinOneEdit(a: string, b: string): boolean {
  if (a === b) return true;
  if (Math.abs(a.length - b.length) > 1) return false;
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i++;
  if (a.length === b.length) {
    return (
      a.slice(i + 1) === b.slice(i + 1) ||
      (a[i] === b[i + 1] &&
        a[i + 1] === b[i] &&
        a.slice(i + 2) === b.slice(i + 2))
    );
  }
  return a.length > b.length
    ? a.slice(i + 1) === b.slice(i)
    : a.slice(i) === b.slice(i + 1);
}

// Compared against the start of each word as well as the whole of it, so a
// typo is forgiven while the word is still being typed ("verison" -> Versions).
function nearMiss(word: string, text: string): boolean {
  if (word.length < 4) return false;
  return words(text).some((w) =>
    [-1, 0, 1].some((d) => withinOneEdit(word, w.slice(0, word.length + d))),
  );
}

// The letters in order, from the start of some word: "pubg" finds
// "Publishing Guide", "sne" "Submit a New Extension".
function abbreviates(word: string, text: string): boolean {
  if (word.length < 3) return false;
  return words(text).some((_, start, all) => {
    const rest = all.slice(start).join(' ');
    let i = 0;
    for (const char of rest) if (char === word[i]) i++;
    return rest.startsWith(word[0]) && i === word.length;
  });
}

// 0 means no match. Every query word has to land somewhere; the label counts
// for more than keywords, an exact match for more than a fuzzy one, and the
// start of a word for more than its middle.
export function score(command: Command, query: string): number {
  const label = normalize(command.label);
  const extra = normalize(`${command.keywords ?? ''} ${command.group}`);
  let total = 0;
  for (const word of words(normalize(query))) {
    if (label.startsWith(word)) total += 8;
    else if (words(label).some((w) => w.startsWith(word))) total += 6;
    else if (label.includes(word)) total += 4;
    else if (words(extra).some((w) => w.startsWith(word))) total += 3;
    else if (nearMiss(word, label)) total += 2;
    else if (abbreviates(word, label)) total += 2;
    else if (extra.includes(word) || nearMiss(word, extra)) total += 1;
    else return 0;
  }
  return total;
}

function group(commands: Command[], label = (c: Command) => c.group) {
  const groups = new Map<string, Command[]>();
  for (const command of commands) {
    const key = label(command);
    groups.set(key, [...(groups.get(key) ?? []), command]);
  }
  return [...groups].map(([label, commands]) => ({ label, commands }));
}

export function arrange(
  commands: Command[],
  query: string,
  recentIds: string[] = [],
): CommandGroup[] {
  if (!query.trim()) {
    const byId = new Map(commands.map((c) => [c.id, c]));
    const recent = recentIds.flatMap((id) => byId.get(id) ?? []);
    const rest = commands.filter((c) => !recent.includes(c));
    return [
      ...(recent.length ? [{ label: RECENT_GROUP, commands: recent }] : []),
      ...group(rest),
    ];
  }
  const scored = commands
    .map((command) => ({ command, score: score(command, query) }))
    .filter((s) => s.score > 0);
  // Stable, so equal scores keep their default order; groups then follow their
  // best match, which keeps the top hit first.
  scored.sort((a, b) => b.score - a.score);
  return group(scored.map((s) => s.command));
}
