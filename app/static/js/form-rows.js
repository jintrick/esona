// 行を追加・削除できる入力欄（window.FormRows）。HTML は ui.form_rows（_ui.html）が出す。全ページ共通で、base.html が読み込む。
// 使い方と責務は docs/ui-guidelines.md 6.11。
//
// 項目名・id・label の番号は、先頭から続くように付け直す。追加と削除のたびに、付け直した後で
// row-added（detail は足した行）か row-removed（detail は null）を1回知らせる。行の中の部品は初期化しない。
// 「上へ」「下へ」（data-row-move）で並べ替えたときは、row-moved（detail は動かした行）を知らせる。
// data-row-restorable があるときは、row-removed の detail が { row, restore } になる。restore() は取り除いた行を
// 削除した場所へ戻し、row-restored（detail は戻した行）を知らせて true を返す。2回目以降は何もせず false。
(() => {
  const initialized = new WeakSet();
  const firstControl = "input:not([type=hidden]):not([disabled]), select:not([disabled]), textarea:not([disabled])";

  function setUp(root) {
    if (initialized.has(root)) return;
    initialized.add(root);
    const list = root.querySelector("ol");
    const template = root.querySelector("[data-row-template]");
    const add = root.querySelector("[data-row-add]");
    // 「名前-番号」と、その前に f_ や item- などが付いた属性値の、番号の部分
    const numbered = new RegExp(`^((?:[a-z]+[_-])?${root.dataset.formRows}-)(?:\\d+|__index__)(?=-|$)`);

    function renumber(row, index) {
      for (const element of [row, ...row.querySelectorAll("*")]) {
        for (const attribute of element.attributes) {
          if (attribute.name === "value") continue;
          const next = attribute.value.replace(numbered, `$1${index}`);
          if (next !== attribute.value) attribute.value = next;
        }
      }
    }

    function notify(type, detail) {
      root.dispatchEvent(new window.CustomEvent(type, { bubbles: true, detail }));
    }

    // 削除した場所の目印（コメント）を残し、取り除いた要素そのものを戻す。入力中の値がそのまま残る。
    // 番号や隣の行ではなく目印で覚えるので、続けて削除した行をどの順で戻しても並びが変わらない。
    function restorer(row, marker) {
      let restored = false;
      return () => {
        if (restored) return false;
        restored = true;
        renumber(row, "__index__");
        marker.replaceWith(row);
        // 後ろの行から付け直す。同じ番号のラジオが同時にできると、選択が消える。
        const rows = Array.from(list.children);
        for (let index = rows.length - 1; index >= 0; index -= 1) renumber(rows[index], index);
        row.querySelector(firstControl)?.focus();
        notify("row-restored", row);
        return true;
      };
    }

    add.addEventListener("click", () => {
      const row = document.importNode(template.content, true).firstElementChild;
      renumber(row, list.children.length);
      list.append(row);
      row.querySelector(firstControl)?.focus();
      notify("row-added", row);
    });

    // 隣の行と入れ替える。隣の行のほうを動かすので、押したボタンのフォーカスは残る。
    list.addEventListener("click", (event) => {
      const button = event.target.closest("[data-row-move]");
      const row = button?.closest("[data-row]");
      if (!row) return;
      const up = button.dataset.rowMove === "up";
      const other = up ? row.previousElementSibling : row.nextElementSibling;
      if (!other) return;
      const from = Array.from(list.children).indexOf(row);
      if (up) row.after(other);
      else row.before(other);
      // いったん空き番号にしてから付け直し、ラジオの選択が別の行と混ざらないようにする。
      renumber(row, "__index__");
      renumber(other, from);
      renumber(row, up ? from - 1 : from + 1);
      notify("row-moved", row);
    });

    list.addEventListener("click", (event) => {
      const row = event.target.closest("[data-row-remove]")?.closest("[data-row]");
      if (!row) return;
      const neighbor = row.nextElementSibling ?? row.previousElementSibling;
      let detail = null;
      if (root.hasAttribute("data-row-restorable")) {
        const marker = document.createComment("removed row");
        row.before(marker);
        detail = { row, restore: restorer(row, marker) };
      }
      row.remove();
      // 前の行から順に替える。替える先の番号は空いているので、ラジオの選択が別の行と混ざらない。
      Array.from(list.children).forEach(renumber);
      (neighbor?.querySelector("[data-row-remove]") ?? add).focus();
      notify("row-removed", detail);
    });
  }

  function initialize(host = document) {
    const roots = [
      ...(host.matches?.("[data-form-rows]") ? [host] : []),
      ...host.querySelectorAll("[data-form-rows]"),
    ];
    for (const root of roots) setUp(root);
  }

  window.FormRows = { initialize };
})();
