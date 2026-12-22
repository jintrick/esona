import { afterEach, describe, expect, it, vi } from "vitest";

// 待機者の登録の利用者選択（在所中でない方を10名ずつ）と、フロアで選ぶ形の利用者選択の動き。
// 行は、サーバーが描いた並び（在所中でない方 → 在所中の方）のまま。

function waitingRows() {
  // 在所中でない方 101〜123（ID の大きい順に描かれる）、在所中の方 201・202（後ろに、隠して描かれる）
  const rows = [];
  for (let id = 123; id >= 101; id -= 1) {
    rows.push(`<tr data-pick-ptid="${id}" data-id="${id}" data-kana="ｶｸｳ ${id}" data-ward="" data-in="0">
      <td class="num">${id}</td><td><a href="#" data-calendar-resident="${id}">架空${id}</a></td></tr>`);
  }
  for (const id of [201, 202]) {
    rows.push(`<tr data-pick-ptid="${id}" data-id="${id}" data-kana="ｻﾞｲｼｮ ${id}" data-ward="２Fフロア" data-in="1" hidden>
      <td class="num">${id}</td><td><a href="#" data-calendar-resident="${id}">在所${id}</a></td></tr>`);
  }
  return rows.join("");
}

function waitingPage() {
  document.body.innerHTML = `
    <div class="picker" data-picker data-picker-listed="not_in_residence">
      <div class="toolbar">
        <span class="incremental"><input type="text" data-picker-query><button type="button" data-incremental-clear hidden>×</button></span>
        <span class="text-note">表示 <span data-picker-count>23</span>名</span>
      </div>
      <p class="text-note" data-picker-note hidden></p>
      <table class="data-table">
        <thead><tr><th>ID</th><th>氏名</th></tr></thead>
        <tbody>${waitingRows()}</tbody>
      </table>
      <nav class="pagination" data-pagination data-page-size="10">
        <button type="button" data-page-prev>前のページ</button>
        <span data-page-status></span>
        <button type="button" data-page-next>次のページ</button>
      </nav>
    </div>`;
  return document.querySelector("[data-picker]");
}

async function loadScripts() {
  vi.resetModules();
  await import("../../app/static/js/kana.js");
  await import("../../app/static/js/incremental.js");
  await import("../../app/static/js/pagination.js");
  await import("../../app/static/js/data-table.js");
  await import("../../app/static/js/resident-picker.js");
}

function visibleIds(picker) {
  return Array.from(picker.querySelectorAll("tbody tr"))
    .filter((row) => !row.hidden)
    .map((row) => row.dataset.id);
}

const type = (picker, text) => {
  const input = picker.querySelector("[data-picker-query]");
  input.value = text;
  input.dispatchEvent(new Event("input", { bubbles: true }));
};

afterEach(() => {
  document.body.innerHTML = "";
  vi.resetModules();
});

