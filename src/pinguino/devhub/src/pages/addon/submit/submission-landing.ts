import { css, html, LitElement, type TemplateResult } from 'lit';
import { customElement, state } from 'lit/decorators.js';
import { BASE } from '../../../base';

const CARDS: { type: string; icon: TemplateResult; href: string }[] = [
  {
    type: 'Extension',
    icon: html`<moz-illustration name="kit-puzzle-extensions-add-ons" label=""></moz-illustration>`,
    href: `${BASE}/addon/submit/distribution`,
  },
  {
    type: 'Theme',
    icon: html`<moz-illustration name="kit-paint-bucket" style="width: 80%" label=""></moz-illustration>`,
    href: `${BASE}/addon/submit/theme/distribution`,
  },
];

@customElement('submission-landing')
export class SubmissionLanding extends LitElement {
  static styles = css`
    :host {
      display: block;
    }
    moz-page-header {
      display: block;
      margin-block: var(--space-xxlarge);
    }
    h3{
        margin: 0;
    }
    .card-section {
      display: flex;
      flex-wrap: wrap;
      justify-content: center;
      gap: var(--space-xxlarge);
      padding: var(--space-xlarge);

    }
    moz-card {
      display: grid;
      flex: 0 1 450px;
    }
    moz-card:hover {
      --card-border-color: var(--color-accent-primary);
    }
    moz-card::part(content) {
      flex: 1;
      display: flex;
      flex-direction: column;
      align-items: center;
      padding: var(--space-small);
    }
    .icon-wrapper {
      display: flex;
      align-items: center;
      justify-content: center;
      flex: 1;
      box-sizing: border-box;
      padding: var(--space-xlarge);
    }
  `;

  @state() private cardHover: string | null = null;

  #getCard = ({
    type,
    icon,
    href,
  }: {
    type: string;
    icon: TemplateResult;
    href: string;
  }) => {
    return html`
    <moz-card spacing="spacious"
    @mouseenter=${() => (this.cardHover = type)}
    @mouseleave=${() => (this.cardHover = null)}
    >
        <h3>New ${type}</h3>
        <div class="icon-wrapper">${icon}</div>
        <moz-button class='' variant=${this.cardHover === type ? 'primary' : 'default'} size="large" href=${href}>Submit ${type.toLowerCase()}</moz-button>
    </moz-card>
    `;
  };

  render() {
    return html`
      <moz-page-header
        heading="What are you creating today?"
        description="Choose what you will submit today."
      >
        <moz-button slot="actions" variant="ghost" size="large" href=${BASE}>
          Return to dashboard
        </moz-button>
      </moz-page-header>
      <section class="card-section">
          ${CARDS.map((card) => this.#getCard(card))}
      </section>
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    'submission-landing': SubmissionLanding;
  }
}
