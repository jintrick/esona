import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// BMI の計算のポップアップ（app/templates/_bmi_popup.html）と、読み込む計算の断片（app/templates/bmi_form.html）の振る舞いを、最小の断片で確かめる。
const POPUP_URL_PREFIX = "/tools/bmi/";
const PTID = 1001;
let fragmentOptions = {};
let fetchMock = null;

function fragment({ weight = "50.0", height = "150.0", initialWeight = "50.0", initialHeight = "150.0" } = {}) {
  return `
    <h2 class="dialog__title">BMIの計算</h2>
    <div data-bmi data-initial-weight="${initialWeight}" data-initial-height="${initialHeight}">
      <div class="field-group">
        <div class="form-field kind-text imported" data-key="bmi-weight" id="bmi-weight">
          <label class="field-label" for="bmi-weight-input">体重</label>
          <div class="form-field__controls">
            <input id="bmi-weight-input" data-calc-input="weight" value="${weight}">
            <span data-weight-source>測定日 2026/8/1</span>
          </div>
        </div>
        <div class="field-group__messages"></div>
      </div>
      <div class="field-group">
        <div class="form-field kind-text imported" data-key="bmi-height" id="bmi-height">
          <label class="field-label" for="bmi-height-input">身長</label>
          <div class="form-field__controls">
            <input id="bmi-height-input" data-calc-input="height" value="${height}">
            <span data-height-source>測定日 2025/4/2</span>
          </div>
        </div>
        <div class="field-group__messages"></div>
      </div>
      <p data-calc-reason></p>
      <div data-calc-process hidden>
        <span data-calc-value="weight"></span><span data-calc-value="height_m"></span><span data-calc-value="height_m"></span><span data-calc-value="result"></span>
      </div>
      <div class="copy-value" data-ui="copy_value" data-copy-panel>
        <label class="copy-value__field">
          <span class="copy-value__label">BMI</span>
          <output class="copy-value__value" data-copy-text data-unit=""><span class="with-unit"><span data-copy-value-number></span><span class="unit"></span></span></output>
        </label>
        <button type="button" class="copy-trigger" data-copy-trigger data-copy-label="クリップボードにコピー" disabled><span class="copy-trigger__label">クリップボードにコピー</span><span class="copy-trigger__measure" aria-hidden="true">✓ クリップボードにコピーしました</span></button>
        <span class="visually-hidden" data-copy-announcement role="status" aria-live="polite"></span>
      </div>
    </div>`;
}

// 利用者の断片を開く枠。fetch の応答は fragmentOptions から作る。
function page(options = {}) {
  fragmentOptions = options;
  document.body.innerHTML = `
    <main>
      <dialog id="bmi-dialog" aria-label="BMIの計算">
        <form method="dialog" class="dialog__bar"><h2 data-dialog-title></h2><button type="submit">閉じる</button></form>
        <div class="dialog__content" id="bmi-content" data-bmi-url-prefix="${POPUP_URL_PREFIX}"></div>
      </dialog>
    </main>`;
  const dialog = document.getElementById("bmi-dialog");
  dialog.showModal = vi.fn(() => dialog.setAttribute("open", ""));
  dialog.close = vi.fn(() => dialog.removeAttribute("open"));
  fetchMock = vi.fn(async () => ({ ok: true, status: 200, text: async () => fragment(fragmentOptions) }));
  vi.stubGlobal("fetch", fetchMock);
}

const input = (name) => document.querySelector(`[data-calc-input="${name}"]`);
const type = (name, value) => {
  input(name).value = value;
  input(name).dispatchEvent(new Event("input", { bubbles: true }));
};
const result = () => document.querySelector("[data-copy-value-number]").textContent;
const button = () => document.querySelector("[data-copy-trigger]");
const process = () => document.querySelector("[data-calc-process]");
const calcValues = (name) => [...document.querySelectorAll(`[data-calc-value="${name}"]`)].map((el) => el.textContent);
const fieldError = (key) => document.querySelector(`[data-msg-key="${key}"][data-msg-kind="error"]`);
const reason = () => document.querySelector("[data-calc-reason]").textContent;
const sourceHidden = (name) => document.querySelector(`[data-${name}-source]`).hidden;

