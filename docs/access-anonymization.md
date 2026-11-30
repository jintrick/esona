# Access データの開発用匿名化

このツールは Access データベースの開発用コピーを作ります。元データを読み取り専用で開き、作業フォルダ直下の `site/` にある匿名化ルール表に従ってコピーを作成します。

ルール表のパスは `.env` の `ACCESS_ANONYMIZATION_RULES_PATH` に設定できます。コマンドラインの `--rules` を指定すると、そのパスを使います。入力ファイルは画面から選ぶか `--source` で指定し、出力先は `--output` で指定できます。

```text
python -m app.access_anonymize --source <入力ファイル> --output <開発用コピー> --rules <ルール表>
```

開発時の i-MEDIC 接続先は匿名化済み開発 DB に限定します。匿名化ルールや施設環境の詳細は作業フォルダ直下の `site/`（worker worktree 外）で管理します。
