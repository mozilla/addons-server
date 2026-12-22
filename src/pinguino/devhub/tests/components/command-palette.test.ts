import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  type CommandPalette,
  openCommandPalette,
  SHORTCUT_LABEL,
} from '../../src/components/command-palette';
import '../../src/components/command-palette';
import {
  ADDON_STATUS,
  type Addon,
  queryClient,
  queryKeys,
} from '../../src/data';
import { mount, seedAddons, settle } from '../helpers/fixture';

const addon: Addon = {
  slug: 'ad-blocker',
  name: 'Ad Blocker',
  type: 'extension',
  icon: 'extension',
  status: ADDON_STATUS.public,
  lastUpdated: 'Aug 18 2025',
  visibility: 'visible',
  canChangeVisibility: true,
};

const MAC = SHORTCUT_LABEL === '⌘K';

function press(target: EventTarget, key: string, init: KeyboardEventInit = {}) {
  target.dispatchEvent(
    new KeyboardEvent('keydown', {
      key,
      bubbles: true,
      composed: true,
      cancelable: true,
      ...init,
    }),
  );
}

const shortcut = () =>
  press(window, 'k', MAC ? { metaKey: true } : { ctrlKey: true });

const dialog = (el: CommandPalette) =>
  el.shadowRoot?.querySelector('moz-dialog');
const input = (el: CommandPalette) =>
  el.shadowRoot?.querySelector('input') as HTMLInputElement;
const options = (el: CommandPalette) => [
  ...(el.shadowRoot?.querySelectorAll('[role="option"]') ?? []),
];
const selected = (el: CommandPalette) =>
  el.shadowRoot?.querySelector('[aria-selected="true"] .label')?.textContent;

async function type(el: CommandPalette, value: string) {
  const field = input(el);
  field.value = value;
  field.dispatchEvent(
    new InputEvent('input', { bubbles: true, composed: true }),
  );
  await el.updateComplete;
}

beforeEach(() => {
  history.replaceState({}, '', '/developers/');
  localStorage.clear();
  queryClient.setQueryData(queryKeys.profile, { name: 'Kate' });
  seedAddons([addon]);
});

afterEach(() => {
  history.replaceState({}, '', '/developers/');
});

describe('command-palette', () => {
  it('renders nothing until first opened', async () => {
    const el = await mount<CommandPalette>('command-palette');
    expect(dialog(el)).toBeNull();
  });

  it('opens on the shortcut and lists the developer’s add-ons', async () => {
    const el = await mount<CommandPalette>('command-palette');
    shortcut();
    await settle(el);
    expect(dialog(el)?.hasAttribute('open')).toBe(true);
    expect(options(el).map((o) => o.textContent?.trim())).toContain(
      'Ad Blocker',
    );
  });

  it('toggles closed on a second press', async () => {
    const el = await mount<CommandPalette>('command-palette');
    shortcut();
    await settle(el);
    shortcut();
    await el.updateComplete;
    expect(dialog(el)?.hasAttribute('open')).toBe(false);
  });

  it('opens on / but not while typing in a field', async () => {
    const el = await mount<CommandPalette>('command-palette');
    const field = document.createElement('input');
    document.body.append(field);
    press(field, '/');
    await el.updateComplete;
    expect(dialog(el)).toBeNull();

    press(document.body, '/');
    await settle(el);
    expect(dialog(el)?.hasAttribute('open')).toBe(true);
  });

  it('opens on / on layouts that need Shift to type it', async () => {
    const el = await mount<CommandPalette>('command-palette');
    press(document.body, '/', { shiftKey: true });
    await settle(el);
    expect(dialog(el)?.hasAttribute('open')).toBe(true);
  });

  it('opens when asked by openCommandPalette()', async () => {
    const el = await mount<CommandPalette>('command-palette');
    openCommandPalette();
    await settle(el);
    expect(dialog(el)?.hasAttribute('open')).toBe(true);
  });

  it('filters as you type and moves the selection with the arrows', async () => {
    const el = await mount<CommandPalette>('command-palette');
    openCommandPalette();
    await settle(el);
    await type(el, 'submit');
    expect(selected(el)).toBe('Submit a New Extension');
    press(input(el), 'ArrowDown');
    await el.updateComplete;
    expect(selected(el)).toBe('Submit a New Theme');
    press(input(el), 'ArrowDown');
    await el.updateComplete;
    expect(selected(el)).toBe('Submit a New Extension');
  });

  it('says so when nothing matches', async () => {
    const el = await mount<CommandPalette>('command-palette');
    openCommandPalette();
    await settle(el);
    await type(el, 'qwertyuiop');
    expect(options(el)).toHaveLength(0);
    expect(el.shadowRoot?.querySelector('.empty')?.textContent).toContain(
      'qwertyuiop',
    );
  });

  it('navigates on Enter, closes, and remembers the choice', async () => {
    const el = await mount<CommandPalette>('command-palette');
    openCommandPalette();
    await settle(el);
    await type(el, 'ad block');
    press(input(el), 'Enter');
    await settle(el);
    expect(location.pathname).toBe('/developers/addon/ad-blocker');
    expect(dialog(el)?.hasAttribute('open')).toBe(false);

    openCommandPalette();
    await settle(el);
    expect(input(el).value).toBe('');
    expect(el.shadowRoot?.querySelector('.group-label')?.textContent).toBe(
      'Recent',
    );
  });

  it('offers the current add-on’s pages first on its manage page', async () => {
    history.replaceState({}, '', '/developers/addon/ad-blocker/edit');
    const el = await mount<CommandPalette>('command-palette');
    openCommandPalette();
    await settle(el);
    expect(el.shadowRoot?.querySelector('.group-label')?.textContent).toBe(
      'Ad Blocker',
    );
  });

  it('closes on Escape', async () => {
    const el = await mount<CommandPalette>('command-palette');
    openCommandPalette();
    await settle(el);
    press(input(el), 'Escape');
    await el.updateComplete;
    expect(dialog(el)?.hasAttribute('open')).toBe(false);
  });
});
