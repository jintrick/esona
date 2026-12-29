// 帳票の操作のうち、ポップアップ（calendar.js）と全画面（form-page.js）で同じ動きをするもの（window.RecordActions）。
// 印刷（print）は、療養録のポップアップ（ryoyoroku.js）も使う。
(() => {
  // 予定の操作の案内は、どのボタンでも同じ id のトースト1つに出す。続けて押すと回数が出て読み上げ直され、
  // 別のボタンを押すと文言が入れ替わる。
  function showGuidance(button) {
    window.Toast.show({
      kind: "warning", text: JSON.parse(button.dataset.externalGuidance), id: "external-record-guidance",
    });
  }

  function loadPrintFrame(frame, url) {
    const expectedPath = new URL(url, window.location.href).pathname;
    return new Promise((resolve, reject) => {
      const cleanup = () => {
        frame.removeEventListener("load", onLoad);
        frame.removeEventListener("error", onError);
      };
      const onLoad = () => {
        cleanup();
        let doc = null;
        let actualPath = "";
        try {
          doc = frame.contentDocument;
          actualPath = frame.contentWindow?.location?.pathname || "";
        } catch {
          doc = null;
        }
        // 削除済み等のときサーバーは利用者ページへ 303 リダイレクトするため、パス違いや印刷本文不在を失敗として扱う。
        const redirected = Boolean(actualPath && actualPath !== "blank" && actualPath !== expectedPath);
        if (!doc || redirected || !doc.querySelector("[data-print-document]")) {
          reject(new Error("印刷用の画面を読み込めませんでした。予定が削除されている可能性があります。"));
          return;
        }
        resolve(frame);
      };
      const onError = () => {
        cleanup();
        reject(new Error("印刷用の画面を読み込めませんでした。接続を確認して再試行してください。"));
      };
      frame.addEventListener("load", onLoad);
      frame.addEventListener("error", onError);
      frame.src = url;
    });
  }

  // 印刷用の画面を host に足した隠し iframe へ読み込んで印刷する。前の印刷の iframe は消す。
  // 読み込みの間に isCurrent() が偽になったら印刷しない。失敗は iframe を消して Error を投げる。
  async function print(url, { host, isCurrent }) {
    host.querySelector("iframe[data-print-iframe]")?.remove();
    const frame = document.createElement("iframe");
    frame.className = "print-iframe no-print";
    frame.dataset.printIframe = "";
    frame.setAttribute("aria-hidden", "true");
    frame.tabIndex = -1;
    host.append(frame);

    try {
      await loadPrintFrame(frame, url);
      if (!isCurrent() || !frame.isConnected) return;
      const doc = frame.contentDocument;
      if (doc?.fonts?.ready) await doc.fonts.ready;
      if (!isCurrent() || !frame.isConnected) return;
      if (typeof frame.contentWindow?.print !== "function") {
        throw new Error("このブラウザでは印刷を実行できませんでした。");
      }
      frame.contentWindow.print();
    } catch (error) {
      frame.remove();
      throw error;
    }
  }

  window.RecordActions = { showGuidance, print };
})();
