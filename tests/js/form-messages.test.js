import { beforeEach, describe, expect, it, vi } from "vitest";

beforeEach(async () => {
  document.body.innerHTML = `
    <div class="field-group">
      <div class="field-label">投薬1</div>
      <div class="form-field" data-key="drug_1"><input name="drug_1"></div>
    </div>
    <div class="field-group">
      <div class="field-label">投薬2</div>
      <div class="form-field has-error" data-key="drug_2"><input name="drug_2"></div>
    </div>`;
  vi.resetModules();
  await import("../../app/static/js/form-messages.js");
});

describe("FormMessages", () => {
  it("renders a labeled warning as text and marks the field for attention", () => {
    expect(window.FormMessages.set("drug_1", {
      kind: "warning", id: "disease", text: "<script>alert(1)</script>",
    })).toBe(true);

    const item = document.querySelector('[data-key="drug_1"]');
    const message = item.closest(".field-group").querySelector(".msg");
    expect(message.getAttribute("role")).toBe("status");
    expect(message.querySelector(".msg__label").textContent).toBe("投薬1：");
    expect(message.querySelector(".msg__text").textContent).toBe("投薬1：<script>alert(1)</script>");
    expect(message.querySelector("script")).toBeNull();
    expect(item.classList.contains("has-warning")).toBe(true);
  });

  it("replaces a message from the same source while retaining other sources", () => {
    window.FormMessages.set("drug_1", { kind: "warning", id: "disease", text: "警告1" });
    window.FormMessages.set("drug_1", { kind: "error", id: "rule", text: "入力エラー" });
    window.FormMessages.set("drug_1", { kind: "warning", id: "disease", text: "警告2" });

    const messages = document.querySelectorAll('[data-msg-key="drug_1"]');
    expect(messages).toHaveLength(2);
    expect(Array.from(messages, (message) => message.textContent)).toEqual([
      "✖投薬1：入力エラー", "⚠投薬1：警告2",
    ]);
    expect(document.querySelector('[data-key="drug_1"]').classList.contains("has-error")).toBe(true);
    expect(document.querySelector('[data-key="drug_1"]').classList.contains("has-warning")).toBe(false);
  });

  it("clears only the requested message source and preserves server errors", () => {
    window.FormMessages.set("drug_2", { kind: "error", id: "rule", text: "不備" });
    window.FormMessages.set("drug_2", { kind: "warning", id: "disease", text: "確認" });

    expect(window.FormMessages.clear("drug_2", "rule")).toBe(true);
    expect(document.querySelector('[data-key="drug_2"]').classList.contains("has-error")).toBe(true);
    expect(document.querySelector('[data-key="drug_2"]').classList.contains("has-warning")).toBe(true);
    expect(window.FormMessages.clearAll("disease")).toBe(1);
    expect(document.querySelector('[data-key="drug_2"]').classList.contains("has-error")).toBe(true);
    expect(document.querySelector('[data-key="drug_2"]').classList.contains("has-warning")).toBe(false);
    expect(document.querySelectorAll('[data-msg-key="drug_2"]')).toHaveLength(0);
  });

  it("reports absent fields and absent message sources without changing the form", () => {
    expect(window.FormMessages.set("missing", { kind: "warning", text: "無効" })).toBe(false);
    expect(window.FormMessages.clear("drug_1", "missing-source")).toBe(false);
    expect(window.FormMessages.clearAll("missing-source")).toBe(0);
    expect(document.querySelectorAll(".field-group__messages")).toHaveLength(0);
  });
});
