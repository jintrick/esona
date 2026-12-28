import { afterEach, beforeAll, describe, expect, it } from "vitest";

const row = (name, index) => `
  <li data-row>
    <input type="text" id="f_${name}-${index}-item" name="${name}-${index}-item">
    <input type="radio" name="${name}-${index}-state" value="new">
    <input type="radio" name="${name}-${index}-state" value="used">
    <input type="checkbox" name="${name}-${index}-checked" value="1">
    <button type="button" data-row-remove>削除</button>
  </li>`;

const component = (name, count) => `
  <div data-form-rows="${name}">
    <ol>${Array.from({ length: count }, (_, i) => row(name, i)).join("")}</ol>
    <template data-row-template>${row(name, "__index__")}</template>
    <button type="button" data-row-add>追加</button>
  </div>`;

function place(...components) {
  document.body.innerHTML = `<form>${components.join("")}</form>`;
  window.FormRows.initialize();
  return [...document.querySelectorAll("[data-form-rows]")];
}

const rows = (root) => [...root.querySelectorAll("li")];
const add = (root) => root.querySelector("[data-row-add]").click();
const remove = (root, index) => rows(root)[index].querySelector("[data-row-remove]").click();
const sent = () => [...new window.FormData(document.querySelector("form"))];
const names = (root) => [...root.querySelectorAll("ol [name]")].map((control) => control.name);

function fill(target, item, state, checked) {
  target.querySelector("[type=text]").value = item;
  target.querySelector(`[value="${state}"]`).checked = true;
  target.querySelector("[type=checkbox]").checked = checked;
}

beforeAll(async () => {
  await import("../../app/static/js/form-rows.js");
});

afterEach(() => {
  document.body.innerHTML = "";
});

describe("form rows", () => {
  describe("restoring removed rows", () => {
    function restorablePage() {
      const [root] = place(component("loans", 3).replace("data-form-rows", "data-row-restorable data-form-rows"));
      const restores = [];
      root.addEventListener("row-removed", (event) => restores.push(event.detail.restore));
      rows(root).forEach((target, index) => fill(target, `item-${index}`, index === 1 ? "used" : "new", index === 2));
      return { root, restores };
    }

    it.each([[[0, 1]], [[1, 0]]])("puts rows removed one after another back where they were (order %j)", (order) => {
      const { root, restores } = restorablePage();
      const before = sent();
      remove(root, 1);
      remove(root, 0);
      for (const index of order) expect(restores[index]()).toBe(true);
      expect(sent()).toEqual(before);
      expect(restores[0]()).toBe(false);
    });

    it("restores before the row added afterwards", () => {
      const { root, restores } = restorablePage();
      remove(root, 2);
      add(root);
      restores[0]();
      expect(rows(root).map((target) => target.querySelector("[type=text]").value)).toEqual(["item-0", "item-1", "item-2", ""]);
      expect(names(root).filter((name) => name.endsWith("item"))).toEqual([0, 1, 2, 3].map((i) => `loans-${i}-item`));
    });
  });

  it("moves a row together with what is in it and renumbers by position", () => {
    document.body.innerHTML = `<form><div data-form-rows="groups"><ol>${[0, 1, 2].map((i) => `
      <li data-row>
        <input type="hidden" name="groups-${i}-id" value="${i + 1}">
        <input type="radio" name="groups-${i}-state" value="new"${i === 1 ? " checked" : ""}>
        <input type="radio" name="groups-${i}-state" value="used"${i === 0 ? " checked" : ""}>
        <button type="button" data-row-move="up">上へ</button>
        <button type="button" data-row-move="down">下へ</button>
      </li>`).join("")}</ol><template data-row-template></template><button type="button" data-row-add></button></div></form>`;
    window.FormRows.initialize();
    const root = document.querySelector("[data-form-rows]");
    let moves = 0;
    root.addEventListener("row-moved", () => { moves += 1; });
    const move = (index, direction) => rows(root)[index].querySelector(`[data-row-move="${direction}"]`).click();

    move(1, "up");
    expect(sent()).toEqual([
      ["groups-0-id", "2"], ["groups-0-state", "new"],
      ["groups-1-id", "1"], ["groups-1-state", "used"],
      ["groups-2-id", "3"],
    ]);
    move(0, "up");
    move(2, "down");
    expect(moves).toBe(1);
    move(0, "down");
    expect(sent().map(([, value]) => value)).toEqual(["1", "used", "2", "new", "3"]);
  });

  it("keeps the remaining rows' values and renumbers them when a middle row is removed", () => {
    const [root] = place(component("loans", 3));
    fill(rows(root)[0], "A", "used", false);
    fill(rows(root)[1], "B", "new", true);
    fill(rows(root)[2], "C", "new", true);

    remove(root, 1);

    expect(sent()).toEqual([
      ["loans-0-item", "A"], ["loans-0-state", "used"],
      ["loans-1-item", "C"], ["loans-1-state", "new"], ["loans-1-checked", "1"],
    ]);
  });

  it("appends a blank numbered row and focuses its first control", () => {
    const [root] = place(component("loans", 2));
    fill(rows(root)[1], "B", "new", true);

    add(root);

    const added = rows(root)[2];
    expect(names(added)).toEqual(["loans-2-item", "loans-2-state", "loans-2-state", "loans-2-checked"]);
    expect([...new window.FormData(document.querySelector("form"))].filter(([name]) => name.startsWith("loans-2")))
      .toEqual([["loans-2-item", ""]]);
    expect(document.activeElement).toBe(added.querySelector("[type=text]"));
  });

  it("moves focus to the next row, the previous row, then the add button", () => {
    const [root] = place(component("loans", 3));
    const buttons = [...root.querySelectorAll("ol [data-row-remove]")];

    remove(root, 1);
    expect(document.activeElement).toBe(buttons[2]);
    remove(root, 1);
    expect(document.activeElement).toBe(buttons[0]);
    remove(root, 0);
    expect(document.activeElement).toBe(root.querySelector("[data-row-add]"));
  });

  it("announces each change once, after renumbering, even when initialized twice", () => {
    const [root] = place(component("loans", 2));
    window.FormRows.initialize();
    const seen = [];
    for (const type of ["row-added", "row-removed"]) {
      document.body.addEventListener(type, (event) => seen.push([type, event.detail, names(root).filter((n) => n.endsWith("item"))]));
    }

    add(root);
    const added = rows(root)[2];
    remove(root, 0);

    expect(seen).toEqual([
      ["row-added", added, ["loans-0-item", "loans-1-item", "loans-2-item"]],
      ["row-removed", null, ["loans-0-item", "loans-1-item"]],
    ]);
  });

  it("does not affect another instance on the same page", () => {
    const [loans, works] = place(component("loans", 2), component("works", 2));
    const sources = [];
    for (const type of ["row-added", "row-removed"]) {
      document.body.addEventListener(type, (event) => sources.push(event.target.dataset.formRows));
    }
    const before = names(loans);

    add(works);
    remove(works, 0);

    expect(names(loans)).toEqual(before);
    expect(sources).toEqual(["works", "works"]);
  });

  it("adds the first row to an empty component", () => {
    const [root] = place(component("loans", 0));

    add(root);

    expect(rows(root)).toHaveLength(1);
    expect(names(root)[0]).toBe("loans-0-item");
  });
});
