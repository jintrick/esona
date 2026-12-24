// 画面上部の誤りの一覧（ui.error_summary）を、可変行の削除に合わせる（window.ErrorSummary）。
//
// 行の削除では残った行の id の番号が付け直されるので、各リンクの行き先は、開いた時点の要素そのものを覚えておく。
// 削除された行の誤りは一覧から消し、残った行のリンクは今の id に直す。
(() => {
  const initialized = new WeakSet();

  function setUp(container) {
    const summary = container.querySelector('[data-ui="error_summary"]');
    if (!summary || initialized.has(summary)) return;
    initialized.add(summary);
    const items = Array.from(summary.querySelectorAll("li")).map((item) => {
      const link = item.querySelector('a[href^="#"]');
      const id = link?.getAttribute("href").slice(1);
      return { item, link, target: id ? container.querySelector(`[id="${id}"]`) : null };
    });

    container.addEventListener("row-removed", () => {
      for (const { item, link, target } of items) {
        if (!target) continue;
        if (container.contains(target)) link.setAttribute("href", `#${target.id}`);
        else item.remove();
      }
      const count = summary.querySelectorAll("li").length;
      const output = summary.querySelector("[data-error-count]");
      if (output) output.textContent = String(count);
      summary.hidden = count === 0;
      const notice = container.querySelector("[data-error-notice]");
      if (notice) notice.hidden = count === 0;
    });
  }

  function initialize(host = document) {
    for (const container of host.querySelectorAll("[data-print-form]")) setUp(container);
  }

  window.ErrorSummary = { initialize };
})();
