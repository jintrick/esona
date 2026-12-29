---
name: facility-update-trial
description: 施設の esona の更新バッチを、実物のパッケージを使って開発機で通し試験する。更新バッチ、バンドルの作成、Python パッケージと Access 読み取り用の 32 ビット版 Python の準備を変える PR をマージする前、またはバンドルを施設へ持っていく前に使う。
---

# 施設の更新の通し試験

自動テストは pip と Access 読み取り用の 32 ビット版 Python を差し替えているため、実物で更新が成功することは確かめていない。この手順で確かめる。

## 使う場面
次のどれかを変える PR をマージする前と、バンドルを施設へ持っていく前。
`facility/update.py`・`facility/update.bat`・`facility/trial_setup.py`・`app/bundle_manifest.py`・`app/batch_message.ps1`・`scripts/build_bundle.py`・`requirements.txt`

## 守ること
- 作業は OS の一時フォルダの中だけで行う。更新バッチには必ず `--target <一時フォルダのインストール先>` を付ける（付けないと `facility.env` の施設のインストール先が使われる）。
- DB の接続先は `imedic_dev` と `esona_app_dev` だけ。`imedic` には接続しない。
- ポートは 8000 以外。サーバーは子プロセスとして起動し、確認後に止める（前面で起動すると戻らない）。
- 自分で起動したプロセスだけを止める。
- git worktree を作った場合は、終わりに `git worktree remove` で登録を消す。
- 報告にファイルの中の値を書かない。コードは直さない。

## バンドルの出力先が見つからないとき
施設へ持っていくバンドルは `scripts\make_bundle.bat` で作る。実行する前に、`site/facility.env` の `BUNDLE_OUTPUT_PARENT` のフォルダがあることを確かめる。
フォルダまたはそのドライブ（D ドライブなど）が見つからないときは、ほかの作業をせず、最初にユーザーへ確認を求める。USB メモリーが接続されていないことが多いため、見つからなかったパスを示し、接続を依頼する。ユーザーの返答を待たずに、別の場所へバンドルを作ったり、`facility.env` を変えたり、先に試験を始めたりしない。

## 手順
1. インストール済みバージョン（`origin/dev`。PR のマージ後なら施設にあるバージョンのコミット）と、新しいバージョン（PR の HEAD）から、それぞれ `scripts/build_bundle.py --output <一時フォルダ内の出力先> --wheels <wheels フォルダ> --clean` を Python で直接実行してバンドルを作る。新しいバージョンでは `--settings-file <facility.env>` も指定し、旧バージョンではリポジトリの `site/facility.env` または共有リポジトリの同じ場所を使う。wheels の既定探索先は実行中のリポジトリの `wheels`、共有リポジトリの `wheels` の順。各バージョンに別の一時出力先を使う。
2. インストール済みバージョンのバンドルをインストール先へ複写し、`system` で `trial_setup.prepare_python_packages()` と `trial_setup.prepare_access_runtime()` を実行する。
3. インストール先に残すはずのファイルを架空の内容で置き、SHA-256 を控える: `system\.env`・`system\.env.production`・その `.bak`・`system\backup.json`・`system\old_layout\` 内の1ファイル・`esona.log`。
4. 新しいバージョンのバンドルの `update.bat --target <インストール先>` を、何も差し替えずに実行する。

## 確認すること
| 場面 | 期待する結果 |
|---|---|
| 通常の更新 | 終了コード 0。`system\version.txt` が新しいバージョンになり、`.esona-update-staging` が残らない |
| 残すファイル | ハッシュが一致。`esona.log` は元の行が残り、追記される |
| `old_layout` へ移ったもの | `esona.log` の記録を報告する。`__pycache__` 以外が移っていれば理由を確かめる |
| 更新後の起動 | 画面が 200 で返る |
| esona を起動したまま更新 | 終了コード 1。何も変わらない |
| Python パッケージのインストール中にプロセスツリーを強制終了 → 再実行 | 終了コード 0、起動できる、残すファイルが一致 |
| 入れ替え中にプロセスツリーを強制終了 → 再実行 | 同上 |
| 一時フォルダの外 | リポジトリの `git status` に変化がなく、施設のインストール先のフォルダが作られていない |

強制終了の2つは、それぞれ新しいインストール先で行う。

## 報告
上の表の行ごとに結果を書く。実行できなかった行は理由を書き、成功にしない。
