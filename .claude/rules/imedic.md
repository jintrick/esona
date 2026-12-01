---
paths:
  - "sql/**"
  - "app/importer.py"
  - "docs/imedic_db.md"
  - "docs/summary_field_mapping.md"
---

# i-MEDIC DB を読む・探すとき

- i-MEDIC DB は全テーブル・全列を調査済みである。テーブル・列を探す前、調査を頼む前に、`docs/imedic_db.md`（要点と調査記録の在り処）を読む。
- 記録にあることを調べ直さない。記録に無いことだけを、接頭辞と列の一覧（リポジトリ本体の作業フォルダ直下にあり、worker の作業フォルダにはない `site/archive/anonymization/rules/privacy_column_inventory.csv`）で候補を絞ってから調べる。全テーブルのデータを走査しない。
- 調査を頼むときは、依頼文に読むべき記録を名指しする。
- 新しく分かったことは `docs/imedic_db.md` か該当する記録に書き足す。
- 取り込み用 SQL（`sql/*.sql`）を足す・変えるときは、取得関数を差し替えず `imedic_dev` へ実行するテストで、最新の値と取消の扱いを確かめる。期待値は同じ SQL ではなく、別の問い合わせか既知の行から作る。該当する実データが `imedic_dev` に無い条件は、その事実をテストに書く。
