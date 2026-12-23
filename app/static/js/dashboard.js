// ui.button の JSON 化された data-picker-url で、利用者を選ぶポップアップを開く。
// 選んだ後の移動は resident-picker.js（行の data-href）。閉じてもダッシュボードは何も変わらない。
(() => {
  const dialog = document.querySelector("[data-picker-dialog]");
  const content = dialog?.querySelector("[data-picker-dialog-content]");
  if (!dialog || !content) return;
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
      await popup.load(pickerUrl, { initialize: (root) => {
        window.DataTable?.initialize(root);
        window.Switcher?.initialize(root);
        window.ResidentPicker?.initialize(root);
      } });
    } catch (error) {
      popup.showError(error.message || "利用者の一覧を読み込めませんでした。");
    }
  });
})();
