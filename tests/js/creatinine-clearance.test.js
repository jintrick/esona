import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// 計算の画面（app/templates/creatinine_clearance.html）と同じ構造の DOM。
function page({ sex = "男", age = "80", initialWeight = "50.0", weight = "50.0", weightSource = true } = {}) {
  document.body.innerHTML = `
    <div data-creatinine-clearance data-sex="${sex}" data-age="${age}" data-initial-weight="${initialWeight}">
      <div class="field-group" data-print-id="group-weight">
        <div class="form-field kind-text imported" data-key="weight" data-print-id="weight" id="item-weight">
          <label class="field-label" for="f_weight">体重（kg）</label>
          <div class="form-field__controls">
            <input id="f_weight" data-creatinine-input="weight" value="${weight}">
            ${weightSource ? '<span data-weight-source>測定日 2026/9/5</span>' : ""}
          </div>
        </div>
        <div class="field-group__messages"></div>
      </div>
      <div class="field-group" data-print-id="group-creatinine">
        <div class="form-field kind-text" data-key="creatinine" data-print-id="creatinine" id="item-creatinine">
          <label class="field-label" for="f_creatinine">血清クレアチニン値（mg/dL）</label>
          <div class="form-field__controls">
            <input id="f_creatinine" data-creatinine-input="creatinine" value="">
          </div>
        </div>
        <div class="field-group__messages"></div>
      </div>
      <p data-creatinine-reason></p>
      <div data-creatinine-caution hidden>注意</div>
      <div class="copy-value" data-ui="copy_value" data-copy-panel>
        <label class="copy-value__field">
          <span class="copy-value__label">クレアチニンクリアランス（mL/min）</span>
          <output class="copy-value__value" data-copy-text></output>
        </label>
        <button type="button" data-copy-trigger disabled>クリップボードにコピー</button>
        <span data-copy-status></span>
      </div>
    </div>`;
}

const input = (name) => document.querySelector(`[data-creatinine-input="${name}"]`);
const type = (name, value) => {
  input(name).value = value;
  input(name).dispatchEvent(new Event("input", { bubbles: true }));
};
const result = () => document.querySelector("[data-copy-text]").textContent;
const button = () => document.querySelector("[data-copy-trigger]");
const reason = () => document.querySelector("[data-creatinine-reason]").textContent;
const caution = () => document.querySelector("[data-creatinine-caution]").hidden;
const fieldError = (key) => document.querySelector(`[data-msg-key="${key}"][data-msg-kind="error"]`);

async function load() {
  // 読み込みのたびに DOM を作り直すので、モジュールも読み直す（IIFE は読み込み時に DOM を参照する）
  vi.resetModules();
  await import("../../app/static/js/form-messages.js");
  await import("../../app/static/js/creatinine-clearance.js");
}

beforeEach(() => {
  delete window.FormMessages;
});

afterEach(() => {
  document.body.innerHTML = "";
});

