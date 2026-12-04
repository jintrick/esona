---
paths:
  - "app/doctype/**"
  - "app/templates/**"
  - "app/static/css/**"
---

# Form-specific definitions and business rules

- A form package holds only that form's own declarations (fields, labels, order and grouping, i-MEDIC source mapping, carry-over overrides) and the formatting that turns values into display strings.
- Anything that would be the same in another form (page structure such as the title row, resident identity, sections and row kinds; templates; markup; CSS) goes in `app/forms/`, `app/templates/_ui.html` or the shared CSS, even if only one form uses it today. Never write it in a form package, and never create a form-specific class, component or style.
- If a form seems to need its own structure, do not create it. Follow the shared rules and wait: the facility owner will point out a truly unavoidable form-specific structure. Until then, no form-specific components or styles.
- When a presentation the shared path lacks is needed, add it to the shared path first (components also go on `/styleguide`), then use it.
- A form package may contain business rules that apply only to that form, including default initialization, validation, and calculated display values. The shared form flow calls these optional hooks.
- Do not put shared creation, saving, revision history, printing workflow, or author handling in a form package. Do not implement i-MEDIC fetching or previous-record carry-over processing there. Use the common paths in `app/forms/` and shared application flow.
- When a shared path is insufficient, improve the shared implementation and its common hook contract instead of duplicating shared processing in a form package.
- Forms that must follow a statutory format (e.g. discharge_info = 別紙様式13) follow the format's sections, rows, cells and header exactly; this is the facility owner's ruling that such forms are form-specific. The sample image in `legacy/excel/print-samples/<form key>/` is the source of truth.
- In such forms' print, show only selected or entered values. Do not print unselected options, ■/□ marks, or procedural states such as 申請中/区変中.
- Follow `docs/adr/0003-same-behavior-across-forms.md`. Every form uses the same creation, saving, carry-over, history, printing, and author-handling behavior.
