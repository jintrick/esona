import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

beforeAll(async () => {
  await import("../../app/static/js/save-form.js");
});

beforeEach(() => {
  document.body.innerHTML = "";
  window.Toast = { show: vi.fn() };
});

function savedForm() {
  document.body.innerHTML = `
    <form data-save-form>
      <input name="notes" value="original">
      <input type="hidden" name="_wizard_id" value="session">
      <button type="submit" name="_wizard_action" value="confirm" data-save-button>confirm</button>
    </form>`;
  window.SaveForm.initialize();
  return document.querySelector("form");
}

describe("save forms", () => {
  it("allows new forms and tracks edits, restoring the saved state when the value is reverted", () => {
    const form = savedForm();
    const button = form.querySelector("button");
    const input = form.querySelector('[name="notes"]');
    expect(button.disabled).toBe(true);
    const unchanged = new window.SubmitEvent("submit", { bubbles: true, cancelable: true, submitter: button });
    expect(form.dispatchEvent(unchanged)).toBe(false);
    input.value = "changed";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(button.disabled).toBe(false);
    input.value = "original";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(button.disabled).toBe(true);

    document.body.innerHTML = '<form data-save-form data-save-new><input name="notes"><button type="submit" data-save-button>save</button></form>';
    window.SaveForm.initialize();
    expect(document.querySelector("button").disabled).toBe(false);
  });

  it("preserves the native submitter and rejects a second submission until history restores the page", () => {
    const form = savedForm();
    const button = form.querySelector("button");
    form.querySelector('[name="notes"]').value = "changed";
    form.dispatchEvent(new Event("input", { bubbles: true }));
    const first = new window.SubmitEvent("submit", { bubbles: true, cancelable: true, submitter: button });
    expect(form.dispatchEvent(first)).toBe(true);
    expect(new window.FormData(form, button).get("_wizard_action")).toBe("confirm");
    expect(new window.FormData(form, button).get("notes")).toBe("changed");
    const second = new window.SubmitEvent("submit", { bubbles: true, cancelable: true, submitter: button });
    expect(form.dispatchEvent(second)).toBe(false);
    window.dispatchEvent(new Event("pageshow"));
    expect(button.disabled).toBe(false);
    expect(form.dispatchEvent(new window.SubmitEvent("submit", { bubbles: true, cancelable: true, submitter: button }))).toBe(true);
  });

  it("recognizes values restored before initialization and rejects output until saved", () => {
    document.body.innerHTML = '<form data-save-form><input name="notes" value="original"><button type="submit" data-save-button>save</button></form>';
    const form = document.querySelector("form");
    const input = form.querySelector("input");
    input.value = "restored";
    window.SaveForm.initialize();
    expect(form.querySelector("button").disabled).toBe(false);
    expect(window.SaveForm.allowOutput(form)).toBe(false);
    expect(window.Toast.show).toHaveBeenCalledOnce();
    input.value = "original";
    expect(window.SaveForm.allowOutput(form)).toBe(true);
  });

  it("announces a redirected save once without moving focus", async () => {
    vi.useFakeTimers();
    document.body.innerHTML = '<div data-save-status role="status"></div><input>';
    const input = document.querySelector("input");
    input.focus();
    window.history.replaceState(null, "", "/?floor=2#saved");
    vi.resetModules();
    await import("../../app/static/js/save-form.js");
    vi.runAllTimers();
    expect(document.querySelector('[role="status"]').textContent).not.toBe("");
    expect(document.activeElement).toBe(input);
    expect(window.location.hash).toBe("");
    expect(window.location.search).toBe("?floor=2");
    window.dispatchEvent(new Event("pagehide"));
    window.dispatchEvent(new Event("pageshow"));
    expect(document.querySelector('[role="status"]').textContent).toBe("");
    window.history.replaceState(null, "", "/");
    vi.useRealTimers();
  });
});
