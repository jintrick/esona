import { afterEach, expect, it } from "vitest";
import "../../app/static/js/switcher.js";

afterEach(() => {
  document.body.innerHTML = "";
});

it("submits the selected weekday and floor and leaves edits in the save form", () => {
  document.body.innerHTML = `
    <form method="get" data-switch-submit>
      <div data-ui="switcher">
        <input type="radio" name="weekday" value="1" checked>
        <input type="radio" name="weekday" value="2">
      </div>
      <div data-ui="switcher">
        <input type="radio" name="ward" value="A" checked>
        <input type="radio" name="ward" value="B">
      </div>
    </form>
    <form method="post">
      <input type="checkbox" name="selected" value="901:10">
    </form>
  `;

  const submissions = [];
  for (const form of document.forms) {
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      submissions.push(Object.fromEntries(new window.FormData(form)));
    });
  }

  document.querySelector('[name="weekday"][value="2"]').click();
  expect(submissions).toEqual([{ weekday: "2", ward: "A" }]);

  document.querySelector('[name="ward"][value="B"]').click();
  expect(submissions).toEqual([{ weekday: "2", ward: "A" }, { weekday: "2", ward: "B" }]);

  document.querySelector('[name="selected"]').click();
  expect(submissions).toHaveLength(2);
});
