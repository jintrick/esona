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
      <p data-creatinine-reason></p>
      <div data-creatinine-caution hidden>注意</div>
      <div data-creatinine-process hidden><span data-calc-value="weight"></span><span data-calc-value="serum"></span><span data-calc-value="result"></span></div>
      <div class="copy-value" data-ui="copy_value" data-copy-panel>
        <label class="copy-value__field">
          <span class="copy-value__label">クレアチニンクリアランス</span>
          <output class="copy-value__value" data-copy-text data-unit="mL/min"><span class="with-unit"><span data-copy-value-number></span><span class="unit"></span></span></output>
        </label>
        <button type="button" class="copy-trigger" data-copy-trigger data-copy-label="クリップボードにコピー" disabled><span class="copy-trigger__label">クリップボードにコピー</span><span class="copy-trigger__measure" aria-hidden="true">✓ クリップボードにコピーしました</span></button>
        <span class="visually-hidden" data-copy-announcement role="status" aria-live="polite"></span>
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
const process = () => document.querySelector("[data-creatinine-process]");
const calcValue = (name) => document.querySelector(`[data-calc-value="${name}"]`).textContent;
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
  await import("../../app/static/js/calc-popup.js");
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
  it("opens the resident's form from a button on the page", async () => {
    page();
    document.querySelector("main").insertAdjacentHTML("afterbegin", '<button type="button" data-creatinine-open="1001">開く</button>');
    vi.resetModules();
    await import("../../app/static/js/form-messages.js");
    await import("../../app/static/js/dialog-content.js");
    await import("../../app/static/js/calc-popup.js");
    await import("../../app/static/js/creatinine-clearance.js");

    document.querySelector("[data-creatinine-open]").click();
    await vi.waitFor(() => expect(document.querySelector("dialog").open).toBe(true));

    expect(String(fetchMock.mock.calls[0][0])).toBe(`${POPUP_URL_PREFIX}1001`);
  });

  it("requests the form of the chosen resident and opens it without changing the page URL", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    const before = window.location.href;

    await load(PTID);

    expect(fetchMock).toHaveBeenCalledWith(`${POPUP_URL_PREFIX}${PTID}`, expect.anything());
    expect(document.getElementById("creatinine-clearance-dialog").open).toBe(true);
    expect(window.location.href).toBe(before);
  });

  it("opens the next resident in the same popup without showing the previous values, result or errors", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load(PTID);
    type("creatinine", "1.0");
    expect(result()).toBe("41.67mL/min");
    document.getElementById("creatinine-clearance-dialog").close();

    // 同じ DOM と読み込み済みのモジュールのまま、応答の断片だけを次の利用者に切り替えて開く
    fragmentOptions = { sex: "女", age: "80", weight: "60.0" };
    await window.CreatinineClearance.open(1002);

    expect(fetchMock).toHaveBeenLastCalledWith(`${POPUP_URL_PREFIX}1002`, expect.anything());
    expect(input("creatinine").value).toBe("");
    expect(result()).toBe("");
    expect(button().disabled).toBe(true);
    expect(process().hidden).toBe(true);
    expect(calcValue("result")).toBe("");
    expect(fieldError(SERUM_KEY)).toBeNull();
    expect(input("weight").value).toBe("60.0");

    type("creatinine", "2.0");

    expect(result()).toBe("21.25mL/min");
  });

  it("does not carry the previous resident's field error into the next popup", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load(PTID);
    type("creatinine", "0");
    expect(fieldError(SERUM_KEY)).not.toBeNull();
    document.getElementById("creatinine-clearance-dialog").close();

    fragmentOptions = { sex: "男", age: "80", weight: "50.0" };
    await window.CreatinineClearance.open(1002);

    expect(fieldError(SERUM_KEY)).toBeNull();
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
    await import("../../app/static/js/calc-popup.js");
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
    await import("../../app/static/js/calc-popup.js");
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

  it("restores the copy button when the calculation changes after success", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();
    type("creatinine", "1.0");
    vi.stubGlobal("isSecureContext", true);
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    const copyButton = button();
    copyButton.click();
    await vi.waitFor(() => expect(copyButton.querySelector(".copy-trigger__label").textContent).toBe("✓ クリップボードにコピーしました"));

    type("creatinine", "2.0");

    expect(copyButton.querySelector(".copy-trigger__label").textContent).toBe("クリップボードにコピー");
  });
});

describe("creatinine clearance process", () => {
  it("shows the entered values and the result in the process elements", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();

    type("creatinine", "1.0");

    expect(process().hidden).toBe(false);
    expect(calcValue("weight")).toBe("50.0");
    expect(calcValue("serum")).toBe("1.0");
    expect(calcValue("result")).toBe("41.67");
  });

  it("shows the same result for a woman, with the 0.85 factor applied", async () => {
    page({ sex: "女", age: "80", weight: "50.0" });
    await load();

    type("creatinine", "1.0");

    expect(calcValue("result")).toBe("35.42");
  });

  it("follows a changed value and shows full-width digits as half-width", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();
    type("creatinine", "１．０");
    expect(calcValue("serum")).toBe("1.0");

    type("weight", "４５");

    expect(calcValue("weight")).toBe("45");
    expect(calcValue("result")).toBe("37.5");
    expect(result()).toBe("37.5mL/min");
  });

  it("hides the process and clears its values when there is no result", async () => {
    page({ sex: "男", age: "80", weight: "50.0" });
    await load();
    type("creatinine", "1.0");
    type("creatinine", "");

    expect(process().hidden).toBe(true);
    expect(calcValue("result")).toBe("");
    expect(document.querySelector("[data-copy-text] .unit").textContent).toBe("");
    expect(button().disabled).toBe(true);
  });
});
