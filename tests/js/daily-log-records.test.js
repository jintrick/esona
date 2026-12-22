import { afterEach, describe, expect, it, vi } from "vitest";

const FLOORS = ["２Fフロア", "新館フロア"];

afterEach(() => {
  window.Toast?.dismiss("daily-log-create");
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function page({ floors = FLOORS, selected = "２Fフロア", today = "2026-12-22" } = {}) {
  const options = ["", ...FLOORS].map((value) => {
    const label = value === "" ? "すべて" : value;
    const checked = value === selected ? " checked" : "";
    return `<label class="pill"><input type="radio" name="floor" value="${value}"${checked}><span>${label}</span></label>`;
  }).join("");
  document.body.innerHTML = `
    <span data-ui="switcher" data-switch-rows="#daily-log-rows">${options}</span>
    <button type="button" data-daily-log-create data-floors='${JSON.stringify(floors)}'>新規作成</button>
    <table class="data-table" id="daily-log-rows"><thead><tr><th>日付</th></tr></thead><tbody></tbody></table>
    <dialog class="dialog" data-daily-log-dialog>
      <form method="dialog" class="dialog__bar"><h2>日誌の日付を選ぶ</h2><button type="submit">閉じる</button></form>
      <div class="dialog__content">
        <p>フロア：<span data-daily-log-floor></span></p>
        <form data-daily-log-open>
          <input type="date" name="date" value="${today}" required>
          <button type="submit">次へ</button>
        </form>
        <div data-daily-log-exists hidden>
          <a data-daily-log-edit href="/daily_log/">日誌を修正する</a>
        </div>
      </div>
    </dialog>`;
  const dialog = document.querySelector("[data-daily-log-dialog]");
  dialog.showModal = vi.fn(() => dialog.setAttribute("open", ""));
  dialog.close = vi.fn(() => {
    dialog.removeAttribute("open");
    dialog.dispatchEvent(new Event("close"));
  });
  return dialog;
}

async function loadScripts() {
  vi.resetModules();
  await import("../../app/static/js/toast.js");
  await import("../../app/static/js/wizard.js");
  await import("../../app/static/js/daily-log-records.js");
}

// 問い合わせは、中止（signal の abort）されると拒否される。応答の頭（status）は test 側が返す。
function controllableFetch() {
  const calls = [];
  const fetchMock = vi.fn((url, options) => new Promise((resolve, reject) => {
    const call = { url: String(url), signal: options.signal, resolve };
    calls.push(call);
    options.signal.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), { name: "AbortError" })));
  }));
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, calls };
}

// 応答の頭と本文を、そろえて返す。
function respond(call, body, ok = true) {
  call.resolve({ ok, status: ok ? 200 : 500, json: async () => body });
}

