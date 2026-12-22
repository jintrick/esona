// 切り替え（ui.switcher）: 選んだ値に合う行だけを一覧表に表示する。全ページ共通で、base.html が読み込む。
//
// 規則（docs/ui-guidelines.md）: 一覧の表示対象を絞るときは、文字での絞り込みではなく、切り替えを使う。
//   - 切り替えには data-switch-rows="一覧表のセレクタ" を付け、行には data-filter-value="値" を付ける。
//   - 値が空の選択肢は「すべて」。
//   - 選んだフロアを覚える・URL へ反映する動きは floor-memory.js が受け持つ（ここでは表の絞り込みだけ）。
//   - 件数を出したい場所には data-switch-count="一覧表のセレクタ" を付ける。
//   - 選択をURLに反映する場合は、GETフォームに data-switch-submit を付ける。
//   - 「戻る」で戻ったときは、選ばれている値に表を合わせ直す。GETフォームの選択は、表示と食い違わないよう元へ戻す。
(function () {
  'use strict';

  function filterTable(group, table) {
    const checked = group.querySelector('input[type=radio]:checked');
    const value = checked ? checked.value : '';
    let shown = 0;
    for (const row of table.tBodies[0].rows) {
      const hide = value !== '' && row.dataset.filterValue !== value;
      row.hidden = hide;
      if (!hide) shown += 1;
    }
    for (const el of document.querySelectorAll('[data-switch-count="' + group.dataset.switchRows + '"]')) el.textContent = String(shown);
  }

  function setUp(group, root) {
    const table = root.querySelector(group.dataset.switchRows);
    if (!table || table.tBodies.length === 0) return;
    group.addEventListener('change', () => filterTable(group, table));
    filterTable(group, table);
  }

  function initialize(root = document) {
    const groups = [...(root.matches?.('[data-switch-rows]') ? [root] : []), ...root.querySelectorAll('[data-switch-rows]')];
    for (const group of groups) setUp(group, root);
  }

  // 「戻る」などで表示したときは、表と選択を今の状態で合わせ直す。
  // 選択は autocomplete="off" で、ブラウザーが前の選択を復元しないので、サーバーが描いた URL どおりになる。
  // 戻る前の画面で押された選択（GETで送る切り替え）は、送る前の表示へ戻す。
  window.addEventListener('pageshow', () => {
    for (const form of document.querySelectorAll('form[data-switch-submit]')) form.reset();
    for (const group of document.querySelectorAll('[data-switch-rows]')) {
      const table = document.querySelector(group.dataset.switchRows);
      if (table && table.tBodies.length > 0) filterTable(group, table);
    }
  });

  window.Switcher = { initialize };
  document.addEventListener('change', (event) => {
    const input = event.target;
    if (!(input instanceof HTMLInputElement) || input.type !== 'radio' || !input.checked) return;
    if (input.closest('[data-ui="switcher"]') && input.form?.matches('form[method="get"][data-switch-submit]')) {
      input.form.requestSubmit();
    }
  });
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => initialize());
  else initialize();
})();
