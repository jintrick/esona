// 打ちながら絞り込む欄（ui.incremental_input）。全ページ共通で、base.html が読み込む（window.Incremental）。
//
// この欄の決まり（docs/ui-guidelines.md）。どの画面で使っても同じ動きになる:
//   - 何を打っても半角カタカナにそろえる（kana.js）。日本語入力で変換中の間は欄を書き換えない。
//   - 数字だけなら ID（前方一致）、それ以外はフリガナ（姓・名それぞれの前方一致）として探す。
//   - Enter では何も起きない。打っている途中（変換の確定を含む）のEnterで、選んだつもりのない
//     ページへ飛ばさないため。進むのは、利用者が行やリンクを押したときだけ。
//   - Esc か、欄の右端の × ボタンで欄を空にする。× は、何か打ってあるときだけ出る。
//
// 使い方は2通り。
//  (1) 表を絞り込むだけなら、書くのはテンプレートだけ:
//        {{ ui.incremental_input(target="#表のid") }}
//        行に data-kana="フリガナ" と data-id="ID" を付ける。件数は data-incremental-count="#表のid" の要素に出る。
//  (2) 絞り込み以外の条件（フロアの切り替えなど）と組み合わせるときは、スクリプトから:
//        Incremental.attach(input, (query) => { ... query.empty / query.isId / query.matches(person) ... });
//        person は Incremental.person(id, kana) で作っておく。
(function () {
  'use strict';

  // 照合用に、ID とフリガナを下ごしらえする
  function person(id, kana) {
    const k = window.Kana.hiraganaToKatakana((kana || '').normalize('NFKC')).toUpperCase();
    return { id: String(id || ''), kana: k.replace(/\s+/g, ''), parts: k.split(/\s+/).filter(Boolean) };
  }

  function query(text) {
    const key = window.Kana.searchKey(text);
    const isId = /^\d+$/.test(key);
    return {
      key,
      empty: key === '',
      isId,
      matches(p) {
        if (key === '') return true;
        if (isId) return p.id.startsWith(key);
        return p.kana.startsWith(key) || p.parts.some((part) => part.startsWith(key));
      },
    };
  }

  // 欄に、この部品の決まりどおりの動きを付ける。打つたびに onChange(query) を呼ぶ。
  function attach(input, onChange) {
    let composing = false;
    const tidy = () => {
      const fixed = window.Kana.toHalfKana(input.value);
      if (fixed !== input.value) input.value = fixed;
    };
    // 消すボタン（欄の右端の ×）。何か打ってあるときだけ出す。
    const clear = input.parentElement ? input.parentElement.querySelector('[data-incremental-clear]') : null;
    const notify = () => {
      if (clear) clear.hidden = input.value === '';
      onChange(query(input.value));
    };
    if (clear) {
      clear.addEventListener('click', () => {
        input.value = '';
        notify();
        input.focus();                            // 消したら、そのまま打ち直せるように欄へ戻る
      });
    }
    input.addEventListener('compositionstart', () => { composing = true; });
    input.addEventListener('compositionend', () => { composing = false; tidy(); notify(); });
    input.addEventListener('input', (e) => {
      if (!composing && !e.isComposing) tidy();
      notify();
    });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();                       // Enter では何も起きない（ページを移らない・送信しない）
      } else if (e.key === 'Escape' && !composing && !e.isComposing) {
        input.value = '';
        notify();
      }
    });
    notify();
    return { refresh: notify };
  }

  // (1) テンプレートだけで使う形: data-incremental-rows="#表のid"
  function setUpDeclarative(input) {
    const selector = input.dataset.incrementalRows;
    const table = document.querySelector(selector);
    if (!table || table.tBodies.length === 0) return;
    const people = Array.from(table.tBodies[0].rows).map((row) => ({ row, p: person(row.dataset.id, row.dataset.kana) }));
    attach(input, (q) => {
      let shown = 0;
      for (const { row, p } of people) {
        const visible = q.matches(p);
        row.hidden = !visible;
        if (visible) shown += 1;
      }
      for (const el of document.querySelectorAll('[data-incremental-count="' + selector + '"]')) el.textContent = String(shown);
    });
  }

  window.Incremental = { attach, person, query };

  function init() {
    for (const input of document.querySelectorAll('input[data-incremental-rows]')) setUpDeclarative(input);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
