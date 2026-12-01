import type { InputFileRejectedDetail } from '@mozilla/lit-web-components';
import { css, html, nothing } from 'lit';
import { customElement, property, query, state } from 'lit/decorators.js';
import { BASE, MAX_UPLOAD_SIZE, PACKAGE_EXTENSIONS } from '../../../../base';
import { createUpload, uploadQuery } from '../../../../data/queries';
import type {
  AddonDistribution,
  FileUpload,
  ValidationMessage,
} from '../../../../data/types';
import { emit, formatFileSize } from '../../../../utils/helper';
import {
  errorBar,
  errorMessage,
  rejectMessage,
  SubmissionStep,
} from '../submission-step';

const PACKAGE_HINT = `Max ${formatFileSize(MAX_UPLOAD_SIZE)} · ${PACKAGE_EXTENSIONS.join(', ')}`;

@customElement('submit-upload')
export class SubmitUpload extends SubmissionStep {
  static styles = [
    SubmissionStep.styles,
    css`
      moz-input-file {
        width: 100%;
      }
      .messages {
        display: flex;
        flex-direction: column;
        gap: var(--space-small);
      }
      .file {
        color: var(--text-color-deemphasized);
        font-size: var(--font-size-small);
        margin: var(--space-xsmall) 0 0 0;
      }
      moz-details::part(content){
        padding: var(--space-small) 0 0 0;
      }
    `,
  ];

  @query('moz-input-file') private input?: HTMLInputElement & {
    clear(): void;
  };

  @property() channel: AddonDistribution = 'listed';
  @property({ attribute: false }) create: (uuid: string) => Promise<void> =
    async () => {};
  @property() uuid?: string;
  @property() addon?: string;
  // Why an upload handed over from elsewhere couldn't be used.
  @property() notice?: string;
  @state() private uploading = false;
  @state() private uploadError?: string;
  @state() private submitError?: string;

  #upload = uploadQuery(
    this,
    () => this.uuid ?? '',
    () => this.addon ?? '',
  );

  private isCurrentUpload(file: File) {
    return this.input?.files?.[0] === file;
  }

  reset() {
    this.uploading = false;
    this.uploadError = undefined;
    this.submitError = undefined;
    this.input?.clear();
  }

  protected get ready() {
    const upload = this.#upload().data;
    return Boolean(
      this.uuid && !this.uploading && upload?.processed && upload.valid,
    );
  }

  async submit(): Promise<boolean> {
    const upload = this.#upload().data;
    if (upload?.submitted) return true;
    if (!this.ready || !this.uuid || !upload) {
      this.submitError = 'Cannot upload invalid package.';
      return false;
    }
    try {
      await this.create(this.uuid);
      return true;
    } catch (err) {
      this.input?.clear();
      this.submitError = errorMessage(err);
      return false;
    }
  }

  // Clearing fires a change, which resets the step and wipes any earlier
  // error, so the rejection has to be recorded after that.
  private onFileReject(e: CustomEvent<InputFileRejectedDetail>) {
    this.input?.clear();
    this.uploadError = rejectMessage(e.detail);
  }

  private async onFileChange() {
    const [file] = this.input?.files ?? [];
    this.uploadError = undefined;
    this.submitError = undefined;
    emit(this, 'upload-change', {
      upload: undefined,
      uploading: Boolean(file),
    });
    if (!file) {
      this.uploading = false;
      return;
    }

    this.uploading = true;
    let upload: FileUpload | undefined;
    let error: unknown;
    try {
      upload = await createUpload(file, this.channel, this.addon);
    } catch (err) {
      error = err;
    }
    if (!this.isCurrentUpload(file)) return;
    this.uploading = false;
    if (upload) {
      emit(this, 'upload-change', { upload, uploading: false });
    } else {
      this.input?.clear();
      this.uploadError = errorMessage(error);
    }
  }

  private renderMessage(message: ValidationMessage) {
    const type = message.type === 'notice' ? 'info' : message.type;
    const location = message.file
      ? `${message.file}${message.line ? `:${message.line}` : ''}`
      : '';
    return html`
      <moz-message-bar
        type=${type}
        variant="stacked"
        heading=${message.message}
      >
        ${message.description}
        ${location ? html`<p class="file">${location}</p>` : nothing}
        ${this.renderAddonActions(message)}
      </moz-message-bar>
    `;
  }

  private renderAddonActions({ addon }: ValidationMessage) {
    if (!addon || !this.uuid) return nothing;
    const addonUrl = `${BASE}/addon/${encodeURIComponent(addon.slug)}`;
    const params = new URLSearchParams({ upload: this.uuid });
    return html`
      <moz-button
        slot="actions"
        size="small"
        variant="primary"
        href="${addonUrl}/versions/submit/upload?${params}"
        >Submit as new version</moz-button
      >
      <moz-button slot="actions" size="small" href=${addonUrl}
        >Go to ${addon.name}</moz-button
      >
    `;
  }

  private renderValidation() {
    if (this.uploadError) return errorBar('Upload failed', this.uploadError);
    const upload = this.#upload().data;
    if (!this.uuid || !upload || this.submitError) return nothing;
    if (!upload.processed) {
      return html`<moz-message-bar
        type="info"
        heading="Validating..."
      ></moz-message-bar>`;
    }

    const messages = upload.validation?.messages ?? [];
    const errors = messages.filter((m) => m.type === 'error');
    const others = messages.filter((m) => m.type !== 'error');

    // Show the first 3 if no errors.
    const [primarySection, secondarySection] = errors.length
      ? [errors, others]
      : [others.slice(0, 3), others.slice(3)];

    return html`
      <submission-header label="Validation"></submission-header>
      <div class="messages">
        ${
          messages.length
            ? nothing
            : html`<moz-message-bar
              type="info"
              heading="Your add-on was validated with no errors or warnings."
            ></moz-message-bar>`
        }
        ${primarySection.map((m) => this.renderMessage(m))}
        ${
          secondarySection.length
            ? html`
            <moz-details heading="Show more">
              <div class="messages">
                ${secondarySection.map((m) => this.renderMessage(m))}
              </div>
            </moz-details>
            `
            : nothing
        }
      </div>
    `;
  }

  render() {
    return html`
      <submission-header
        label="Upload version"
        description="Use the fields below to upload your add-on package. After upload, a series of automated validation tests will be run on your file. The maximum file size accepted is 200.0 MB. If your add-on is larger than 200.0 MB, it will fail validation."
      ></submission-header>
      <moz-input-file
        name="package"
        accept=${PACKAGE_EXTENSIONS.join(',')}
        max-size=${MAX_UPLOAD_SIZE}
        placeholder="Drag &amp; drop your package, or"
        ?disabled=${this.uploading}
        @change=${this.onFileChange}
        @moz-input-file:rejected=${this.onFileReject}
      >
        <span slot="hint">${PACKAGE_HINT}</span>
      </moz-input-file>

      ${errorBar('Could not use that upload', this.notice)}
      ${errorBar('Could not upload version', this.submitError)}
      ${this.renderValidation()}
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    'submit-upload': SubmitUpload;
  }
  interface HTMLElementEventMap {
    'upload-change': CustomEvent<{
      upload: FileUpload | undefined;
      uploading: boolean;
    }>;
  }
}
