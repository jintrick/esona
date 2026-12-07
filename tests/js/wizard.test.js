import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  window.dispatchEvent(new Event("pagehide"));
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

async function loadWizardScript() {
  await import("../../app/static/js/wizard.js");
  window.FormWizard.initialize(document);
  window.FormWizard.initializeDemoDialog();
}

function wizardForm(value = "保存時") {
  document.body.innerHTML = `
    <form data-wizard>
      <input type="hidden" name="_wizard_answers" value='{"answer":"${value}"}'>
      <input type="hidden" name="_wizard_baseline" value='{"answer":"保存時"}'>
      <input type="hidden" name="_wizard_reviewed" value="[]">
      <input type="hidden" name="_wizard_visited" value='["first"]'>
      <div data-wizard-page="first">
        <div class="form-field" data-key="answer" data-kind="text">
          <input name="answer" value="${value}">
        </div>
      </div>
      <button type="submit" name="_wizard_action" value="confirm">Confirm</button>
    </form>`;
  return document.querySelector("form[data-wizard]");
}

function wouldBlockDeparture() {
  const event = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
}

describe("form wizard behavior", () => {
  it("warns about changed answers until they are restored or submitted", async () => {
    const form = wizardForm();
    await loadWizardScript();
    const input = form.querySelector('[name="answer"]');

    expect(wouldBlockDeparture()).toBe(false);
    input.value = "変更後";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(wouldBlockDeparture()).toBe(true);

    input.value = "保存時";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(wouldBlockDeparture()).toBe(false);

    input.value = "変更後";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    const submit = new Event("submit", { bubbles: true, cancelable: true });
    Object.defineProperty(submit, "submitter", { value: form.querySelector('button[type="submit"]') });
    form.dispatchEvent(submit);
    expect(wouldBlockDeparture()).toBe(false);
  });

  it("returns focus to the element active when Esc or the close button requested closure", async () => {
    document.body.innerHTML = `
      <dialog data-wizard-demo-dialog>
        <div data-wizard-demo-content>
          <form data-wizard>
            <input type="hidden" name="_wizard_answers" value='{"answer":"保存時"}'>
            <input type="hidden" name="_wizard_baseline" value='{"answer":"保存時"}'>
            <input type="hidden" name="_wizard_reviewed" value="[]">
            <input type="hidden" name="_wizard_visited" value='["first"]'>
            <div data-wizard-page="first">
              <div class="form-field" data-key="answer" data-kind="text"><input name="answer" value="保存時"></div>
            </div>
            <button type="button" data-dialog-close>Close</button>
          </form>
        </div>
      </dialog>`;
    const dialog = document.querySelector("dialog");
    dialog.showModal = vi.fn(() => dialog.setAttribute("open", ""));
    dialog.close = vi.fn(() => dialog.removeAttribute("open"));
    await loadWizardScript();
    dialog.showModal();

    const form = dialog.querySelector("form");
    const input = form.querySelector('[name="answer"]');
    const close = form.querySelector("[data-dialog-close]");
    const focusThief = document.createElement("button");
    document.body.append(focusThief);
    input.value = "変更後";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    vi.stubGlobal("confirm", vi.fn(() => {
      focusThief.focus();
      expect(document.activeElement).toBe(focusThief);
      return false;
    }));

    input.focus();
    const cancel = new Event("cancel", { cancelable: true });
    dialog.dispatchEvent(cancel);
    expect(cancel.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(input);
    expect(dialog.open).toBe(true);

    close.focus();
    close.click();
    expect(document.activeElement).toBe(close);
    expect(dialog.open).toBe(true);

    window.confirm.mockReturnValue(true);
    close.click();
    expect(dialog.open).toBe(false);
    expect(wouldBlockDeparture()).toBe(false);
  });

  it("includes the selected submit button when sending the styleguide example", async () => {
    document.body.innerHTML = `
      <button type="button" data-wizard-demo-open="/styleguide/wizard?wizard_dialog=1">Open</button>
      <dialog data-wizard-demo-dialog><div data-wizard-demo-content></div></dialog>`;
    const dialog = document.querySelector("dialog");
    dialog.showModal = vi.fn(() => dialog.setAttribute("open", ""));
    dialog.close = vi.fn(() => dialog.removeAttribute("open"));
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, text: async () => `
        <form data-calendar-form data-wizard action="/styleguide/wizard?wizard_dialog=1">
          <input type="hidden" name="_wizard_answers" value='{"answer":"Saved"}'>
          <input type="hidden" name="_wizard_baseline" value='{"answer":"Saved"}'>
          <input type="hidden" name="_wizard_reviewed" value="[]">
          <input type="hidden" name="_wizard_visited" value='["first"]'>
          <div data-wizard-page="first"><div class="form-field" data-key="answer" data-kind="text"><input name="answer" value="Saved"></div></div>
          <button type="submit" name="_wizard_action" value="next">Next</button>
        </form>` })
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => "<p>Next page</p>" });
    vi.stubGlobal("fetch", fetchMock);
    await loadWizardScript();

    document.querySelector("[data-wizard-demo-open]").click();
    await vi.waitFor(() => expect(dialog.open).toBe(true));
    const form = dialog.querySelector("form[data-wizard]");
    const next = form.querySelector('button[value="next"]');
    const submit = new Event("submit", { bubbles: true, cancelable: true });
    Object.defineProperty(submit, "submitter", { value: next });
    form.dispatchEvent(submit);

    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(fetchMock.mock.calls[1][1].body.get("_wizard_action")).toBe("next");
  });
});
