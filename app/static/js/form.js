(() => {
  // 帳票の可変行。行を動かすのは form-rows.js、足した行の部品の初期化と、誤りの一覧の追従はここでつなぐ。
  // 見本ページ（styleguide.js が自分でつなぐ）と二重にならないよう、帳票のフォームの中だけを扱う。
  function initializeRows(root) {
    for (const form of root.querySelectorAll("form[data-save-form]")) {
      const rows = form.querySelectorAll("[data-form-rows]");
      for (const element of rows) {
        window.FormRows.initialize(element);
        element.addEventListener("row-added", (event) => initialize(event.detail));
      }
    }
    window.ErrorSummary?.initialize(root);
  }

  function initialize(root = document) {
    initializeRows(root);
    for (const select of root.querySelectorAll("[data-custom-choice]")) {
      const input = select.nextElementSibling;
      select.addEventListener("change", () => {
        const custom = select.value === "__custom__";
        input.hidden = !custom;
        input.disabled = !custom;
        if (custom) input.focus();
      });
    }
    for (const toggle of root.querySelectorAll("[data-time-toggle]")) {
      const time = toggle.closest("label").nextElementSibling;
      toggle.addEventListener("change", () => {
        time.disabled = !toggle.checked;
        if (!toggle.checked) time.value = "";
      });
    }

  // In a multi-choice group, choosing an exclusive option (e.g. "なし") clears other options,
  // and choosing another option clears the exclusive option. Existing saved values are kept on load.
    const exclusiveGroups = new Map();
    for (const box of root.querySelectorAll('input[type="checkbox"][data-exclusive-option]')) {
      const container = box.closest(".choices") || box.closest("form") || root;
      let names = exclusiveGroups.get(container);
      if (!names) {
        names = new Set();
        exclusiveGroups.set(container, names);
      }
      names.add(box.name);
    }
    for (const [container, names] of exclusiveGroups) {
      for (const name of names) {
        const boxes = Array.from(container.querySelectorAll('input[type="checkbox"]'))
          .filter((box) => !name || box.name === name);
        for (const box of boxes) {
          box.addEventListener("change", () => {
            if (!box.checked) return;
            const isExclusive = box.hasAttribute("data-exclusive-option");
            for (const other of boxes) {
              if (other === box) continue;
              if (isExclusive || other.hasAttribute("data-exclusive-option")) {
                other.checked = false;
              }
            }
          });
        }
      }
    }

    for (const select of root.querySelectorAll("select[data-time-select]")) {
      select.addEventListener("keydown", (event) => {
        if (event.altKey) return;
        const previous = event.key === "ArrowUp" || event.key === "ArrowLeft";
        const next = event.key === "ArrowDown" || event.key === "ArrowRight";
        if ((previous && select.selectedIndex === 0) ||
            (next && select.selectedIndex === select.options.length - 1)) {
          event.preventDefault();
        }
      });
    }

    for (const textarea of root.querySelectorAll("textarea[data-count]")) {
      const output = root.querySelector(`.character-count[data-for="${textarea.id}"]`);
      const show = () => {
        if (output) output.textContent = `${textarea.value.length} / ${textarea.maxLength}字`;
      };
      textarea.addEventListener("input", show);
      show();
    }

  // Carried fields remain marked until staff change a value or confirm it as reviewed.
    const remaining = root.querySelector("#remaining");
    const updateRemaining = () => {
      if (!remaining) return;
      const count = root.querySelectorAll(".form-field.carried").length;
      remaining.textContent = count > 0
        ? `前回から引き継いだまま未確認の項目: ${count}件`
        : "前回から引き継いだ項目はすべて確認済みです。";
    };
    for (const item of root.querySelectorAll(".form-field.carried")) {
      const clear = () => {
        item.classList.remove("carried");
        item.querySelector("[data-confirm]")?.remove();
        updateRemaining();
      };
      // 可変行は、行の追加と削除でも確認したことにする。
      for (const type of ["input", "change", "row-added", "row-removed"]) {
        item.addEventListener(type, clear, { once: true });
      }
      item.querySelector("[data-confirm]")?.addEventListener("click", clear);
    }
    updateRemaining();

  // Copying a previous narrative replaces existing text only after explicit confirmation.
    for (const button of root.querySelectorAll("[data-copy]")) {
      button.addEventListener("click", () => {
        const textarea = Array.from(root.querySelectorAll("textarea"))
          .find((field) => field.id === button.dataset.copy);
        const previous = Array.from(root.querySelectorAll("[id]"))
          .find((field) => field.id === `prev_${button.dataset.copy.slice(2)}`)?.textContent;
        if (!textarea || previous === null || previous === undefined) return;
        if (textarea.value.trim() !== ""
          && !confirm("入力済みの内容を、前回の文章で置き換えます。よろしいですか？")) return;
        textarea.value = previous;
        textarea.dispatchEvent(new Event("input", { bubbles: true }));
        textarea.focus();
      });
    }

  // A multi-line box that starts short grows with what is typed (data-autogrow).
    for (const textarea of root.querySelectorAll("textarea[data-autogrow]")) {
      const fit = () => {
        textarea.style.height = "auto";
        if (textarea.scrollHeight > 0) textarea.style.height = `${textarea.scrollHeight}px`;
      };
      textarea.addEventListener("input", fit);
      fit();
    }

  // A time list whose choices depend on another field's value (data-slots-rule).
  // Out-of-range times stay shown when a saved form is opened, but changing the other field clears them.
    for (const select of root.querySelectorAll("select[data-slots-rule]")) {
      const rule = JSON.parse(select.dataset.slotsRule);
      const radios = Array.from(root.querySelectorAll(`input[name="${rule.field}"]`));
      const label = (time) => (time.startsWith("0") ? time.slice(1) : time);
      // 保存済みの値は、サーバーが描いた selected の属性から読み、作り直した選択肢にも同じ既定値として残す。
      // 作り直すと既定値が消え、保存済みの値が職員の変更として扱われてしまうため（save-form.js が比べる）。
      let savedValue = null;
      const apply = (clear) => {
        const checked = radios.find((radio) => radio.checked)?.value ?? "";
        const slots = rule.byValue[checked] ?? rule.default;
        const current = select.value;
        if (savedValue === null) savedValue = select.querySelector("option[selected]")?.value ?? "";
        const keep = current && (slots.includes(current) || !clear);
        const options = [["", "--:--"], ...slots.map((time) => [time, label(time)])];
        if (keep && !slots.includes(current)) options.push([current, label(current)]);
        // 開いたときだけ、保存済みの値を選択肢に残す。ブラウザーが未保存の別の値（空欄など）を復元していても、
        // 保存済みの値を既定値として持ち続け、未保存の変更を比べられるようにするため。
        if (!clear && savedValue && !slots.includes(savedValue) && savedValue !== current) {
          options.push([savedValue, label(savedValue)]);
        }
        select.replaceChildren(...options.map(([value, text]) => {
          const option = document.createElement("option");
          option.value = value;
          option.textContent = text;
          option.defaultSelected = value === savedValue;
          return option;
        }));
        select.value = keep ? current : "";
      };
      for (const radio of radios) radio.addEventListener("change", () => apply(true));
      apply(false);
    }

  // The current value of the named field (the checked one for a group of radio buttons; "" if none).
    const valueOf = (name) => {
      const controls = Array.from(root.querySelectorAll(`[name="${name}"]`));
      const radios = controls.filter((control) => control.type === "radio");
      if (radios.length > 0) return radios.find((radio) => radio.checked)?.value ?? "";
      const checkboxes = controls.filter((control) => control.type === "checkbox");
      if (checkboxes.length > 0) return checkboxes.filter((control) => control.checked).map((control) => control.value).join(",");
      return controls[0]?.value ?? "";
    };
    const watch = (name, update) => {
      for (const control of root.querySelectorAll(`[name="${name}"]`)) {
        control.addEventListener("input", update);
        control.addEventListener("change", update);
      }
    };

    for (const block of root.querySelectorAll("[data-visible-when]")) {
      // Keep the server decision when a condition uses values outside this page.
      if (block.hasAttribute("data-server-visible")) continue;
      const conditions = JSON.parse(block.dataset.visibleWhen);
      const update = () => {
        block.hidden = !Object.entries(conditions).every(([name, values]) => values.includes(valueOf(name)));
      };
      for (const name of Object.keys(conditions)) watch(name, update);
      update();
    }

    // Buttons with data-replace-confirm ask before they change a value that is already entered,
    // and leave everything as it is when there is nothing to copy. Returns whether to copy.
    const mayReplace = (form, labels, copies) => {
      const text = (value) => String(value ?? "").replace(/\r\n/g, "\n").trim();
      if (copies.every(([, value]) => !text(value))) {
        window.Toast?.show({ kind: "warning", text: "写す値がありません。", id: "nothing-to-copy" });
        return false;
      }
      const changes = copies
        .map(([name, value]) => ({ name, now: text(form.elements.namedItem(name)?.value), next: text(value) }))
        .filter(({ now, next }) => now && now !== next);
      if (changes.length === 0) return true;
      const shown = (value) => value || "（空）";
      if (changes.length === 1) {
        const [{ now, next }] = changes;
        return window.confirm(`${now}を${shown(next)}に置き換えますがよろしいですか？`);
      }
      const lines = changes.map(({ name, now, next }) => `${labels[name]}: ${now} → ${shown(next)}`);
      return window.confirm(`${lines.join("\n")}\n置き換えますがよろしいですか？`);
    };

    for (const button of root.querySelectorAll("[data-copy-fields], [data-copy-values]")) {
      button.addEventListener("click", () => {
        const form = button.closest("form");
        if (!form) return;
        const fields = JSON.parse(button.dataset.copyFields || "[]");
        const values = JSON.parse(button.dataset.copyValues || "{}");
        const writable = (name) => {
          const element = form.elements.namedItem(name);
          return element && "value" in element ? element : null;
        };
        const copies = [
          ...fields.map(([targetName, sourceName]) => [targetName, writable(sourceName)?.value]),
          ...Object.entries(values),
        ].filter(([targetName, value]) => value !== undefined && writable(targetName));
        if (button.dataset.replaceConfirm
          && !mayReplace(form, JSON.parse(button.dataset.replaceConfirm), copies)) return;
        for (const [targetName, value] of copies) writable(targetName).value = value;
        for (const [targetName] of copies) {
          const target = writable(targetName);
          // A radio field resolves to a RadioNodeList; send events through its selected input.
          const controls = typeof target.dispatchEvent === "function"
            ? [target]
            : Array.from(target).filter((control) => control.checked);
          for (const control of controls) {
            control.dispatchEvent(new Event("input", { bubbles: true }));
            control.dispatchEvent(new Event("change", { bubbles: true }));
          }
        }
      });
    }

  // A field with data-inactive-when is unavailable while the named field has a value
  // (or, with data-inactive-values, one of those values). For example the planned month is
  // only for visits whose date is not decided, and an urgent visit has no appointment time.
    for (const input of root.querySelectorAll("[data-inactive-when]")) {
      const name = input.dataset.inactiveWhen;
      if (root.querySelectorAll(`[name="${name}"]`).length === 0) continue;
      const values = input.dataset.inactiveValues ? JSON.parse(input.dataset.inactiveValues) : null;
      const update = () => {
        const current = valueOf(name);
        input.disabled = values ? values.includes(current) : current !== "";
      };
      watch(name, update);
      update();
    }

    for (const target of root.querySelectorAll("[data-any-checked-fields]")) {
      const fields = JSON.parse(target.dataset.anyCheckedFields || "[]");
      const text = target.dataset.anyCheckedText || "";
      const update = () => {
        const anyChecked = fields.some((name) => {
          const control = root.querySelector(`[name="${name}"][type="checkbox"]`);
          return Boolean(control && control.checked);
        });
        target.textContent = anyChecked ? text : "";
      };
      for (const name of fields) watch(name, update);
      update();
    }

    // A text field with data-empty-warning shows that warning while it is blank. It never blocks saving.
    for (const item of root.querySelectorAll(".form-field[data-empty-warning]")) {
      const input = item.querySelector("input, textarea");
      if (!input || !window.FormMessages) continue;
      const update = () => {
        if (input.value.trim() === "") {
          window.FormMessages.set(item.dataset.key, { kind: "warning", text: item.dataset.emptyWarning, id: "empty" });
        } else {
          window.FormMessages.clear(item.dataset.key, "empty");
        }
      };
      input.addEventListener("input", update);
      update();
    }

  // Prevent accidental submission when pressing Enter in single-line inputs or selection controls.
    for (const form of root.querySelectorAll("form")) {
      form.addEventListener("keydown", (e) => {
        if (e.key !== "Enter") return;
        const target = e.target;
        if (!target || typeof target.closest !== "function") return;
        if (target.closest('textarea, button, a, input[type="submit"], input[type="image"], input[type="button"], input[type="reset"]')) {
          return;
        }
        e.preventDefault();
      });
    }

  // IntersectionObserver highlights the section nearest the reading position.
    const links = new Map(Array.from(root.querySelectorAll(".section-navigation a"))
      .map((link) => [link.getAttribute("href").slice(1), link]));
    if (typeof IntersectionObserver !== "undefined") {
      const observer = new IntersectionObserver((entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          for (const link of links.values()) link.classList.remove("current");
          links.get(entry.target.id)?.classList.add("current");
        }
      }, { rootMargin: "-10% 0px -75% 0px" });
      for (const section of root.querySelectorAll(".form-section")) observer.observe(section);
    }
  }

  window.SummaryForm = { initialize };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => initialize());
  else initialize();
})();
