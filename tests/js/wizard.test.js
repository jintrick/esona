import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function loadWizardScript() {
  vi.resetModules();
  // base.html と同じ順（見本のダイアログは DialogContent で開く）。
  await import("../../app/static/js/dialog-content.js");
  await import("../../app/static/js/save-form.js");
  await import("../../app/static/js/wizard.js");
}

function wizardDialog() {
  document.body.innerHTML = `
    <dialog data-wizard-demo-dialog>
      <h2 data-dialog-title></h2>
      <div class="dialog__content" data-wizard-demo-content>
        <form data-save-form data-wizard data-calendar-form data-wizard-persisted-dirty>
          <label>回答 <input name="answer" value="入力済み"></label>
          <button type="button" data-confirm-moves-focus>別のフォーカス先</button>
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
    const otherFocusTarget = dialog.querySelector("[data-confirm-moves-focus]");
    vi.stubGlobal("confirm", vi.fn(() => {
      otherFocusTarget.focus();
      return false;
    }));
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

  it("shows the user's answers and a link to the current record after a conflict", async () => {
    const dialog = wizardDialog();
    const form = dialog.querySelector("form");
    const editUrl = "/admission/421/501";
    const draft = "変更した回答";
    form.action = editUrl;
    form.querySelector("[name=answer]").value = draft;
    vi.stubGlobal("fetch", vi.fn(async (_url, options) => ({
      ok: false,
      status: 409,
      headers: new globalThis.Headers({ "X-Save-Conflict": "1" }),
      text: async () => `<a href="${editUrl}" target="_blank">最新の内容を開く</a>
        <p data-wizard-review>${options.body.get("answer")}</p>`,
    })));
    vi.resetModules();
    await import("../../app/static/js/dialog-content.js");
    await import("../../app/static/js/wizard.js");

    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));

    await vi.waitFor(() => expect(dialog.querySelector("[data-wizard-review]")?.textContent).toBe(draft));
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector("a").getAttribute("href")).toBe(editUrl);
  });

  it("includes the clicked action when it disables the wizard submitter", async () => {
    const dialog = wizardDialog();
    const form = dialog.querySelector("form");
    form.action = "/wizard-demo";
    const submitter = document.createElement("button");
    submitter.type = "submit";
    submitter.name = "_wizard_action";
    submitter.value = "confirm";
    form.append(submitter);
    let submittedAction = "";
    let disabledAtSend = false;
    const fetchMock = vi.fn(async (_url, options) => {
      submittedAction = options.body.get("_wizard_action");
      disabledAtSend = submitter.disabled;
      return {
        ok: true,
        status: 200,
        headers: { get: () => "text/html" },
        text: async () => "<p>完了</p>",
      };
    });
    vi.stubGlobal("fetch", fetchMock);
    await loadWizardScript();

    const submitEvent = new Event("submit", { bubbles: true, cancelable: true });
    Object.defineProperty(submitEvent, "submitter", { value: submitter });
    form.dispatchEvent(submitEvent);

    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledOnce());
    expect(submittedAction).toBe("confirm");
    expect(disabledAtSend).toBe(true);
  });
});
