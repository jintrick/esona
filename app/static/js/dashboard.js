// ui.button の JSON 化された data-picker-url で、利用者を選ぶポップアップを開く。
// 行のリンク先（その利用者のその帳票の一覧）は、断片の利用者選択のコンポーネントが持つ。
// 閉じてもダッシュボードは何も変わらない。
(() => {
  const dialog = document.querySelector("[data-picker-dialog]");
  if (!dialog) return;
  // 読み込みに失敗して showError だけで開いたときも、閉じる操作を requestClose に通す。
  const popup = window.DialogContent.attach(dialog);

  document.addEventListener("click", async (event) => {
    const button = event.target.closest?.("[data-picker-url]");
    if (!button) return;
    try {
      const pickerUrlJson = button.dataset.pickerUrl;
      if (!pickerUrlJson) throw new Error("利用者の一覧を読み込めませんでした。");
      const pickerUrl = JSON.parse(pickerUrlJson);
      if (typeof pickerUrl !== "string" || !pickerUrl) {
        throw new Error("利用者の一覧を読み込めませんでした。");
      }
      await popup.load(pickerUrl, { initialize: (root) => window.ResidentChoice.initialize(root) });
    } catch (error) {
      popup.showError(error.message || "利用者の一覧を読み込めませんでした。");
    }
  });
})();
