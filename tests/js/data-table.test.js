import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

beforeEach(() => {
  document.body.innerHTML = [
    '<table class="data-table"><thead><tr><th>ID</th></tr></thead>',
    '<tbody><tr><td>120</td></tr><tr><td>35</td></tr><tr><td>90</td></tr><tr><td></td></tr></tbody></table>',
  ].join("");
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.resetModules();
});

describe("sortable resident lists", () => {
  it("orders values both ways, keeps blanks last, and restores the starting order", async () => {
    await import("../../app/static/js/data-table.js");
    document.dispatchEvent(new Event("DOMContentLoaded"));

    const header = document.querySelector("th");
    const values = () => [...document.querySelectorAll("tbody tr")].map((row) => row.cells[0].textContent);

    header.querySelector("button").click();
    expect(values()).toEqual(["35", "90", "120", ""]);
    expect(header.getAttribute("aria-sort")).toBe("ascending");

    header.querySelector("button").click();
    expect(values()).toEqual(["120", "90", "35", ""]);
    expect(header.getAttribute("aria-sort")).toBe("descending");

    header.querySelector("button").click();
    expect(values()).toEqual(["120", "35", "90", ""]);
    expect(header.getAttribute("aria-sort")).toBe("none");
  });
});
