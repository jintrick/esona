import { beforeEach, describe, expect, it, vi } from "vitest";

const text = (key) => document.querySelector(`[data-calculated="${key}"]`).textContent;
const type = (name, value) => {
  const input = document.querySelector(`[name="${name}"]`);
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
};

beforeEach(async () => {
  vi.resetModules();
  const outputs = ["care_weighted_total", "nurse_per_staff", "care_per_staff", "visit_regular_count",
    "visit_temporary_count", "outing_count", "overnight_count"];
  document.body.innerHTML = `<div class="summary-editor"><form>
    ${[1, 2, 3, 4, 5].map((n) => `<input name="care_level${n}">`).join("")}
    <input name="nurse_staff"><input name="care_staff">
    ${[1, 2].map((n) => `<input type="radio" name="visit_${n}_kind" value="定期"><input type="radio" name="visit_${n}_kind" value="臨時">`).join("")}
    <input type="radio" name="outing_1_kind" value="外出"><input type="radio" name="outing_1_kind" value="外泊">
    ${outputs.map((key) => `<span data-calculated="${key}"></span>`).join("")}
  </form></div>`;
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
    select("visit_1_kind", "定期");
    select("visit_2_kind", "臨時");
    select("outing_1_kind", "外泊");
    expect(text("visit_regular_count")).toBe("1");
    expect(text("visit_temporary_count")).toBe("1");
    expect(text("outing_count")).toBe("0");
    expect(text("overnight_count")).toBe("1");
  });
});
