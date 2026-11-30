// 入力画面の項目に、ブラウザ側からエラー・警告を出す・消す（window.FormMessages）。全ページ共通で、base.html が読み込む。
//
// 見た目は ui.message（_ui.html）と同じ。項目群（.field-group）の下、行全体の幅に出る。
// 欄の枠は、残っているメッセージから決まる（誤りは赤、警告は黄）。
//
// 使い方（判定はこちらで行い、ここは出す・消すだけ）:
//   FormMessages.set("drug_1", { kind: "warning", text: "帯状疱疹では通常使わない薬剤です", id: "disease" });
//   FormMessages.set("drug_1", { kind: "error", text: "……", id: "rule" });   // 同じ項目・同じ id は置き換える
//   FormMessages.clear("drug_1", "disease");                               // その項目の、その id のメッセージを消す
//   FormMessages.clearAll("disease");                                      // 全項目から、その id のメッセージを消す
//
// 規則:
//   - id を省略すると "client"。同じ項目に複数の出どころ（id）のメッセージを並べられる。
//     出どころごとに出し直し・消し直しをするため、判定の種類ごとに id を分けること。
//   - 項目名（先頭に付く「項目名：」）は、項目自身か項目群の .field-label から取る。
//   - 保存時にサーバーが返した誤り（最初から枠が赤い項目）は、ここで消さない。
//   - 画面上部のまとめ（ui.error_summary）は保存時の誤りにだけ使う。ここからは作らない。
//   - 文言は textContent で入れる（HTMLとして解釈しない）。
(function () {
  'use strict';

  function items() {
    return Array.from(document.querySelectorAll('.form-field[data-key]'));
  }

  function itemFor(key) {
    return items().find((el) => el.dataset.key === key) || null;
  }

  function messagesFor(key) {
    return Array.from(document.querySelectorAll('[data-msg-key]')).filter((m) => m.dataset.msgKey === key);
  }

  // 最初に触れたとき、サーバーが付けた誤りの枠かどうかを覚えておく（ここで消さないため）
  function track(item) {
    if (!('serverError' in item.dataset)) {
      item.dataset.serverError = item.classList.contains('has-error') ? '1' : '0';
    }
  }

  function labelOf(item) {
    const own = item.querySelector('.field-label');
    if (own) return own.textContent.trim();
    const group = item.closest('.field-group');
    const label = group && group.querySelector(':scope > .field-label');
    return label ? label.textContent.trim() : '';
  }

  function messageBox(item) {
    const group = item.closest('.field-group') || item.parentElement;
    let box = Array.from(group.children).find((el) => el.classList.contains('field-group__messages'));
    if (!box) {
      box = document.createElement('div');
      box.className = 'field-group__messages';
      group.appendChild(box);
    }
    return box;
  }

  // 残っているメッセージから、枠の色を決め直す
  function refresh(item) {
    track(item);
    const msgs = messagesFor(item.dataset.key);
    const hasError = msgs.some((m) => m.dataset.msgKind === 'error');
    const hasWarning = msgs.some((m) => m.dataset.msgKind === 'warning');
    item.classList.toggle('has-error', hasError || item.dataset.serverError === '1');
    item.classList.toggle('has-warning', hasWarning && !hasError);
  }

  function removeOne(key, id) {
    const target = messagesFor(key).filter((m) => m.dataset.msgId === id);
    target.forEach((m) => m.remove());
    return target.length > 0;
  }

  function set(key, opts) {
    const item = itemFor(key);
    if (!item) return false;
    const kind = opts && opts.kind === 'warning' ? 'warning' : 'error';
    const id = (opts && opts.id) || 'client';
    track(item);
    removeOne(key, id);

    const p = document.createElement('p');
    p.className = 'msg msg--' + kind;
    p.setAttribute('role', kind === 'error' ? 'alert' : 'status');
    p.dataset.msgKey = key;
    p.dataset.msgId = id;
    p.dataset.msgKind = kind;

    const icon = document.createElement('span');
    icon.className = 'msg__icon';
    icon.setAttribute('aria-hidden', 'true');
    icon.textContent = kind === 'error' ? '✖' : '⚠';

    const text = document.createElement('span');
    text.className = 'msg__text';
    const label = labelOf(item);
    if (label) {
      const l = document.createElement('span');
      l.className = 'msg__label';
      l.textContent = label + '：';
      text.appendChild(l);
    }
    text.appendChild(document.createTextNode(String((opts && opts.text) || '')));

    p.appendChild(icon);
    p.appendChild(text);
    messageBox(item).appendChild(p);
    refresh(item);
    return true;
  }

  function clear(key, id) {
    const item = itemFor(key);
    const removed = removeOne(key, id || 'client');
    if (item) refresh(item);
    return removed;
  }

  function clearAll(id) {
    const keys = new Set();
    Array.from(document.querySelectorAll('[data-msg-key]')).forEach((m) => {
      if (m.dataset.msgId === id) {
        keys.add(m.dataset.msgKey);
        m.remove();
      }
    });
    for (const key of keys) {
      const item = itemFor(key);
      if (item) refresh(item);
    }
    return keys.size;
  }

  window.FormMessages = { set, clear, clearAll };
})();
