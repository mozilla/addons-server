import type { IconName } from '@mozilla/lit-web-components';
import { BASE } from './base';
import { ADDONS_BLOG, ADDONS_FORUM, extensionWorkshop } from './links';

const MENU_PARAM = {
  utm_content: 'pinguino-menu-link',
};

// Destinations shared by the header menus and the command palette, so the two
// can't drift apart.
export interface NavItem {
  label: string;
  href: string;
  external?: boolean;
  icon?: IconName;
  // Searched by the command palette, never shown.
  keywords?: string;
}

export const DOCUMENTATION_LINKS: NavItem[] = [
  {
    label: 'Extension Development',
    href: extensionWorkshop({
      path: '/documentation/develop/',
      param: MENU_PARAM,
    }),
    keywords: 'docs documentation webextensions api manifest mv3 build',
    external: true,
  },
  {
    label: 'Themes',
    href: extensionWorkshop({
      path: '/documentation/themes/',
      param: MENU_PARAM,
    }),
    keywords: 'docs documentation theme colors images',
    external: true,
  },
  {
    label: 'Developer Add-on Policies',
    href: extensionWorkshop({
      path: '/documentation/publish/add-on-policies/',
      param: MENU_PARAM,
    }),
    keywords: 'docs rules guidelines review requirements',
    external: true,
  },
  {
    label: 'Publishing Guide',
    href: extensionWorkshop({
      path: '/documentation/publish/',
      param: MENU_PARAM,
    }),
    keywords: 'docs documentation publish sign signing release distribute',
    external: true,
  },
  {
    label: 'Add-on Blog',
    href: ADDONS_BLOG,
    external: true,
    keywords: 'news announcements updates',
  },
  {
    label: 'Add-on Forum',
    href: ADDONS_FORUM,
    external: true,
    keywords: 'discourse community questions help',
  },
  {
    label: 'Contact Support',
    href: `${BASE}/support`,
    keywords: 'help email contact question problem',
  },
];

export const TOOL_LINKS: NavItem[] = [
  {
    label: 'Add-on Validator',
    href: `${BASE}/addon/validate`,
    keywords: 'lint check validate test xpi errors',
  },
];

export const CREATE_LINKS: NavItem[] = [
  {
    label: 'Submit a New Extension',
    href: `${BASE}/addon/submit/agreement`,
    keywords: 'create add upload xpi',
  },
  {
    label: 'Submit a New Theme',
    href: `${BASE}/addon/submit/theme/agreement`,
    keywords: 'create add upload',
  },
];
