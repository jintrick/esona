import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

// 在所中でない人12人と、欄が空のときは並ばない人1人。
function fragment({ continues = false } = {}) {
  const row = (id, listed) => `
    <tr data-id="${id}" data-kana="カクウ" data-ward="" data-listed="${listed ? 1 : 0}">
      <td>${id}</td><td><a href="/to/${id}">架空${id}</a></td>
    </tr>`;
  const rows = Array.from({ length: 12 }, (_, i) => row(101 + i, true)).join("") + row(900, false);
  return `
    <h2 class="dialog__title">利用者を選ぶ</h2>
    <div data-resident-choice data-page-size="10" data-search-note="全員から探しています。"${continues ? " data-continues" : ""}>
      <span><input type="text" data-choice-query></span>
      <span data-choice-count></span><p data-choice-note></p>
      <table class="data-table"><thead><tr><th>ID</th><th>氏名</th></tr></thead><tbody>${rows}</tbody></table>
      <button type="button" data-page-prev>前のページ</button><span data-page-status></span>
      <button type="button" data-page-next>次のページ</button>
    </div>`;
}

let dialog;

async function open(options) {
  document.body.innerHTML = `<main><button type="button" data-resident-picker-url='"/list"'>選ぶ</button></main>`;
  const fetchMock = vi.fn(async (url) => ({
    ok: true, status: 200,
    text: async () => (url === "/list" ? fragment(options) : `<p>続き ${new window.URL(url).pathname}</p>`),
  }));
  vi.stubGlobal("fetch", fetchMock);
  document.querySelector("[data-resident-picker-url]").click();
  await vi.waitFor(() => expect(document.querySelector("tbody")).not.toBeNull());
  dialog = document.querySelector("dialog");
  return fetchMock;
}

const shownIds = () => [...dialog.querySelectorAll("tbody tr")].filter((tr) => !tr.hidden).map((tr) => tr.dataset.id);
const ids = (from, to) => Array.from({ length: to - from + 1 }, (_, i) => String(from + i));

function type(value) {
  const input = dialog.querySelector("[data-choice-query]");
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

// スクリプトは document に処理を登録するので、1回だけ読み込む。
beforeAll(async () => {
  window.HTMLDialogElement.prototype.showModal = function showModal() { this.setAttribute("open", ""); };
  for (const name of ["kana", "incremental", "data-table", "dialog-content", "resident-picker-button"]) {
    await import(`../../app/static/js/${name}.js`);
  }
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("resident picker component", () => {
  it("searches people outside the initial list", async () => {
    await open();

    type("900");

    expect(shownIds()).toEqual(["900"]);
  });

  it("returns to the first page when the search is typed, changed or cleared", async () => {
    await open();
    const nextPage = () => dialog.querySelector("[data-page-next]").click();

    for (const value of ["1", "ｶｸｳ", ""]) {
      nextPage();
      type(value);
      expect(shownIds()).toEqual(ids(101, 110));
    }
  });

  it("shows ten people per page and restarts from the top of the whole list after sorting", async () => {
    await open();
    expect(shownIds()).toEqual(ids(101, 110));

    dialog.querySelector("[data-page-next]").click();
    expect(shownIds()).toEqual(["111", "112"]);

    const sortById = dialog.querySelector("thead th button");
    sortById.click(); // 昇順
    dialog.querySelector("[data-page-next]").click();
    sortById.click(); // 降順
    // 900 は欄が空のときの対象外なので、降順の先頭は 112
    expect(shownIds()).toEqual(ids(103, 112).reverse());
  });

  it("navigates once with the person's own link when the name or the row is pressed", async () => {
    await open();
    const followed = [];
    dialog.addEventListener("click", (event) => {
      const link = event.target.closest("a");
      if (!link) return;
      followed.push(link.getAttribute("href"));
      event.preventDefault(); // jsdom はページを移れない
    });

    dialog.querySelector('a[href="/to/102"]').click();
    dialog.querySelector('tr[data-id="103"] td').click();

    expect(followed).toEqual(["/to/102", "/to/103"]);
  });

  it("shows the next content of the selected person once in the same dialog", async () => {
    const fetchMock = await open({ continues: true });

    dialog.querySelector('tr[data-id="103"] td').click();
    await vi.waitFor(() => expect(dialog.textContent).toContain("続き /to/103"));

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(document.querySelectorAll("dialog")).toHaveLength(1);
    expect(dialog.querySelector("table")).toBeNull();
  });
});
