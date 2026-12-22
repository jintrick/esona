// 利用者選択（ui.resident_picker）。全ページ共通で、base.html が読み込む。
//
// 表は1つだけで、いつも同じ形をしている。並べる人だけが指定で変わる（data-picker-listed）。
//   - 何も打っていないとき: 選んだフロアの、在所中の方が並ぶ。
//     data-picker-listed="not_in_residence"（待機者の登録）なら、在所中でない方が並ぶ（フロアの切り替えは無い）。
//   - 欄に打ったとき      : 全フロアと在所中でない方から、一致する方が並ぶ（在所中 → 在所中でない方の順の並びのまま）。
//   - 進むのは、行を押したときだけ。
// ページの区切り（data-pagination があるとき）は、一覧の今の並び順のまま10名ずつ出す（pagination.js）。
// 絞り込み・フロア・並べ替えを変えたら1ページ目へ戻る。
// 打つ欄の動き（半角カタカナにそろえる、IDかフリガナかの見分け、Enter無効、Escで空にする）は incremental.js が受け持つ。
// フロアの選択は Cookie に覚える（floor-memory.js）。ここでは表の絞り込みと区切りだけを扱う。
(function () {
  'use strict';

  function setUp(picker) {
    const table = picker.querySelector('table');
    const body = table.tBodies[0];
    const input = picker.querySelector('[data-picker-query]');
    const count = picker.querySelector('[data-picker-count]');
    const note = picker.querySelector('[data-picker-note]');
    const group = picker.querySelector('[role=radiogroup]');
    const radios = group ? Array.from(group.querySelectorAll('input[type=radio]')) : [];
    const listedNotInResidence = picker.dataset.pickerListed === 'not_in_residence';
    const nav = picker.querySelector('[data-pagination]');

    const people = Array.from(body.rows).map((row) => ({
      row,
      ward: row.dataset.ward || '',
      inResidence: row.dataset.in === '1',
      p: window.Incremental.person(row.dataset.id, row.dataset.kana),
    }));
    const personByRow = new Map(people.map((person) => [person.row, person]));

    let query = window.Incremental.query('');
    let lastKey = null;
    const paging = nav ? window.Pagination.attach(nav, () => redraw()) : null;

    function ward() {
      const checked = radios.find((r) => r.checked);
      return checked ? checked.value : '';
    }

    // 打っていないときに並べる方。打ったら、全員から一致する方を探す。
    function visible(person, w) {
      if (!query.empty) return query.matches(person.p);
      if (listedNotInResidence) return !person.inResidence;
      return person.inResidence && (w === '' || person.ward === w);
    }

    function redraw() {
      const w = ward();
      const key = [query.key, w, listedNotInResidence ? '1' : '0'].join('\u0000');
      if (key !== lastKey) {
        lastKey = key;
        if (paging) paging.reset();
      }
      // 行の並びは、並べ替えの後の今の並びに従う
      const matching = Array.from(body.rows).map((row) => personByRow.get(row)).filter((person) => visible(person, w));
      const range = paging ? paging.range(matching.length) : { start: 0, end: matching.length };
      const shown = new Set(matching.slice(range.start, range.end).map((person) => person.row));
      for (const person of people) person.row.hidden = !shown.has(person.row);

      picker.classList.toggle('picker--searching', !query.empty);
      if (count) count.textContent = String(matching.length);
      if (note) {
        note.hidden = query.empty;
        note.textContent = query.empty ? ''
          : matching.length === 0 ? '一致する方がいません。'
          : listedNotInResidence ? '在所中の方も含めた全員から探しています。選ぶには、行を押してください。'
          : '全フロアと退所済みの方から探しています。選ぶには、行を押してください。';
      }
    }

    function apply(next) {
      query = next;
      redraw();
    }

    const field = window.Incremental.attach(input, apply);
    if (group) group.addEventListener('change', () => field.refresh());
    // 見出しを押して並べ替えたときは、今の並びの全体を1ページ目から出す（data-table.js が知らせる）
    table.addEventListener('data-table:sort', () => {
      if (paging) paging.reset();
      redraw();
    });
    // 「戻る」で戻ったときは、今チェックされているフロアと打った文字で絞り直す。
    window.addEventListener('pageshow', () => field.refresh());
    body.addEventListener('click', (e) => {
      if (e.target.closest('a')) return;                 // 氏名のリンクは、そのままリンクとして働く
      const row = e.target.closest('tr');
      if (row && row.dataset.href) window.location.href = row.dataset.href;
    });
    input.focus();
  }

  function initialize(root = document) {
    const pickers = [...(root.matches?.('[data-picker]') ? [root] : []), ...root.querySelectorAll('[data-picker]')];
    for (const picker of pickers) setUp(picker);
  }
  window.ResidentPicker = { initialize };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => initialize());
  else initialize();
})();
