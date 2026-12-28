import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { formRows } from "./variable-rows.fixture.js";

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

describe("visit form opened from the calendar and from the full screen", () => {
  // 受診予定の形: 受診日あり（予定月は無効）・出発時間は保存済みの 09:00・予約時間は無効にならない定期の予約。
  const visitHtml = `
    <form data-save-form data-calendar-form>
      <input type="date" name="visit_date" value="2026-12-02">
      <input type="month" name="planned_month" value="2026-12" data-inactive-when="visit_date">
      <select name="departure_time" data-slots-rule='{"field":"transport","byValue":{},"default":["08:30","09:00"]}'>
        <option value="">--:--</option>
        <option value="08:30">8:30</option>
        <option value="09:00" selected>9:00</option>
      </select>
      <input type="radio" name="transport" value="自家用車" checked>
      <select name="appointment_time" data-inactive-when="schedule_type" data-inactive-values='["緊急"]'>
        <option value="">--:--</option>
        <option value="10:00" selected>10:00</option>
      </select>
      <input type="radio" name="schedule_type" value="定期" checked>
      <input type="radio" name="schedule_type" value="緊急">
      <button type="submit" data-save-button>保存する</button>
    </form>`;

  // 順番: "popup" は calendar.js と同じく、表示の初期化（SummaryForm）のあとに保存の基準（SaveForm）を取る。
  // "full" は form-page 側と同じく、保存の基準のあとに表示の初期化を行う。
  const orders = {
    popup: (root) => { window.SummaryForm.initialize(root); window.SaveForm.initialize(root); },
    full: (root) => { window.SaveForm.initialize(root); window.SummaryForm.initialize(root); },
  };

  function openVisit(order, html = visitHtml) {
    document.body.innerHTML = html;
    const form = document.querySelector("form");
    orders[order](document);
    return form;
  }

  function fire(element) {
    element.dispatchEvent(new Event("input", { bubbles: true }));
    element.dispatchEvent(new Event("change", { bubbles: true }));
  }

  beforeAll(async () => {
    await import("../../app/static/js/form.js");
  });

  it.each(["popup", "full"])("opens unchanged (%s) without warning and keeps the sent values", (order) => {
    const form = openVisit(order);
    expect(form.querySelector("[data-save-button]").disabled).toBe(true);
    expect(window.SaveForm.allowOutput(form)).toBe(true);
    expect(window.Toast.show).not.toHaveBeenCalled();
    const sent = Object.fromEntries(new window.FormData(form).entries());
    expect(sent).toEqual({
      visit_date: "2026-12-02",
      departure_time: "09:00",
      transport: "自家用車",
      appointment_time: "10:00",
      schedule_type: "定期",
    });
    expect(sent).not.toHaveProperty("planned_month");
  });

  it.each(["popup", "full"])("blocks output after a change and allows it after reverting (%s)", (order) => {
    const form = openVisit(order);
    const date = form.querySelector('[name="visit_date"]');
    date.value = "2026-12-03";
    fire(date);
    expect(form.querySelector("[data-save-button]").disabled).toBe(false);
    expect(window.SaveForm.allowOutput(form)).toBe(false);
    expect(window.Toast.show).toHaveBeenCalledOnce();
    date.value = "2026-12-02";
    fire(date);
    expect(window.SaveForm.allowOutput(form)).toBe(true);
  });

  it.each(["popup", "full"])("treats a changed departure time as a change (%s)", (order) => {
    const form = openVisit(order);
    const departure = form.querySelector('[name="departure_time"]');
    departure.value = "08:30";
    fire(departure);
    expect(window.SaveForm.allowOutput(form)).toBe(false);
  });

  it.each(["popup", "full"])("rejects output when a value restored before initialization differs (%s)", (order) => {
    document.body.innerHTML = visitHtml;
    const form = document.querySelector("form");
    form.querySelector('[name="visit_date"]').value = "2026-12-03";
    orders[order](document);
    expect(window.SaveForm.allowOutput(form)).toBe(false);
  });
});

