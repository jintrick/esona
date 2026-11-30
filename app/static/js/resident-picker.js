// 利用者選択（ui.resident_picker）。全ページ共通で、base.html が読み込む。
//
// 表は1つだけで、いつも同じ形をしている。
//   - 何も打っていないとき: 選んだフロアの、在所中の方が並ぶ。
//   - 欄に打ったとき      : 全フロアと退所済みの方から、一致する方が並ぶ（在所中 → 退所済みの順）。
//   - 進むのは、行を押したときだけ。
// 打ちながら絞り込む欄の動き（半角カタカナにそろえる、IDかフリガナかの見分け、Enter無効、Escで空にする）は
// 共通の部品 incremental.js が受け持つ。ここに書くのは、利用者選択だけの決まり（フロアとの組み合わせ）。
// フロアの選択は、タブを閉じるまで覚えておく（利用者一覧と同じ名前で覚えるので、どの入口でも同じフロアから始まる）。
(function () {
  'use strict';

  function storage() {
    try { return window.sessionStorage; } catch (e) { return null; }
  }

  function setUp(picker) {
    const table = picker.querySelector('table');
    const input = picker.querySelector('[data-picker-query]');
    const count = picker.querySelector('[data-picker-count]');
    const note = picker.querySelector('[data-picker-note]');
    const group = picker.querySelector('[role=radiogroup]');
    const radios = group ? Array.from(group.querySelectorAll('input[type=radio]')) : [];
    const key = group && group.dataset.remember ? 'switcher.' + group.dataset.remember : null;
    const store = key ? storage() : null;

    const people = Array.from(table.tBodies[0].rows).map((row) => ({
      row,
      ward: row.dataset.ward || '',
      inResidence: row.dataset.in === '1',
      p: window.Incremental.person(row.dataset.id, row.dataset.kana),
    }));

    function ward() {
      const checked = radios.find((r) => r.checked);
      return checked ? checked.value : '';
    }

    function apply(query) {
      const searching = !query.empty;
      const w = ward();
      let shown = 0;
      for (const person of people) {
        // 打っていないときは「選んだフロアの在所中の方」、打ったら「全員から一致する方」
        const visible = searching ? query.matches(person.p) : (person.inResidence && (w === '' || person.ward === w));
        person.row.hidden = !visible;
        if (visible) shown += 1;
      }
      picker.classList.toggle('picker--searching', searching);
      if (count) count.textContent = String(shown);
      if (note) {
        note.hidden = !searching;
        note.textContent = !searching ? ''
          : shown === 0 ? '一致する方がいません。'
          : '全フロアと退所済みの方から探しています。選ぶには、行を押してください。';
      }
    }

    if (store) {
      const saved = store.getItem(key);
      const match = saved === null ? null : radios.find((r) => r.value === saved);
      if (match) match.checked = true;
    }
    const field = window.Incremental.attach(input, apply);
    if (group) {
      group.addEventListener('change', () => {
        const checked = radios.find((r) => r.checked);
        if (store && checked) store.setItem(key, checked.value);
        field.refresh();
      });
    }
    table.tBodies[0].addEventListener('click', (e) => {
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
