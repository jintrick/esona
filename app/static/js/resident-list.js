// 利用者一覧のページ（/residents/）の表（picker.html）と、体重推移表（/weights/）の表（weight_list.html）が読み込む。
// 行を押すと、その利用者のページへ移る（行の data-row-link。動きは data-table.js）。
// 利用者を選ぶ場面は、利用者選択のコンポーネント（resident-choice.js）を使う。
//
// 表は1つだけで、いつも同じ形をしている。
//   - 何も打っていないとき: 選んだフロアの、在所中の方が並ぶ。
//   - 欄に打ったとき      : 全フロアと退所済みの方から、一致する方が並ぶ（在所中 → 退所済みの順）。
//   - 進むのは、行を押したときだけ。
// 打ちながら絞り込む欄の動き（半角カタカナにそろえる、IDかフリガナかの見分け、Enter無効、Escで空にする）は
// 共通の部品 incremental.js が受け持つ。ここに書くのは、利用者選択だけの決まり（フロアとの組み合わせ）。
// フロアの選択は Cookie に覚える（floor-memory.js）。ここでは表の絞り込みだけを扱う。
(function () {
  'use strict';

  function setUp(picker) {
    const table = picker.querySelector('table');
    const input = picker.querySelector('[data-picker-query]');
    const count = picker.querySelector('[data-picker-count]');
    const note = picker.querySelector('[data-picker-note]');
    const group = picker.querySelector('[role=radiogroup]');
    const radios = group ? Array.from(group.querySelectorAll('input[type=radio]')) : [];

    const people = Array.from(table.tBodies[0].rows).map((row) => ({
      row,
      ward: row.dataset.ward || '',
      inResidence: row.dataset.in === '1',
      weekdays: new Set((row.dataset.daycare || '').split(',').filter(Boolean).map(Number)),
      p: window.Incremental.person(row.dataset.id, row.dataset.kana),
    }));

    function ward() {
      const checked = radios.find((r) => r.checked);
      return checked ? checked.value : '';
    }

    function apply(query) {
      const searching = !query.empty;
      const w = ward();
      const match = /^daycare-([1-6])$/.exec(w);
      const daycareWeekday = match ? Number(match[1]) : null;
      let shown = 0;
      for (const person of people) {
        const daycareMatch = daycareWeekday !== null && person.weekdays.has(daycareWeekday);
        const activeDaycareMatch = !searching && daycareMatch;
        const visible = searching ? query.matches(person.p)
          : daycareWeekday !== null ? daycareMatch
            : person.inResidence && (w === '' || person.ward === w);
        person.row.hidden = !visible;
        person.row.classList.toggle('is-muted', !person.inResidence && !activeDaycareMatch);
        const room = person.row.querySelector('[data-room-cell]');
        if (room) room.textContent = activeDaycareMatch && !person.inResidence
          ? '' : (person.inResidence ? room.dataset.roomValue : room.dataset.awayValue);
        if (visible) shown += 1;
      }
      picker.classList.toggle('picker--searching', searching);
      if (count) count.textContent = String(shown);
      // 表の絞り込みが済んだことを知らせる（体重推移表の印刷ボタンが、表示している行に合わせるため）。
      picker.dispatchEvent(new CustomEvent('picker:applied'));
      if (note) {
        note.hidden = !searching;
        note.textContent = !searching ? ''
          : shown === 0 ? '一致する方がいません。'
          : '全フロアと退所済みの方から探しています。選ぶには、行を押してください。';
      }
    }

    const field = window.Incremental.attach(input, apply);
    if (group) group.addEventListener('change', () => field.refresh());
    // 「戻る」で戻ったときは、今チェックされているフロアと打った文字で絞り直す。
    window.addEventListener('pageshow', () => field.refresh());
    // 行を押したときの動き（ページを移す）は data-table.js が行の data-row-link で行う。
    input.focus();
  }

  function initialize(root = document) {
    const pickers = [...(root.matches?.('[data-picker]') ? [root] : []), ...root.querySelectorAll('[data-picker]')];
    for (const picker of pickers) setUp(picker);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => initialize());
  else initialize();
})();