describe("creatinine clearance", () => {
  it("calculates the male value of the Cockcroft-Gault formula and shows it with the unit", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();

    type("creatinine", "1.0");

    expect(result()).toBe("41.67mL/min");
    expect(button().disabled).toBe(false);
  });

  it("multiplies the female value by 0.85", async () => {
    page({ sex: "女", age: "80", weight: "50.0" });
    await load();

    type("creatinine", "1.0");

    expect(result()).toBe("35.42mL/min");
  });

  it("recalculates without a button when a value changes", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();
    type("creatinine", "1.0");

    type("creatinine", "2.0");

    expect(result()).toBe("20.83mL/min");
  });

  it("accepts full-width digits", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();

    type("creatinine", "１．０");

    expect(result()).toBe("41.67mL/min");
  });

  it("rounds the exact decimal value, not a binary approximation", async () => {
    // (140 − 80) × 50.07 ÷ 72 = 41.725 を正しく切り上げて 41.73 にする（浮動小数点では 41.72 になりうる）
    page({ sex: "男", age: "80", weight: "50.07" });
    await load();

    type("creatinine", "1.0");

    expect(result()).toBe("41.73mL/min");
  });

  it("applies the 0.85 factor exactly for women", async () => {
    // 41.725 × 0.85 = 35.46625 → 35.47
    page({ sex: "女", age: "80", weight: "50.07" });
    await load();

    type("creatinine", "1.0");

    expect(result()).toBe("35.47mL/min");
  });

  it("accepts a number with the integer or the decimal part omitted", async () => {
    // (140 − 80) × 50.0 ÷ (72 × 0.5) = 83.333… → 83.33
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();

    type("creatinine", ".5");
    expect(result()).toBe("83.33mL/min");

    type("creatinine", "．５");
    expect(result()).toBe("83.33mL/min");

    type("creatinine", "1.");
    expect(result()).toBe("41.67mL/min");
  });

  it("rejects a lone decimal point as a field error", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();

    type("creatinine", ".");

    expect(fieldError("creatinine")).not.toBeNull();
    expect(result()).toBe("");
    expect(button().disabled).toBe(true);
  });

  it("shows the caution only below 0.6 mg/dL", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();

    type("creatinine", "0.59");
    expect(caution()).toBe(false);

    type("creatinine", "0.6");
    expect(caution()).toBe(true);
  });

  it("shows no result and a reason when the values are empty", async () => {
    page({ sex: "男", age: "80", weight: "" });
    await load();

    expect(result()).toBe("");
    expect(button().disabled).toBe(true);
    expect(reason()).not.toBe("");
  });

  it("marks a value that is not a number, and a value of zero or less, as a field error", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();

    type("creatinine", "abc");
    expect(fieldError("creatinine")).not.toBeNull();
    expect(button().disabled).toBe(true);
    expect(reason()).not.toBe("");

    type("creatinine", "0");
    expect(fieldError("creatinine")).not.toBeNull();

    type("weight", "-1");
    expect(fieldError("weight")).not.toBeNull();
    expect(result()).toBe("");
    expect(reason()).not.toBe("");
  });

  it("clears the field error once the value is valid", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();
    type("creatinine", "abc");

    type("creatinine", "1.0");

    expect(fieldError("creatinine")).toBeNull();
  });

  it("does not calculate when the sex is missing", async () => {
    page({ sex: "", age: "80", weight: "50.0" });
    await load();

    type("creatinine", "1.0");

    expect(result()).toBe("");
    expect(button().disabled).toBe(true);
    expect(reason()).not.toBe("");
  });

  it("does not calculate when the birth date is missing", async () => {
    page({ sex: "男", age: "", weight: "50.0" });
    await load();

    type("creatinine", "1.0");

    expect(result()).toBe("");
    expect(button().disabled).toBe(true);
    expect(reason()).not.toBe("");
  });

  it("hides the weight date when the weight is changed and shows it again when restored", async () => {
    page({ sex: "男", age: "80", initialWeight: "50.0", weight: "50.0" });
    await load();
    const field = document.querySelector('[data-key="weight"]');
    expect(document.querySelector("[data-weight-source]").hidden).toBe(false);

    type("weight", "51.0");
    expect(document.querySelector("[data-weight-source]").hidden).toBe(true);
    expect(field.classList.contains("imported")).toBe(false);

    type("weight", "50.0");
    expect(document.querySelector("[data-weight-source]").hidden).toBe(false);
    expect(field.classList.contains("imported")).toBe(true);
  });

  it("treats the same weight written differently as unchanged", async () => {
    page({ sex: "男", age: "80", initialWeight: "50.0", weight: "50.0" });
    await load();
    const source = () => document.querySelector("[data-weight-source]");

    type("weight", "50");
    expect(source().hidden).toBe(false);

    type("weight", "５０");
    expect(source().hidden).toBe(false);

    type("weight", "51");
    expect(source().hidden).toBe(true);
  });

  it("clears a shown copy status when the result changes", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();
    type("creatinine", "1.0");
    document.querySelector("[data-copy-status]").textContent = "クリップボードにコピーしました";

    type("creatinine", "2.0");

    expect(document.querySelector("[data-copy-status]").textContent).toBe("");
  });
});
