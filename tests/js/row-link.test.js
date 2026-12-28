import { afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

// 一覧表の行の主要なリンク先（data-row-link）。動きは data-table.js が受け持つ。
beforeAll(async () => {
  await import("../../app/static/js/data-table.js");
});

beforeEach(() => {
  Object.defineProperty(window, "location", { configurable: true, writable: true, value: { href: "http://localhost/start" } });
  document.body.innerHTML = `
    <table class="data-table"><thead><tr><th>氏名</th><th>操作</th></tr></thead><tbody>
      <tr data-row-link="/residents/1"><td><span class="name">架空 1</span></td><td><button type="button" class="inner">別の操作</button></td></tr>
      <tr data-row-link="/residents/2"><td><span class="name">架空 2</span></td><td><button type="button" data-row-link-open>開く</button></td></tr>
      <tr><td><span class="name">架空 3</span></td><td></td></tr>
    </tbody></table>`;
});

afterEach(() => {
  window.getSelection()?.removeAllRanges();
  document.body.innerHTML = "";
});

function rows() {
  return document.querySelectorAll("tbody tr");
}

function selectText(element) {
  const range = document.createRange();
  range.selectNodeContents(element);
  window.getSelection().removeAllRanges();
  window.getSelection().addRange(range);
}

describe("row primary link", () => {
  it("opens the row's link when the row is pressed outside its controls", () => {
    rows()[0].querySelector(".name").click();

    expect(window.location.href).toBe("/residents/1");
  });

  it("leaves the row's own controls to their own behaviour", () => {
    rows()[0].querySelector(".inner").click();

    expect(window.location.href).toBe("http://localhost/start");
  });

  it("does nothing for a row without a primary link", () => {
    rows()[2].querySelector(".name").click();

    expect(window.location.href).toBe("http://localhost/start");
  });

  it("does not open the link while text in the row is being selected", () => {
    selectText(rows()[0].querySelector(".name"));
    rows()[0].querySelector(".name").click();

    expect(window.location.href).toBe("http://localhost/start");
  });

  it("still opens from the keyboard control while text is selected", () => {
    selectText(rows()[1].querySelector(".name"));
    rows()[1].querySelector("[data-row-link-open]").click();

    expect(window.location.href).toBe("/residents/2");
  });

  it("opens again after the selection is cleared", () => {
    selectText(rows()[0].querySelector(".name"));
    window.getSelection().removeAllRanges();
    rows()[0].querySelector(".name").click();

    expect(window.location.href).toBe("/residents/1");
  });

  it("lets the page take over the opening with rowlink:open", () => {
    let detail = null;
    rows()[0].addEventListener("rowlink:open", (event) => {
      detail = event.detail;
      event.preventDefault();
    });
    rows()[0].querySelector(".name").click();

    expect(detail).toEqual({ url: "/residents/1" });
    expect(window.location.href).toBe("http://localhost/start");
  });
});
