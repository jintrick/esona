import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function loadWizardScript() {
  vi.resetModules();
  await import("../../app/static/js/wizard.js");
}

function wizardDialog() {
  document.body.innerHTML = `
    <dialog data-wizard-demo-dialog>
      <div data-wizard-demo-content>
        <form data-wizard data-calendar-form data-wizard-persisted-dirty>
          <label>回答 <input name="answer" value="入力済み"></label>
          <button type="button" data-dialog-close>閉じる</button>
        </form>
      </div>
    </dialog>`;
  const dialog = document.querySelector("dialog");
  dialog.showModal = vi.fn(() => dialog.setAttribute("open", ""));
  dialog.close = vi.fn(() => dialog.removeAttribute("open"));
  dialog.showModal();
  return dialog;
}

describe("form wizard dialog", () => {
  it("keeps the dialog open and restores focus when a dirty form is not discarded", async () => {
    const dialog = wizardDialog();
    const closeButton = dialog.querySelector("[data-dialog-close]");
    const answer = dialog.querySelector("[name=answer]");
    vi.stubGlobal("confirm", vi.fn(() => false));
    await loadWizardScript();

    answer.focus();
    const cancel = new Event("cancel", { cancelable: true });
    dialog.dispatchEvent(cancel);
    expect(cancel.defaultPrevented).toBe(true);
    expect(dialog.open).toBe(true);
    expect(document.activeElement).toBe(answer);

    closeButton.focus();
    closeButton.click();
    expect(dialog.open).toBe(true);
    expect(document.activeElement).toBe(closeButton);
  });

  it("closes after the user confirms discarding the submitted changes", async () => {
    const dialog = wizardDialog();
    const closeButton = dialog.querySelector("[data-dialog-close]");
    vi.stubGlobal("confirm", vi.fn(() => true));
    await loadWizardScript();

    closeButton.focus();
    closeButton.click();
    expect(dialog.open).toBe(false);
    expect(dialog.close).toHaveBeenCalledOnce();
  });
});
