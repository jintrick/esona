import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// ポップアップ（app/templates/_creatinine_clearance_popup.html）と、読み込む計算の断片（app/templates/creatinine_clearance_form.html）と同じ構造。
// 断片は fetch で取得する。テストごとに、取得する断片の値を page() で決める。
const POPUP_URL_PREFIX = "/tools/creatinine-clearance/";
const PTID = 1001;
let fragmentOptions = {};
let fetchMock = null;

function fragment({ sex = "男", age = "80", initialWeight = "50.0", weight = "50.0", weightSource = true } = {}) {
  return `
    <h2 class="dialog__title">クレアチニンクリアランスの計算</h2>
    <div data-creatinine-clearance data-sex="${sex}" data-age="${age}" data-initial-weight="${initialWeight}">
      <div class="field-group" data-print-id="group-weight">
        <div class="form-field kind-text imported" data-key="creatinine-clearance-weight" data-print-id="weight" id="creatinine-clearance-weight">
          <label class="field-label" for="creatinine-clearance-weight-input">体重（kg）</label>
          <div class="form-field__controls">
            <input id="creatinine-clearance-weight-input" data-creatinine-input="weight" value="${weight}">
            ${weightSource ? '<span data-weight-source>測定日 2026/9/5</span>' : ""}
          </div>
        </div>
        <div class="field-group__messages"></div>
      </div>
      <div class="field-group" data-print-id="group-creatinine">
        <div class="form-field kind-text" data-key="creatinine-clearance-serum" data-print-id="creatinine" id="creatinine-clearance-serum">
          <label class="field-label" for="creatinine-clearance-serum-input">血清クレアチニン値（mg/dL）</label>
          <div class="form-field__controls">
            <input id="creatinine-clearance-serum-input" data-creatinine-input="creatinine" value="" autofocus>
          </div>
        </div>
        <div class="field-group__messages"></div>
      </div>
      <p data-creatinine-formula hidden></p>
      <p data-creatinine-reason></p>
      <div data-creatinine-caution hidden>注意</div>
      <p data-creatinine-process hidden></p>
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

// 利用者選択のページの中にあるポップアップの枠。fetch の応答は fragmentOptions から作る。
function page(options = {}) {
  fragmentOptions = options;
  document.body.innerHTML = `
    <main>
      <dialog id="creatinine-clearance-dialog" aria-label="クレアチニンクリアランスの計算">
        <form method="dialog" class="dialog__bar"><h2 data-dialog-title></h2><button type="submit">閉じる</button></form>
        <div class="dialog__content" id="creatinine-clearance-content" data-creatinine-url-prefix="${POPUP_URL_PREFIX}"></div>
      </dialog>
    </main>`;
  const dialog = document.getElementById("creatinine-clearance-dialog");
  dialog.showModal = vi.fn(() => dialog.setAttribute("open", ""));
  dialog.close = vi.fn(() => dialog.removeAttribute("open"));
  fetchMock = vi.fn(async () => ({ ok: true, status: 200, text: async () => fragment(fragmentOptions) }));
  vi.stubGlobal("fetch", fetchMock);
}

const input = (name) => document.querySelector(`[data-creatinine-input="${name}"]`);
const type = (name, value) => {
  input(name).value = value;
  input(name).dispatchEvent(new Event("input", { bubbles: true }));
};
const result = () => document.querySelector("[data-copy-text]").textContent;
const button = () => document.querySelector("[data-copy-trigger]");
const formula = () => document.querySelector("[data-creatinine-formula]");
const process = () => document.querySelector("[data-creatinine-process]");
const reason = () => document.querySelector("[data-creatinine-reason]").textContent;
const caution = () => document.querySelector("[data-creatinine-caution]").hidden;
const fieldError = (key) => document.querySelector(`[data-msg-key="${key}"][data-msg-kind="error"]`);
const WEIGHT_KEY = "creatinine-clearance-weight";
const SERUM_KEY = "creatinine-clearance-serum";

// 計算の断片を、利用者の ptid で開く。読み込むたびにモジュールも読み直す（同じ DOM に対する二重の登録を防ぐ）。
async function load(ptid = PTID) {
  vi.resetModules();
  await import("../../app/static/js/form-messages.js");
  await import("../../app/static/js/dialog-content.js");
  await import("../../app/static/js/creatinine-clearance.js");
  await window.CreatinineClearance.open(ptid);
}

beforeEach(() => {
  // jsdom は dialog の開閉を持たないため、属性だけで開閉する
  const { HTMLDialogElement } = window;
  if (!HTMLDialogElement.prototype.showModal) {
    HTMLDialogElement.prototype.showModal = function showModal() { this.setAttribute("open", ""); };
    HTMLDialogElement.prototype.close = function close() { this.removeAttribute("open"); };
  }
  delete window.FormMessages;
  delete window.DialogContent;
  delete window.CreatinineClearance;
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("creatinine clearance popup", () => {
  it("requests the form of the chosen resident and opens it without changing the page URL", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    const before = window.location.href;

    await load(PTID);

    expect(fetchMock).toHaveBeenCalledWith(`${POPUP_URL_PREFIX}${PTID}`, expect.anything());
    expect(document.getElementById("creatinine-clearance-dialog").open).toBe(true);
    expect(window.location.href).toBe(before);
  });

  it("puts the cursor in the serum creatinine field when opened", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });

    await load();

    expect(document.activeElement).toBe(input("creatinine"));
  });

  it("does not keep the values and the result of the resident shown before", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();
    type("creatinine", "1.0");
    expect(result()).toBe("41.67mL/min");
    document.getElementById("creatinine-clearance-dialog").close();

    page({ sex: "女", age: "80", weight: "50.0" });
    await load(1002);

    expect(input("creatinine").value).toBe("");
    expect(result()).toBe("");
    expect(button().disabled).toBe(true);
  });

  it("ignores another resident while the form is still loading", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    let release;
    fetchMock.mockImplementationOnce(() => new Promise((resolve) => {
      release = () => resolve({ ok: true, status: 200, text: async () => fragment(fragmentOptions) });
    }));
    vi.resetModules();
    await import("../../app/static/js/form-messages.js");
    await import("../../app/static/js/dialog-content.js");
    await import("../../app/static/js/creatinine-clearance.js");

    const first = window.CreatinineClearance.open(PTID);
    await window.CreatinineClearance.open(1002);
    release();
    await first;

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith(`${POPUP_URL_PREFIX}${PTID}`, expect.anything());
  });

  it("shows a failed read as the message only, with no input and no result", async () => {
    page({});
    fetchMock.mockImplementationOnce(async () => ({
      ok: false, status: 503, text: async () => "i-MEDIC の値を読み込めませんでした。",
    }));

    await load();

    expect(document.querySelector("[data-copy-text]")).toBeNull();
    expect(document.querySelector("[data-creatinine-input]")).toBeNull();
    expect(document.querySelector(".dialog__content").textContent.trim()).not.toBe("");
  });

  it("copies the shown result from inside the popup", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    vi.stubGlobal("isSecureContext", true);
    const writeText = vi.fn(async () => {});
    Object.defineProperty(window.navigator, "clipboard", { value: { writeText }, configurable: true });
    vi.resetModules();
    await import("../../app/static/js/form-messages.js");
    await import("../../app/static/js/dialog-content.js");
    await import("../../app/static/js/clipboard.js");
    await import("../../app/static/js/creatinine-clearance.js");
    await window.CreatinineClearance.open(PTID);

    type("creatinine", "1.0");
    button().click();
    await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith("41.67mL/min"));
  });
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

    expect(fieldError(SERUM_KEY)).not.toBeNull();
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
    expect(fieldError(SERUM_KEY)).not.toBeNull();
    expect(button().disabled).toBe(true);
    expect(reason()).not.toBe("");

    type("creatinine", "0");
    expect(fieldError(SERUM_KEY)).not.toBeNull();

    type("weight", "-1");
    expect(fieldError(WEIGHT_KEY)).not.toBeNull();
    expect(result()).toBe("");
    expect(reason()).not.toBe("");
  });

  it("clears the field error once the value is valid", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();
    type("creatinine", "abc");

    type("creatinine", "1.0");

    expect(fieldError(SERUM_KEY)).toBeNull();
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
    const field = document.querySelector(`[data-key="${WEIGHT_KEY}"]`);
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

describe("creatinine clearance process", () => {
  it("shows the male formula when the popup opens, and the female formula with the 0.85 factor", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();
    expect(formula().hidden).toBe(false);
    expect(formula().textContent).not.toContain("0.85");

    page({ sex: "女", age: "80", weight: "50.0" });
    await load();
    expect(formula().textContent).toContain("0.85");
  });

  it("shows no formula when the sex is missing", async () => {
    page({ sex: "", age: "80", weight: "50.0" });
    await load();

    expect(formula().hidden).toBe(true);
  });

  it("shows the male process with the entered values and the result", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();

    type("creatinine", "1.0");

    expect(process().hidden).toBe(false);
    expect(process().textContent).toBe("(140 − 80) × 50.0 ÷ (72 × 1.0) = 41.67");
  });

  it("shows the female process with the 0.85 factor and the result", async () => {
    page({ sex: "女", age: "80", weight: "50.0" });
    await load();

    type("creatinine", "1.0");

    expect(process().textContent).toBe("(140 − 80) × 50.0 ÷ (72 × 1.0) × 0.85 = 35.42");
  });

  it("follows a changed value and shows full-width digits as half-width", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();
    type("creatinine", "１．０");
    expect(process().textContent).toContain("(72 × 1.0)");

    type("weight", "４５");

    expect(process().textContent).toBe("(140 − 80) × 45 ÷ (72 × 1.0) = 37.5");
    expect(result()).toBe("37.5mL/min");
  });

  it("shows no process when there is no result", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();
    type("creatinine", "1.0");
    type("creatinine", "");

    expect(process().hidden).toBe(true);
    expect(process().textContent).toBe("");
  });
});