describe("visit form with a saved time outside the choices or an urgent visit", () => {
  const orders = {
    popup: (root) => { window.SummaryForm.initialize(root); window.SaveForm.initialize(root); },
    full: (root) => { window.SaveForm.initialize(root); window.SummaryForm.initialize(root); },
  };
  const fire = (element) => {
    element.dispatchEvent(new Event("input", { bubbles: true }));
    element.dispatchEvent(new Event("change", { bubbles: true }));
  };
  const open = (order, html) => {
    document.body.innerHTML = html;
    const form = document.querySelector("form");
    orders[order](document);
    return form;
  };

  beforeAll(async () => {
    await import("../../app/static/js/form.js");
  });

  // 保存済みの出発時間 06:00 は、選択肢（08:30・09:00）に無い。ブラウザーは初期化の前に空欄を復元している。
  const outOfRangeHtml = `
    <form data-save-form data-calendar-form>
      <select name="departure_time" data-slots-rule='{"field":"transport","byValue":{},"default":["08:30","09:00"]}'>
        <option value="">--:--</option>
        <option value="08:30">8:30</option>
        <option value="09:00">9:00</option>
        <option value="06:00" selected>6:00</option>
      </select>
      <input type="radio" name="transport" value="自家用車" checked>
      <button type="submit" data-save-button>保存する</button>
    </form>`;

  it.each(["popup", "full"])("rejects output when a saved out-of-range time was restored as blank (%s)", (order) => {
    document.body.innerHTML = outOfRangeHtml;
    document.querySelector('[name="departure_time"]').value = "";
    const form = document.querySelector("form");
    orders[order](document);
    expect(window.SaveForm.allowOutput(form)).toBe(false);
    expect(window.Toast.show).toHaveBeenCalledOnce();
  });

  // 緊急の予定: 受診日があるので予定月は無効、緊急なので予約時間は無効。保存済みの予約時間は残っている。
  const urgentHtml = (visitDate) => `
    <form data-save-form data-calendar-form>
      <input type="date" name="visit_date" value="${visitDate}">
      <input type="month" name="planned_month" value="2026-12" data-inactive-when="visit_date">
      <input type="radio" name="transport" value="自家用車" checked>
      <input type="radio" name="schedule_type" value="定期">
      <input type="radio" name="schedule_type" value="緊急" checked>
      <select name="appointment_time" data-inactive-when="schedule_type" data-inactive-values='["緊急"]'>
        <option value="">--:--</option>
        <option value="10:00" selected>10:00</option>
      </select>
      <button type="submit" data-save-button>保存する</button>
    </form>`;

  it.each(["popup", "full"])("allows printing an urgent visit opened unchanged (%s)", (order) => {
    const form = open(order, urgentHtml("2026-12-02"));
    expect(form.querySelector("[data-save-button]").disabled).toBe(true);
    expect(window.SaveForm.allowOutput(form)).toBe(true);
    expect(window.Toast.show).not.toHaveBeenCalled();
  });

  it.each(["popup", "full"])("allows printing an urgent visit after a change is saved (%s)", (order) => {
    const form = open(order, urgentHtml("2026-12-02"));
    const date = form.querySelector('[name="visit_date"]');
    date.value = "2026-12-03";
    fire(date);
    expect(window.SaveForm.allowOutput(form)).toBe(false);
    // 保存したあとは、保存した値を既定値にして開き直す（保存後の画面と同じ）。
    const saved = open(order, urgentHtml("2026-12-03"));
    expect(window.SaveForm.allowOutput(saved)).toBe(true);
  });
});

describe("saved forms with variable rows", () => {
  beforeAll(async () => {
    await import("../../app/static/js/form-rows.js");
  });

  function rowForm(rows) {
    document.body.innerHTML = `<form data-save-form><input name="notes" value="original">${formRows("loans", rows)}
      <button type="submit" data-save-button>save</button></form>`;
    window.FormRows.initialize();
    window.SaveForm.initialize();
    return document.querySelector("form");
  }

  const remove = (form, index) => form.querySelectorAll("[data-row-remove]")[index].click();
  const add = (form) => form.querySelector("[data-row-add]").click();
  const type = (input, value) => {
    input.value = value;
    input.dispatchEvent(new Event("input", { bubbles: true }));
  };

  it.each([0, 1])("treats removing a written row (index %i) as a change", (index) => {
    const form = rowForm([{ item: "A" }, { item: "B" }]);
    remove(form, index);
    expect(window.SaveForm.changed(form)).toBe(true);
  });

  it("does not treat adding or removing blank rows as a change", () => {
    const form = rowForm([{ item: "A" }, {}]);
    add(form);
    expect(window.SaveForm.changed(form)).toBe(false);
    remove(form, 1);
    expect(window.SaveForm.changed(form)).toBe(false);
  });

  it("treats reordering rows as a change until the order is put back", () => {
    const form = rowForm([{ item: "A" }, { item: "B" }]);
    for (const row of form.querySelectorAll("li")) {
      row.insertAdjacentHTML("beforeend", '<button type="button" data-row-move="down">下へ</button>');
    }
    const button = form.querySelector("[data-save-button]");
    const moveFirstDown = () => form.querySelector("li [data-row-move]").click();
    moveFirstDown();
    expect(button.getAttribute("aria-disabled")).toBe("false");
    moveFirstDown();
    expect(button.getAttribute("aria-disabled")).toBe("true");
  });

  it("returns to the saved state when a removed row is restored", () => {
    const form = rowForm([{ item: "A" }, { item: "B" }]);
    form.querySelector("[data-form-rows]").setAttribute("data-row-restorable", "");
    let restore;
    form.addEventListener("row-removed", (event) => { restore = event.detail.restore; });
    const button = form.querySelector("[data-save-button]");
    remove(form, 0);
    expect(button.getAttribute("aria-disabled")).toBe("false");
    restore();
    expect(button.getAttribute("aria-disabled")).toBe("true");
  });

  it("follows what is written in an added row", () => {
    const form = rowForm([{ item: "A" }]);
    add(form);
    type(form.querySelector('[name="loans-1-item"]'), "B");
    expect(window.SaveForm.changed(form)).toBe(true);
    remove(form, 1);
    expect(window.SaveForm.changed(form)).toBe(false);
  });
});
