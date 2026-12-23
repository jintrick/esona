// 利用者選択（ui.resident_picker）。全ページ共通で、base.html が読み込む。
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

  const initialized = new WeakSet();
  const refreshers = new WeakMap();

  function setUp(picker) {
    if (initialized.has(picker)) return;
    initialized.add(picker);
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

    const field = window.Incremental.attach(input, apply);
    if (group) group.addEventListener('change', () => field.refresh());
    // 「戻る」で戻ったときは、今チェックされているフロアと打った文字で絞り直す。
    refreshers.set(picker, field);
    table.tBodies[0].addEventListener('click', (event) => {
      const link = event.target.closest('a');
      if (link) {
        if (!link.hasAttribute('data-picker-continue')) return;
        event.preventDefault();
        const dialog = picker.closest('dialog');
        if (dialog) window.DialogContent.load(dialog, link.href, 'form');
        return;
      }
      const row = event.target.closest('tr');
      row?.querySelector('a[href]')?.click();
    });
    input.focus();
  }

  function initialize(root = document) {
    const pickers = [...(root.matches?.('[data-picker]') ? [root] : []), ...root.querySelectorAll('[data-picker]')];
    for (const picker of pickers) setUp(picker);
  }
  window.addEventListener('pageshow', () => {
    for (const picker of document.querySelectorAll('[data-picker]')) {
      refreshers.get(picker)?.refresh();
    }
  });
  document.addEventListener('click', (event) => {
    const button = event.target.closest?.('[data-picker-open]');
    if (!button) return;
    const host = button.closest('[data-dialog-host]') || button.closest('main');
    const dialog = host && window.DialogContent.forHost(host);
    if (!dialog) return;
    const url = new URL(button.dataset.pickerOpen, window.location.href);
    if (button.dataset.pickerOn) url.searchParams.set('on', button.dataset.pickerOn);
    window.DialogContent.load(dialog, url, 'picker', { opener: button });
  });
  window.ResidentPicker = { initialize };
  window.DialogContent.register('picker', initialize);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => initialize());
  else initialize();
})();
