---
paths:
  - "app/templates/**"
  - "app/doctype/**/templates/**"
  - "app/static/**"
  - "tools/ui-lint/**"
---

# 画面と印刷の規約

- テンプレート・CSS・JavaScript・UI のリントの規則を変える前に、`docs/ui-guidelines.md` を全文読む。画面と印刷の規約（トークン、`app/templates/_ui.html` の共通部品、`/styleguide`、表、印刷面の文字、リントが確かめること）の正本は、この文書だけである。
- これらの規約を他の場所に書き写さない。足りない規約は `docs/ui-guidelines.md` に足し、機械で確かめられるものは `tools/ui-lint/` のリントにも足す。
理由と経緯: docs/adr/0011-provenance-only-for-journal-values.md
理由と経緯: docs/adr/0017-multistep-only-on-first-entry.md
理由と経緯: docs/adr/0019-breadcrumb-shows-hierarchy-not-history.md
理由と経緯: docs/adr/0025-print-without-provenance.md
- `ui.report_section` の `resident` 部品にある利用者の氏名の行（氏名、生年月日、性別、要介護度）は、列の幅を固定した1行の CSS Grid である。折り返し・改行をさせず、flex に変えない。列に収まらない値は、その列の `text-fit: shrink` で縮めて収める。
理由と経緯: docs/adr/0007-resident-name-row-fixed-grid.md
