import { afterEach, beforeAll, describe, expect, it } from "vitest";

const STORAGE_KEY = "esona_floor_vitals_prefs";

beforeAll(async () => {
  await import("../../app/static/js/floor-vitals.js");
});

afterEach(() => {
  document.body.innerHTML = "";
  window.localStorage.clear();
});

function renderForm({ ward = "新館１Fフロア", format = "bath" } = {}) {
  document.body.innerHTML = `
    <form data-floor-vitals-form data-format-rules='${JSON.stringify({
      bath: { hasWeekdays: true, hasSpo2: false },
      daily: { hasWeekdays: false, hasSpo2: true },
      bp: { hasWeekdays: true, hasSpo2: true },
      vital: { hasWeekdays: false, hasSpo2: false },
    })}'>
      <input type="radio" name="ward" value="新館１Fフロア" ${ward === "新館１Fフロア" ? "checked" : ""}>
      <input type="radio" name="ward" value="２Fフロア" ${ward === "２Fフロア" ? "checked" : ""}>
      <input type="radio" name="format" value="bath" ${format === "bath" ? "checked" : ""}>
      <input type="radio" name="format" value="daily" ${format === "daily" ? "checked" : ""}>
      <input type="radio" name="format" value="bp" ${format === "bp" ? "checked" : ""}>
      <input type="radio" name="format" value="vital" ${format === "vital" ? "checked" : ""}>
      <div data-floor-vitals-weekdays>
        <input type="checkbox" name="weekdays" value="1">
        <input type="checkbox" name="weekdays" value="2">
        <input type="checkbox" name="weekdays" value="5">
      </div>
      <div data-floor-vitals-error hidden>曜日を1つ以上選んでください。</div>
      <div data-floor-vitals-spo2>
        <input type="checkbox" name="spo2" value="1">
      </div>
      <button type="submit">印刷する</button>
    </form>
  `;
  window.FloorVitals.initialize();
  return document.querySelector("[data-floor-vitals-form]");
}

describe("floor vitals form", () => {
  it("saves and restores weekdays and spo2 independently per ward and format pair", () => {
    const form = renderForm({ ward: "新館１Fフロア", format: "bp" });
    const tue = form.querySelector('input[name="weekdays"][value="2"]');
    const spo2 = form.querySelector('input[name="spo2"]');

    tue.checked = true;
    tue.dispatchEvent(new window.Event("change", { bubbles: true }));
    spo2.checked = true;
    spo2.dispatchEvent(new window.Event("change", { bubbles: true }));

    // 別のフロアへ切り替えると初期状態（未チェック）になり、元の組には影響しない
    const ward2 = form.querySelector('input[name="ward"][value="２Fフロア"]');
    ward2.checked = true;
    ward2.dispatchEvent(new window.Event("change", { bubbles: true }));
    expect(tue.checked).toBe(false);
    expect(spo2.checked).toBe(false);

    // 元の組に戻すと保存した選択が復元される
    const ward1 = form.querySelector('input[name="ward"][value="新館１Fフロア"]');
    ward1.checked = true;
    ward1.dispatchEvent(new window.Event("change", { bubbles: true }));
    expect(tue.checked).toBe(true);
    expect(spo2.checked).toBe(true);

    // 同じフロアでも別の形式へ切り替えると別の組として扱われる
    const bath = form.querySelector('input[name="format"][value="bath"]');
    bath.checked = true;
    bath.dispatchEvent(new window.Event("change", { bubbles: true }));
    expect(tue.checked).toBe(false);

    expect(JSON.parse(window.localStorage.getItem(STORAGE_KEY))).toEqual({
      "新館１Fフロア::bp": { weekdays: ["2"], spo2: true },
    });
  });

  it("blocks submit and shows error when weekdays are required but none are selected", () => {
    const form = renderForm({ ward: "新館１Fフロア", format: "bath" });
    const errorBox = form.querySelector("[data-floor-vitals-error]");

    const event = new window.Event("submit", { bubbles: true, cancelable: true });
    form.dispatchEvent(event);

    expect(event.defaultPrevented).toBe(true);
    expect(errorBox.hidden).toBe(false);

    // 曜日を選べばエラーが消えて送信できる
    const fri = form.querySelector('input[name="weekdays"][value="5"]');
    fri.checked = true;
    fri.dispatchEvent(new window.Event("change", { bubbles: true }));
    expect(errorBox.hidden).toBe(true);

    const okEvent = new window.Event("submit", { bubbles: true, cancelable: true });
    form.dispatchEvent(okEvent);
    expect(okEvent.defaultPrevented).toBe(false);
  });
});
