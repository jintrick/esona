import { beforeAll, describe, expect, it } from "vitest";
import { formRows } from "./variable-rows.fixture.js";

beforeAll(async () => {
  await import("../../app/static/js/form-rows.js");
  await import("../../app/static/js/error-summary.js");
});

function page() {
  document.body.innerHTML = `<div data-print-form="x">
    <div data-error-notice>notice</div>
    <section data-ui="error_summary"><span data-error-count>2</span>
      <ul><li><a href="#item-loans-1-item">second</a></li><li><a href="#item-loans-2-item">third</a></li></ul></section>
    <form>${formRows("loans", [{}, {}, {}])}</form></div>`;
  window.FormRows.initialize();
  window.ErrorSummary.initialize();
  return (index) => document.querySelectorAll("[data-row-remove]")[index].click();
}

const links = () => [...document.querySelectorAll("li a")].map((link) => [link.textContent, link.getAttribute("href")]);

describe("error summary with variable rows", () => {
  it("keeps each link on its own row when an earlier row is removed", () => {
    page()(0);
    expect(links()).toEqual([["second", "#item-loans-0-item"], ["third", "#item-loans-1-item"]]);
  });

  it("brings the error of a restored row back, pointing at the row's current id", () => {
    const remove = page();
    document.querySelector("[data-form-rows]").setAttribute("data-row-restorable", "");
    let restore;
    document.querySelector("form").addEventListener("row-removed", (event) => { restore = event.detail.restore; });
    remove(1);
    expect(document.querySelector("[data-error-count]").textContent).toBe("1");
    restore();
    expect(document.querySelector("[data-error-count]").textContent).toBe("2");
    expect(links()).toEqual([["second", "#item-loans-1-item"], ["third", "#item-loans-2-item"]]);
  });

  it("drops the errors of removed rows and hides the summary when none are left", () => {
    const remove = page();
    remove(1);
    expect(links()).toEqual([["third", "#item-loans-1-item"]]);
    expect(document.querySelector("[data-error-count]").textContent).toBe("1");
    remove(1);
    expect(document.querySelector('[data-ui="error_summary"]').hidden).toBe(true);
    expect(document.querySelector("[data-error-notice]").hidden).toBe(true);
  });
});
