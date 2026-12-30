import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

function renderList() {
  document.body.innerHTML = `
    <div data-picker>
      <input data-picker-query>
      <span role="radiogroup">
        <input type="radio" name="ward" value="" checked>
        <input type="radio" name="ward" value="A">
        <input type="radio" name="ward" value="daycare-1">
        <input type="radio" name="ward" value="daycare-2">
      </span>
      <span data-picker-count></span><p data-picker-note hidden></p>
      <table><tbody>
        <tr data-id="100" data-kana="ｻﾞｲｼｮ" data-ward="A" data-in="1" data-daycare="1,2"><td data-room-cell data-room-value="101-1" data-away-value=""></td></tr>
        <tr data-id="200" data-kana="ﾀｲｼｮ" data-ward="A" data-in="0" data-daycare="1"><td data-room-cell data-room-value="" data-away-value="退所 2026/5/1">退所 2026/5/1</td></tr>
        <tr data-id="300" data-kana="ﾍﾞﾂ" data-ward="B" data-in="1" data-daycare="2"><td data-room-cell data-room-value="202-1" data-away-value=""></td></tr>
      </tbody></table>
    </div>`;
}

function choose(value) {
  const radio = document.querySelector(`input[name="ward"][value="${value}"]`);
  radio.checked = true;
  radio.dispatchEvent(new Event("change", { bubbles: true }));
}

function rows() {
  return [...document.querySelectorAll("tbody tr")];
}

beforeEach(async () => {
  vi.resetModules();
  renderList();
  await import("../../app/static/js/kana.js");
  await import("../../app/static/js/incremental.js");
  await import("../../app/static/js/resident-list.js");
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.resetModules();
});

describe("resident list weekday filtering", () => {
  it("shows each scheduled resident and restores the ordinary room display when the filter changes", () => {
    choose("daycare-1");
    expect(rows().map((row) => row.hidden)).toEqual([false, false, true]);
    expect(rows()[1].classList.contains("is-muted")).toBe(false);
    expect(rows()[1].querySelector("[data-room-cell]").textContent).toBe("");
    expect(document.querySelector("[data-picker-count]").textContent).toBe("2");

    choose("");
    expect(rows().map((row) => row.hidden)).toEqual([false, true, false]);
    expect(rows()[1].classList.contains("is-muted")).toBe(true);
    expect(rows()[1].querySelector("[data-room-cell]").textContent).toBe("退所 2026/5/1");
  });

  it("keeps ID search across the full directory and does not keep the weekday room state", () => {
    choose("daycare-1");
    const input = document.querySelector("[data-picker-query]");
    input.value = "200";
    input.dispatchEvent(new Event("input", { bubbles: true }));

    expect(rows().map((row) => row.hidden)).toEqual([true, false, true]);
    expect(rows()[1].classList.contains("is-muted")).toBe(true);
    expect(rows()[1].querySelector("[data-room-cell]").textContent).toBe("退所 2026/5/1");
  });
});
