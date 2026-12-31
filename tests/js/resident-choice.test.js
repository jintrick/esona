import { afterEach, beforeAll, describe, expect, it } from "vitest";

function fragment({ floors = false } = {}) {
  const row = (id, listed, ward = "") => `
    <tr data-ptid="${id + 4000}" data-id="${id}" data-kana="カクウ" data-ward="${ward}" data-listed="${listed ? 1 : 0}">
      <td>${id}</td><td><button type="button">架空${id}</button></td>
    </tr>`;
  const rows = floors
    ? row(101, true, "A") + row(102, true, "B") + row(900, false)
    : Array.from({ length: 12 }, (_, i) => row(101 + i, true)).join("") + row(900, false);
  const switcher = floors ? `
    <div role="radiogroup">
      <input type="radio" name="floor" value="A" checked>
      <input type="radio" name="floor" value="B">
    </div>` : "";
  return `
    <div data-resident-choice data-page-size="${floors ? 0 : 10}" data-search-note="探しています">
      <span><input type="text" data-choice-query></span>
      ${switcher}
      <span data-choice-count></span><p data-choice-note></p>
      <table class="data-table"><thead><tr><th>ID</th><th>氏名</th></tr></thead><tbody>${rows}</tbody></table>
      ${floors ? "" : '<button type="button" data-page-prev>前</button><span data-page-status></span><button type="button" data-page-next>次</button>'}
    </div>`;
}

function place({ dialog = false, floors = false } = {}) {
  document.body.innerHTML = dialog ? '<dialog open><div id="host"></div></dialog>' : '<main id="host"></main>';
  const host = document.querySelector("#host");
  host.innerHTML = fragment({ floors });
  window.ResidentChoice.initialize(host);
  return host;
}

const shownIds = (host) => [...host.querySelectorAll("tbody tr")]
  .filter((row) => !row.hidden).map((row) => row.dataset.id);
const ids = (from, to) => Array.from({ length: to - from + 1 }, (_, i) => String(from + i));

function type(host, value) {
  const input = host.querySelector("[data-choice-query]");
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

beforeAll(async () => {
  for (const name of ["kana", "incremental", "data-table", "resident-choice"]) {
    await import(`../../app/static/js/${name}.js`);
  }
});

afterEach(() => {
  document.body.innerHTML = "";
});

describe("resident choice", () => {
  it.each([false, true])("returns each selected internal ID once with dialog=%s", (dialog) => {
    const host = place({ dialog });
    const selected = [];
    host.addEventListener("resident-selected", (event) => selected.push(event.detail));
    window.ResidentChoice.initialize(host);
    window.ResidentChoice.initialize(host.querySelector("[data-resident-choice]"));

    host.querySelector('tr[data-id="102"] button').click();
    expect(selected).toEqual([4102]);
    host.querySelector('tr[data-id="103"] td').click();
    expect(selected).toEqual([4102, 4103]);
    host.querySelector("[data-choice-query]").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(selected).toEqual([4102, 4103]);
  });

  it("filters by floor, searches all people and restores the selected floor", () => {
    const host = place({ floors: true });
    expect(shownIds(host)).toEqual(["101"]);
    const floor = host.querySelector('input[value="B"]');
    floor.checked = true;
    floor.dispatchEvent(new Event("change", { bubbles: true }));
    expect(shownIds(host)).toEqual(["102"]);
    type(host, "900");
    expect(shownIds(host)).toEqual(["900"]);
    type(host, "101");
    expect(shownIds(host)).toEqual(["101"]);
    type(host, "");
    expect(shownIds(host)).toEqual(["102"]);
  });

  it("leaves a linked row to its link instead of returning the ID", () => {
    const host = place({ floors: true });
    const row = host.querySelector('tr[data-id="101"]');
    row.dataset.rowLink = "/residents/4101";
    const opened = [];
    const selected = [];
    host.addEventListener("rowlink:open", (event) => { event.preventDefault(); opened.push(event.detail.url); });
    host.addEventListener("resident-selected", (event) => selected.push(event.detail));
    row.querySelector("td").click();
    expect(opened).toEqual(["/residents/4101"]);
    expect(selected).toEqual([]);
  });

  it("lists the people of an extra option as current, and only while it is in effect", () => {
    document.body.innerHTML = `<main id="host">${fragment({ floors: true })}</main>`;
    const host = document.querySelector("#host");
    host.querySelector("[role=radiogroup]").insertAdjacentHTML("beforeend",
      '<input type="radio" name="floor" value="extra-1" data-floor-memory-skip><input type="radio" name="floor" value="extra-2" data-floor-memory-skip>');
    const left = host.querySelector('tr[data-id="900"]');
    left.dataset.faded = "1";
    left.dataset.options = "extra-1";
    left.insertAdjacentHTML("beforeend", "<td><span data-away>退所</span></td>");
    host.querySelector('tr[data-id="102"]').dataset.options = "extra-1";
    window.ResidentChoice.initialize(host);
    const choose = (value) => {
      const radio = host.querySelector(`input[value="${value}"]`);
      radio.checked = true;
      radio.dispatchEvent(new Event("change", { bubbles: true }));
    };
    const looksAway = () => [left.classList.contains("is-muted"), !left.querySelector("[data-away]").hidden];

    choose("extra-1");
    expect(shownIds(host)).toEqual(["102", "900"]);
    expect(looksAway()).toEqual([false, false]);
    type(host, "900");
    expect(looksAway()).toEqual([true, true]);
    type(host, "");
    choose("extra-2");                       // 該当する人がいない選択肢
    expect(shownIds(host)).toEqual([]);
    choose("A");
    expect(shownIds(host)).toEqual(["101"]);
    expect(looksAway()).toEqual([true, true]);
  });

  it("paginates, searches outside the initial list and resets after search and sorting", () => {
    const host = place();
    expect(shownIds(host)).toEqual(ids(101, 110));
    host.querySelector("[data-page-next]").click();
    expect(shownIds(host)).toEqual(["111", "112"]);
    type(host, "1");
    expect(shownIds(host)).toEqual(ids(101, 110));
    type(host, "900");
    expect(shownIds(host)).toEqual(["900"]);
    type(host, "");
    expect(shownIds(host)).toEqual(ids(101, 110));
    host.querySelector("[data-page-next]").click();
    host.querySelector("thead th button").click();
    host.querySelector("[data-page-next]").click();
    host.querySelector("thead th button").click();
    expect(shownIds(host)).toEqual(ids(103, 112).reverse());
  });
});
