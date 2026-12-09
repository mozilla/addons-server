import { css, html, LitElement, nothing } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import { FEEDBACK_SURVEY_URL } from '../../../../base';
import kitSubmit from '../../../../static/img/firefox_motion_off_switch.gif';

const SURVEY_SEEN_ONCE_KEY = 'seen-new-devhub-feedback-survey';

@customElement('submit-finish')
export class SubmitFinish extends LitElement {
  static styles = css`
    :host {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: var(--space-xlarge);
      text-align: center;
    }
    h2 {
      margin: 0;
    }
    p {
      margin: var(--space-xsmall) 0 0;
      font-size: var(--font-size-small);
    }
    #kit-submit {
      width: 25em;
      padding: var(--space-xlarge);
    }
    #survey-iframe {
      border: none;
      border-top: 1px solid var(--border-color, #e4d7fc);
      overflow: hidden;
      width: 100%;
      height: 480px;
    }
  `;

  @property({ type: Boolean }) theme = false;

  render() {
    const surveySeenOnce = localStorage.getItem(SURVEY_SEEN_ONCE_KEY) === '1';
    localStorage.setItem(SURVEY_SEEN_ONCE_KEY, '1');
    return html`
      <div>
        <h2>All done! Thanks for shaping Firefox.</h2>
        <p>
          Your ${this.theme ? 'theme' : 'extension'} has been submitted for
          review. Follow the progress on your dashboard.
        </p>
      </div>
      <img id="kit-submit" src=${kitSubmit} alt="" />
      <moz-button variant="primary" size="medium" href="/developers/">
        Go to dashboard
      </moz-button>
      ${
        surveySeenOnce
          ? nothing
          : html`<iframe
        id="survey-iframe"
        src="${FEEDBACK_SURVEY_URL}"
        ></iframe>`
      }
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    'submit-finish': SubmitFinish;
  }
}
