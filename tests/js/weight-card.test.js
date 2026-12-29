import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function listPage() {
  document.body.innerHTML = `
    <main>
      <table class="data-table" id="weight-list"><tbody>
        <tr data-row-link="/weights/1"><td data-field="name"><button type="button" class="weight-list__name" data-row-link-open>架空 1</button></td></tr>
        <tr data-row-link="/weights/2"><td data-field="name"><button type="button" class="weight-list__name" data-row-link-open>架空 2</button></td></tr>
      </tbody></table>
      <dialog id="weight-dialog" aria-label="体重の推移">
        <div class="dialog__bar"><h2 class="page-title" data-dialog-title></h2>
          <form method="dialog"><button type="submit">閉じる</button></form></div>
        <div class="dialog__content" id="weight-card-content"></div>
      </dialog>
    </main>`;
  const dialog = document.getElementById("weight-dialog");
  dialog.showModal = vi.fn(() => dialog.setAttribute("open", ""));
  dialog.close = vi.fn(() => dialog.removeAttribute("open"));
  return dialog;
}

function cardHtml(name) {
  return `
    <h2 class="dialog__title">${name}</h2>
    <div class="weight-range"><span role="radiogroup">
      <label><input type="radio" name="weight-range" value="1m" checked><span>1か月</span></label>
      <label><input type="radio" name="weight-range" value="6m"><span>6か月</span></label>
    </span></div>
    <section data-weight-period="1m"><table class="data-table"><tbody><tr><td>1m</td></tr></tbody></table></section>
    <section data-weight-period="6m" hidden><table class="data-table"><tbody><tr><td>6m</td></tr></tbody></table></section>`;
}

async function loadScripts() {
  vi.resetModules();
  await import("../../app/static/js/dialog-content.js");
  await import("../../app/static/js/data-table.js");
  await import("../../app/static/js/weight-card.js");
}

function okResponse(html) {
  return { ok: true, status: 200, text: async () => html };
}

describe("weight card dialog", () => {
  it("opens the card of the pressed row from its name button", async () => {
    const dialog = listPage();
    const fetchMock = vi.fn().mockResolvedValue(okResponse(cardHtml("架空 1")));
    vi.stubGlobal("fetch", fetchMock);
    await loadScripts();

    document.querySelector(".weight-list__name").click();
    await vi.waitFor(() => expect(dialog.open).toBe(true));

    expect(String(fetchMock.mock.calls[0][0])).toBe("/weights/1");
    expect(dialog.querySelector("[data-dialog-title]").textContent).toContain("架空 1");
    expect(dialog.querySelector(".dialog__title")).toBeNull();
  });

  it("opens the resident's card from a button on a page without the list", async () => {
    const dialog = listPage();
    document.getElementById("weight-list").outerHTML = '<button type="button" data-weight-open="2">体重推移表</button>';
    const fetchMock = vi.fn().mockResolvedValue(okResponse(cardHtml("架空 2")));
    vi.stubGlobal("fetch", fetchMock);
    await loadScripts();

    document.querySelector("[data-weight-open]").click();
    await vi.waitFor(() => expect(dialog.open).toBe(true));

    expect(String(fetchMock.mock.calls[0][0])).toBe("/weights/2");
  });

  it("keeps the chosen period for the next card and resets to one month on a new page", async () => {
    const dialog = listPage();
    const content = dialog.querySelector("#weight-card-content");
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(okResponse(cardHtml("架空 1")))
      .mockResolvedValueOnce(okResponse(cardHtml("架空 2")));
    vi.stubGlobal("fetch", fetchMock);
    await loadScripts();

    document.querySelectorAll("tr[data-row-link]")[0].click();
    await vi.waitFor(() => expect(dialog.querySelector("[data-dialog-title]").textContent).toBe("架空 1"));
    const sixMonths = content.querySelector('input[value="6m"]');
    sixMonths.checked = true;
    sixMonths.dispatchEvent(new Event("change", { bubbles: true }));
    expect(content.querySelector('[data-weight-period="6m"]').hidden).toBe(false);

    dialog.removeAttribute("open");
    document.querySelectorAll("tr[data-row-link]")[1].click();
    // 2人目のカードが出てから期間を確かめる（1人目のカードが残ったまま判定しない）
    await vi.waitFor(() => expect(dialog.querySelector("[data-dialog-title]").textContent).toBe("架空 2"));
    expect(content.querySelector('[data-weight-period="6m"]').hidden).toBe(false);
    expect(content.querySelector('[data-weight-period="1m"]').hidden).toBe(true);
  });

  it("starts at one month again when the page is opened afresh", async () => {
    const dialog = listPage();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(okResponse(cardHtml("架空 1"))));
    await loadScripts();

    document.querySelectorAll("tr[data-row-link]")[0].click();
    await vi.waitFor(() => expect(dialog.open).toBe(true));
    const sixMonths = dialog.querySelector('input[value="6m"]');
    sixMonths.checked = true;
    sixMonths.dispatchEvent(new Event("change", { bubbles: true }));

    // 画面を開き直す（ページの読み込みをやり直す）
    listPage();
    await loadScripts();
    document.querySelector("tr[data-row-link]").click();
    const content = document.getElementById("weight-card-content");
    await vi.waitFor(() => expect(content.querySelector('[data-weight-period="1m"]')?.hidden).toBe(false));
    expect(content.querySelector('[data-weight-period="6m"]').hidden).toBe(true);
  });

  it("shows the failure inside the open dialog and still opens another row afterwards", async () => {
    const dialog = listPage();
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: false, status: 503, text: async () => "テスト用の失敗本文" })
      .mockResolvedValueOnce(okResponse(cardHtml("架空 2")));
    vi.stubGlobal("fetch", fetchMock);
    await loadScripts();

    document.querySelectorAll("tr[data-row-link]")[0].click();
    await vi.waitFor(() => expect(dialog.querySelector("#weight-card-content").textContent)
      .toContain("テスト用の失敗本文"));

    dialog.removeAttribute("open");
    document.querySelectorAll("tr[data-row-link]")[1].click();
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(String(fetchMock.mock.calls[1][0])).toBe("/weights/2");
  });

  it("ignores a second row while the first card is still loading", async () => {
    listPage();
    let finish;
    const pending = new Promise((resolve) => { finish = resolve; });
    const fetchMock = vi.fn(() => pending);
    vi.stubGlobal("fetch", fetchMock);
    await loadScripts();

    const [first, second] = document.querySelectorAll("tr[data-row-link]");
    first.click();
    second.click();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    finish(okResponse(cardHtml("架空 1")));
    await vi.waitFor(() => expect(document.getElementById("weight-dialog").querySelector("[data-dialog-title]").textContent).toContain("架空 1"));
  });
});

describe("weight card print button", () => {
  it("opens the print page for this resident in the chosen period", async () => {
    const dialog = listPage();
    Object.defineProperty(window, "location", { configurable: true, writable: true, value: { href: "http://localhost/weights/" } });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(okResponse(
      cardHtml("架空 1").replace("</h2>", '</h2><div class="weight-card__actions"><button type="button" data-weight-print="1">印刷</button></div>'),
    )));
    await loadScripts();

    document.querySelector(".weight-list__name").click();
    await vi.waitFor(() => expect(dialog.open).toBe(true));
    const sixMonths = dialog.querySelector('input[value="6m"]');
    sixMonths.checked = true;
    sixMonths.dispatchEvent(new Event("change", { bubbles: true }));
    dialog.querySelector("[data-weight-print]").click();

    expect(window.location.href).toBe("/weights/print?kind=individual&ptids=1&period=6m");
  });
});
