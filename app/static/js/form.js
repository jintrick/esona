(() => {
  function initialize(root = document) {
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
      item.addEventListener("input", clear, { once: true });
      item.addEventListener("change", clear, { once: true });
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
      const apply = (clear) => {
        const checked = radios.find((radio) => radio.checked)?.value ?? "";
        const slots = rule.byValue[checked] ?? rule.default;
        const current = select.value;
        const keep = current && (slots.includes(current) || !clear);
        const options = [["", "--:--"], ...slots.map((time) => [time, label(time)])];
        if (keep && !slots.includes(current)) options.push([current, label(current)]);
        select.replaceChildren(...options.map(([value, text]) => {
          const option = document.createElement("option");
          option.value = value;
          option.textContent = text;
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
      return controls[0]?.value ?? "";
    };
    const watch = (name, update) => {
      for (const control of root.querySelectorAll(`[name="${name}"]`)) {
        control.addEventListener("input", update);
        control.addEventListener("change", update);
      }
    };
    const controlsInForm = (form, names) => {
      const controls = new Map(names.map((name) => [
        name,
        Array.from(form.elements).filter((control) => control.name === name),
      ]));
      return Array.from(controls.values()).some((items) => items.length === 0) ? null : controls;
    };
    const conditionMatches = (items, expected) => {
      const radios = items.filter((control) => control.type === "radio");
      if (radios.length > 0) return expected.includes(radios.find((radio) => radio.checked)?.value ?? "");
      const checkboxes = items.filter((control) => control.type === "checkbox");
      if (checkboxes.length > 0) return checkboxes.some((box) => box.checked && expected.includes(box.value));
      const multiple = items.find((control) => control.multiple);
      if (multiple) return Array.from(multiple.selectedOptions).some((option) => expected.includes(option.value));
      return expected.includes(items[0]?.value ?? "");
    };
    const hasFormValue = (items) => {
      const checkboxes = items.filter((control) => control.type === "checkbox");
      if (checkboxes.length > 0) return checkboxes.some((box) => box.checked);
      const radios = items.filter((control) => control.type === "radio");
      if (radios.length > 0) return radios.some((radio) => radio.checked);
      const multiple = items.find((control) => control.multiple);
      if (multiple) return Array.from(multiple.selectedOptions).some((option) => option.value !== "");
      return items.some((control) => control.value !== "");
    };

    for (const block of root.querySelectorAll("[data-visible-when]")) {
      const form = block.closest("form");
      if (!form) continue;
      const conditions = JSON.parse(block.dataset.visibleWhen);
      const names = Object.keys(conditions);
      const controls = controlsInForm(form, names);
      if (!controls) continue;
      const update = () => {
        block.hidden = !names.every((name) => conditionMatches(controls.get(name), conditions[name]));
      };
      for (const items of controls.values()) {
        for (const control of items) {
          control.addEventListener("input", update);
          control.addEventListener("change", update);
        }
      }
      update();
    }

    for (const button of root.querySelectorAll("[data-copy-fields], [data-copy-values]")) {
      button.addEventListener("click", () => {
        const form = button.closest("form");
        if (!form) return;
        const fields = JSON.parse(button.dataset.copyFields || "[]");
        const values = JSON.parse(button.dataset.copyValues || "{}");
        for (const [targetName, sourceName] of fields) {
          const source = form.elements.namedItem(sourceName);
          const target = form.elements.namedItem(targetName);
          if (source && target && "value" in source && "value" in target) target.value = source.value;
        }
        for (const [targetName, value] of Object.entries(values)) {
          const target = form.elements.namedItem(targetName);
          if (target && "value" in target) target.value = value;
        }
        const targets = [...fields.map(([targetName]) => targetName), ...Object.keys(values)];
        for (const targetName of targets) {
          const target = form.elements.namedItem(targetName);
          if (!target || !("value" in target)) continue;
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
      const values = input.dataset.inactiveValues ? JSON.parse(input.dataset.inactiveValues) : null;
      const update = () => {
        const current = valueOf(name);
        input.disabled = values ? values.includes(current) : current !== "";
      };
      watch(name, update);
      update();
    }

  // A block with data-gated-by stays unavailable (inert, shown faded) until every named field has a value.
    for (const block of root.querySelectorAll("[data-gated-by]")) {
      const form = block.closest("form");
      if (!form) continue;
      const names = block.dataset.gatedBy.split(" ");
      const controls = controlsInForm(form, names);
      if (!controls) continue;
      const update = () => block.toggleAttribute(
        "inert", !names.every((name) => hasFormValue(controls.get(name))),
      );
      for (const items of controls.values()) {
        for (const control of items) {
          control.addEventListener("input", update);
          control.addEventListener("change", update);
        }
      }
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
