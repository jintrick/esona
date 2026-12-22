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

// 問い合わせは、中止（signal の abort）されるまで解決しない。解決は test 側が行う。
function controllableFetch() {
  const calls = [];
  const fetchMock = vi.fn((url, options) => new Promise((resolve, reject) => {
    const call = { url: String(url), signal: options.signal, resolve, reject };
    calls.push(call);
    options.signal.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), { name: "AbortError" })));
  }));
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, calls };
}

function respond(call, body, ok = true) {
  call.resolve({ ok, status: ok ? 200 : 500, json: async () => body });
}

const warning = () => document.querySelector('[data-toast-id="daily-log-create"]');
const warningText = () => warning()?.querySelector(".toast__text")?.textContent;
const clickNew = () => document.querySelector("[data-daily-log-create]").click();
const submitNext = () => document.querySelector("[data-daily-log-open]").requestSubmit();
const dateInput = () => document.querySelector('[data-daily-log-open] input[name="date"]');
const existsBox = () => document.querySelector("[data-daily-log-exists]");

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

  it("does not open the dialog for 'すべて' and warns to choose a floor", async () => {
    const dialog = page({ selected: "" });
    const { fetchMock } = controllableFetch();
    await loadScripts();

    clickNew();

    expect(dialog.open).toBe(false);
    await vi.waitFor(() => expect(warningText()).toContain("フロアの切り替えで選んでください"));
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not open the dialog when no floor is configured and asks an administrator", async () => {
    const dialog = page({ floors: [], selected: "" });
    await loadScripts();

    clickNew();

    expect(dialog.open).toBe(false);
    await vi.waitFor(() => expect(warningText()).toContain("管理者に設定を頼んでください"));
  });

  it("does not open the dialog for a floor missing from the setting", async () => {
    const dialog = page({ floors: ["２Fフロア"], selected: "新館フロア" });
    await loadScripts();

    clickNew();

    expect(dialog.open).toBe(false);
    await vi.waitFor(() => expect(warningText()).toContain("「新館フロア」はフロアの設定に無いため"));
  });

  it("replaces the same warning instead of stacking a new one", async () => {
    page({ selected: "" });
    await loadScripts();

    clickNew();
    clickNew();

    expect(document.querySelectorAll('[data-toast-id="daily-log-create"]')).toHaveLength(1);
    expect(warning().dataset.toastCount).toBe("2");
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

  it("keeps the dialog open and warns when the check fails", async () => {
    const dialog = page();
    const { calls } = controllableFetch();
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    await loadScripts();

    clickNew();
    submitNext();
    respond(calls[0], { error: "x" }, false);

    await vi.waitFor(() => expect(warningText()).toContain("日誌を確認できませんでした"));
    expect(dialog.open).toBe(true);
    expect(assign).not.toHaveBeenCalled();
  });

  it("aborts the pending check when the dialog is closed, so a late answer moves nothing", async () => {
    const dialog = page();
    const { calls } = controllableFetch();
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    await loadScripts();

    clickNew();
    submitNext();
    document.querySelector('[data-daily-log-dialog] form[method="dialog"]').requestSubmit();

    expect(calls[0].signal.aborted).toBe(true);
    expect(dialog.open).toBe(false);
    expect(warning()).toBeNull();
    respond(calls[0], { exists: false, url: "/daily_log/new" });
    await Promise.resolve();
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
