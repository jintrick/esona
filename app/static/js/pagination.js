// ページの切り替え（ui.pagination）。全ページ共通で、base.html が読み込む（window.Pagination）。
//
// 一覧を10名ずつ等に区切り、「前のページ」「次のページ」で移る。表示そのものは持たない。
// 行を出し入れするのは呼び出し側（resident-picker.js）で、ここは今のページの範囲と、ページの表示・ボタンの有効・無効だけを扱う。
//   - attach(nav, onChange): nav（data-pagination。data-page-size を持つ）に動きを付ける。押すとページを動かして onChange() を呼ぶ。
//   - range(total): 件数 total に対する今のページの範囲 {start, end}（添字の範囲）を返し、「N / 全体 ページ」と前後のボタンの有効・無効を更新する。
//   - reset(): 1ページ目へ戻す（絞り込みや並べ替えを変えたとき）。
(function () {
  'use strict';

  function attach(nav, onChange) {
    const size = Number(nav.dataset.pageSize) || 10;
    const prev = nav.querySelector('[data-page-prev]');
    const next = nav.querySelector('[data-page-next]');
    const status = nav.querySelector('[data-page-status]');
    let page = 0;
    let pages = 1;

    prev.addEventListener('click', () => {
      if (page <= 0) return;
      page -= 1;
      onChange();
    });
    next.addEventListener('click', () => {
      if (page >= pages - 1) return;
      page += 1;
      onChange();
    });

    function range(total) {
      pages = Math.max(1, Math.ceil(total / size));
      if (page > pages - 1) page = pages - 1;
      prev.disabled = page === 0;
      next.disabled = page >= pages - 1;
      status.textContent = `${page + 1} / ${pages} ページ`;
      return { start: page * size, end: page * size + size };
    }

    return { range, reset() { page = 0; } };
  }

  window.Pagination = { attach };
})();
