import type { IconName } from '@mozilla/lit-web-components';
import { css, html, LitElement, nothing } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import { BASE, FEEDBACK_SURVEY_URL, LOCALE } from '../base';
import type { Developer } from '../data';
import { logout } from '../data';
import { panelPointer } from '../foundations/panel';
import { setTheme, ThemeController, type ThemePreference } from '../theme';

// The user's AMO profile page lives on the frontend so prefix the locale.
const profileUrl = (id: string) => `/${LOCALE}/firefox/user/${id}/`;

const THEMES: { value: ThemePreference; label: string; icon: IconName }[] = [
  { value: 'light', label: 'Light', icon: 'sun' },
  { value: 'dark', label: 'Dark', icon: 'moon' },
  { value: 'auto', label: 'System', icon: 'local-host' },
];

// An account avatar plus dropdown menu, show for logged-in developers.
@customElement('devhub-account-menu')
export class DevhubAccountMenu extends LitElement {
  static styles = [
    panelPointer,
    css`
      :host {
        display: inline-flex;
      }
      .trigger::part(button) {
        padding-block: 0;
        padding-inline: 0 var(--space-small);
        min-width: auto;
        border-radius: var(--border-radius-circle);
      }
      .avatar {
        display: block;
        width: 32px;
        height: 32px;
        border-radius: 50%;
        object-fit: cover;
      }
      /* Initials circle shown only when a picture_url is missing. */
      .avatar--fallback {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        font-size: 0.8rem;
        font-weight: 600;
        background: light-dark(rgba(21, 20, 26, 0.1), rgba(251, 251, 254, 0.16));
      }
      #account-menu {
        box-sizing: border-box;
        inline-size: 313px;
        padding: var(--space-xlarge);
        --panel-border-radius: var(--border-radius-large);
        --panel-separator-padding-block: var(--space-xsmall);
      }
      #account-menu::part(list) {
        gap: var(--space-medium);
      }
      .section {
        display: flex;
        flex-direction: column;
        align-items: start;
        gap: var(--space-large);
      }
      .identity {
        display: flex;
        flex-direction: column;
        gap: var(--space-small);
        max-inline-size: 100%;
      }
      .name,
      .email {
        margin: 0;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }
      .name {
        font-size: var(--font-size-heading-medium);
        font-weight: var(--font-weight-heading);
      }
      .email {
        color: var(--text-color-deemphasized);
      }
    `,
  ];

  @property({ attribute: false }) profile!: Developer;

  #theme = new ThemeController(this);

  #selectTheme = (e: Event) => {
    const { value } = (e as CustomEvent<{ value: ThemePreference }>).detail;
    setTheme(value);
  };

  // Log out by ending the session server-side, then reload so everything is rebuilt as
  // signed-out. Reload even if the request fails - the session may already be gone.
  #logout = async (event: Event) => {
    event.preventDefault();
    try {
      await logout();
    } finally {
      location.reload();
    }
  };

  render() {
    const profile = this.profile;
    return html`
      <moz-button
        class="trigger"
        variant="ghost"
        icon-end="chevron-down"
        menu-id="account-menu"
      >
        ${
          profile.pictureUrl
            ? html`<img class="avatar" src="${profile.pictureUrl}" alt="Account" />`
            : html`<span class="avatar avatar--fallback" role="img" aria-label="Account"
                >${(profile.name || '?').charAt(0).toUpperCase()}</span
              >`
        }
      </moz-button>
      <moz-panel-list
        id="account-menu"
        type="slot"
        label="${profile.name || 'Account'}"
      >
        <div class="section profile">
          <div class="identity">
            <p class="name">${profile.name}</p>
            ${profile.email ? html`<p class="email">${profile.email}</p>` : nothing}
          </div>
          <moz-button href="${profileUrl(profile.id)}">Manage profile</moz-button>
        </div>
        <hr />
        <h2>Website appearance</h2>
        <div class="section theme">
          <moz-segmented-control
            label="Website appearance"
            value=${this.#theme.value}
            @moz-segmented-control:change=${this.#selectTheme}
          >
            ${THEMES.map(
              (t) => html`<moz-segmented-control-item
                value=${t.value}
                label=${t.label}
                icon-start=${t.icon}
                icon-only
              ></moz-segmented-control-item>`,
            )}
          </moz-segmented-control>
        </div>
        <hr />
        <moz-panel-item
          class="api-keys"
          icon-start="passkey"
          href="${BASE}/addon/api/key"
          >Manage API keys</moz-panel-item
        >
        <moz-panel-item
          class="feedback"
          icon-start="comment"
          href="${FEEDBACK_SURVEY_URL}"
          target="_blank"
          >Leave us feedback</moz-panel-item
        >
        <hr />
        <moz-panel-item class="logout" @click=${this.#logout}
          >Log out</moz-panel-item
        >
      </moz-panel-list>
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    'devhub-account-menu': DevhubAccountMenu;
  }
}
