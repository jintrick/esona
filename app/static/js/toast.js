// 操作への警告を、画面の端に重ねて出すトースト通知（window.Toast）。全ページ共通で、base.html が読み込む。
//
// 使い方:
//   Toast.show({ kind: "warning", text: "……", id: "admission-cancel" });  // 戻り値は通知の id
//   Toast.dismiss("admission-cancel");                                    // 閉じたら true、無ければ false
//
// 規則:
//   - kind は KINDS にある名前。text は空でない文字列。どちらかが違うと TypeError を投げ、何も出さない。
//   - 同じ id は1つの通知にまとめる。id を省くと、毎回新しい通知になる。
//   - 自動では消えない。閉じるボタンか dismiss() で閉じる。
//   - 出してもフォーカスは移さない。
//   - 文言は textContent で入れる（HTMLとして解釈しない）。
//
// 種類を足すときは KINDS と components.css に足す。呼び出し側には種類ごとの処理を書かない。
(function () {
  'use strict';

  if (window.Toast) return;

  const KINDS = Object.freeze({
    warning: Object.freeze({ className: 'toast--warning', role: 'status', icon: '⚠' }),
  });

  // 空にした読み上げ欄へ文言を入れるまでの時間。同じ文言の入れ直しや、中身入りで足した live region は
  // 読み上げられないことがあるため、一度空の状態を作ってから入れる。
  const ANNOUNCE_DELAY_MS = 100;

  // id を省いた通知に振る id の先頭。呼び出し側が書く id と重ならないように、NUL 文字で始める。
  const AUTO_ID_PREFIX = '\u0000toast-';

  const states = new Map(); // トースト要素 → { id, kind, text, count, timer }
  let region = null;
  let nextId = 1;
  let lastFocusOutside = null;

  // showModal() で開いたダイアログの外は inert になるので、置き場はいちばん後ろの開いたダイアログの中に置く。
  // このアプリはダイアログを必ず showModal() で開くため、[open] をモーダルとみなす。
  function hostElement() {
    const dialogs = document.querySelectorAll('dialog[open]');
    return dialogs.length ? dialogs[dialogs.length - 1] : document.body;
  }

  function placeRegion() {
    if (!region) {
      region = document.createElement('div');
      region.className = 'toast-region';
      region.dataset.toastRegion = '';
      region.addEventListener('click', (event) => {
        const button = event.target.closest('.toast__close');
        if (button) remove(button.closest('.toast'));
      });
      // 強調が終わったら外す（置き場を移したときに、古い通知の強調がやり直されないように）
      region.addEventListener('animationend', (event) => event.target.classList.remove('toast--repeat'));
    }
    const host = hostElement();
    if (region.parentElement !== host) host.append(region);
  }

  function findToast(id) {
    return Array.from(states.keys()).find((toast) => states.get(toast).id === id) || null;
  }

  function span(className) {
    const element = document.createElement('span');
    element.className = className;
    return element;
  }

  function createToast(id) {
    const toast = document.createElement('div');
    toast.dataset.toastId = id;

    const icon = span('toast__icon');
    icon.setAttribute('aria-hidden', 'true');
    const count = span('toast__count');
    count.setAttribute('aria-hidden', 'true');

    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'btn btn--small toast__close';
    close.textContent = '閉じる';

    toast.append(icon, span('toast__text'), count, close);
    return toast;
  }

  function render(toast) {
    const state = states.get(toast);
    const kind = KINDS[state.kind];
    toast.className = 'toast ' + kind.className;
    toast.dataset.toastCount = String(state.count);
    toast.querySelector('.toast__icon').textContent = kind.icon;

    const count = toast.querySelector('.toast__count');
    count.textContent = state.count > 1 ? state.count + '回目' : '';
    count.hidden = state.count === 1;

    const text = toast.querySelector('.toast__text');
    text.setAttribute('role', kind.role);
    text.textContent = '';
    clearTimeout(state.timer);
    state.timer = setTimeout(() => { text.textContent = state.text; }, ANNOUNCE_DELAY_MS);
  }

  function show(options) {
    const { kind, text, id } = options || {};
    if (!Object.hasOwn(KINDS, kind)) throw new TypeError('Toast.show: unknown kind: ' + kind);
    if (typeof text !== 'string' || text === '') throw new TypeError('Toast.show: text must be a non-empty string');

    const key = id === undefined || id === null ? AUTO_ID_PREFIX + nextId++ : String(id);
    placeRegion();

    let toast = findToast(key);
    const repeated = toast !== null;
    if (repeated) {
      const state = states.get(toast);
      state.count = state.kind === kind && state.text === text ? state.count + 1 : 1;
      state.kind = kind;
      state.text = text;
    } else {
      toast = createToast(key);
      states.set(toast, { id: key, kind, text, count: 1, timer: undefined });
      region.append(toast);
    }
    render(toast);
    if (repeated) {
      void toast.offsetWidth; // クラスを外した状態を一度反映させ、CSS のアニメーションをやり直させる
      toast.classList.add('toast--repeat');
    }
    return key;
  }

  function remove(toast) {
    const hadFocus = toast.contains(document.activeElement);
    clearTimeout(states.get(toast).timer);
    states.delete(toast);
    toast.remove();
    // フォーカスがトーストの外にあるときは動かさない
    if (hadFocus && lastFocusOutside && lastFocusOutside.isConnected) {
      lastFocusOutside.focus({ preventScroll: true });
    }
  }

  function dismiss(id) {
    const toast = findToast(String(id));
    if (!toast) return false;
    remove(toast);
    return true;
  }

  document.addEventListener('focusin', (event) => {
    if (!region || !region.contains(event.target)) lastFocusOutside = event.target;
  }, true);

  // ダイアログの開閉（open 属性の変化）に合わせて置き場を移す。出したあとに開いたダイアログの背後に残らず、
  // ダイアログを閉じても、閉じていない通知は見えるままになる。
  new MutationObserver((records) => {
    if (region?.isConnected && records.some((record) => record.target.tagName === 'DIALOG')) placeRegion();
  }).observe(document, { subtree: true, attributes: true, attributeFilter: ['open'] });

  window.Toast = Object.freeze({ show, dismiss });
})();
