---
paths:
  - "**/*.bat"
---

# バッチの delayed expansion

`( )` の中の `%VAR%` は、ブロックを読み込んだ時点で展開される。同じブロックの中で `set` した値は読めない。

```bat
rem 誤り: 2行目の %DIR% は空
if not defined DIR (
  set "DIR=%~dp0"
  if not exist "%DIR%\x" echo ...
)

rem 正しい: set をブロックの外に出す
if not defined DIR set "DIR=%~dp0"
if not exist "%DIR%\x" echo ...
```

ブロックの中で読む必要があるときは、`setlocal EnableDelayedExpansion` と `!VAR!` を使う。この指定をすると、パスなどに含まれる `!` が消えるので、まずブロックの外に出せないかを考える。
