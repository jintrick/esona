import { beforeEach, describe, expect, it, vi } from "vitest";

beforeEach(() => {
  vi.resetModules();
  document.body.innerHTML = `
    <div class="summary-editor"><form>
      <div class="field-group"><div class="form-field" data-key="medication_assistance">
        <input type="radio" name="medication_assistance" value="自立">
        <input type="radio" name="medication_assistance" value="一部介助" checked>
        <input type="radio" name="medication_assistance" value="全介助">
      </div></div>
      <input name="服薬介助_方法" value="">
    </form></div>`;
});

describe("discharge info input guidance", () => {
  it("warns when partial medication assistance has no method and clears after entry", async () => {
    await import("../../app/static/js/form-messages.js");
    await import("../../app/static/js/discharge-info.js");
    const group = document.querySelector('[data-key="medication_assistance"]').closest(".field-group");
    expect(group.querySelector('[data-msg-id="discharge-medication-method"]')?.textContent)
      .toContain("必要に応じて方法を記載");

    const method = document.querySelector('[name="服薬介助_方法"]');
    method.value = "食事と一緒に服用";
    method.dispatchEvent(new Event("input", { bubbles: true }));
    expect(group.querySelector('[data-msg-id="discharge-medication-method"]')).toBeNull();
  });

  it("keeps the warning advisory for self or full assistance", async () => {
    const self = document.querySelector('[name="medication_assistance"][value="自立"]');
    self.checked = true;
    await import("../../app/static/js/form-messages.js");
    await import("../../app/static/js/discharge-info.js");
    expect(document.querySelector('[data-msg-id="discharge-medication-method"]')).toBeNull();

    self.dispatchEvent(new Event("change", { bubbles: true }));
    expect(document.querySelector('[data-msg-id="discharge-medication-method"]')).toBeNull();

    const full = document.querySelector('[name="medication_assistance"][value="全介助"]');
    full.checked = true;
    full.dispatchEvent(new Event("change", { bubbles: true }));
    expect(document.querySelector('[data-msg-id="discharge-medication-method"]')).toBeNull();
  });
});
