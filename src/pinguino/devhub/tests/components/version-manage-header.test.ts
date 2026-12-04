import { beforeEach, describe, expect, it } from 'vitest';
import type { VersionManageHeader } from '../../src/components/addon-version/version-manage-header';
import { formatFileSize } from '../../src/utils/helper';
import '../../src/components/addon-version/version-manage-header';
import type { Addon, Version } from '../../src/data';
import { ADDON_STATUS } from '../../src/data';
import {
  DEFAULT_VERSION,
  mount,
  PROFILE,
  stubRequests,
} from '../helpers/fixture';

const addon: Addon = {
  slug: 'ad-blocker',
  name: 'Ad Blocker',
  type: 'extension',
  icon: 'extension',
  status: ADDON_STATUS.public,
  lastUpdated: 'Aug 18 2025',
  visibility: 'visible',
  canChangeVisibility: true,
  channels: ['listed'],
};

const version: Version = {
  ...DEFAULT_VERSION,
  id: 7,
  version: '3.2.1',
  file: { ...DEFAULT_VERSION.file, size: 150000, status: 'public' },
};

beforeEach(() => {
  stubRequests({
    '/api/v5/accounts/profile/': PROFILE,
    '/api/v5/addons/addon/ad-blocker/authors/': [],
  });
});

async function header(v: Partial<Version> | null = {}, a: Partial<Addon> = {}) {
  const el = await mount<VersionManageHeader>('version-manage-header', {
    addon: { ...addon, ...a },
    version: v ? { ...version, ...v } : undefined,
  });
  return el.shadowRoot as ShadowRoot;
}

describe('version-manage-header', () => {
  it('populates the crumbs with the version number', async () => {
    const root = await header();
    expect(root.querySelector('h1')?.textContent?.trim()).toBe('Version 3.2.1');
    const crumbs = [...root.querySelectorAll('moz-breadcrumb')];
    expect(crumbs.map((c) => c.textContent?.trim())).toEqual([
      'Dashboard',
      'Ad Blocker',
      'Version 3.2.1',
    ]);
    expect(crumbs[1].getAttribute('href')).toBe(
      '/developers/addon/ad-blocker/versions',
    );
  });

  it('reports the version stats', async () => {
    const root = await header({ channel: 'unlisted' });
    const stats = root.querySelector('.stats') as HTMLElement;

    expect(stats.textContent).toContain('Status:');
    expect(stats.textContent).toContain('Distribution:');
    expect(stats.textContent).toContain(formatFileSize(150000));

    const status = stats.querySelector('version-badge');
    expect(status?.getAttribute('status')).toBe('public');
    expect(status?.hasAttribute('user-disabled')).toBe(false);

    expect(
      stats.querySelector('distribution-badge')?.getAttribute('distribution'),
    ).toBe('unlisted');
  });
});
