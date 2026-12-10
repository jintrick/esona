---
trigger: glob
globs: *.bat
---

- 施設で動かすバッチは `.venv` を使わず、`access_import.bat` と同じく `py -3.12` と `PYTHONPATH=%~dp0lib;%~dp0` で起動する。本番機では `.venv` が固まるため。
- 開発機専用のバッチを足すときは、lint の許可リストに足す。
