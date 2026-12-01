# REVIEW.md

## 一時的な回避策（gh-maestro の Review Manager の欠陥が直るまで）

- Issue 本文から受け入れ条件を抜き出すとき、PowerShell の `Select-Object -SkipWhile` を使わない。PowerShell 7 には無く、エラーになって受け入れ条件が空のまま manifest に書かれる。抜き出しは Node.js（`node -e`）か、`## 受け入れ条件` の行より後ろを `-split` で切り出す方法で行う。抜き出した `acceptanceCriteria` が空でないことを確かめてから manifest を書き終える。
- manifest に書くレビュー観点（葉）の名前は、`gh-maestro-reviewer` の手順書にある一覧の名前をそのまま写す。一覧に無い名前を作らない。
