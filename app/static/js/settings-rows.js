// 行（ui.form_rows）で設定を編集するページ。削除した行を「元に戻す」で戻せるようにする。
// 対象のフォームは data-settings-rows を持つ。知らせに出す行の名前は data-row-label-fields
// （欄のキーを空白区切り）の値から作り、無ければ data-row-label-empty を使う。
(() => {
  // このページが表示した、削除の知らせ。
  const removalToasts = new Set();

  // 行の中の、欄のキーが key の欄（項目名は「名前-番号-キー」）。
  const fields = (row, key) => [...row.querySelectorAll(`[name$="-${key}"]`)];

  // 欄に表示されている値。選ぶ欄は、値のある選択肢の表示文。
  function shown(row, key) {
    return fields(row, key).map((field) => {
      if (field.type === "radio") return field.checked && field.value ? field.parentElement.textContent.trim() : "";
      if (field.tagName === "SELECT") return field.value ? field.selectedOptions[0].textContent.trim() : "";
      return field.value.trim() || field.defaultValue.trim();
    }).join("");
  }

  // 何か値のある欄があるか。
  const written = (row) => [...row.querySelectorAll("[name]")].some((field) => (
    field.type === "checkbox" || field.type === "radio" ? field.checked && field.value !== "" : field.value.trim() !== ""
  ));

  // 削除した行は「元に戻す」で戻せる。何も入力していない行は、失う内容が無いので知らせない。
  document.addEventListener("row-removed", ({ target, detail }) => {
    const form = target.closest("[data-settings-rows]");
    if (!detail || !form) return;
    const { row, restore } = detail;
    if (!written(row)) return;
    const label = form.dataset.rowLabelFields.split(" ").map((key) => shown(row, key)).filter(Boolean).join(" ")
      || form.dataset.rowLabelEmpty;
    removalToasts.add(window.Toast.show({
      kind: "info",
      text: `「${label}」を削除しました。「保存する」を押すまで、削除は確定しません。`,
      action: { label: "元に戻す", onSelect: restore },
    }));
  });

  // 保存を送るときは、戻せなくなる知らせを閉じる。save-form.js が止めた送信では閉じない。
  document.addEventListener("submit", (event) => {
    if (event.defaultPrevented || !event.target.matches("[data-settings-rows]")) return;
    for (const id of removalToasts) window.Toast.dismiss(id);
    removalToasts.clear();
  });

  window.FormRows?.initialize();
  window.ErrorSummary?.initialize();
})();
