import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function loadCalendarScript() {
  vi.resetModules();
  // calendar.js は、断片の読み込みと表示を共有の dialog-content.js（base.html が先に読み込む）に任せる。
  await import("../../app/static/js/dialog-content.js");
  await import("../../app/static/js/data-table.js");
  await import("../../app/static/js/record-actions.js");
  await import("../../app/static/js/save-form.js");
  await import("../../app/static/js/calendar.js");
}

async function loadWizardScript() {
  vi.resetModules();
  await import("../../app/static/js/save-form.js");
  await import("../../app/static/js/wizard.js");
}

async function loadFormScript() {
  vi.resetModules();
  await import("../../app/static/js/form.js");
  if (document.readyState === "loading") {
    document.dispatchEvent(new Event("DOMContentLoaded", { bubbles: true }));
  }
}

function calendarPage() {
  document.body.innerHTML = `
    <main data-calendar data-view-url="/calendars/visits/month" data-view-param="month" data-new-url="/calendars/visits/new">
      <button data-calendar-create data-date="2026-11-25">追加</button>
      <h2 data-calendar-view-label>2026年11月</h2>
      <div id="calendar-grid"><div class="calendar" data-view-value="2026-11" data-view-prev="2026-10" data-view-next="2026-12"></div></div>
      <dialog id="calendar-dialog"><form method="dialog"><h2 data-dialog-title></h2><div data-dialog-info></div><div data-dialog-actions></div><button type="submit">閉じる</button></form><div class="dialog__content" id="calendar-dialog-content"></div></dialog>
    </main>`;
  const dialog = document.getElementById("calendar-dialog");
  dialog.showModal = vi.fn(() => dialog.setAttribute("open", ""));
  dialog.close = vi.fn(() => dialog.removeAttribute("open"));
  return dialog;
}

function setFrameBody(frame, html) {
  const doc = frame.contentDocument;
  const root = doc.documentElement || doc.appendChild(doc.createElement("html"));
  const body = doc.body || root.appendChild(doc.createElement("body"));
  body.innerHTML = html;
}

