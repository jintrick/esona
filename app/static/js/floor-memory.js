// 選んだフロアを、ブラウザーの Cookie（esona_floor）に覚える。全ページ共通で、base.html が読み込む（window.FloorMemory）。
// 読むのはサーバー（app/floor_choice.py）。書くのはここだけ。docs/ui-guidelines.md 6 を参照。
//
// 覚えるのは職員がフロアの切り替えで選んだときだけ。URL を開いただけ、曜日を切り替えただけでは覚えない。
//   - data-floor-memory を付けた切り替えの選択で書く。「すべて」（値 ""）は空の値として覚える。
//   - data-floor-wards（日誌・看護処置状況のように、1つのフロアが複数の病棟をまとめるとき）: 覚える病棟は、選んだフロアに今覚えている病棟が含まれていればそのまま、
//     含まれていなければそのフロアの最初の病棟。値は病棟名で、フロアの名前ではない。
//   - data-floor-url="パラメータ名": 選んだ値を URL のそのパラメータへ反映する（replaceState）。
//     同じ画面の下にある前の月・次の月のリンク（data-floor-link）も、同じ値に合わせる。
//     data-floor-url が無いポップアップでは URL を書き換えない。
(function () {
  'use strict';
  if (window.FloorMemory) return;

  const COOKIE = 'esona_floor';
  const MAX_AGE_SECONDS = 400 * 24 * 60 * 60;

  // 覚えた病棟名。Cookie が無ければ null、「すべて」を覚えていれば空文字。
  function read() {
    const entry = document.cookie.split('; ').find((item) => item.startsWith(COOKIE + '='));
    return entry === undefined ? null : decodeURIComponent(entry.slice(COOKIE.length + 1));
  }

  function write(value) {
    document.cookie = COOKIE + '=' + encodeURIComponent(value) + '; Path=/; Max-Age=' + MAX_AGE_SECONDS + '; SameSite=Lax';
  }

  function wardFor(value, wards) {
    const remembered = read();
    return remembered !== null && wards.includes(remembered) ? remembered : wards[0];
  }

  function reflectInUrl(param, value) {
    const url = new URL(window.location.href);
    url.searchParams.set(param, value);
    window.history.replaceState(window.history.state, '', url);
    for (const link of document.querySelectorAll('a[data-floor-link]')) {
      const next = new URL(link.getAttribute('href'), window.location.href);
      next.searchParams.set(param, value);
      link.setAttribute('href', next.pathname + next.search);
    }
  }

  document.addEventListener('change', (event) => {
    const input = event.target;
    if (!(input instanceof HTMLInputElement) || input.type !== 'radio' || !input.checked) return;
    const group = input.closest('[data-floor-memory]');
    if (!group) return;
    const value = input.value;

    // 設定に無いフロア（日誌で、設定から外れて記録だけが残るフロア）は覚えない。URL にはそのまま反映する。
    if (!input.hasAttribute('data-floor-memory-skip')) {
      if (value === '') {
        write('');
      } else if (group.dataset.floorWards !== undefined) {
        const floors = JSON.parse(group.dataset.floorWards);
        if (Object.hasOwn(floors, value)) write(wardFor(value, floors[value]));
      } else {
        write(value);
      }
    }

    if (group.dataset.floorUrl) reflectInUrl(group.dataset.floorUrl, value);
  });

  window.FloorMemory = { read };
})();
