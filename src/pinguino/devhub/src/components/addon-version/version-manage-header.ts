import { css, html, type TemplateResult } from 'lit';
import { customElement } from 'lit/decorators.js';
import '../../foundations/badges';
import '../addon-actions-menu';
import '../addon-manage-header';
import { formatFileSize } from '../../utils/helper';
import { AddonManageHeader } from '../addon-manage-header';

@customElement('version-manage-header')
export class VersionManageHeader extends AddonManageHeader {
  static styles = [
    AddonManageHeader.styles,
    css`
    distribution-badge::part(badge) {
      padding: 0;
    }
    `,
  ];

  stats() {
    const { version: v } = this;
    const parts: TemplateResult<1>[] = [];
    if (!v) return parts;
    parts.push(html`
    <span>
      Status:
      <version-badge
        status=${v.file.status}
        ?user-disabled=${v.is_disabled}
        .reviewed=${v.reviewed}
      ></version-badge>
    </span>
    `);
    parts.push(
      html`
      <span>
        Distribution:
        <distribution-badge distribution=${v.channel}></distribution-badge>
      </span>
      `,
    );
    parts.push(
      html`
      Size:
      ${formatFileSize(v.file.size)}
      `,
    );
    return parts;
  }

  render() {
    const { version: v } = this;
    if (!v) return html``;
    return html`
      ${this.getBreadcrumbs()}
      ${this.getPreview()}
      <div class="bar">
        ${this.getIcon()}
        <div class="body">
          <div class="title">
            <h1>Version ${v.version}</h1>
          </div>
          ${this.getStats()}
        </div>
      </div>
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    'version-manage-header': VersionManageHeader;
  }
}
