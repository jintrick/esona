import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const text = (key) => document.querySelector(`[data-calculated="${key}"]`).textContent;
const type = (name, value) => {
  const input = document.querySelector(`[name="${name}"]`);
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
};

const kindRow = (name, kinds, index) => `<li data-row>${kinds.map((kind) =>
  `<input type="radio" name="${name}-${index}-kind" value="${kind}">`).join("")}<button type="button" data-row-remove>削除</button></li>`;
const kindRows = (name, kinds, count) => `<div data-form-rows="${name}">
  <ol>${Array.from({ length: count }, (_, index) => kindRow(name, kinds, index)).join("")}</ol>
  <template data-row-template>${kindRow(name, kinds, "__index__")}</template>
  <button type="button" data-row-add>追加</button></div>`;

beforeAll(async () => {
  await import("../../app/static/js/form-rows.js");
});

beforeEach(async () => {
  vi.resetModules();
  const outputs = ["care_weighted_total", "nurse_per_staff", "care_per_staff", "visit_regular_count",
    "visit_temporary_count", "outing_count", "overnight_count"];
  document.body.innerHTML = `<div class="summary-editor"><form>
    ${[1, 2, 3, 4, 5].map((n) => `<input name="care_level${n}">`).join("")}
    <input name="nurse_staff"><input name="care_staff">
    ${kindRows("visit", ["定期", "臨時"], 6)}
    ${kindRows("outing", ["外出", "外泊"], 1)}
    ${outputs.map((key) => `<span data-calculated="${key}"></span>`).join("")}
  </form></div>`;
  window.FormRows.initialize();
  await import("../../app/static/js/daily-log.js");
});

describe("daily log calculated fields", () => {
  it("weights care levels by the square of the level and divides by staff", () => {
    for (const [index, count] of [9, 15, 7, 12, 2].entries()) type(`care_level${index + 1}`, String(count));
    type("nurse_staff", "3");
    expect(text("care_weighted_total")).toBe(String(9 + 60 + 63 + 192 + 50));
    expect(text("nurse_per_staff")).toBe("124.7");
    expect(text("care_per_staff")).toBe("");
  });

  it("leaves the per-staff values empty when the staff count is zero", () => {
    type("care_level1", "4");
    type("nurse_staff", "0");
    expect(text("nurse_per_staff")).toBe("");
  });

  it("counts regular and temporary visits and outings from the kind selections", () => {
    const select = (name, value) => {
      const element = document.querySelector(`[name="${name}"][value="${value}"]`);
      element.checked = true;
      element.dispatchEvent(new Event("change", { bubbles: true }));
    };
    select("visit-0-kind", "定期");
    select("visit-5-kind", "臨時");
    select("outing-0-kind", "外泊");
    expect(text("visit_regular_count")).toBe("1");
    expect(text("visit_temporary_count")).toBe("1");
    expect(text("outing_count")).toBe("0");
    expect(text("overnight_count")).toBe("1");

    document.querySelector('[data-form-rows="visit"] [data-row-add]').click();
    select("visit-6-kind", "臨時");
    expect(text("visit_temporary_count")).toBe("2");
    document.querySelector('[data-form-rows="visit"] [data-row-remove]').click();
    expect([text("visit_regular_count"), text("visit_temporary_count")]).toEqual(["0", "2"]);
  });
});
