// グループの設定のページ。行（ui.form_rows）を動かし、削除したグループを「元に戻す」で戻せるようにする。
(() => {
  // このページが表示した、削除の知らせ。
  const removalToasts = new Set();

  // 削除した行は「元に戻す」で戻せる。何も入力していない行は、失う内容が無いので知らせない。
  document.addEventListener("row-removed", ({ target, detail }) => {
    if (!detail || !target.closest("[data-home-group-form]")) return;
    const { row, restore } = detail;
    const number = row.querySelector('input[name$="-id"]');
    const name = row.querySelector('input[name$="-name"]');
    if (!number?.value && !name.value.trim() && !row.querySelector('input[name$="-items"]:checked')) return;
    const label = name.value.trim() || name.defaultValue.trim() || "名前の無いグループ";
    removalToasts.add(window.Toast.show({
      kind: "info",
      text: `「${label}」を削除しました。「保存する」を押すまで、削除は確定しません。`,
      action: { label: "元に戻す", onSelect: restore },
    }));
  });

  // 保存を送るときは、戻せなくなる知らせを閉じる。save-form.js が止めた送信では閉じない。
  document.addEventListener("submit", (event) => {
    if (event.defaultPrevented || !event.target.matches("[data-home-group-form]")) return;
    for (const id of removalToasts) window.Toast.dismiss(id);
    removalToasts.clear();
  });

  window.FormRows?.initialize();
  window.ErrorSummary?.initialize();
})();
