import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function loadCalendarScript() {
  vi.resetModules();
  await import("../../app/static/js/calendar.js");
}

async function loadWizardScript() {
  vi.resetModules();
  await import("../../app/static/js/wizard.js");
  window.FormWizard.initialize(document);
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
    <main data-calendar data-month-url="/calendars/visits/month" data-new-url="/calendars/visits/new">
      <button data-calendar-create data-date="2026-11-25">追加</button>
      <h2 data-calendar-month-label>2026年11月</h2>
      <div id="calendar-grid"><div class="calendar" data-month-value="2026-11" data-prev-month="2026-10" data-next-month="2026-12"></div></div>
      <dialog id="calendar-dialog"><div id="calendar-dialog-content"></div></dialog>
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
  it("routes Escape and the close button through the unsaved-answer confirmation", async () => {
    const dialog = calendarPage();
    const dialogContent = dialog.querySelector("#calendar-dialog-content");
    dialogContent.innerHTML = `
      <form data-wizard><input name="answer" value="編集中"></form>
      <button type="button" data-dialog-close>閉じる</button>
      <form method="dialog"><button type="submit" id="method-dialog-close">閉じる</button></form>`;
    const wizard = { isDirty: vi.fn(() => true), discard: vi.fn() };
    const confirm = vi.fn(() => false);
    vi.stubGlobal("FormWizard", wizard);
    vi.stubGlobal("confirm", confirm);
    await loadCalendarScript();
    dialog.showModal();

    const cancel = new Event("cancel", { cancelable: true });
    dialog.dispatchEvent(cancel);
    expect(cancel.defaultPrevented).toBe(true);
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(dialog.close).not.toHaveBeenCalled();

    const closeButton = dialogContent.querySelector("[data-dialog-close]");
    closeButton.focus();
    closeButton.click();
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(dialog.close).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(closeButton);

    const methodDialogButton = dialogContent.querySelector("#method-dialog-close");
    methodDialogButton.focus();
    const methodDialogSubmit = new Event("submit", { bubbles: true, cancelable: true });
    dialogContent.querySelector('form[method="dialog"]').dispatchEvent(methodDialogSubmit);
    expect(methodDialogSubmit.defaultPrevented).toBe(true);
    expect(confirm).toHaveBeenCalledTimes(3);
    expect(dialog.close).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(methodDialogButton);

    confirm.mockReturnValue(true);
    closeButton.click();
    expect(dialog.close).toHaveBeenCalledTimes(1);
    expect(wizard.discard).toHaveBeenCalledTimes(1);
  });

  it("restores focus inside the calendar dialog when its unsaved-answer confirmation is cancelled", async () => {
    const dialog = calendarPage();
    const dialogContent = dialog.querySelector("#calendar-dialog-content");
    dialogContent.innerHTML = `
      <form data-calendar-form data-wizard>
        <input type="hidden" name="_wizard_values" value='{"answer":"Saved"}'>
        <input type="hidden" name="_wizard_baseline" value='{"answer":"Saved"}'>
        <input type="hidden" name="_wizard_action" value="">
        <input type="hidden" name="_wizard_page" value="page-0-0">
        <input type="hidden" name="_wizard_old_path" value='{"pages":["page-0-0"]}'>
        <div data-wizard-page="page-0-0">
          <div class="form-field" data-key="answer" data-kind="text"><input name="answer" value="Saved"></div>
        </div>
        <button type="button" data-dialog-close>Close</button>
      </form>`;
    await loadWizardScript();
    await loadCalendarScript();
    dialog.showModal();

    const input = dialog.querySelector('[name="answer"]');
    const close = dialog.querySelector("[data-dialog-close]");
    input.value = "Edited";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    vi.stubGlobal("confirm", vi.fn(() => false));
    input.focus();
    const cancel = new Event("cancel", { cancelable: true });
    dialog.dispatchEvent(cancel);

    expect(cancel.defaultPrevented).toBe(true);
    expect(dialog.open).toBe(true);
    expect(document.activeElement).toBe(input);

    input.focus();
    close.focus();
    expect(document.activeElement).toBe(close);
    close.click();
    expect(dialog.open).toBe(true);
    expect(document.activeElement).toBe(close);
  });

  it("keeps rendered transport groups and actions visible when their controls are outside the step form", async () => {
    document.body.innerHTML = `
      <form data-calendar-form data-calendar-step>
        <div class="field-group" data-visible-when='{"admission_transport":["公用車"]}'>
          <input name="pickup_destination">
        </div>
        <div class="field-group" data-visible-when='{"discharge_transport":["公用車"]}'>
          <input name="dropoff_destination">
        </div>
        <button type="button" data-visible-when='{"admission_transport":["公用車"],"discharge_transport":["公用車"]}'>
          迎えの内容を送りへ写す
        </button>
      </form>`;

    await loadFormScript();

    expect(document.querySelector('[name="pickup_destination"]').closest(".field-group").hidden).toBe(false);
    expect(document.querySelector('[name="dropoff_destination"]').closest(".field-group").hidden).toBe(false);
    expect(document.querySelector("button[data-visible-when]").hidden).toBe(false);
  });

  it("shows external-record guidance without submitting or changing the form", async () => {
    const dialog = calendarPage();
    const dialogContent = dialog.querySelector("#calendar-dialog-content");
    dialogContent.innerHTML = [
      '<div class="calendar-dialog__form">',
      "<section>",
      '<button type="button" data-external-guidance="application-cancellation">申込キャンセル</button>',
      '<button type="button" data-external-guidance="deletion">削除</button>',
      '<div data-external-guidance-message="application-cancellation" hidden>取消の案内</div>',
      '<div data-external-guidance-message="deletion" hidden>削除の案内</div>',
      "</section>",
      '<form data-calendar-form><input name="notes" value="保存済みの入力"></form>',
      "</div>",
    ].join("");
    const form = dialogContent.querySelector("form");
    const notes = form.querySelector("[name=notes]");
    const submit = vi.fn();
    form.addEventListener("submit", submit);
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    await loadCalendarScript();
    dialog.showModal();

    dialogContent.querySelector('[data-external-guidance="application-cancellation"]').click();
    expect(dialogContent.querySelector('[data-external-guidance-message="application-cancellation"]').hidden).toBe(false);
    expect(dialogContent.querySelector('[data-external-guidance-message="deletion"]').hidden).toBe(true);

    dialogContent.querySelector('[data-external-guidance="deletion"]').click();
    expect(dialogContent.querySelector('[data-external-guidance-message="application-cancellation"]').hidden).toBe(true);
    expect(dialogContent.querySelector('[data-external-guidance-message="deletion"]').hidden).toBe(false);
    expect(notes.value).toBe("保存済みの入力");
    expect(submit).not.toHaveBeenCalled();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(dialog.open).toBe(true);
    expect(dialog.close).not.toHaveBeenCalled();
  });

  it("opens the linked admission form from its read-only calendar", async () => {
    document.body.innerHTML = `
      <main data-calendar data-month-url="/calendars/admissions/month">
        <div class="calendar-toolbar__month">
          <button data-calendar-month="2026-10" aria-label="前月を表示">前月</button>
          <h2 data-calendar-month-label>2026年11月</h2>
          <button data-calendar-month="2026-12" aria-label="翌月を表示">翌月</button>
        </div>
        <div id="calendar-grid">
          <div class="calendar" data-month-value="2026-11" data-prev-month="2026-10" data-next-month="2026-12">
            <a class="calendar-entry__label" href="/calendars/admissions/records/421/99001" data-calendar-edit>[S] 居室 架空利用者</a>
          </div>
        </div>
        <dialog id="calendar-dialog"><div id="calendar-dialog-content"></div></dialog>
      </main>`;
    const dialog = document.getElementById("calendar-dialog");
    dialog.showModal = vi.fn(() => dialog.setAttribute("open", ""));
    dialog.close = vi.fn(() => dialog.removeAttribute("open"));
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        text: async () => '<div class="calendar" data-month-value="2026-12" data-prev-month="2026-11" data-next-month="2027-01"><a class="calendar-entry__label" href="/calendars/admissions/records/421/99001" data-calendar-edit>[S] 居室 架空利用者</a></div>',
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        text: async () => '<form data-calendar-form action="/calendars/admissions/records/421/99001?calendar_dialog=1"><input name="notes"></form>',
      });
    vi.stubGlobal("fetch", fetchMock);
    await loadCalendarScript();

    document.querySelector('[aria-label="翌月を表示"]').click();
    await vi.waitFor(() => expect(document.querySelector("[data-calendar-month-label]").textContent).toBe("2026年12月"));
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
        <form data-calendar-form action="/visit/421?calendar_dialog=1">
          <input name="visit_date" value=""><button type="submit">保存する</button>
        </form>` })
      .mockResolvedValueOnce({ ok: false, status: 422, text: async () => `
        <form data-calendar-form action="/visit/421?calendar_dialog=1">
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

  it("opens each saved form step in the same dialog", async () => {
    const dialog = calendarPage();
    const nextUrl = "/visit/421/501?calendar_dialog=1&form_step=pickup&form_steps=pickup&form_step_flow=initial";
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        text: async () => '<form data-calendar-form action="/visit/421?calendar_dialog=1"><input name="transport"><button type="submit" disabled>保存する</button></form>',
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ summary_id: 501, edit_url: "/visit/421/501", next_url: nextUrl }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        text: async () => `<form data-calendar-form data-calendar-step action="${nextUrl}"><input name="pickup"><button type="submit" disabled>保存する</button></form>`,
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        text: async () => '<div class="calendar" data-month-value="2026-11"></div>',
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ summary_id: 501, edit_url: "/visit/421/501" }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        text: async () => '<form data-calendar-form action="/visit/421/501?calendar_dialog=1"><input name="pickup"></form>',
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        text: async () => '<div class="calendar" data-month-value="2026-11"></div>',
      });
    vi.stubGlobal("fetch", fetchMock);

    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());
    dialog.querySelector("form[data-calendar-form]").dispatchEvent(new Event("submit", {
      bubbles: true,
      cancelable: true,
    }));
    await vi.waitFor(() => expect(dialog.querySelector("[name=pickup]")).not.toBeNull());
    expect(String(fetchMock.mock.calls[2][0])).toContain(nextUrl);

    const stepForm = dialog.querySelector("form[data-calendar-form]");
    expect(stepForm.querySelector('button[type="submit"]').disabled).toBe(false);
    stepForm.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(
      dialog.querySelector("form[data-calendar-form]")?.getAttribute("action"),
    ).toBe("/visit/421/501?calendar_dialog=1"));
    expect(String(fetchMock.mock.calls[5][0])).toContain("/visit/421/501?calendar_dialog=1");
    expect(dialog.open).toBe(true);
  });

  it("keeps entered values and allows retry after network and server failures", async () => {
    const dialog = calendarPage();
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
        <form data-calendar-form action="/visit/421?calendar_dialog=1">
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

  it("re-enables the clicked Next button after its request fails", async () => {
    const dialog = calendarPage();
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
        <form data-calendar-form data-wizard action="/styleguide/wizard?wizard_dialog=1">
          <input type="hidden" name="_wizard_values" value='{"answer":"Saved"}'>
          <input type="hidden" name="_wizard_baseline" value='{"answer":"Saved"}'>
          <input type="hidden" name="_wizard_action" value="">
          <input type="hidden" name="_wizard_page" value="page-0-0">
          <input type="hidden" name="_wizard_old_path" value='{"pages":["page-0-0"]}'>
          <div data-wizard-page="page-0-0">
            <div class="form-field" data-key="answer" data-kind="text"><input name="answer" value="Saved"></div>
          </div>
          <button type="submit" data-wizard-action="back">Back</button>
          <button type="submit" data-wizard-action="next">Next</button>
          <button type="button" data-copy-trigger disabled>Copy</button>
        </form>` })
      .mockRejectedValueOnce(new TypeError("offline")));

    await loadWizardScript();
    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-wizard]")).not.toBeNull());
    const form = dialog.querySelector("form[data-wizard]");
    const input = form.querySelector('[name="answer"]');
    const next = form.querySelector('[data-wizard-action="next"]');
    const back = form.querySelector('[data-wizard-action="back"]');
    const copy = form.querySelector("[data-copy-trigger]");
    next.disabled = true;
    const submit = new Event("submit", { bubbles: true, cancelable: true });
    Object.defineProperty(submit, "submitter", { value: next });
    form.dispatchEvent(submit);

    await vi.waitFor(() => expect(form.querySelector("[data-calendar-error]")?.textContent).toBe("offline"));
    expect(dialog.open).toBe(true);
    expect(input.value).toBe("Saved");
    expect(next.disabled).toBe(false);
    expect(back.disabled).toBe(false);
    expect(copy.disabled).toBe(false);
  });

  it("enables save only after a change, and print only for a saved clean form", async () => {
    const dialog = calendarPage();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
      <form data-calendar-form action="/visit/421/501?calendar_dialog=1">
        <input name="hospital" value="見本病院">
        <button type="submit" disabled>保存する</button>
        <button type="button" data-calendar-print="/visit/421/501/print" disabled>印刷する</button>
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
    expect(print.disabled).toBe(true);

    hospital.value = "見本病院";
    hospital.dispatchEvent(new Event("input", { bubbles: true }));
    expect(save.disabled).toBe(true);
    expect(print.disabled).toBe(false);
  });

  it("reopens the saved visit after saving, without an extra confirmation screen", async () => {
    const dialog = calendarPage();
    const formHtml = (disabledSave) => `
      <form data-calendar-form action="/visit/421?calendar_dialog=1">
        <input name="hospital" value=""><button type="submit"${disabledSave ? " disabled" : ""}>保存する</button>
      </form>`;
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => formHtml(true) })
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => JSON.stringify({ summary_id: 501, edit_url: "/visit/421/501", print_url: "/visit/421/501/print" }) })
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => '<form data-calendar-form action="/visit/421/501?calendar_dialog=1"><p data-reopened>保存済み</p></form>' })
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => '<div class="calendar" data-month-value="2026-11" data-prev-month="2026-10" data-next-month="2026-12"></div>' });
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
    dialog.insertAdjacentHTML("afterbegin", '<form method="dialog" class="calendar-dialog__bar"><h2 class="page-title" data-dialog-title></h2><div data-dialog-info></div><button type="submit">閉じる</button></form>');
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
      <div><h1 class="page-title">受診予定 <small>修正</small></h1>
      <form data-calendar-form action="/visit/421/501?calendar_dialog=1">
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
    const formHtml = '<form data-calendar-form action="/visit/421?calendar_dialog=1"><input name="hospital"></form>';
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
        <form data-calendar-form action="/visit/421/501?calendar_dialog=1">
          <input name="hospital" value="見本病院">
          <button type="submit" disabled>保存する</button>
          <button type="button" data-calendar-print="/visit/421/501/print" disabled>印刷する</button>
        </form>` }));
      await loadCalendarScript();
      document.querySelector("[data-calendar-create]").click();
      await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());
      const printButton = dialog.querySelector("[data-calendar-print]");
      printButton.click();

      const frame = document.querySelector("iframe[data-calendar-print-frame]");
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
      expect(document.querySelector("[data-calendar-month-label]")?.textContent).toBe("2026年11月");
      expect(printButton.disabled).toBe(false);
      expect(dialog.querySelector("[data-calendar-error]")).toBeNull();
    },
  );

  it("shows an error in the popup and skips printing when the print frame fails to load", async () => {
    const dialog = calendarPage();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
      <form data-calendar-form action="/visit/421/501?calendar_dialog=1">
        <input name="hospital" value="見本病院">
        <button type="submit" disabled>保存する</button>
        <button type="button" data-calendar-print="/visit/421/501/print" disabled>印刷する</button>
      </form>` }));
    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());
    const printButton = dialog.querySelector("[data-calendar-print]");
    printButton.click();

    const frame = document.querySelector("iframe[data-calendar-print-frame]");
    const printMock = vi.fn();
    frame.contentWindow.print = printMock;
    frame.dispatchEvent(new Event("error"));

    await vi.waitFor(() => expect(dialog.querySelector("[data-calendar-error]")).not.toBeNull());
    expect(printMock).not.toHaveBeenCalled();
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector('form[data-calendar-form] [name="hospital"]')?.value).toBe("見本病院");
    expect(printButton.disabled).toBe(false);
    expect(document.querySelector("iframe[data-calendar-print-frame]")).toBeNull();
  });

  it("shows an error in the popup and skips printing when the print URL redirects away from a print sheet", async () => {
    const dialog = calendarPage();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
      <form data-calendar-form action="/visit/421/501?calendar_dialog=1">
        <input name="hospital" value="見本病院">
        <button type="submit" disabled>保存する</button>
        <button type="button" data-calendar-print="/visit/421/501/print" disabled>印刷する</button>
      </form>` }));
    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());
    const printButton = dialog.querySelector("[data-calendar-print]");
    printButton.click();

    const frame = document.querySelector("iframe[data-calendar-print-frame]");
    const printMock = vi.fn();
    frame.contentWindow.print = printMock;
    setFrameBody(frame, "<main><h1>利用者のサマリー履歴</h1></main>");
    frame.dispatchEvent(new Event("load"));

    await vi.waitFor(() => expect(dialog.querySelector("[data-calendar-error]")).not.toBeNull());
    expect(printMock).not.toHaveBeenCalled();
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull();
    expect(printButton.disabled).toBe(false);
    expect(document.querySelector("iframe[data-calendar-print-frame]")).toBeNull();
  });

  it("disables the copy button and shows an unsaved notice when form values change", async () => {
    const dialog = calendarPage();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
      <div class="calendar-dialog__form">
        <section class="panel copy-panel" data-copy-panel>
          <button type="button" data-copy-trigger>連絡文をクリップボードにコピー</button>
          <span class="copy-panel__status copy-panel__status--ok" data-copy-status>クリップボードにコピーしました</span>
          <p class="copy-panel__unsaved" data-copy-unsaved hidden>未保存の変更があります。</p>
        </section>
        <form data-calendar-form action="/calendars/admissions/records/421/99001?calendar_dialog=1">
          <input name="notes" value="保存済み備考">
          <button type="submit" disabled>保存する</button>
        </form>
      </div>` }));
    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());

    const form = dialog.querySelector("form[data-calendar-form]");
    const copyButton = dialog.querySelector("[data-copy-trigger]");
    const unsavedNote = dialog.querySelector("[data-copy-unsaved]");
    const status = dialog.querySelector("[data-copy-status]");
    const notes = form.querySelector('[name="notes"]');

    expect(copyButton.disabled).toBe(false);
    expect(unsavedNote.hidden).toBe(true);

    notes.value = "未保存の備考";
    notes.dispatchEvent(new Event("input", { bubbles: true }));
    expect(copyButton.disabled).toBe(true);
    expect(unsavedNote.hidden).toBe(false);
    expect(status.textContent).toBe("");

    notes.value = "保存済み備考";
    notes.dispatchEvent(new Event("input", { bubbles: true }));
    expect(copyButton.disabled).toBe(false);
    expect(unsavedNote.hidden).toBe(true);
  });

  it("keeps print and copy buttons disabled while submitting even if inputs are reverted until reopened", async () => {
    const dialog = calendarPage();
    let resolveSave;
    const savePromise = new Promise((resolve) => { resolveSave = resolve; });
    const initialHtml = `
      <div class="calendar-dialog__form">
        <section class="panel copy-panel" data-copy-panel>
          <button type="button" data-copy-trigger>連絡文をクリップボードにコピー</button>
          <p class="copy-panel__unsaved" data-copy-unsaved hidden>未保存の変更があります。</p>
        </section>
        <form data-calendar-form action="/calendars/admissions/records/421/99001?calendar_dialog=1">
          <input name="notes" value="保存済み備考">
          <button type="submit" disabled>保存する</button>
          <button type="button" data-calendar-print="/calendars/admissions/records/421/99001/print" disabled>印刷する</button>
        </form>
      </div>`;
    const reopenedHtml = `
      <div class="calendar-dialog__form">
        <section class="panel copy-panel" data-copy-panel>
          <button type="button" data-copy-trigger>連絡文をクリップボードにコピー</button>
          <p class="copy-panel__unsaved" data-copy-unsaved hidden>未保存の変更があります。</p>
        </section>
        <form data-calendar-form action="/calendars/admissions/records/421/99001?calendar_dialog=1">
          <input name="notes" value="更新後の備考">
          <button type="submit" disabled>保存する</button>
          <button type="button" data-calendar-print="/calendars/admissions/records/421/99001/print" disabled>印刷する</button>
        </form>
      </div>`;
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => initialHtml })
      .mockImplementationOnce(() => savePromise)
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => reopenedHtml })
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => '<div class="calendar" data-month-value="2026-11" data-prev-month="2026-10" data-next-month="2026-12"></div>' });
    vi.stubGlobal("fetch", fetchMock);
    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());

    const form = dialog.querySelector("form[data-calendar-form]");
    const notes = form.querySelector('[name="notes"]');
    const printButton = form.querySelector("[data-calendar-print]");
    const copyButton = dialog.querySelector("[data-copy-trigger]");

    expect(printButton.disabled).toBe(false);
    expect(copyButton.disabled).toBe(false);

    notes.value = "更新後の備考";
    notes.dispatchEvent(new Event("input", { bubbles: true }));
    expect(printButton.disabled).toBe(true);
    expect(copyButton.disabled).toBe(true);

    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    expect(printButton.disabled).toBe(true);
    expect(copyButton.disabled).toBe(true);

    // 送信中に入力を元へ戻しても、保存が完了して開き直されるまで印刷もコピーも無効のまま。
    notes.value = "保存済み備考";
    notes.dispatchEvent(new Event("input", { bubbles: true }));
    expect(printButton.disabled).toBe(true);
    expect(copyButton.disabled).toBe(true);

    resolveSave({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ summary_id: 10, edit_url: "/calendars/admissions/records/421/99001", print_url: "/calendars/admissions/records/421/99001/print" }),
    });
    await vi.waitFor(() => expect(dialog.querySelector('[name="notes"]')?.value).toBe("更新後の備考"));
    expect(dialog.querySelector("[data-calendar-print]").disabled).toBe(false);
    expect(dialog.querySelector("[data-copy-trigger]").disabled).toBe(false);
  });

  it("keeps print and copy buttons disabled when reopening the saved form fails", async () => {
    const dialog = calendarPage();
    const initialHtml = `
      <div class="calendar-dialog__form">
        <section class="panel copy-panel" data-copy-panel>
          <button type="button" data-copy-trigger>連絡文をクリップボードにコピー</button>
          <p class="copy-panel__unsaved" data-copy-unsaved hidden>未保存の変更があります。</p>
        </section>
        <form data-calendar-form action="/calendars/admissions/records/421/99001?calendar_dialog=1">
          <input name="notes" value="保存済み備考">
          <button type="submit" disabled>保存する</button>
          <button type="button" data-calendar-print="/calendars/admissions/records/421/99001/print" disabled>印刷する</button>
        </form>
      </div>`;
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => initialHtml })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        text: async () => JSON.stringify({ summary_id: 10, edit_url: "/calendars/admissions/records/421/99001", print_url: "/calendars/admissions/records/421/99001/print" }),
      })
      .mockRejectedValueOnce(new Error("再読み込み失敗"))
      .mockResolvedValueOnce({ ok: true, status: 200, text: async () => '<div class="calendar" data-month-value="2026-11" data-prev-month="2026-10" data-next-month="2026-12"></div>' }));
    await loadCalendarScript();
    document.querySelector("[data-calendar-create]").click();
    await vi.waitFor(() => expect(dialog.querySelector("form[data-calendar-form]")).not.toBeNull());

    const form = dialog.querySelector("form[data-calendar-form]");
    const notes = form.querySelector('[name="notes"]');
    const printButton = form.querySelector("[data-calendar-print]");
    const copyButton = dialog.querySelector("[data-copy-trigger]");

    expect(printButton.disabled).toBe(false);
    expect(copyButton.disabled).toBe(false);

    notes.value = "更新後の備考";
    notes.dispatchEvent(new Event("input", { bubbles: true }));
    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));

    // 送信中に入力を元へ戻したあと開き直しに失敗しても、印刷も古い連絡文のコピーも無効のまま。
    notes.value = "保存済み備考";
    notes.dispatchEvent(new Event("input", { bubbles: true }));

    await vi.waitFor(() => expect(dialog.querySelector("[data-calendar-error]")?.textContent).toContain("入力画面を開き直せませんでした"));
    expect(printButton.disabled).toBe(true);
    expect(copyButton.disabled).toBe(true);
    expect(dialog.querySelector("[data-copy-unsaved]").hidden).toBe(false);
  });

  it("keeps save disabled and print/copy enabled when editing the copy message textarea", async () => {
    const dialog = calendarPage();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce({ ok: true, status: 200, text: async () => `
      <div class="calendar-dialog__form">
        <section class="panel copy-panel" data-copy-panel>
          <button type="button" data-copy-trigger>連絡文をクリップボードにコピー</button>
          <span class="copy-panel__status" data-copy-status role="status"></span>
          <p class="copy-panel__unsaved" data-copy-unsaved hidden>未保存の変更があります。</p>
          <textarea class="input input--paragraph copy-panel__text" data-copy-text rows="10" data-copy-byte-limit="400">元の文</textarea>
          <div class="copy-panel__footer"><span class="copy-panel__bytes" data-copy-bytes></span></div>
        </section>
        <form data-calendar-form action="/calendars/admissions/records/421/99001?calendar_dialog=1">
          <input name="notes" value="保存済み備考">
          <button type="submit" disabled>保存する</button>
          <button type="button" data-calendar-print="/calendars/admissions/records/421/99001/print" disabled>印刷する</button>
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
    const unsavedNote = dialog.querySelector("[data-copy-unsaved]");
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
    expect(unsavedNote.hidden).toBe(true);
  });
});