// 応答の頭だけを先に返し、本文は戻り値の関数で届ける。本文の読み取りは中止の影響を受けない。
// 閉じた後や日付を変えた後に、古い応答の本文が遅れて届く場合を再現する。
function respondLate(call) {
  let deliver;
  const body = new Promise((resolve) => { deliver = resolve; });
  call.resolve({ ok: true, status: 200, json: () => body });
  return (value) => deliver(value);
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const warning = () => document.querySelector('[data-toast-id="daily-log-create"]');
const clickNew = () => document.querySelector("[data-daily-log-create]").click();
const submitNext = () => document.querySelector("[data-daily-log-open]").requestSubmit();
const dateInput = () => document.querySelector('[data-daily-log-open] input[name="date"]');
const existsBox = () => document.querySelector("[data-daily-log-exists]");
const closeButton = () => document.querySelector('[data-daily-log-dialog] form[method="dialog"]');

describe("daily log list: create button", () => {
  it("opens the date dialog for the floor selected in the switcher, with today's date", async () => {
    const dialog = page({ selected: "２Fフロア", today: "2026-12-22" });
    await loadScripts();

    clickNew();

    expect(dialog.open).toBe(true);
    expect(document.querySelector("[data-daily-log-floor]").textContent).toBe("２Fフロア");
    expect(dateInput().value).toBe("2026-12-22");
    expect(warning()).toBeNull();
  });

  it("does not open the dialog for 'すべて' and shows a warning", async () => {
    const dialog = page({ selected: "" });
    const { fetchMock } = controllableFetch();
    await loadScripts();

    clickNew();

    expect(dialog.open).toBe(false);
    await vi.waitFor(() => expect(warning()).not.toBeNull());
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not open the dialog when no floor is configured and shows a warning", async () => {
    const dialog = page({ floors: [], selected: "" });
    await loadScripts();

    clickNew();

    expect(dialog.open).toBe(false);
    await vi.waitFor(() => expect(warning()).not.toBeNull());
  });

  it("does not open the dialog for a floor missing from the setting and names that floor", async () => {
    const dialog = page({ floors: ["２Fフロア"], selected: "新館フロア" });
    await loadScripts();

    clickNew();

    expect(dialog.open).toBe(false);
    await vi.waitFor(() => expect(warning()?.querySelector(".toast__text")?.textContent).toContain("新館フロア"));
  });
});

describe("daily log list: choosing the date", () => {
  it("moves to the new form when no record exists for the floor and date", async () => {
    page();
    const { fetchMock, calls } = controllableFetch();
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    await loadScripts();

    clickNew();
    dateInput().value = "2026-12-01";
    submitNext();
    respond(calls[0], { exists: false, url: "/daily_log/new?floor=%EF%BC%92F&date=2026-12-01" });

    await vi.waitFor(() => expect(assign).toHaveBeenCalledTimes(1));
    expect(String(fetchMock.mock.calls[0][0])).toContain("floor=%EF%BC%92F%E3%83%95%E3%83%AD%E3%82%A2");
    expect(String(fetchMock.mock.calls[0][0])).toContain("date=2026-12-01");
    expect(assign).toHaveBeenCalledWith("/daily_log/new?floor=%EF%BC%92F&date=2026-12-01");
  });

  it("shows the existing record and does not move when one already exists", async () => {
    page();
    const { calls } = controllableFetch();
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    await loadScripts();

    clickNew();
    submitNext();
    respond(calls[0], { exists: true, url: "/daily_log/7" });

    await vi.waitFor(() => expect(existsBox().hidden).toBe(false));
    expect(assign).not.toHaveBeenCalled();
    expect(document.querySelector("[data-daily-log-edit]").getAttribute("href")).toBe("/daily_log/7");
  });

  it("hides the existing-record notice when the date changes", async () => {
    page();
    const { calls } = controllableFetch();
    await loadScripts();

    clickNew();
    submitNext();
    respond(calls[0], { exists: true, url: "/daily_log/7" });
    await vi.waitFor(() => expect(existsBox().hidden).toBe(false));

    dateInput().value = "2026-12-02";
    dateInput().dispatchEvent(new Event("input"));

    expect(existsBox().hidden).toBe(true);
  });

  it("keeps the dialog open and shows a warning when the check fails", async () => {
    const dialog = page();
    const { calls } = controllableFetch();
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    await loadScripts();

    clickNew();
    submitNext();
    respond(calls[0], { error: "x" }, false);

    await vi.waitFor(() => expect(warning()).not.toBeNull());
    expect(dialog.open).toBe(true);
    expect(assign).not.toHaveBeenCalled();
  });

  it("aborts the earlier check when the date changes or 'next' is pressed again", async () => {
    page();
    const { calls } = controllableFetch();
    await loadScripts();

    clickNew();
    submitNext();
    dateInput().value = "2026-12-03";
    dateInput().dispatchEvent(new Event("input"));
    expect(calls[0].signal.aborted).toBe(true);

    submitNext();
    expect(calls[1].signal.aborted).toBe(false);
    submitNext();
    expect(calls[1].signal.aborted).toBe(true);
    expect(warning()).toBeNull();
  });

  it("ignores a late answer that arrives after the dialog was closed", async () => {
    const dialog = page();
    const { calls } = controllableFetch();
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    await loadScripts();

    clickNew();
    submitNext();
    const deliver = respondLate(calls[0]);
    await flush();
    closeButton().requestSubmit();
    expect(calls[0].signal.aborted).toBe(true);

    deliver({ exists: false, url: "/daily_log/new" });
    await flush();

    expect(dialog.open).toBe(false);
    expect(assign).not.toHaveBeenCalled();
    expect(existsBox().hidden).toBe(true);
    expect(warning()).toBeNull();
  });

  it("ignores a late existing-record answer that arrives after the date was changed", async () => {
    const dialog = page();
    const { calls } = controllableFetch();
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    await loadScripts();

    clickNew();
    submitNext();
    const deliver = respondLate(calls[0]);
    await flush();
    dateInput().value = "2026-12-03";
    dateInput().dispatchEvent(new Event("input"));
    expect(calls[0].signal.aborted).toBe(true);

    deliver({ exists: true, url: "/daily_log/7" });
    await flush();

    expect(dialog.open).toBe(true);
    expect(assign).not.toHaveBeenCalled();
    expect(existsBox().hidden).toBe(true);
    expect(warning()).toBeNull();
  });
});

describe("daily log list: going back", () => {
  it("closes a dialog that comes back open from the back/forward cache", async () => {
    const dialog = page();
    await loadScripts();
    clickNew();
    expect(dialog.open).toBe(true);

    const pageshow = new Event("pageshow");
    Object.defineProperty(pageshow, "persisted", { value: true });
    window.dispatchEvent(pageshow);

    expect(dialog.open).toBe(false);
  });
});
