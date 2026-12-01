# Access データの開発用匿名化

このツールは Access データベースの開発用コピーを作ります。元データを読み取り専用で開き、作業フォルダ直下の `site/` にある匿名化ルール表に従ってコピーを作成します。

ルール表のパスは `.env` の `ACCESS_ANONYMIZATION_RULES_PATH` に設定できます。コマンドラインの `--rules` を指定すると、そのパスを使います。入力ファイルは画面から選ぶか `--source` で指定し、出力先は `--output` で指定できます。

ルール表は Access の表名・列名ごとに処理を指定します。`KEEP` は値を保持し、`EMPTY` は空欄にします。`ALLOWLIST` はアプリで定義した選択肢だけを保持し、`TIME` は有効な `HH:MM` だけを保持します。`REMAP_RESIDENT` は i-MEDIC 開発用利用者へ対応付けます。主キーは `FAKE_KEY`、受診予定 ID は安定した `FAKE_VISIT_ID` に置き換えます。親キーを参照する列には `FAKE_KEY_REFERENCE` を指定すると、親の置換値を共有し、親の無い参照は空欄にします。

```text
python -m app.access_anonymize --source <入力ファイル> --output <開発用コピー> --rules <ルール表>
```

開発時の i-MEDIC 接続先は匿名化済み開発 DB に限定します。匿名化ルールや施設環境の詳細は作業フォルダ直下の `site/`（worker worktree 外）で管理します。