describe("waiting picker: people not in residence, ten at a time", () => {
  it("shows the first ten of the people not in residence, with the page status and the buttons", async () => {
    const picker = waitingPage();
    await loadScripts();

    expect(visibleIds(picker)).toEqual(["123", "122", "121", "120", "119", "118", "117", "116", "115", "114"]);
    expect(picker.querySelector("[data-picker-count]").textContent).toBe("23");
    expect(picker.querySelector("[data-page-status]").textContent).toBe("1 / 3 ページ");
    expect(picker.querySelector("[data-page-prev]").disabled).toBe(true);
    expect(picker.querySelector("[data-page-next]").disabled).toBe(false);
  });

  it("moves forward and back, and stops at the first and the last page", async () => {
    const picker = waitingPage();
    await loadScripts();
    const next = picker.querySelector("[data-page-next]");
    const prev = picker.querySelector("[data-page-prev]");

    next.click();
    next.click();
    expect(visibleIds(picker)).toEqual(["103", "102", "101"]);
    expect(picker.querySelector("[data-page-status]").textContent).toBe("3 / 3 ページ");
    expect(next.disabled).toBe(true);

    prev.click();
    expect(visibleIds(picker)).toEqual(["113", "112", "111", "110", "109", "108", "107", "106", "105", "104"]);
  });

  it("sorts all of the people, then shows the first page of the sorted order", async () => {
    const picker = waitingPage();
    await loadScripts();
    picker.querySelector("[data-page-next]").click();
    picker.querySelector("[data-page-next]").click();
    expect(visibleIds(picker)).toEqual(["103", "102", "101"]);

    picker.querySelector("thead th .data-table__sort").click();   // ID を昇順に
    expect(visibleIds(picker)).toEqual(["101", "102", "103", "104", "105", "106", "107", "108", "109", "110"]);
    expect(picker.querySelector("[data-page-status]").textContent).toBe("1 / 3 ページ");
  });

  it("searches all of the people (in residence too), ten at a time from the first page", async () => {
    const picker = waitingPage();
    await loadScripts();
    picker.querySelector("[data-page-next]").click();

    type(picker, "1");                                            // 101〜123 がすべて一致する
    expect(visibleIds(picker)).toEqual(["123", "122", "121", "120", "119", "118", "117", "116", "115", "114"]);
    expect(picker.querySelector("[data-picker-count]").textContent).toBe("23");
    expect(picker.querySelector("[data-page-status]").textContent).toBe("1 / 3 ページ");

    type(picker, "20");                                           // 在所中の方も一致する
    expect(visibleIds(picker)).toEqual(["201", "202"]);
    expect(picker.querySelector("[data-picker-count]").textContent).toBe("2");
    expect(picker.querySelector("[data-page-status]").textContent).toBe("1 / 1 ページ");
    expect(picker.querySelector("[data-page-next]").disabled).toBe(true);
  });

  it("goes back to the first page of the people not in residence when the search is cleared", async () => {
    const picker = waitingPage();
    await loadScripts();
    picker.querySelector("[data-page-next]").click();
    type(picker, "20");
    expect(visibleIds(picker)).toEqual(["201", "202"]);

    const input = picker.querySelector("[data-picker-query]");
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(input.value).toBe("");
    expect(visibleIds(picker)).toEqual(["123", "122", "121", "120", "119", "118", "117", "116", "115", "114"]);
    expect(picker.querySelector("[data-picker-count]").textContent).toBe("23");
  });
});

describe("floor picker: the people in residence of the chosen floor, no pages", () => {
  it("keeps the floor choice and shows no pages", async () => {
    document.body.innerHTML = `
      <div class="picker" data-picker>
        <input type="text" data-picker-query>
        <span role="radiogroup">
          <label><input type="radio" name="ward" value="" checked>すべて</label>
          <label><input type="radio" name="ward" value="２Fフロア">２F</label>
        </span>
        <span data-picker-count>2</span>
        <table class="data-table"><tbody>
          <tr data-pick-ptid="1" data-id="1" data-kana="ｱ" data-ward="２Fフロア" data-in="1"><td>1</td></tr>
          <tr data-pick-ptid="2" data-id="2" data-kana="ｲ" data-ward="３Fフロア" data-in="1"><td>2</td></tr>
          <tr data-pick-ptid="3" data-id="3" data-kana="ｳ" data-ward="２Fフロア" data-in="0" hidden><td>3</td></tr>
        </tbody></table>
      </div>`;
    await loadScripts();
    const picker = document.querySelector("[data-picker]");
    expect(visibleIds(picker)).toEqual(["1", "2"]);

    picker.querySelector('input[value="２Fフロア"]').click();
    expect(visibleIds(picker)).toEqual(["1"]);
    expect(picker.querySelector("[data-picker-count]").textContent).toBe("1");
    expect(picker.querySelector("[data-pagination]")).toBeNull();
  });
});
