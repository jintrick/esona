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

it("re-filters the rows from the checked floor when the page comes back from history", () => {
  document.body.innerHTML = `
    <div data-ui="switcher" data-switch-rows="#rows">
      <input type="radio" name="floor" value="" checked>
      <input type="radio" name="floor" value="A">
    </div>
    <table id="rows"><tbody>
      <tr data-filter-value="A"><td>a</td></tr>
      <tr data-filter-value="B"><td>b</td></tr>
    </tbody></table>`;
  // 戻る前に押された状態が、表と食い違って残っている（change は起きない）
  document.querySelector('[name="floor"][value="A"]').checked = true;
  const rows = [...document.querySelectorAll("#rows tbody tr")];
  expect(rows.map((row) => row.hidden)).toEqual([false, false]);

  window.dispatchEvent(Object.assign(new Event("pageshow"), { persisted: true }));

  expect(rows.map((row) => row.hidden)).toEqual([false, true]);
});

it("restores the GET switcher to the state the page was rendered with when returning from history", () => {
  document.body.innerHTML = `
    <form method="get" data-switch-submit>
      <div data-ui="switcher"><input type="radio" name="ward" value="A" checked><input type="radio" name="ward" value="B"></div>
    </form>`;
  document.querySelector('[name="ward"][value="B"]').checked = true;

  window.dispatchEvent(Object.assign(new Event("pageshow"), { persisted: true }));

  expect(document.querySelector('[name="ward"][value="A"]').checked).toBe(true);
  expect(document.querySelector('[name="ward"][value="B"]').checked).toBe(false);
});
