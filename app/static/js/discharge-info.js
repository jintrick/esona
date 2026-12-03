// 意味のある条件だけを入力時に知らせ、未入力のままでも保存できるようにする。
(() => {
  const initialize = () => {
    const form = document.querySelector(".summary-editor form");
    if (!form || !window.FormMessages) return;
    const value = (key) => form.elements.namedItem(key)?.value || "";
    const updateMedicationWarning = () => {
      FormMessages.clear("medication_assistance", "discharge-medication-method");
      if (value("medication_assistance") === "一部介助" && !value("服薬介助_方法").trim()) {
        FormMessages.set("medication_assistance", {
          kind: "warning",
          id: "discharge-medication-method",
          text: "一部介助を選んだ場合は、必要に応じて方法を記載してください。",
        });
      }
    };
    form.addEventListener("input", updateMedicationWarning);
    form.addEventListener("change", updateMedicationWarning);
    updateMedicationWarning();
  };
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initialize, { once: true });
  } else {
    initialize();
  }
})();
