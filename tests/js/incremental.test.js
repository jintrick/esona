import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

beforeEach(() => {
  document.body.innerHTML = [
    '<form>',
    '<span class="incremental">',
    '<input type="text" data-incremental-rows="#residents">',
    '<button type="button" data-incremental-clear hidden>消す</button>',
    '</span>',
    '</form>',
    '<span data-incremental-count="#residents"></span>',
    '<table id="residents"><tbody>',
    '<tr data-id="120" data-kana="ｻﾄｳ ﾀﾛｳ"><td>佐藤太郎</td></tr>',
    '<tr data-id="1200" data-kana="ﾐﾎﾝ ﾀﾛｳ"><td>見本太郎</td></tr>',
    '</tbody></table>',
  ].join("");
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.resetModules();
});

describe("incremental resident search", () => {
  it("filters by ID and normalized kana, blocks Enter, and clears on Escape", async () => {
    await import("../../app/static/js/kana.js");
    await import("../../app/static/js/incremental.js");
    document.dispatchEvent(new Event("DOMContentLoaded"));

    const input = document.querySelector("input");
    const rows = [...document.querySelectorAll("tbody tr")];
    const count = document.querySelector("[data-incremental-count]");

    input.value = "12";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(rows.map((row) => row.hidden)).toEqual([false, false]);
    expect(count.textContent).toBe("2");

    input.value = "1200";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(rows.map((row) => row.hidden)).toEqual([true, false]);
    expect(count.textContent).toBe("1");

    input.value = "mihonn";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    expect(input.value).toBe("ﾐﾎﾝ");
    expect(rows.map((row) => row.hidden)).toEqual([true, false]);

    const enter = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
    input.dispatchEvent(enter);
    expect(enter.defaultPrevented).toBe(true);

    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(input.value).toBe("");
    expect(rows.map((row) => row.hidden)).toEqual([false, false]);
    expect(count.textContent).toBe("2");
  });
});
