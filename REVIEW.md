# REVIEW.md

## 一時的な回避策（gh-maestro の Review Manager の欠陥が直るまで）

- Issue 本文から受け入れ条件を抜き出すとき、PowerShell の `Select-Object -SkipWhile` を使わない。PowerShell 7 には無く、エラーになって受け入れ条件が空のまま manifest に書かれる。抜き出しは Node.js（`node -e`）か、`## 受け入れ条件` の行より後ろを `-split` で切り出す方法で行う。抜き出した `acceptanceCriteria` が空でないことを確かめてから manifest を書き終える。
- manifest に書くレビュー観点（葉）の名前は、`gh-maestro-reviewer` の手順書にある一覧の名前をそのまま写す。一覧に無い名前を作らない。

## Access からの移行

- 帳票ごとの違いを、帳票定義の中の対応表（Access の表・列 → 帳票の項目）の宣言以外で表す変更があれば指摘する。Access 移行のためだけの帳票専用の関数・コールバックや、帳票定義の外での登録が該当する。通常の画面と共有している帳票の処理（入力の整え・検証・i-MEDIC 取り込み）を移行から呼ぶことは対象外とする。
- Access・Excel・CSV など施設の Windows 由来のデータを読むとき、文字コードを明示していなければ指摘する。日本語の Windows のデータは cp932（Shift-JIS）で来ることが多く、指定しないと UTF-8 として読まれて施設でだけ失敗する。ODBC では、狭い文字（SQL_CHAR）の読み方（`setdecoding`）を指定しているかを見る。開発機の匿名化データで読めたことは、施設で読める根拠にならない。
- Access・Excel・CSV など施設の Windows 由来のデータを読むとき、文字コードを明示していなければ指摘する。日本語の Windows のデータは cp932（Shift-JIS）で来ることが多く、指定しないと UTF-8 として読まれて施設でだけ失敗する。ODBC では、狭い文字（SQL_CHAR）の読み方（`setdecoding`）を指定しているかを見る。開発機の匿名化データで読めたことは、施設で読める根拠にならない。
