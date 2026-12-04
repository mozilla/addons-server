import { css, html, LitElement, nothing } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import { addonAccessQuery } from '../../../data';
import { createRoutes } from '../../../utils/helper';

import '../../../components/addon-version/version-detail';
import '../../../components/error-page';
import './submit/main';

@customElement('version-routes')
class VersionRoutes extends LitElement {
  @property() slug = '';

  // See addon-routes.
  static styles = css`
    :host {
      display: flex;
      flex-direction: column;
      flex: 1;
    }
  `;

  #access = addonAccessQuery(this, () => this.slug);

  get #addon() {
    const access = this.#access();
    return 'addon' in access ? access.addon : undefined;
  }

  private _routes = createRoutes(this, [
    {
      path: 'submit/*',
      render: () =>
        html`<version-submit-routes .slug=${this.slug}></version-submit-routes>`,
    },
    {
      path: ':versionId',
      render: ({ versionId }) =>
        html`<version-detail
          .addon=${this.#addon}
          .versionId=${Number(versionId)}
        ></version-detail>`,
    },
  ]);

  render() {
    const access = this.#access();
    if ('pending' in access) return nothing;
    if ('error' in access) {
      return html`<error-page .code=${access.error}></error-page>`;
    }
    return this._routes.outlet();
  }
}

declare global {
  interface HTMLElementTagNameMap {
    'version-routes': VersionRoutes;
  }
}
