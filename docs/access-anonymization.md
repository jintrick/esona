# Access データの開発用匿名化

このツールは Access データベースの開発用コピーを作ります。元データを読み取り専用で開き、作業フォルダ直下の `site/` にある匿名化ルール表に従ってコピーを作成します。Access の利用者 ID は、`imedic_dev` の `tbl_ptcnv.pt_num` に一意に照合できる場合に限り、元の利用者番号を保持します。該当する利用者がいない番号と複数の利用者に一致する番号は空欄にします。内部 ID の `ptid` は Access に書き込みません。

ルール表のパスは `.env` の `ACCESS_ANONYMIZATION_RULES_PATH` に設定できます。コマンドラインの `--rules` を指定すると、そのパスを使います。入力ファイルは画面から選ぶか `--source` で指定し、出力先は `--output` で指定できます。

ルール表は Access の表名・列名ごとに処理を指定します。`KEEP` は値を保持し、`EMPTY` は空欄にします。`ALLOWLIST` はアプリで定義した選択肢だけを保持し、`TIME` は有効な `HH:MM` だけを保持します。`REMAP_RESIDENT` は i-MEDIC 開発用利用者へ対応付けます。主キーは `FAKE_KEY`、受診予定 ID は安定した `FAKE_VISIT_ID` に置き換えます。親キーを参照する列には `FAKE_KEY_REFERENCE` を指定すると、親の置換値を共有し、親の無い参照は空欄にします。

## 匿名化済み MDB の作成

開発担当者が開発機で `scripts\access_anonymize.bat` を実行し、匿名化前ファイルを選びます。出力先を指定しない場合は、元ファイルと同じフォルダーに元ファイル名（拡張子を除く）へ `.anonymized.candidate.mdb` を付けたファイルを作成します。たとえば `misatocc.resona.mdb` から `misatocc.resona.anonymized.candidate.mdb` を作ります。既存の `misatocc.resona.anonymized.mdb` は既定の出力先になりません。

コマンドで実行する場合は、worktree のルートで次の形を使います。`--output` は既存の `misatocc.resona.anonymized.mdb` と異なるファイルにしてください。

```text
scripts\access_anonymize.bat --source "<worktree>\legacy\access\misatocc.resona.mdb" --output "<worktree>\legacy\access\misatocc.resona.anonymized.candidate.mdb" --rules "<workspace>\site\archive\anonymization\rules\access_anonymization_rules.csv"
```

処理結果には表・行・検査項目数、空欄化対象列の残存値数、元の番号を保持した利用者番号数と照合不能数だけが表示されます。残存値 0 件は、検査した空欄化対象列に限ります。名前や行の値は表示しません。出力先の候補 MDB を使って移行を確かめ、件数を PR に記録します。既存の `legacy/access/misatocc.resona.anonymized.mdb` は他の試験が使うため、置き換えが必要な場合は PR に置き換え可否を書き、承認を得てから行います。

開発時の i-MEDIC 接続先は匿名化済み開発 DB に限定します。匿名化ルールや施設環境の詳細は作業フォルダ直下の `site/`（worker worktree 外）で管理します。
