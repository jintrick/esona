// お知らせの HTML 断片を非同期で読み込み、指定領域へ差し込む共通部品。
// 値は開くたびにサーバー（i-MEDIC）から読み直すため、pageshow ごとに cache: "no-store" で取得する。
// 200 と 503 の応答はそのまま表示する。それ以外の応答や通信失敗時は data-async-notice-error の警告を表示する。
(() => {
  function showFailure(area, host, hideEmpty) {
    if (hideEmpty) {
      host.hidden = false;
    }
    const notice = document.createElement("div");
    notice.className = "notice notice--danger";
    notice.dataset.ui = "notice";
    notice.setAttribute("role", "alert");
    notice.textContent = area.dataset.asyncNoticeError || "お知らせを読み込めませんでした。";
    const href = area.dataset.asyncNoticeLinkHref;
    const linkText = area.dataset.asyncNoticeLinkText;
    if (href && linkText) {
      notice.append(" ");
      const link = document.createElement("a");
      link.href = href;
      link.textContent = linkText;
      notice.append(link);
    }
    area.replaceChildren(notice);
  }

  async function loadArea(area) {
    const url = area.dataset.asyncNotice;
    if (!url) return;
    const hideEmpty = area.hasAttribute("data-async-notice-hide-empty");
    const host = area.closest("[data-async-notice-host]") || area;
    try {
      const response = await fetch(url, { cache: "no-store" });
      if (response.status !== 200 && response.status !== 503) {
        showFailure(area, host, hideEmpty);
        return;
      }
      const html = await response.text();
      if (html.trim() === "") {
        if (response.status !== 200) {
          showFailure(area, host, hideEmpty);
          return;
        }
        if (hideEmpty) {
          area.replaceChildren();
          host.hidden = true;
          return;
        }
      }
      if (hideEmpty) {
        host.hidden = false;
      }
      area.innerHTML = html;
    } catch {
      showFailure(area, host, hideEmpty);
    }
  }

  function loadAll() {
    for (const area of document.querySelectorAll("[data-async-notice]")) {
      loadArea(area);
    }
  }

  window.addEventListener("pageshow", loadAll);
})();
