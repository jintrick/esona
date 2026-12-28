import { afterEach, expect, it } from "vitest";
import "../../app/static/js/daycare-absence.js";

afterEach(() => {
  document.body.innerHTML = "";
});

function rowForm(checked) {
  document.body.innerHTML = `
    <form method="post" action="/daycare-absence/check" data-daycare-check
          data-check-url="/daycare-absence/check" data-uncheck-url="/daycare-absence/uncheck">
      <input type="hidden" name="record" value="1000|1|1151280015|16|1|0">
      <input type="hidden" name="version" value="0">
      <input type="checkbox" name="done" ${checked ? "checked" : ""}>
    </form>`;
  const form = document.querySelector("form");
  const submissions = [];
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submissions.push(form.getAttribute("action"));
  });
  return { form, input: form.querySelector('input[type="checkbox"]'), submissions };
}

it("sends the check address when the switch is turned on, and the uncheck address when it is turned off", () => {
  const on = rowForm(false);
  on.input.click();
  expect(on.submissions).toEqual(["/daycare-absence/check"]);
  expect(on.input.disabled).toBe(true);

  const off = rowForm(true);
  off.input.click();
  expect(off.submissions).toEqual(["/daycare-absence/uncheck"]);
});

it("re-enables the switch and restores the saved state when the page is shown again", () => {
  const { form, input } = rowForm(false);
  input.click();
  expect(input.disabled).toBe(true);

  window.dispatchEvent(new Event("pageshow"));
  expect(input.disabled).toBe(false);
  expect(input.checked).toBe(false);
  expect(form.querySelector('input[name="version"]').value).toBe("0");
});