// 計算の断片を、利用者の ptid で開く。読み込むたびにモジュールも読み直す（同じ DOM に対する二重の登録を防ぐ）。
async function load(ptid = PTID) {
  vi.resetModules();
  await import("../../app/static/js/form-messages.js");
  await import("../../app/static/js/dialog-content.js");
  await import("../../app/static/js/calc-popup.js");
  await import("../../app/static/js/bmi.js");
  await window.Bmi.open(ptid);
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
  delete window.CalcPopup;
  delete window.Bmi;
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("BMI popup", () => {
  it("opens the resident's form from a button on the page", async () => {
    page();
    document.querySelector("main").insertAdjacentHTML("afterbegin", '<button type="button" data-bmi-open="1001">開く</button>');
    vi.resetModules();
    await import("../../app/static/js/form-messages.js");
    await import("../../app/static/js/dialog-content.js");
    await import("../../app/static/js/calc-popup.js");
    await import("../../app/static/js/bmi.js");

    document.querySelector("[data-bmi-open]").click();
    await vi.waitFor(() => expect(document.querySelector("dialog").open).toBe(true));

    expect(String(fetchMock.mock.calls[0][0])).toBe(`${POPUP_URL_PREFIX}1001`);
  });

  it("opens the form of the chosen resident with the values in place", async () => {
    page({ weight: "50.0", height: "150.0" });

    await load(PTID);

    expect(fetchMock).toHaveBeenCalledWith(`${POPUP_URL_PREFIX}${PTID}`, expect.anything());
    expect(document.getElementById("bmi-dialog").open).toBe(true);
    expect(input("weight").value).toBe("50.0");
    expect(input("height").value).toBe("150.0");
  });

  it("calculates the BMI to one decimal place and shows the process with the height in metres", async () => {
    page({ weight: "50.0", height: "150.0" });
    await load();

    expect(result()).toBe("22.2");
    expect(process().hidden).toBe(false);
    expect(calcValues("weight")).toEqual(["50.0"]);
    expect(calcValues("height_m")).toEqual(["1.5", "1.5"]);
    expect(calcValues("result")).toEqual(["22.2"]);
  });

  it("rounds half up at the first decimal place and drops a trailing zero", async () => {
    page({ weight: "88.2", height: "200.0" });
    await load();
    expect(result()).toBe("22.1");

    type("weight", "88");
    type("height", "200");
    expect(result()).toBe("22");
  });

  it("accepts full-width digits", async () => {
    page({ weight: "50.0", height: "150.0" });
    await load();

    type("weight", "５０");
    type("height", "１５０．０");

    expect(result()).toBe("22.2");
  });

  it("shows no result and no copy when the height is empty or not a number, and marks the height", async () => {
    page({ weight: "50.0", height: "150.0" });
    await load();

    type("height", "");
    expect(result()).toBe("");
    expect(button().disabled).toBe(true);
    expect(reason()).not.toBe("");
    expect(process().hidden).toBe(true);

    type("height", "150.0");
    expect(button().disabled).toBe(false);

    type("height", "abc");
    expect(result()).toBe("");
    expect(button().disabled).toBe(true);
    expect(fieldError("bmi-height")).not.toBeNull();
  });

  it("shows no result and no copy when the weight is zero, with a valid height, and marks the weight", async () => {
    page({ weight: "50.0", height: "150.0" });
    await load();
    type("height", "150.0");

    type("weight", "0");

    expect(result()).toBe("");
    expect(button().disabled).toBe(true);
    expect(fieldError("bmi-weight")).not.toBeNull();
  });

  it("shows no result and no copy when the height is zero, with a valid weight, and marks the height", async () => {
    page({ weight: "50.0", height: "150.0" });
    await load();
    type("weight", "50.0");

    type("height", "0");

    expect(result()).toBe("");
    expect(button().disabled).toBe(true);
    expect(fieldError("bmi-height")).not.toBeNull();
  });

  it("recalculates the process and the result when a value changes", async () => {
    page({ weight: "50.0", height: "150.0" });
    await load();

    type("weight", "60");

    expect(result()).toBe("26.7");
    expect(calcValues("weight")).toEqual(["60"]);
    expect(calcValues("result")).toEqual(["26.7"]);
  });

  it("hides a measured date when its value changes and shows it again when the value is restored", async () => {
    page({ weight: "50.0", height: "150.0" });
    await load();
    expect(sourceHidden("height")).toBe(false);

    type("height", "151");
    expect(sourceHidden("height")).toBe(true);
    expect(sourceHidden("weight")).toBe(false);

    type("height", "150.0");
    expect(sourceHidden("height")).toBe(false);
  });

  it("moves the cursor to the empty field, or to the copy button when both values are present", async () => {
    page({ weight: "50.0", height: "" });
    await load();
    expect(document.activeElement).toBe(input("height"));

    page({ weight: "", height: "150.0" });
    await load();
    expect(document.activeElement).toBe(input("weight"));

    page({ weight: "50.0", height: "150.0" });
    await load();
    expect(document.activeElement).toBe(button());
  });

  it("copies the shown result from inside the popup", async () => {
    page({ weight: "50.0", height: "150.0" });
    vi.stubGlobal("isSecureContext", true);
    const writeText = vi.fn(async () => {});
    Object.defineProperty(window.navigator, "clipboard", { value: { writeText }, configurable: true });
    vi.resetModules();
    await import("../../app/static/js/form-messages.js");
    await import("../../app/static/js/dialog-content.js");
    await import("../../app/static/js/clipboard.js");
    await import("../../app/static/js/calc-popup.js");
    await import("../../app/static/js/bmi.js");
    await window.Bmi.open(PTID);

    button().click();

    await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith("22.2"));
  });

  it("does not keep the previous resident's values and result", async () => {
    page({ weight: "50.0", height: "150.0" });
    await load();
    type("weight", "60");
    document.getElementById("bmi-dialog").close();

    fragmentOptions = { weight: "70.0", height: "160.0", initialWeight: "70.0", initialHeight: "160.0" };
    await window.Bmi.open(1002);

    expect(input("weight").value).toBe("70.0");
    expect(result()).toBe("27.3");
  });
});
