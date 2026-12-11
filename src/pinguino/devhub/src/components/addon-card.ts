import { css, html, LitElement, nothing } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import { BASE } from '../base';
import { type Addon, resolveListingState } from '../data';
import '../foundations/badges';
import { promotedBadges } from '../foundations/badges/promoted-badge';
import './theme-preview';

@customElement('addon-card')
export class AddonCard extends LitElement {
  @property({ attribute: false }) addon!: Addon;

  static styles = css`
    :host {
      display: block;
      height: 100%;
    }
    /* Fill the grid cell so the body's margin-top:auto pins the tags to the
     * bottom and cards in a row stay equal height. */
    moz-card,
    moz-card::part(card),
    moz-card::part(content) {
      height: 100%;
    }
    .body {
      container: addon-card / inline-size;
      box-sizing: border-box;
      height: 100%;
      display: flex;
      flex-direction: column;
      gap: var(--space-small);
      justify-content: space-between;
    }
    /* The badges get their own row so they can run on under Manage, while the
     * logo spans both rows and keeps the name and badges aligned beside it. */
    .top {
      display: grid;
      grid-template-columns: auto 1fr auto;
      grid-template-areas:
        'logo name manage'
        'logo badges badges';
      align-content: start;
      gap: var(--space-small);
      flex-grow: 2;
    }
    .top.no-logo {
      grid-template-columns: 1fr auto;
      grid-template-areas:
        'name manage'
        'badges badges';
    }
    /* Too narrow to share a row with the logo: the badges take the full width. */
    @container addon-card (max-width: 300px) {
      .top {
        grid-template-areas:
          'logo name manage'
          'badges badges badges';
      }
      .name {
        align-self: center;
      }
    }
    .top moz-button {
      grid-area: manage;
      align-self: start;
    }
    .kind {
      font-size: 0.75rem;
      color: var(--text-color-deemphasized, GrayText);
    }
    .name {
      grid-area: name;
      margin: 0;
      font-size: var(--font-size-large);
      font-weight: 600;
    }
    .logo {
      grid-area: logo;
      width: 32px;
      height: 32px;
      padding: 12px;
      background: var(--background-color-canvas);
      border-radius: var(--border-radius-small, 4px);
    }
    .version {
      vertical-align: middle;
    }
    .bottom {
      border-top: 1px solid color-mix(in srgb, var(--color-violet-10) 50%, transparent);
      padding-top: var(--space-medium);
    }
    .upcoming {
      display: flex;
      align-items: center;
      gap: var(--space-xsmall);
      font-size: 0.9rem; /* --font-size-small is too small */
      color: var(--text-color-deemphasized, GrayText);
    }
    .pending-review {
      color: var(--icon-color-warning);
    }
    .badges {
      grid-area: badges;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-small);
    }
    listing-status-badge::part(badge),
    promoted-badge::part(badge) {
      font-size: var(--font-size-small);
      min-block-size: 24px;
      padding-inline: var(--space-medium);
    }
    theme-preview::part(preview){
      height: 72px;
      object-position: top left;
    }
  `;

  render() {
    const a = this.addon;
    const isTheme = a.type === 'statictheme';
    const hasLogo = !isTheme && Boolean(a.iconUrl);
    const mostRelevantVersion =
      a.currentVersion || a.latestUnlistedVersion || a.latestEnterpriseVersion;
    const state = resolveListingState(a.status, a.visibility);

    return html`
      <moz-card appearance="outline">
        <div class="body">
          <div class=${hasLogo ? 'top' : 'top no-logo'}>
            ${
              hasLogo
                ? html`<img class="logo" src=${a.iconUrl} alt="" />`
                : nothing
            }
            <h2 class="name">${a.name}</h2>
            <div class="badges">
              <listing-status-badge type=${state.badge}>
                ${state.label}
              </listing-status-badge>
              ${promotedBadges(a)}
            </div>
            <moz-button size="small" href="${BASE}/addon/${a.slug}">
              Manage
            </moz-button>
          </div>

          ${
            mostRelevantVersion
              ? html`<div class="middle">
                <span class="version">Version: ${mostRelevantVersion.version}</span>
                <distribution-badge distribution=${mostRelevantVersion.channel}></distribution-badge>
              </div>`
              : nothing
          }

          <div class="bottom">
            ${
              isTheme
                ? html`<theme-preview .addon=${a}></theme-preview>`
                : html`<div class="upcoming">Upcoming version: ${
                    a.latestListedVersion &&
                    a.latestListedVersion.version !== a.currentVersion?.version
                      ? html`${a.latestListedVersion?.version} <span class="pending-review">Pending review</span>`
                      : '—'
                  }</div>`
            }
          </div>
        </div>
      </moz-card>
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    'addon-card': AddonCard;
  }
}
