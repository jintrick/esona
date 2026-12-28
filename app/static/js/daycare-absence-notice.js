// ホームのお知らせに、デイケア休み連絡の未処理の件数を差し込む。
// 件数は開くたびに i-MEDIC から読むので、ページを表示するたび（「戻る」を含む）に取り直す。
// 読めなかったとき（503 の断片）は、その断片をそのまま出す。それ以外の応答や通信の失敗は、読めなかったことを出す。
(() => {
  const area = document.querySelector("[data-daycare-absence-notice]");
  if (!area) return;

  function showFailure() {
    const notice = document.createElement("div");
    notice.className = "notice notice--danger";
    notice.dataset.ui = "notice";
    notice.textContent = "休み連絡の件数を読み込めませんでした。 ";
    const link = document.createElement("a");
    link.href = "/daycare-absence/";
    link.textContent = "デイケア休み連絡を開く";
    notice.append(link);
    area.replaceChildren(notice);
  }

  async function load() {
    try {
      const response = await fetch("/daycare-absence/notice", { cache: "no-store" });
      if (response.status !== 200 && response.status !== 503) {
        showFailure();
        return;
      }
      area.innerHTML = await response.text();
    } catch {
      showFailure();
    }
  }

  window.addEventListener("pageshow", load);
})();
