// 体重推移表（/weights/）の「全体印刷」「簡易全体印刷」の押せる状態と、押したときの動作を定める。
// 押せる状態は、resident-list.js の絞り込みが済んだとき（picker:applied）に決める。
// 押すと、表示されている在所中の利用者の ptid を、表の並び（見出しの並べ替えの結果）のまま印刷用のページへ渡す。
// 検索欄に入力がある間は押せない。検索は退所した利用者も対象とするため、全体の印刷の対象にしない（docs/ui-guidelines.md）。
(() => {
  'use strict';
  const table = document.getElementById('weight-list');
  const picker = document.querySelector('[data-picker]');
  const buttons = Array.from(document.querySelectorAll('[data-weight-print-list]'));
  if (!table || !picker || buttons.length === 0 || !window.Incremental) return;
  const input = picker.querySelector('[data-picker-query]');

  // 表示されている在所中の利用者の ptid を、表の並びのまま集める。
  function printableIds() {
    return Array.from(table.tBodies[0].rows)
      .filter((row) => !row.hidden && row.dataset.in === '1' && row.dataset.ptid)
      .map((row) => row.dataset.ptid);
  }

  // 検索欄の入力の有無で決める（空白だけ・変換途中の1文字でも入力ありとして無効にする）。
  function refresh() {
    const searching = input ? input.value !== '' : false;
    const none = printableIds().length === 0;
    for (const button of buttons) button.disabled = searching || none;
  }

  picker.addEventListener('picker:applied', refresh);
  for (const button of buttons) {
    button.addEventListener('click', () => {
      const ids = printableIds();
      if (ids.length === 0) return;
      window.location.href = '/weights/print?kind=' + encodeURIComponent(button.dataset.weightPrintList)
        + '&ptids=' + ids.map(encodeURIComponent).join(',');
    });
  }
  refresh();
})();
