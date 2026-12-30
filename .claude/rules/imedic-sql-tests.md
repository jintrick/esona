---
paths:
  - "sql/**"
---

# 取り込み用 SQL のテスト

- 取り込み用 SQL（`sql/*.sql`）を足す・変えるときは、取得関数を差し替えず `imedic_dev` へ実行するテストで、最新の値と取消の扱いを確かめる。期待値は同じ SQL ではなく、別の問い合わせか既知の行から作る。
- 並び順や取消の条件を誤っても結果が変わらないなど、`imedic_dev` の実データで確かめられない条件は、アプリ用のテスト DB の一時テーブルに架空の行を置き、実際の SQL ファイルを実行して確かめる（例: `tests/test_renal_dose.py` の `test_fetch_latest_ccr_selects_latest_valid_on_same_day`）。並び順や取消の条件を一時的に誤らせ、テストが失敗することを確かめる。
