import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  window.dispatchEvent(new Event("pagehide"));
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

async function loadWizardScript() {
  await import("../../app/static/js/wizard.js");
  window.FormWizard.initialize(document);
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

  it("guards full-page departure only while answers differ from the saved baseline", async () => {
    const form = renderForm("保存時", { answer: "保存時" });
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
    expect(form.dataset.wizardSubmitting).toBe("1");
    expect(form._wizardBeforeUnload).toBeUndefined();
    expect(wouldBlockDeparture()).toBe(false);
  });
});
