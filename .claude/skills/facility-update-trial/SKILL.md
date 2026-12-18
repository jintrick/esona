---
name: facility-update-trial
description: 施設の esona の更新バッチを、実物の部品を使って開発機で通し試験する。更新バッチ、一式の作成、部品と Access 読み取り環境の準備を変える PR をマージする前、または一式を施設へ持っていく前に使う。
---

# 施設の更新の通し試験

自動テストは pip と Access 読み取り環境を差し替えているため、実物で更新が成功することは確かめていない。この手順で確かめる。

## 使う場面
次のどれかを変える PR をマージする前と、一式を施設へ持っていく前。
`facility/update.py`・`facility/esona を更新する.bat`・`facility/trial_setup.py`・`app/bundle_manifest.py`・`app/batch_message.ps1`・`scripts/build_bundle.py`・`requirements.txt`

## 守ること
- 作業は OS の一時フォルダの中だけで行う。更新バッチには必ず `--target <一時フォルダの導入先>` を付ける（付けないと `facility.env` の施設の導入先が使われる）。
- DB の接続先は `imedic_dev` と `esona_app_dev` だけ。`imedic` には接続しない。
- ポートは 8000 以外。サーバーは子プロセスとして起動し、確認後に止める（前面で起動すると戻らない）。
- 自分で起動したプロセスだけを止める。
- git worktree を作った場合は、終わりに `git worktree remove` で登録を消す。
- 報告にファイルの中の値を書かない。コードは直さない。

## 手順
1. 入っている版（`origin/dev`。PR のマージ後なら施設にある版のコミット）と、持ち込む版（PR の HEAD）から、それぞれ `scripts\make_bundle.bat` で一式を作る（出力先は `ESONA_BUNDLE_OUTPUT`、`ESONA_BUNDLE_NO_OPEN=1`）。
2. 入っている版の一式を導入先へ複写し、`system` で `trial_setup.prepare_python_packages()` と `trial_setup.prepare_access_runtime()` を実行する。
3. 導入先に残すはずのファイルを架空の内容で置き、SHA-256 を控える: `system\.env`・`system\.env.production`・その `.bak`・`system\backup.json`・`system\old_layout\` 内の1ファイル・`esona.log`。
4. 持ち込む版の一式の `esona を更新する.bat --target <導入先>` を、何も差し替えずに実行する。

## 確認すること
| 場面 | 期待する結果 |
|---|---|
| 通常の更新 | 終了コード 0。`system\version.txt` が持ち込んだ版になり、`.esona-update-staging` が残らない |
| 残すファイル | ハッシュが一致。`esona.log` は元の行が残り、追記される |
| `old_layout` へ移ったもの | `esona.log` の記録を報告する。`__pycache__` 以外が移っていれば理由を確かめる |
| 更新後の起動 | 画面が 200 で返る |
| esona を起動したまま更新 | 終了コード 1。何も変わらない |
| 部品の準備中にプロセスツリーを強制終了 → 再実行 | 終了コード 0、起動できる、残すファイルが一致 |
| 入れ替え中にプロセスツリーを強制終了 → 再実行 | 同上 |
| 一時フォルダの外 | リポジトリの `git status` に変化がなく、施設の導入先のフォルダが作られていない |

強制終了の2つは、それぞれ新しい導入先で行う。

## 報告
上の表の行ごとに結果を書く。実行できなかった行は理由を書き、成功にしない。
