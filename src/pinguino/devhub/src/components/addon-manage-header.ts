import { type CSSResultGroup, css, html, LitElement, nothing } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import { BASE } from '../base';
import {
  type Addon,
  resolveListingState,
  type StatusInfo,
  type Version,
} from '../data';
import '../foundations/badges';
import { promotedBadges } from '../foundations/badges/promoted-badge';
import './addon-actions-menu';

// Host only (strip scheme/path) for the compact homepage link in the stats row.
function hostOf(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

@customElement('addon-manage-header')
export class AddonManageHeader extends LitElement {
  @property({ attribute: false }) addon!: Addon;
  @property({ attribute: false }) version?: Version;

  static styles: CSSResultGroup = css`
    :host {
      display: block;
    }
    moz-breadcrumb-group {
      display: block;
      margin: var(--space-xlarge) 0;
    }
    .bar {
      display: flex;
      align-items: flex-start;
      gap: var(--space-large);
    }
    .logo {
      width: 52px;
      height: 52px;
      padding: 22px;
      background: var(--background-color-canvas);
      border-radius: var(--border-radius-large, 8px);
    }
    .body {
      flex: 1;
      min-width: 0;
      display: flex;
      flex-direction: column;
      gap: var(--space-small);
    }
    .title {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-small) var(--space-xlarge);
    }
    h1 {
      margin: 0;
      font-size: 1.5rem;
    }
    .tagline {
      margin: 0;
      color: var(--text-color-deemphasized, GrayText);
    }
    .stats {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-xsmall) var(--space-xlarge);
      font-size: var(--font-size-small);
      margin-top: var(--space-xsmall);
    }
    .stats > * {
      display: flex;
      align-items: center;
      gap: var(--space-xsmall);
    }
    .rating {
      display: inline-flex;
      gap: var(--space-small);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-medium);
    }
    promoted-badge::part(badge) {
      min-block-size: 32px;
      padding-inline: var(--space-medium);
    }
    theme-preview {
      margin: var(--space-large) 0;
      max-width: 900px;
    }
    .homepage-url {
      text-decoration: none;
      color: inherit;
    }
    .listing-url {
      color: var(--link-color, LinkText);
    }
  `;

  stats() {
    const a = this.addon;
    const parts = [];
    if (a.rating != null) {
      parts.push(html`
        <span class="rating">
          <moz-five-star rating=${a.rating}></moz-five-star>
          ${a.rating.toFixed(1)}${
            a.reviewCount != null ? html` (${a.reviewCount} reviews)` : nothing
          }
        </span>
      `);
    }
    if (a.averageDailyUsers != null) {
      parts.push(
        html`<span>${a.averageDailyUsers.toLocaleString(document.documentElement.lang || undefined)} users</span>`,
      );
    }
    if (a.homepageUrl) {
      parts.push(
        html`<a class="homepage-url" href=${a.homepageUrl} target="_blank" rel="noopener"
          >${hostOf(a.homepageUrl)}</a
        >`,
      );
    }
    parts.push(html`<span>
    Last updated ${a.lastUpdated}</span>`);
    if (a.listingUrl) {
      parts.push(
        html`<a class="listing-url" href=${a.listingUrl} target="_blank" rel="noopener"
          >View listing page</a
        >`,
      );
    }
    return parts;
  }

  getPreview() {
    const { addon: a } = this;
    return a.type === 'statictheme'
      ? html`<theme-preview .addon=${a}></theme-preview>`
      : nothing;
  }

  getIcon() {
    const { addon: a } = this;
    if (a.type !== 'statictheme' && a.iconUrl)
      return html`<img class="logo" src=${a.iconUrl} alt="" />`;
    return nothing;
  }

  getBreadcrumbs() {
    const { addon: a, version: v } = this;
    return html`
      <moz-breadcrumb-group label="Breadcrumb">
        <moz-breadcrumb href="${BASE}/">Dashboard</moz-breadcrumb>
        <moz-breadcrumb href=${v ? `${BASE}/addon/${a.slug}/versions` : nothing}
          >${a.name}</moz-breadcrumb
        >
        ${v && html`<moz-breadcrumb>Version ${v.version}</moz-breadcrumb>`}
      </moz-breadcrumb-group>
    `;
  }

  getActions(state: StatusInfo) {
    const { addon: a } = this;
    return html`
      <div class="actions">
        <listing-status-badge type=${state.badge}>
          ${state.label}
        </listing-status-badge>
        ${promotedBadges(a)}
        <addon-actions-menu .addon=${a}></addon-actions-menu>
      </div>
    `;
  }

  getStats() {
    return html`
      <div class="stats">${this.stats()}</div>
    `;
  }

  render() {
    const { addon: a } = this;
    const state = resolveListingState(a.status, a.visibility);
    return html`
      ${this.getBreadcrumbs()}
      ${this.getPreview()}
      <div class="bar">
        ${this.getIcon()}
        <div class="body">
          <div class="title">
            <h1>${a.name}</h1>
            ${this.getActions(state)}
          </div>
          ${a.summary ? html`<p class="tagline">${a.summary}</p>` : nothing}
          ${this.getStats()}
        </div>
      </div>
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    'addon-manage-header': AddonManageHeader;
  }
}
