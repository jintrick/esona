---
paths:
  - "app/templates/**"
  - "app/doctype/**/templates/**"
  - "app/static/**"
  - "tools/ui-lint/**"
---

# Screen and print conventions

- Before changing any template, CSS, JavaScript or UI lint rule, read `docs/ui-guidelines.md` in full. It is the single source of the screen and print conventions (tokens, shared components in `app/templates/_ui.html`, `/styleguide`, tables, print-surface typography, what the linters check).
- Do not restate those conventions elsewhere. If a convention is missing, add it to `docs/ui-guidelines.md` and, where it can be checked mechanically, to the linters in `tools/ui-lint/`.
理由と経緯: docs/adr/0011-provenance-only-for-journal-values.md
理由と経緯: docs/adr/0017-multistep-only-on-first-entry.md
理由と経緯: docs/adr/0019-breadcrumb-shows-hierarchy-not-history.md
理由と経緯: docs/adr/0025-print-without-provenance.md
- The resident name row in `ui.report_section` の `resident` 部品 (name, birth date, sex, care level) is a CSS Grid on a single line with fixed column widths. Never wrap it, break it, or turn it into flex. A value that does not fit its column is shrunk to fit with `text-fit: shrink` on that column.
理由と経緯: docs/adr/0007-resident-name-row-fixed-grid.md
