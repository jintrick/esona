// 一覧表（table.data-table）の並べ替え。全ページ共通で、base.html が読み込む。
//
// 規則（docs/ui-guidelines.md）: 一覧表は標準で並べ替えできる。
//   - 見出しを押すたびに 昇順 → 降順 → 元の並び と切り替わる。
//   - 数値・日付・文字は自動で見分ける。文字は日本語の並び順で、文字の中の数字は数値として比べる（201 < 1001）。
//     漢字は読みの順にはならないので、氏名で並べたいときはフリガナの列を使う。
//   - 空の値は、昇順でも降順でも最後に置く。
// テンプレート側で指定できること:
//   - セルに data-sort-value="..."   表示と違う値で並べたいとき（例: 表示は 2026/11/16、値は 2026-11-16）
//   - 見出しに data-sort="off"        その列を並べ替えの対象にしない（操作のリンクが並ぶ列など）
//   - 見出しに data-sort-type="text"  自動判定を使わず、文字として並べる（number / date も可）
//   - table に data-sort="off"        その表全体を並べ替えの対象にしない
(function () {
  'use strict';

  const collator = new Intl.Collator('ja', { numeric: true, sensitivity: 'base' });
  const NUMBER = /^[-+]?\d{1,3}(,\d{3})*(\.\d+)?$|^[-+]?\d+(\.\d+)?$/;
  const DATE = /^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ T](\d{1,2}):(\d{2}))?$/;

  function cellValue(row, index) {
    const cell = row.cells[index];
    if (!cell) return '';
    return (cell.dataset.sortValue !== undefined ? cell.dataset.sortValue : cell.textContent).trim();
  }

  function dateKey(text) {
    const m = DATE.exec(text);
    if (!m) return null;
    const pad = (s) => String(s || 0).padStart(2, '0');
    return m[1] + pad(m[2]) + pad(m[3]) + pad(m[4]) + pad(m[5]);
  }

  // 列の種類を決める。空でない値がすべて数値なら number、すべて日付なら date、それ以外は text。
  function detectType(values) {
    const filled = values.filter((v) => v !== '');
    if (filled.length === 0) return 'text';
    if (filled.every((v) => NUMBER.test(v))) return 'number';
    if (filled.every((v) => DATE.test(v))) return 'date';
    return 'text';
  }

  function comparer(type) {
    if (type === 'number') return (a, b) => Number(a.replace(/,/g, '')) - Number(b.replace(/,/g, ''));
    if (type === 'date') return (a, b) => (dateKey(a) || '').localeCompare(dateKey(b) || '');
    return (a, b) => collator.compare(a, b);
  }

  function setUp(table) {
    if (table.dataset.sort === 'off' || !table.tHead || table.tBodies.length === 0) return;
    const body = table.tBodies[0];
    const headers = Array.from(table.tHead.rows[0].cells);
    const original = Array.from(body.rows);       // 元の並び（サーバーが返した順）
    let current = { index: -1, direction: 'none' };

    function apply(index, direction) {
      const rows = Array.from(body.rows);
      let sorted;
      if (direction === 'none') {
        sorted = original.filter((r) => r.parentNode === body);
      } else {
        const type = headers[index].dataset.sortType || detectType(rows.map((r) => cellValue(r, index)));
        const compare = comparer(type);
        const sign = direction === 'ascending' ? 1 : -1;
        const order = new Map(rows.map((r, i) => [r, i]));
        sorted = rows.slice().sort((ra, rb) => {
          const a = cellValue(ra, index), b = cellValue(rb, index);
          if (a === '' || b === '') return (a === '' ? 1 : 0) - (b === '' ? 1 : 0) || order.get(ra) - order.get(rb);
          return sign * compare(a, b) || order.get(ra) - order.get(rb);   // 同じ値なら今の順を保つ
        });
      }
      const fragment = document.createDocumentFragment();
      for (const r of sorted) fragment.appendChild(r);
      body.appendChild(fragment);
      headers.forEach((th, i) => {
        if (th.dataset.sortable !== 'true') return;
        th.setAttribute('aria-sort', i === index ? direction : 'none');
      });
      current = { index, direction };
      // 並べ替えたことを知らせる（利用者選択のページ区切りが、1ページ目から出し直すために使う）
      table.dispatchEvent(new CustomEvent("data-table:sort", { bubbles: true }));
    }

    headers.forEach((th, index) => {
      if (th.dataset.sort === 'off' || th.textContent.trim() === '') return;
      th.dataset.sortable = 'true';
      th.setAttribute('aria-sort', 'none');
      const label = th.textContent.trim();
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'data-table__sort';
      button.title = label + 'で並べ替え';
      while (th.firstChild) button.appendChild(th.firstChild);
      th.appendChild(button);
      button.addEventListener('click', () => {
        const next = current.index !== index ? 'ascending'
          : current.direction === 'ascending' ? 'descending'
          : current.direction === 'descending' ? 'none' : 'ascending';
        apply(index, next);
      });
    });
  }

  function initialize(root = document) {
    const tables = [...(root.matches?.('table.data-table') ? [root] : []), ...root.querySelectorAll('table.data-table')];
    for (const table of tables) setUp(table);
  }
  window.DataTable = { initialize };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => initialize());
  else initialize();
})();
