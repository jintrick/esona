// 切り替え（ui.switcher）: 選んだ値に合う行だけを一覧表に表示する。全ページ共通で、base.html が読み込む。
//
// 規則（docs/ui-guidelines.md）: 一覧の表示対象を絞るときは、文字での絞り込みではなく、切り替えを使う。
//   - 切り替えには data-switch-rows="一覧表のセレクタ" を付け、行には data-filter-value="値" を付ける。
//   - 値が空の選択肢は「すべて」。
//   - data-remember="名前" があれば、選んだ値をタブを閉じるまで覚えておき、同じ画面に戻ったときに復元する。
//     覚えた値が無いときは、サーバーが選んだ初期値（checked）のまま。
//   - 件数を出したい場所には data-switch-count="一覧表のセレクタ" を付ける。
//   - 選択をURLに反映する場合は、GETフォームに data-switch-submit を付ける。
(function () {
  'use strict';

  function storage() {
    try { return window.sessionStorage; } catch (e) { return null; }
  }

  function setUp(group, root) {
    const table = root.querySelector(group.dataset.switchRows);
    if (!table || table.tBodies.length === 0) return;
    const radios = Array.from(group.querySelectorAll('input[type=radio]'));
    const key = group.dataset.remember ? 'switcher.' + group.dataset.remember : null;
    const store = key ? storage() : null;

    function apply() {
      const checked = radios.find((r) => r.checked);
      const value = checked ? checked.value : '';
      let shown = 0;
      for (const row of table.tBodies[0].rows) {
        const hide = value !== '' && row.dataset.filterValue !== value;
        row.hidden = hide;
        if (!hide) shown += 1;
      }
      for (const el of document.querySelectorAll('[data-switch-count="' + group.dataset.switchRows + '"]')) el.textContent = String(shown);
    }

    if (store) {
      const saved = store.getItem(key);
      const match = saved === null ? null : radios.find((r) => r.value === saved);
      if (match) match.checked = true;
    }
    group.addEventListener('change', () => {
      const checked = radios.find((r) => r.checked);
      if (store && checked) store.setItem(key, checked.value);
      apply();
    });
    apply();
  }

  function initialize(root = document) {
    const groups = [...(root.matches?.('[data-switch-rows]') ? [root] : []), ...root.querySelectorAll('[data-switch-rows]')];
    for (const group of groups) setUp(group, root);
  }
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
