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

function renderForm(value, state) {
  document.body.innerHTML = `
    <form data-wizard>
      <input type="hidden" name="_wizard_values" value='${JSON.stringify(state)}'>
      <input type="hidden" name="_wizard_baseline" value='{"answer":"保存時"}'>
      <input type="hidden" name="_wizard_action" value="">
      <input type="hidden" name="_wizard_page" value="page-0-0">
      <input type="hidden" name="_wizard_old_path" value='{"pages":["page-0-0"]}'>
      <div data-wizard-page="page-0-0">
        <div class="form-field" data-key="answer" data-kind="text">
          <input name="answer" value="${value}">
        </div>
      </div>
    </form>`;
    return document.querySelector("form[data-wizard]");
}

describe("form wizard state", () => {
  it("carries answers across pages and compares them with the saved baseline", async () => {
    const form = renderForm("保存時", { answer: "保存時" });
    await loadWizardScript();

    const input = form.querySelector('[name="answer"]');
    input.value = "変更後";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(JSON.parse(form.elements.namedItem("_wizard_values").value)).toEqual({ answer: "変更後" });
    expect(window.FormWizard.isDirty(form)).toBe(true);

    window.FormWizard.discard(form);
    renderForm("変更後", { answer: "変更後" });
    window.FormWizard.initialize(document);
    const reopened = document.querySelector("form[data-wizard]");
    expect(window.FormWizard.isDirty(reopened)).toBe(true);

    const restored = reopened.querySelector('[name="answer"]');
    restored.value = "保存時";
    restored.dispatchEvent(new Event("input", { bubbles: true }));
    expect(window.FormWizard.isDirty(reopened)).toBe(false);
    expect(reopened.hasAttribute("data-calendar-unsaved")).toBe(false);
  });

  it("prepares the selected action and target page before submitting", async () => {
    renderForm("保存時", { answer: "保存時" });
    await loadWizardScript();
    const form = document.querySelector("form[data-wizard]");
    const button = document.createElement("button");
    button.dataset.wizardAction = "change";
    button.dataset.wizardPage = "page-0-1";
    form.append(button);

    const event = new Event("submit", { bubbles: true, cancelable: true });
    Object.defineProperty(event, "submitter", { value: button });
    form.dispatchEvent(event);

    expect(form.elements.namedItem("_wizard_action").value).toBe("change");
    expect(form.elements.namedItem("_wizard_page").value).toBe("page-0-1");
  });

  it("submits an error-summary link to its owning page", async () => {
    const form = renderForm("保存時", { answer: "保存時" });
    await loadWizardScript();
    const link = document.createElement("a");
    link.href = "#item-answer";
    link.dataset.wizardErrorPage = "page-0-1";
    form.prepend(link);
    form.requestSubmit = vi.fn((submitter) => {
      const event = new Event("submit", { bubbles: true, cancelable: true });
      Object.defineProperty(event, "submitter", { value: submitter });
      form.dispatchEvent(event);
    });

    link.click();

    expect(form.requestSubmit).toHaveBeenCalledOnce();
    expect(form.elements.namedItem("_wizard_action").value).toBe("change");
    expect(form.elements.namedItem("_wizard_page").value).toBe("page-0-1");
  });

  it("opens the styleguide sample in a dialog and restores focus when either close request is cancelled", async () => {
    document.body.innerHTML = `
      <button type="button" data-wizard-demo-open="/styleguide/wizard?wizard_dialog=1">Open</button>
      <dialog data-wizard-demo-dialog><div data-wizard-demo-content></div></dialog>`;
    const dialog = document.querySelector("dialog");
    dialog.showModal = vi.fn(() => dialog.setAttribute("open", ""));
    dialog.close = vi.fn(() => dialog.removeAttribute("open"));
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: true,
      text: async () => `
        <form data-calendar-form data-wizard action="/styleguide/wizard?wizard_dialog=1">
          <input type="hidden" name="_wizard_values" value='{"answer":"保存時"}'>
          <input type="hidden" name="_wizard_baseline" value='{"answer":"保存時"}'>
          <input type="hidden" name="_wizard_action" value="">
          <input type="hidden" name="_wizard_page" value="page-0-0">
          <input type="hidden" name="_wizard_old_path" value='{"pages":["page-0-0"]}'>
          <div data-wizard-page="page-0-0">
            <div class="form-field" data-key="answer" data-kind="text"><input name="answer" value="保存時"></div>
          </div>
          <button type="submit" data-wizard-action="next">Next</button>
          <button type="button" data-dialog-close>Close</button>
        </form>
        <form method="dialog"><button type="submit" id="method-dialog-close">Close</button></form>`,
    }));
    await loadWizardScript();

    document.querySelector("[data-wizard-demo-open]").click();
    await vi.waitFor(() => expect(dialog.open).toBe(true));
    const input = dialog.querySelector('[name="answer"]');
    const closeButton = dialog.querySelector("[data-dialog-close]");
    const wouldBlockDeparture = () => {
      const event = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };
    expect(wouldBlockDeparture()).toBe(false);
    input.value = "Unsaved";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(wouldBlockDeparture()).toBe(true);
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);

    input.focus();
    const cancel = new Event("cancel", { cancelable: true });
    dialog.dispatchEvent(cancel);
    expect(cancel.defaultPrevented).toBe(true);
    expect(confirm).toHaveBeenCalledOnce();
    expect(dialog.open).toBe(true);
    expect(document.activeElement).toBe(input);
    expect(wouldBlockDeparture()).toBe(true);

    input.focus();
    closeButton.focus();
    expect(document.activeElement).toBe(closeButton);
    closeButton.click();
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(dialog.open).toBe(true);
    expect(document.activeElement).toBe(closeButton);

    const methodDialogButton = dialog.querySelector("#method-dialog-close");
    methodDialogButton.focus();
    const methodDialogSubmit = new Event("submit", { bubbles: true, cancelable: true });
    dialog.querySelector('form[method="dialog"]').dispatchEvent(methodDialogSubmit);
    expect(methodDialogSubmit.defaultPrevented).toBe(true);
    expect(confirm).toHaveBeenCalledTimes(3);
    expect(dialog.open).toBe(true);
    expect(document.activeElement).toBe(methodDialogButton);

    confirm.mockReturnValue(true);
    closeButton.focus();
    closeButton.click();
    expect(dialog.open).toBe(false);
    expect(wouldBlockDeparture()).toBe(false);
  });

  it("guards departure only while calendar-form answers differ from the saved baseline", async () => {
    const form = renderForm("保存時", { answer: "保存時" });
    form.dataset.calendarForm = "";
    await loadWizardScript();
    const wouldBlockDeparture = () => {
      const event = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };
    expect(wouldBlockDeparture()).toBe(false);

    const input = form.querySelector('[name="answer"]');
    input.value = "変更後";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(wouldBlockDeparture()).toBe(true);

    const button = document.createElement("button");
    button.dataset.wizardAction = "confirm";
    form.append(button);
    const submit = new Event("submit", { bubbles: true, cancelable: true });
    Object.defineProperty(submit, "submitter", { value: button });
    form.dispatchEvent(submit);
    expect(wouldBlockDeparture()).toBe(false);
  });
});