describe("calendar dialog", () => {
  it("keeps server-approved transport groups and actions visible on the rendered page", async () => {
    document.body.innerHTML = `
      <form data-save-form data-calendar-form data-wizard>
        <div class="field-group" data-visible-when='{"admission_transport":["公用車"]}' data-server-visible>
          <input name="pickup_destination">
        </div>
        <div class="field-group" data-visible-when='{"discharge_transport":["公用車"]}' data-server-visible>
          <input name="dropoff_destination">
        </div>
        <button type="button" data-visible-when='{"admission_transport":["公用車"],"discharge_transport":["公用車"]}' data-server-visible>
          迎えの内容を送りへ写す
        </button>
      </form>`;

    await loadFormScript();

    expect(document.querySelector('[name="pickup_destination"]').closest(".field-group").hidden).toBe(false);
    expect(document.querySelector('[name="dropoff_destination"]').closest(".field-group").hidden).toBe(false);
    expect(document.querySelector("button[data-visible-when]").hidden).toBe(false);
  });

  it("opens the linked admission form from its read-only calendar", async () => {
    document.body.innerHTML = `
      <main data-calendar data-view-url="/calendars/admissions/month" data-view-param="month">
        <div class="calendar-toolbar__view">
          <button data-calendar-view="2026-10" data-calendar-step="prev" aria-label="前月を表示">前月</button>
          <h2 data-calendar-view-label>2026年11月</h2>
          <button data-calendar-view="2026-12" data-calendar-step="next" aria-label="翌月を表示">翌月</button>
        </div>
        <div id="calendar-grid">
          <div class="calendar" data-view-value="2026-11" data-view-prev="2026-10" data-view-next="2026-12">
            <a class="calendar-entry__label" href="/calendars/admissions/records/421/99001" data-calendar-edit>[S] 居室 架空利用者</a>
          </div>
        </div>
        <dialog id="calendar-dialog"><form method="dialog"><h2 data-dialog-title></h2><div data-dialog-info></div><div data-dialog-actions></div><button type="submit">閉じる</button></form><div class="dialog__content" id="calendar-dialog-content"></div></dialog>
      </main>`;
    const dialog = document.getElementById("calendar-dialog");
    dialog.showModal = vi.fn(() => dialog.setAttribute("open", ""));
    dialog.close = vi.fn(() => dialog.removeAttribute("open"));
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        text: async () => '<div class="calendar" data-view-value="2026-12" data-view-label="2026年12月" data-view-prev="2026-11" data-view-next="2027-01"><a class="calendar-entry__label" href="/calendars/admissions/records/421/99001" data-calendar-edit>[S] 居室 架空利用者</a></div>',
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        text: async () => '<form data-save-form data-calendar-form action="/calendars/admissions/records/421/99001?calendar_dialog=1"><input name="notes"></form>',
      });
    vi.stubGlobal("fetch", fetchMock);
    await loadCalendarScript();

    document.querySelector('[aria-label="翌月を表示"]').click();
    await vi.waitFor(() => expect(document.querySelector("[data-calendar-view-label]").textContent).toBe("2026年12月"));
    document.querySelector(".calendar-entry__label").click();
    await vi.waitFor(() => expect(document.querySelector("#calendar-dialog").open).toBe(true));

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(String(fetchMock.mock.calls[1][0])).toContain("/calendars/admissions/records/421/99001?calendar_dialog=1");
    expect(document.querySelector("#calendar-dialog [name=notes]")).not.toBeNull();
  });

  it("keeps the open dialog and validation form after a 422 response", async () => {
    const dialog = calendarPage();
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
        <form data-save-form data-calendar-form action="/visit/421?calendar_dialog=1">
          <input name="visit_date" value=""><button type="submit">保存する</button>
        </form>` })
      .mockResolvedValueOnce({ ok: false, status: 422, text: async () => `
        <form data-save-form data-calendar-form action="/visit/421?calendar_dialog=1">
          <p data-validation-error>受診日を確認してください。</p>
          <input name="visit_date" value=""><button type="submit">保存する</button>
        </form>` }));

    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.open).toBe(true));
    const form = dialog.querySelector("form[data-calendar-form]");
    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));

    await vi.waitFor(() => expect(dialog.querySelector("[data-validation-error]")).not.toBeNull());
    expect(dialog.open).toBe(true);
    expect(dialog.showModal).toHaveBeenCalledOnce();
    expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull();
  });

  it("keeps the draft and provides a link to the current record after a rejected delete", async () => {
    const dialog = calendarPage();
    const editUrl = "/visit/421/501";
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
        <form data-save-form data-calendar-form action="${editUrl}?calendar_dialog=1">
          <input name="_save_version" type="hidden" value="15"><input name="notes">
          <button type="button" data-calendar-delete="/calendars/visits/documents/501/delete">削除する</button>
        </form>` })
      .mockResolvedValueOnce({ ok: false, status: 409, headers: new globalThis.Headers({ "X-Save-Conflict": "1" }),
        text: async () => `<div data-ui="save_conflict"><a href="${editUrl}" target="_blank">最新の内容を開く</a></div>` });
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("confirm", vi.fn(() => true));
    await loadCalendarScript();

    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("[data-calendar-delete]")).not.toBeNull());
    dialog.querySelector('[name="notes"]').value = "入力途中の備考";
    dialog.querySelector("[data-calendar-delete]").click();

    await vi.waitFor(() => expect(dialog.querySelector("a")?.getAttribute("href")).toBe(editUrl));
    expect(fetchMock.mock.calls[1][1].body.get("_save_version")).toBe("15");
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector('[name="notes"]').value).toBe("入力途中の備考");
  });

  it("shows the save-conflict guidance inside the dialog and keeps the entered input", async () => {
    const dialog = calendarPage();
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
        <form data-save-form data-calendar-form action="/admission/421?calendar_dialog=1">
          <input name="notes" value=""><button type="submit">保存する</button>
        </form>` })
      .mockResolvedValueOnce({ ok: false, status: 409, headers: new globalThis.Headers({ "X-Save-Conflict": "1" }),
        text: async () => `<div data-ui="save_conflict"><a href="/admission/421/900" target="_blank">最新の内容を別タブで開く</a></div>
        <form data-save-form data-calendar-form action="/admission/421?calendar_dialog=1">
          <input name="notes" value="入力した備考"><button type="submit">保存する</button>
        </form>` });
    vi.stubGlobal("fetch", fetchMock);
    await loadCalendarScript();

    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());
    dialog.querySelector('[name="notes"]').value = "入力した備考";
    dialog.querySelector("form[data-calendar-form]").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));

    await vi.waitFor(() => expect(dialog.querySelector('[data-ui="save_conflict"] a')?.getAttribute("href")).toBe("/admission/421/900"));
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector('[name="notes"]').value).toBe("入力した備考");
  });

  it("includes the clicked action when the calendar disables its submitter", async () => {
    const dialog = calendarPage();
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
        <form data-save-form data-calendar-form action="/visit/421?calendar_dialog=1">
          <input name="notes" value="">
          <button type="submit" name="_wizard_action" value="back">戻る</button>
        </form>` })
      .mockResolvedValueOnce({ ok: false, status: 500, text: async () => "再試行してください" });
    vi.stubGlobal("fetch", fetchMock);
    await loadCalendarScript();

    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());
    const form = dialog.querySelector("form[data-calendar-form]");
    const submitter = form.querySelector('button[name="_wizard_action"]');
    const notes = form.querySelector('[name="notes"]');
    notes.value = "変更した入力";
    notes.dispatchEvent(new Event("input", { bubbles: true }));
    expect(submitter.disabled).toBe(false);

    const submitEvent = new Event("submit", { bubbles: true, cancelable: true });
    Object.defineProperty(submitEvent, "submitter", { value: submitter });
    form.dispatchEvent(submitEvent);

    await vi.waitFor(() => expect(form.querySelector("[data-calendar-error]")).not.toBeNull());
    expect(fetchMock.mock.calls[1][1].body.get("_wizard_action")).toBe("back");
  });

  it("keeps the dialog open when its close request is cancelled", async () => {
    const dialog = calendarPage();
    dialog.querySelector("#calendar-dialog-content").innerHTML = `
      <form data-save-form data-wizard data-calendar-form data-wizard-persisted-dirty>
        <button type="button" data-confirm-moves-focus>別のフォーカス先</button>
        <button type="button" data-dialog-close>閉じる</button>
      </form>`;
    const closeButton = dialog.querySelector("[data-dialog-close]");
    const otherFocusTarget = dialog.querySelector("[data-confirm-moves-focus]");
    vi.stubGlobal("confirm", vi.fn(() => {
      otherFocusTarget.focus();
      return false;
    }));
    await loadWizardScript();
    window.FormWizard.initialize(dialog);
    await loadCalendarScript();
    window.FormWizard.guardDialog(dialog);
    dialog.showModal();

    closeButton.focus();
    closeButton.click();

    expect(dialog.open).toBe(true);
    expect(document.activeElement).toBe(closeButton);
  });

  it("keeps page navigation in the dialog and refreshes the calendar after confirmation", async () => {
    const dialog = calendarPage();
    const nextUrl = "/visit/421?calendar_dialog=1&wizard_id=wizard-1";
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: true, status: 200,
        text: async () => '<div class="calendar-dialog__form"><form data-save-form data-wizard data-calendar-form action="/visit/421?calendar_dialog=1"><input name="transport"><button type="submit">次へ</button></form></div>',
      })
      .mockResolvedValueOnce({
        ok: true, status: 200,
        text: async () => JSON.stringify({ next_url: nextUrl }),
      })
      .mockResolvedValueOnce({
        ok: true, status: 200,
        text: async () => `<div class="calendar-dialog__form"><form data-save-form data-wizard data-calendar-form action="${nextUrl}"><input name="pickup"><button type="submit">次へ</button></form></div>`,
      })
      .mockResolvedValueOnce({
        ok: true, status: 200,
        text: async () => JSON.stringify({ summary_id: 501, edit_url: "/visit/421/501" }),
      })
      .mockResolvedValueOnce({
        ok: true, status: 200,
        text: async () => '<div class="calendar-dialog__form"><form data-save-form data-wizard data-calendar-form><div data-review></div><button type="submit">確定して保存する</button></form></div>',
      })
      .mockResolvedValueOnce({
        ok: true, status: 200,
        text: async () => '<div class="calendar" data-view-value="2026-11" data-view-prev="2026-10" data-view-next="2026-12"></div>',
      });
    vi.stubGlobal("fetch", fetchMock);

    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());
    dialog.querySelector("form[data-calendar-form]").dispatchEvent(new Event("submit", {
      bubbles: true, cancelable: true,
    }));
    await vi.waitFor(() => expect(dialog.querySelector("[name=pickup]")).not.toBeNull());
    expect(String(fetchMock.mock.calls[2][0])).toContain(nextUrl);
    expect(fetchMock).toHaveBeenCalledTimes(3);

    dialog.querySelector("form[data-calendar-form]").dispatchEvent(new Event("submit", {
      bubbles: true, cancelable: true,
    }));
    await vi.waitFor(() => expect(dialog.querySelector("[data-review]")).not.toBeNull());
    expect(String(fetchMock.mock.calls[4][0])).toContain("/visit/421/501?calendar_dialog=1");
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(6));
    expect(String(fetchMock.mock.calls[5][0])).toContain("/calendars/visits/month?month=2026-11");
    expect(dialog.open).toBe(true);
  });

  it("keeps entered values and allows retry after network and server failures", async () => {
    const dialog = calendarPage();
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
        <form data-save-form data-calendar-form action="/visit/421?calendar_dialog=1">
          <input name="notes" value=""><button type="submit">保存する</button>
        </form>` })
      .mockRejectedValueOnce(new TypeError("ネットワークエラー"))
      .mockResolvedValueOnce({ ok: false, status: 500, text: async () => "サーバーエラー" });
    vi.stubGlobal("fetch", fetchMock);

    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());
    const form = dialog.querySelector("form[data-calendar-form]");
    const notes = form.querySelector('[name="notes"]');
    notes.value = "保存したい入力";

    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(form.querySelector("[data-calendar-error]")?.textContent).toBe("ネットワークエラー"));
    expect(dialog.querySelector("form[data-calendar-form]")).toBe(form);
    expect(notes.value).toBe("保存したい入力");
    expect(form.querySelector('button[type="submit"]').disabled).toBe(false);

    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(form.querySelector("[data-calendar-error]")?.textContent).toBe("サーバーエラー"));
    expect(dialog.querySelector("form[data-calendar-form]")).toBe(form);
    expect(notes.value).toBe("保存したい入力");
    expect(form.querySelector('button[type="submit"]').disabled).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("enables save after a change and disables it again when the value is restored", async () => {
    const dialog = calendarPage();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
      <form data-save-form data-calendar-form action="/visit/421/501?calendar_dialog=1">
        <input name="hospital" value="見本病院">
        <button type="submit" data-save-button>保存する</button>
        <button type="button" data-calendar-print="/visit/421/501/print">印刷する</button>
      </form>` }));
    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());
    const form = dialog.querySelector("form[data-calendar-form]");
    const save = form.querySelector('button[type="submit"]');
    const print = form.querySelector("[data-calendar-print]");

    expect(save.disabled).toBe(true);
    expect(print.disabled).toBe(false);

    const hospital = form.querySelector('[name="hospital"]');
    hospital.value = "別の病院";
    hospital.dispatchEvent(new Event("input", { bubbles: true }));
    expect(save.disabled).toBe(false);
    expect(print.disabled).toBe(false);

    hospital.value = "見本病院";
    hospital.dispatchEvent(new Event("input", { bubbles: true }));
    expect(save.disabled).toBe(true);
    expect(print.disabled).toBe(false);
  });

  it("reopens the saved visit after saving, without an extra confirmation screen", async () => {
    const dialog = calendarPage();
    const formHtml = (disabledSave) => `
      <form data-save-form data-calendar-form action="/visit/421?calendar_dialog=1">
        <input name="hospital" value=""><button type="submit"${disabledSave ? " disabled" : ""}>保存する</button>
      </form>`;
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => formHtml(true) })
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => JSON.stringify({ summary_id: 501, edit_url: "/visit/421/501", print_url: "/visit/421/501/print" }) })
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => '<form data-save-form data-calendar-form action="/visit/421/501?calendar_dialog=1"><p data-reopened>保存済み</p></form>' })
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => '<div class="calendar" data-view-value="2026-11" data-view-prev="2026-10" data-view-next="2026-12"></div>' });
    vi.stubGlobal("fetch", fetchMock);
    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());
    const form = dialog.querySelector("form[data-calendar-form]");
    form.querySelector('[name="hospital"]').value = "見本病院";
    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));

    await vi.waitFor(() => expect(dialog.querySelector("[data-reopened]")).not.toBeNull());
    expect(dialog.open).toBe(true);
    expect(String(fetchMock.mock.calls[2][0])).toContain("/visit/421/501");
    expect(dialog.textContent).not.toContain("保存しました。カレンダーに反映しました。");
  });

  it("shows the form heading on the same row as the close button", async () => {
    const dialog = calendarPage();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
      <div><h1 class="page-title">受診予定 <small>修正</small></h1>
      <form data-save-form data-calendar-form action="/visit/421/501?calendar_dialog=1">
        <div class="field-group" data-dialog-header><span class="calculated-value">利用者の氏名</span></div>
        <input name="hospital"></form></div>` }));
    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());

    expect(dialog.querySelector("[data-dialog-title]").textContent).toContain("受診予定");
    expect(dialog.querySelector("[data-dialog-title]").textContent).toContain("修正");
    expect(dialog.querySelector("#calendar-dialog-content .page-title")).toBeNull();
    expect(dialog.querySelector("[data-dialog-info]").textContent).toContain("利用者の氏名");
    expect(dialog.querySelector("#calendar-dialog-content [data-dialog-header]")).toBeNull();
  });

  it("starts at the top every time the dialog content is replaced", async () => {
    const dialog = calendarPage();
    const content = dialog.querySelector("#calendar-dialog-content");
    let scrollTop = 0;
    Object.defineProperty(content, "scrollTop", { configurable: true, get: () => scrollTop, set: (value) => { scrollTop = value; } });
    const formHtml = '<form data-save-form data-calendar-form action="/visit/421?calendar_dialog=1"><input name="hospital"></form>';
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => formHtml })
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => formHtml }));
    await loadCalendarScript();

    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(content.querySelector("form[data-calendar-form]")).not.toBeNull());
    scrollTop = 133;                       // 下へスクロールして閉じた状態
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(globalThis.fetch).toHaveBeenCalledTimes(2));
    await vi.waitFor(() => expect(scrollTop).toBe(0));
  });

  it("updates dependent suggestion lists from field declarations", async () => {
    const dialog = calendarPage();
    const dialogContent = dialog.querySelector("#calendar-dialog-content");
    dialogContent.innerHTML = `
      <div data-suggestion-maps='{"hospital":{"department":{"Hospital A":["Cardiology"]}}}'>
        <input id="f_hospital" name="hospital">
        <input id="f_department" name="department" list="options_department">
        <datalist id="options_department"><option value="Old option"></option></datalist>
      </div>`;
    await loadCalendarScript();

    const hospital = dialog.querySelector("#f_hospital");
    hospital.value = "Hospital A";
    hospital.dispatchEvent(new Event("change", { bubbles: true }));

    expect(Array.from(dialogContent.querySelectorAll("#options_department option"), (option) => option.value))
      .toEqual(["Cardiology"]);
  });

  it.each(["report-sheet", "print-document"])(
    "loads %s print content into a hidden iframe and calls contentWindow.print without closing the dialog",
    async (printClass) => {
      const dialog = calendarPage();
      vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
        <form data-save-form data-calendar-form action="/visit/421/501?calendar_dialog=1">
          <input name="hospital" value="見本病院">
          <button type="submit" data-save-button>保存する</button>
          <button type="button" data-calendar-print="/visit/421/501/print">印刷する</button>
        </form>` }));
      await loadCalendarScript();
      document.querySelector("[data-calendar-create]").click();
      await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());
      const printButton = dialog.querySelector("[data-calendar-print]");
      printButton.click();

      const frame = document.querySelector("iframe[data-print-iframe]");
      expect(frame).not.toBeNull();
      expect(frame.getAttribute("src")).toBe("/visit/421/501/print");
      expect(printButton.disabled).toBe(true);

      const printMock = vi.fn();
      frame.contentWindow.print = printMock;
      setFrameBody(frame, `<article class="${printClass}" data-print-document></article>`);
      frame.dispatchEvent(new Event("load"));

      await vi.waitFor(() => expect(printMock).toHaveBeenCalledOnce());
      expect(dialog.open).toBe(true);
      expect(dialog.querySelector('form[data-calendar-form] [name="hospital"]')?.value).toBe("見本病院");
      expect(document.querySelector("[data-calendar-view-label]")?.textContent).toBe("2026年11月");
      expect(printButton.disabled).toBe(false);
      expect(dialog.querySelector("[data-calendar-error]")).toBeNull();
    },
  );

  it("shows an error in the popup and skips printing when the print frame fails to load", async () => {
    const dialog = calendarPage();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
      <form data-save-form data-calendar-form action="/visit/421/501?calendar_dialog=1">
        <input name="hospital" value="見本病院">
        <button type="submit" data-save-button>保存する</button>
        <button type="button" data-calendar-print="/visit/421/501/print">印刷する</button>
      </form>` }));
    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());
    const printButton = dialog.querySelector("[data-calendar-print]");
    printButton.click();

    const frame = document.querySelector("iframe[data-print-iframe]");
    const printMock = vi.fn();
    frame.contentWindow.print = printMock;
    frame.dispatchEvent(new Event("error"));

    await vi.waitFor(() => expect(dialog.querySelector("[data-calendar-error]")).not.toBeNull());
    expect(printMock).not.toHaveBeenCalled();
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector('form[data-calendar-form] [name="hospital"]')?.value).toBe("見本病院");
    expect(printButton.disabled).toBe(false);
    expect(document.querySelector("iframe[data-print-iframe]")).toBeNull();
  });

  it("shows an error in the popup and skips printing when the print URL redirects away from a print sheet", async () => {
    const dialog = calendarPage();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
      <form data-save-form data-calendar-form action="/visit/421/501?calendar_dialog=1">
        <input name="hospital" value="見本病院">
        <button type="submit" data-save-button>保存する</button>
        <button type="button" data-calendar-print="/visit/421/501/print">印刷する</button>
      </form>` }));
    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());
    const printButton = dialog.querySelector("[data-calendar-print]");
    printButton.click();

    const frame = document.querySelector("iframe[data-print-iframe]");
    const printMock = vi.fn();
    frame.contentWindow.print = printMock;
    setFrameBody(frame, "<main><h1>利用者のサマリー履歴</h1></main>");
    frame.dispatchEvent(new Event("load"));

    await vi.waitFor(() => expect(dialog.querySelector("[data-calendar-error]")).not.toBeNull());
    expect(printMock).not.toHaveBeenCalled();
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull();
    expect(printButton.disabled).toBe(false);
    expect(document.querySelector("iframe[data-print-iframe]")).toBeNull();
  });

  it("blocks printing and copying changed values and allows both after reverting them", async () => {
    const dialog = calendarPage();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
      <div data-print-form="visit">
        <section data-copy-panel><textarea data-copy-text>saved message</textarea><button data-copy-trigger>copy</button></section>
        <form data-save-form data-calendar-form action="/visit/421/501?calendar_dialog=1">
          <input name="notes" value="original"><button type="submit" data-save-button>save</button>
          <button type="button" data-calendar-print="/visit/421/501/print">print</button>
        </form>
      </div>` }).mockImplementationOnce(() => new Promise(() => {})));
    window.Toast = { show: vi.fn() };
    document.execCommand = vi.fn(() => true);
    await import("../../app/static/js/clipboard.js");
    await loadCalendarScript();
    const print = vi.spyOn(window.RecordActions, "print").mockResolvedValue();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-save-form]")).not.toBeNull());
    const input = dialog.querySelector('[name="notes"]');
    input.value = "changed";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    dialog.querySelector("[data-calendar-print]").click();
    dialog.querySelector("[data-copy-trigger]").click();
    expect(print).not.toHaveBeenCalled();
    expect(document.execCommand).not.toHaveBeenCalled();
    expect(window.Toast.show).toHaveBeenCalledTimes(2);

    const form = dialog.querySelector("form[data-save-form]");
    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    input.value = "original";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    dialog.querySelector("[data-calendar-print]").click();
    dialog.querySelector("[data-copy-trigger]").click();
    expect(print).not.toHaveBeenCalled();
    expect(document.execCommand).not.toHaveBeenCalled();
    expect(window.Toast.show).toHaveBeenCalledTimes(4);
    window.SaveForm.restore(form);
    dialog.querySelector("[data-calendar-print]").click();
    dialog.querySelector("[data-copy-trigger]").click();
    expect(print).toHaveBeenCalledOnce();
    expect(document.execCommand).toHaveBeenCalledWith("copy");
  });

  it("blocks output after the save succeeds but reopening the record fails", async () => {
    const dialog = calendarPage();
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
        <div data-print-form="visit"><section data-copy-panel><textarea data-copy-text>old</textarea><button data-copy-trigger>copy</button></section>
          <form data-save-form data-calendar-form action="/visit/421/501?calendar_dialog=1">
            <input name="notes" value="original"><button type="submit" data-save-button>save</button>
            <button type="button" data-calendar-print="/visit/421/501/print">print</button>
          </form></div>` })
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => JSON.stringify({ edit_url: "/visit/421/501" }) })
      .mockRejectedValueOnce(new Error("reopen failed"))
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => '<div class="calendar" data-view-value="2026-11"></div>' }));
    window.Toast = { show: vi.fn() };
    document.execCommand = vi.fn(() => true);
    await import("../../app/static/js/clipboard.js");
    await loadCalendarScript();
    const print = vi.spyOn(window.RecordActions, "print").mockResolvedValue();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-save-form]")).not.toBeNull());
    const form = dialog.querySelector("form[data-save-form]");
    const input = form.querySelector('[name="notes"]');
    input.value = "changed";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(form.querySelector("[data-calendar-error]")).not.toBeNull());
    input.value = "original";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    form.querySelector("[data-calendar-print]").click();
    dialog.querySelector("[data-copy-trigger]").click();
    expect(print).not.toHaveBeenCalled();
    expect(document.execCommand).not.toHaveBeenCalled();
    expect(window.Toast.show).toHaveBeenCalledTimes(2);
  });

  it("keeps save disabled and print/copy enabled when editing the copy message textarea", async () => {
    const dialog = calendarPage();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
      <div class="calendar-dialog__form">
        <section class="panel copy-panel" data-copy-panel>
          <button type="button" class="copy-trigger" data-copy-trigger data-copy-label="連絡文をクリップボードにコピー"><span class="copy-trigger__label">連絡文をクリップボードにコピー</span><span class="copy-trigger__measure" aria-hidden="true">✓ クリップボードにコピーしました</span></button>
          <span class="visually-hidden" data-copy-announcement role="status" aria-live="polite"></span>
          <p class="copy-panel__unsaved" data-copy-unsaved hidden>未保存の変更があります。</p>
          <textarea class="input input--paragraph copy-panel__text" data-copy-text rows="10" data-copy-byte-limit="400">元の文</textarea>
          <div class="copy-panel__footer"><span class="copy-panel__bytes" data-copy-bytes></span></div>
        </section>
        <form data-save-form data-calendar-form action="/calendars/admissions/records/421/99001?calendar_dialog=1">
          <input name="notes" value="保存済み備考">
          <button type="submit" data-save-button>保存する</button>
          <button type="button" data-calendar-print="/calendars/admissions/records/421/99001/print">印刷する</button>
        </form>
      </div>` }));
    await import("../../app/static/js/clipboard.js");
    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());

    const form = dialog.querySelector("form[data-calendar-form]");
    const saveButton = form.querySelector('button[type="submit"]');
    const printButton = form.querySelector("[data-calendar-print]");
    const copyButton = dialog.querySelector("[data-copy-trigger]");
    const messageInput = dialog.querySelector("[data-copy-text]");
    const bytes = dialog.querySelector("[data-copy-bytes]");

    expect(bytes.textContent).toBe("6Byte");
    expect(saveButton.disabled).toBe(true);
    expect(printButton.disabled).toBe(false);
    expect(copyButton.disabled).toBe(false);

    messageInput.value = "a".repeat(400);
    messageInput.dispatchEvent(new Event("input", { bubbles: true }));
    messageInput.dispatchEvent(new Event("change", { bubbles: true }));

    expect(bytes.textContent).toBe("400Byte（400Byte以上）");
    expect(saveButton.disabled).toBe(true);
    expect(printButton.disabled).toBe(false);
    expect(copyButton.disabled).toBe(false);
  });
});

describe("calendar resident choice", () => {
  const choicePicker = `
    <div data-resident-choice data-page-size="10" data-search-note="探しています">
      <span><input type="text" data-choice-query></span>
      <span data-choice-count>1</span><p data-choice-note hidden></p>
      <table class="data-table"><thead><tr><th>ID</th><th>氏名</th></tr></thead>
        <tbody><tr data-ptid="421" data-id="735" data-kana="カクウ" data-ward="" data-listed="1">
          <td>735</td><td><button type="button">架空利用者</button></td>
        </tr></tbody>
      </table>
      <button type="button" data-page-prev>前</button><span data-page-status></span><button type="button" data-page-next>次</button>
    </div>`;
  const formHtml = '<form data-save-form data-calendar-form action="/calendars/visits/new/421?calendar_dialog=1"><input name="hospital"></form>';

  async function loadChoiceScripts() {
    vi.resetModules();
    for (const name of ["kana", "incremental", "data-table", "resident-choice"]) {
      await import(`../../app/static/js/${name}.js`);
    }
  }

  it("opens the form of the picked person in the same dialog for the clicked date", async () => {
    const dialog = calendarPage();
    const content = dialog.querySelector("#calendar-dialog-content");
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => choicePicker })
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => formHtml }));
    await loadChoiceScripts();
    await loadCalendarScript();

    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(content.querySelector("[data-resident-choice]")).not.toBeNull());
    content.querySelector('tbody tr[data-ptid="421"] button').click();

    await vi.waitFor(() => expect(content.querySelector("form[data-calendar-form]")).not.toBeNull());
    const requested = new globalThis.URL(globalThis.fetch.mock.calls[1][0], "http://localhost");
    expect(requested.pathname).toBe("/calendars/visits/new/421");
    expect(requested.searchParams.get("on")).toBe("2026-11-25");
    expect(requested.searchParams.get("calendar_dialog")).toBe("1");
    expect(dialog.open).toBe(true);
  });

  it("opens the form of a person selected in the picker for the pressed date, in the same dialog", async () => {
    const dialog = calendarPage();
    const content = dialog.querySelector("#calendar-dialog-content");
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => choicePicker })
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => formHtml });
    vi.stubGlobal("fetch", fetchMock);
    await loadChoiceScripts();
    await loadCalendarScript();

    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(content.querySelector("[data-resident-choice]")).not.toBeNull());
    content.querySelector("[data-resident-choice]").dispatchEvent(
      new window.CustomEvent("resident-selected", { bubbles: true, detail: 421 }),
    );

    await vi.waitFor(() => expect(content.querySelector("form[data-calendar-form]")).not.toBeNull());
    const requested = new globalThis.URL(fetchMock.mock.calls[1][0], "http://localhost");
    expect(requested.pathname).toBe("/calendars/visits/new/421");
    expect(requested.searchParams.get("on")).toBe("2026-11-25");
    expect(dialog.open).toBe(true);
    expect(content.querySelector("[data-resident-choice]")).toBeNull();   // 利用者の一覧が、帳票に置き換わる
  });

  it("shows the server's message in the dialog when the picked form cannot be opened", async () => {
    const dialog = calendarPage();
    const content = dialog.querySelector("#calendar-dialog-content");
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => choicePicker })
      .mockResolvedValueOnce({ ok: false, status: 503, text: async () => "i-MEDIC から予定の情報を取得できませんでした。" }));
    await loadChoiceScripts();
    await loadCalendarScript();

    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(content.querySelector("[data-resident-choice]")).not.toBeNull());
    content.querySelector('tbody tr[data-ptid="421"] td').click();

    await vi.waitFor(() => expect(content.textContent).toContain("i-MEDIC から予定の情報を取得できませんでした。"));
  });
});

// 日ごとの表示（送迎予定表）。開始日を断片の取得に使う。
function daysFragment(value, next, body = "") {
  return `<div class="calendar-days" data-view-value="${value}" data-view-next="${next}">${body}</div>`;
}

function daysPage() {
  document.body.innerHTML = `
    <main data-calendar data-view-url="/calendars/transport/days" data-view-param="start">
      <button data-calendar-view="">今日</button>
      <button data-calendar-view="2026-12-29" data-calendar-step="next">翌日</button>
      <div id="calendar-grid">${daysFragment("", "2026-12-29", '<a href="/visit/421/501" data-calendar-edit>架空利用者</a>')}</div>
      <dialog id="calendar-dialog"><form method="dialog"><h2 data-dialog-title></h2><div data-dialog-info></div><div data-dialog-actions></div><button type="submit">閉じる</button></form><div class="dialog__content" id="calendar-dialog-content"></div></dialog>
    </main>`;
  const dialog = document.getElementById("calendar-dialog");
  dialog.showModal = vi.fn(() => dialog.setAttribute("open", ""));
  dialog.close = vi.fn(() => dialog.removeAttribute("open"));
  return dialog;
}

describe("calendar day view", () => {
  it("advances one day at a time and returns to today without a start date", async () => {
    daysPage();
    const fragment = (value, next) => ({ ok: true, status: 200, text: async () => daysFragment(value, next) });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(fragment("2026-12-29", "2026-12-30"))
      .mockResolvedValueOnce(fragment("2026-12-30", "2026-12-31"))
      .mockResolvedValueOnce(fragment("", "2026-12-29"));
    vi.stubGlobal("fetch", fetchMock);
    await loadCalendarScript();
    const next = document.querySelector("[data-calendar-step]");
    const shown = () => document.querySelector("[data-view-value]").dataset.viewValue;

    next.click();
    await vi.waitFor(() => expect(shown()).toBe("2026-12-29"));
    next.click();
    await vi.waitFor(() => expect(shown()).toBe("2026-12-30"));
    document.querySelector('[data-calendar-view=""]').click();
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));

    const starts = fetchMock.mock.calls.map(([url]) => new globalThis.URL(url).searchParams.get("start"));
    expect(starts).toEqual(["2026-12-29", "2026-12-30", null]);
  });

  it("reloads the displayed start date after saving from the dialog", async () => {
    const dialog = daysPage();
    const entry = '<a href="/visit/421/501" data-calendar-edit>架空利用者</a>';
    const form = '<form data-save-form data-calendar-form action="/visit/421/501?calendar_dialog=1"><button type="submit">保存する</button></form>';
    const days = { ok: true, status: 200, text: async () => daysFragment("2026-12-29", "2026-12-30", entry) };
    const opened = { ok: true, status: 200, text: async () => form };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(days)
      .mockResolvedValueOnce(opened)
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => JSON.stringify({ edit_url: "/visit/421/501" }) })
      .mockResolvedValueOnce(opened)
      .mockResolvedValueOnce(days);
    vi.stubGlobal("fetch", fetchMock);
    await loadCalendarScript();

    document.querySelector("[data-calendar-step]").click();
    await vi.waitFor(() => expect(document.querySelector("[data-view-value]").dataset.viewValue).toBe("2026-12-29"));
    document.querySelector("[data-calendar-edit]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());
    dialog.querySelector("form[data-calendar-form]").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(5));

    const reloaded = new globalThis.URL(fetchMock.mock.calls[4][0]);
    expect(reloaded.pathname).toBe("/calendars/transport/days");
    expect(reloaded.searchParams.get("start")).toBe("2026-12-29");
  });
});

describe("calendar row press", () => {
  it("opens the form of a row with a primary link in the popup, without moving the page", async () => {
    const dialog = calendarPage();
    Object.defineProperty(window, "location", { configurable: true, writable: true, value: { href: "http://localhost/calendars/transport" } });
    const grid = document.getElementById("calendar-grid");
    grid.innerHTML = `<div class="calendar-days" data-view-value="2026-11-25"><section><table class="data-table" data-sort="off"><tbody>
      <tr data-row-link="/visit/421/9"><td class="calendar-days__resident"><a href="/visit/421/9" data-calendar-edit>架空 利用者</a></td></tr>
    </tbody></table></section></div>`;
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      text: async () => '<form data-save-form data-calendar-form action="/visit/421/9?calendar_dialog=1"><input name="notes"></form>',
    });
    vi.stubGlobal("fetch", fetchMock);
    await loadCalendarScript();

    grid.querySelector("tbody td").click();
    await vi.waitFor(() => expect(dialog.open).toBe(true));

    expect(String(fetchMock.mock.calls[0][0])).toContain("/visit/421/9?calendar_dialog=1");
    expect(document.querySelector("#calendar-dialog [name=notes]")).not.toBeNull();
    expect(window.location.href).toBe("http://localhost/calendars/transport");
  });
});
