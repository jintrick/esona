# i-MEDIC DB の知見（調査済み）

このアプリは、i-MEDIC DB から正しく読むことの上に成り立っている。i-MEDIC DB（約1,520テーブル・約7万列）は開発の最初に全テーブル・全列を調査済みである。その要点を下に置き、詳しい記録の在り処を続けて示す。ここと記録にあることは調べ直さない。記録に無いことだけを、接頭辞と列の一覧で候補を絞ってから調べる。DB の全テーブル・全列のデータを読む走査はしない。調査を頼むときは、依頼文に該当する記録を名指しする。新しく分かったことは、該当する記録に書き足す。

## テーブル名の接頭辞（業務領域）

詳細は `docs/table_naming_conventions.md`

- `tbl_` 基幹共通（利用者台帳、病床、入退所、オーダ・処方、予約、職員、部門）
- `ktbl_` 介護・ケアマネジメント（ケアプラン、LIFE、全老健R4、介護保険、既往歴、家族）
- `mtbl_` 医療・診療支援（病名、診療病歴、注射、処置）
- `btbl_` 病棟・看護ケア（バイタル、排泄、食事、看護記録）
- `etbl_`・`etbl2_`・`etbl3_` 栄養（世代違いで並存。身長・体重の実測は `etbl3_eiyo_ass_d`）
- `dtbl_` DPC・医事分析、`jset_` 医薬品マスタ、`stbl_` 職員・勤務、`iftbl_` 外部連携、`j_`・`journal_` 変更履歴、`sytbl_` システム、`wk_` 作業用、`max_` 最新履歴、`v_` ビュー
- 接尾辞: `_m` マスタ、`_h` ヘッダ、`_d` 明細、`_sub` 補助、`_reki` 履歴、`_jnl` 監査履歴、`_tmp`・`_wk` 一時、`_kbn` 区分、`_send`・`_receive` 送受信、`_2021`・`_2024` 制度改定版
- 共通列: `ptid` i-MEDIC内部の利用者キー（全領域共通）、`kikan_cd` 事業所、`del_flg` 論理削除（0=有効）、`creymd`・`upymd`・`uphms`・`opid` 作成・更新の日時と操作者。外部キーは定義されていないので、結合はキー列の名前で判断する。
- 施設で使う利用者番号は `tbl_ptcnv.pt_num` にあり、内部キーの `ptid` とは別の番号である。Access の「利用者ID」は `pt_num` と対応し、Access では先頭のゼロが取り除かれる。照合時は数字として比較してから、対応する `ptid` を使う。`tbl_ptcnv` の複数行が同じ `ptid` を示す場合は同じ利用者として扱い、異なる `ptid` が複数示される場合は一意に解決できない。

## 領域ごとに使うテーブル（名前から想定したものと違うものがある）

詳細は `docs/final_investigation_summary.md`

- 利用者基本情報: `tbl_ptinf`
- 身長・体重: `etbl3_eiyo_ass_d`（栄養アセスメント）とバイタル入力。栄養アセスメントの体重は施設管理からの転記（`docs/summary_field_mapping.md` 7章・15章）。`mtbl_ptinf_sub` は全件0で使えない。
- バイタル入力 `tbl_result` は削除を `del_flg=1` で表す。体重（900000008）・身長（900000007）とも削除済みの行がある。取り込みでは削除済みを除く（`sql/weight_list.sql`）。
- 家族・キーパーソン: `ktbl_ptprofile` と続柄マスタ `ktbl_zokugara_m`
- 要介護認定: `ktbl_pthkninf` の `st_date`・`end_date` が有効期間、`sakjokbn='1'` が取消。開発用 `imedic_dev` の `public.ktbl_pthkninf` 列定義で確認した（2026-12-03）。
- 病棟・居室・ベッド: `tbl_bedj` と `tbl_byoutou_m`・`tbl_room_m`・`tbl_bed_m`。在所中は番兵の未来日付で表される。
- 入退所: `tbl_inout`。`btbl_jnyutai` は0件で使えない。入所・SS の予定と、入所前の状態・退所後の状況は `ktbl_riyorireki`（下の「入所・SS の予定」）。
- 現病名: `mtbl_byoreki` と病名マスタ `mtbl_byomei_all`。既往歴（テキスト）: `ktbl_ptbyoreki`
- 処方: `tbl_order_head`・`tbl_order_rp`・`tbl_order_data` と `v_yaku_m`
- 受診予定（外部の病院への受診の予定）は i-MEDIC に無い。`tbl_yoyaku_h` は施設内の予約で、`tbl_jusin` は過去の受診実績。従来は Access の独自テーブル `受診予定` で管理していた（`docs/summary_field_mapping.md`）。

## 入所・SS の予定（入退所登録の画面）

2026-11-26 に調べた（調査の経緯は Issue #104）。

- 職員は、入所予定・SS の予定を「サービス実績管理 > 入所サービス実績管理 > 入退所登録（ボタン）」で登録する。画面の項目: 入所日、入所時刻、入所日食事、入所昼食時、入所前の状態、詳細、トグル（療養食、認知症行動・心理症状緊急対応、認知症ケア、初期加算、入所前後、起算日、安全対策）。退所の側に、退所日、退所時刻、退所後の状況、詳細、退所理由がある。
- 入退所登録の時点で入所時刻・退所時刻・居室が i-MEDIC に入力されている。未入力の場合は施設が i-MEDIC 側で入力する。
- 予約専用のテーブルは無い。登録した時点で、ふつうの入所と同じ形で `tbl_inout`・`tbl_bedj`・`ktbl_riyorireki` に入る。「予定」の印になる列は無く、入所日が今日より先なら予定である。入所系の行の約8割は、入所日より前に登録されている。SS は登録の時点で入所日と退所日の両方が入る。
- `ktbl_riyorireki`（介護保険サービスの利用履歴）が、入所・SS の1回の利用を1行で持つ。旧 Access の入所SSカレンダーが取り込んでいた i-MEDIC の CSV（事業体集計処理 > 利用履歴）は、このテーブルの出力に当たる。
  - サービス種類 `syurui_cd`: `52` 長期入所、`22` SS（短期入所療養介護）、`25` 予防SS。ほかに通所リハ `16`、居宅介護支援 `43`、訪問リハ `14` などの行もある。`tyoutan_flg` は `1` 長期、`2` 短期。`tbl_bedj.syurui_cd` も同じコード。
  - 入所日 `date_s`・入所時刻 `time_s`、退所日 `date_e`（在所中は番兵 `3000-01-01`）・退所時刻 `time_e`。取消は `del_flg = 1`。
  - 入所系（`52`・`22`・`25`）の行は、すべて `tbl_inout` と `ptid` ＋ `date_s = io_nyuin_ymd` で結び付く。
  - 入所前の詳細は `before_kkn_name`（施設名）・`before_jigyosyo_cd`（事業所番号）、退所後の詳細は `next_kkn_name`・`next_jigyosyo_cd`。初期加算は `syoki_flg`。
  - 入所連絡票の区分（ショートステイ・再利用・新規）を表す列は無い。`sql/admission_records.cte.sql` が `syurui_cd` と過去の利用履歴から決める: `22`・`25` ならショートステイ。`52` で、それより前の入所日に `52`・`22`・`25` の取消されていない行が1件でもあれば再利用、無ければ新規。以前に SS（予防 SS を含む）だけを利用した人が初めて長期入所するときは再利用として扱う（2026-11-27 に施設担当者から伺った）。
- コードの意味はDBにマスタが無い（i-MEDIC が画面と CSV の出力で文字に直している）。旧 Access に取り込まれていた CSV の文字と、入所日・区分で1対1に結び付けて確かめた（934組）。

  入所前の状態 `before_kbn`（画面の選択肢の並び順とは一致しない）:

  | コード | 意味 |
  |---|---|
  | 0 | 空欄 |
  | 2 | 医療機関（協力） |
  | 3 | 医療機関（その他） |
  | 4 | 介護老人福祉施設 |
  | 5 | 介護老人保健施設 |
  | 6 | 居宅 |
  | 7 | その他 |
  | 12 | 有料老人ホーム |
  | 13 | 認知症高齢者ｸﾞﾙｰﾌﾟﾎｰﾑ |
  | 14 | ｻｰﾋﾞｽ付き高齢者向け住宅 |

  1・8〜11 は未確認（画面の選択肢のうち、医療機関（併設）・介護療養型医療施設・介護医療院・認知症対応型共同生活介護・特定施設入居者生活介護のどれかに当たる）。9・10 は `ktbl_riyorireki` に数件あるが、結び付いた組に無かった。

  退所後の状況 `next_kbn`:

  | コード | 意味 |
  |---|---|
  | 0 | 空欄（在所中） |
  | 1 | 居宅 |
  | 3 | 医療機関入院 |
  | 4 | 死亡 |
  | 5 | その他 |
  | 6 | 介護老人福祉施設入所 |
  | 7 | 介護老人保健施設入所 |
  | 10 | 有料老人ホーム |
  | 11 | 認知症高齢者ｸﾞﾙｰﾌﾟﾎｰﾑ |
  | 12 | ｻｰﾋﾞｽ付き高齢者向け住宅 |

- 加算のトグルは、単位マスタ `ktbl_tani_m`（`syurui_cd` と `komoku_cd`）で次の加算に当たる: 療養食 `6275`、認知症行動・心理症状緊急対応 `6121`、認知症ケア `6254`、初期加算 `6400`、安全対策 `6270`（長期のみ）、入所前後 `6401`〜`6404`（長期のみ）。利用者ごとの算定は `ktbl_ptkasaninf`（`kind_l`・`kind_m`・`kind_s` で単位マスタと結び付く。`kasan_no` は通番）。
- 要介護度は `ktbl_pthkninf.kaigodo` とマスタ `ktbl_kbngendo_m`、有効期間は `st_date`〜`end_date`、住所は `tbl_ptinf`。入所時点の要介護度は、入所日が有効期間に含まれる認定を選ぶ。
- 開発用DB `imedic_dev` には、2026-09-12 より後の日付の行が DB 全体で1件も無い。先の入所予定を開発で確かめることはできない。
- 開発用DBの `ptid` は匿名化で別の番号に置き換えてあり、本番や旧 Access の内部キーとは結び付かない。匿名化済み Access の「利用者ID」も `imedic_dev` の `ptid` に置き換わっているため、開発用 Access と `pt_num` の照合検証には使えない。日付は本番と同じなので、番号を使わない予定の照合は日付で行う。

- 退所した人のフロアは、現在の病床ではなく、退所日に入っていた病床（`tbl_bedj` の `rec_sts = '0'`・`byoutou_id > 0` で `ent_date` ≦ 退所日 ≦ `out_date`）の病棟で読む（`sql/discharge_record.sql`）。2026-12-22 に `imedic_dev` で確認: 有効な長期入所の退所 1170件のうち、該当する病床があるのは1158件で、どれも病棟は1つ。残り12件はフロアが分からない。退所より後に別の病棟へ入った人の退所が178件ある。

## 通所リハ・介護予防通所リハの利用履歴（デイケアカレンダー）

- `ktbl_riyorireki` のうち `syurui_cd` が `16`（通所リハ）・`66`（介護予防通所リハ）で `del_flg = 0` の行が、デイケアの開始日 `date_s` と終了日 `date_e` を持つ。
- 終了理由 `end_reson` は、退所後の状況 `next_kbn` と同じ番号体系で読む（`next_kbn` と同じ番号だと確認できたのは `7`「介護老人保健施設入所」で、2024年以降の終了で `7` の23件中22件が終了から14日以内に自施設への入所またはショートステイの利用が始まっている。他の番号は i-MEDIC 画面の表示とは未照合）。
- 利用中の終了日は番兵値 `3000-01-01` で表されるため、終了予定としては扱わない。
- 要介護と要支援の切り替わりにより `syurui_cd` が `16` と `66` の間で変わり、終了日の当日または翌日に次の利用が始まる場合（`date_s` が直前の `date_e` 当日または翌日）は利用が続いているため、その終了と開始は表示しない。
- 取得は `sql/calendar_daycare.sql` が行う。

## 通所リハの経過記録（デイケア休み連絡。2026-12-28 に `imedic_dev` で確認）

- 通所リハ・介護予防通所リハの経過記録は `ktbl_keikakiroku` にある。`syurui_cd` が `16`（通所リハ）と `66`（介護予防通所リハ）の行。入所の経過記録は別の表 `btbl_keika_kiroku`（`docs/summary_field_mapping.md` の経過記録の項目）で、`ktbl_keikakiroku` とは表が違う。入所の経過記録を読むときは、表を取り違えない。
- 主な列: 本文 `kisai_comm`（varchar 2000）、記載日 `kisai_date`、時刻 `kisai_time`（文字列。`99:99` や `9:99` があり、時刻の順に並ばない。空や時刻の形でない値もわずかにある）、記載者の職員ID `kisai_user`（`tbl_user_m.userid`）、有効な記録 `del_flg = 0`。
- 一意キーは `kikan_cd, ptid, jigyosyo_no, syurui_cd, keikakiroku_no, st_no`（主キー `PRI_KTBL_KEIKAKIROKU`）。`keikakiroku_no` は整数10桁、`st_no` は整数1桁。
- 変更履歴は `ktbl_keikakiroku_jnl`。本文が直された記録は、履歴に今と違う本文が残る。
- 本番DBでは、職員が i-MEDIC の「居宅サービス実績管理」から書いた「休み連絡」がこの表に入る（Issue #336）。`imedic_dev` の本文は匿名化でダミーの文になっている。
- 取り込みは `sql/daycare_absences.sql`（デイケア休み連絡の一覧）が行う。本文の中の語で絞るため、「【休み連絡】」の書き方に依らず、語が入っていれば拾う。

## 通所リハ・訪問リハの利用予定（利用者一覧の曜日切り替え）

- 日ごとの予定日は `ktbl_riyo_head.service_day`、利用者は `ptid`、サービス種類は `syurui_cd`、利用先事業所番号は `do_jigyosyo_no`、削除フラグは `del_flg` に記録される。
- 利用者一覧では `syurui_cd` が `16`（通所リハ）・`66`（介護予防通所リハ）の予定をデイケアに、`14`（訪問リハ）・`64`（介護予防訪問リハ）の予定を訪問に使う。どちらも `del_flg = 0` の行だけとする。月初以上・翌月初未満の日付から ISO 曜日を求める。
- 自施設の事業所番号は `ktbl_riyorireki.jigyosyo_no` から取得する。履歴の `syurui_cd` が `16`・`66`・`52`・`22`・`25` の番号を予定の `do_jigyosyo_no` と照合する。具体的な SQL は `sql/service_weekdays.sql`。
- 訪問介護 `11`・訪問入浴 `12`・訪問看護 `13` などの予定もあるが、2027-01-01 に `imedic_dev` で確認した範囲では、すべて他の事業所のもの。
- 介護予防通所リハ `66` の `service_cd` が `662112`・`662122` の行は、日割り請求のための行とみられ、通わない日や休業日の日曜日も含めてほぼ毎日並ぶ（2027-01-01 に `imedic_dev` で確認。コードの名称は i-MEDIC 内で確認できておらず、日割りは推定）。通う曜日が分からないので、曜日の選択肢には使わず、「すべて」にだけ使う。2022年9月以降は延べ11名の月にあり、その多くは同じ月に通う日の行を持たない。日曜日の予定191件は、すべてこの行である。
- 利用者ごと・曜日ごとに当月の予定が1回以上あれば、曜日一覧の対象とする。結果は保持せず、利用者一覧を開くたびに読む。
- 通所連絡票（開始）（`sql/daycare_start_schedule.sql`）では、利用開始日から 4 週間以内の月〜土の予定を `ktbl_riyo_head` から取得し、要介護（`syurui_cd = '16'`）の入浴する曜日は `ktbl_riyo_data`（`kikan_cd`・`data_id`・`ptid`・`service_day` で結合、`del_flg = 0`、`service_cd` が `165301`・`165302`・`165303`）から取得する。2027-01-01 に `imedic_dev` で確認した範囲では `165301`（`syurui_cd = '16'`）が 52,472 件あり、`165302`・`165303` および要支援（`syurui_cd = '66'`）の行は 0 件であった。
- `ktbl_riyorireki`（`syurui_cd IN ('16', '66')`）の削除済み（`del_flg = 1`）は、2027-01-01 に `imedic_dev` で確認した範囲では `16` が 11 件、`66` が 3 件ある。

## 経過記録 `tbl_keika_kiroku`（医師の記載。2026-12-30 に `imedic_dev` で確認）

- 医師の経過記録は `tbl_keika_kiroku` にある。病棟・看護ケアの経過記録 `btbl_keika_kiroku` や通所リハの経過記録 `ktbl_keikakiroku` とは別の表である。
- 主な列: 一意キー `sid`（numeric）、利用者内部キー `ptid`（numeric）、事業所 `kikan_cd`（varchar）、記載日 `kdt`（date、NULL 無し）、時刻 `kti`（time、NULL 無し）、本文 `subject`（varchar）、取消フラグ `torikesi_flg`（numeric、`0` が有効）。
- `(ptid, kikan_cd, kdt)` の索引があり、利用者を指定した検索にはこの索引が使われる。
- 取り込みは `sql/patient_ccr_records.sql` が行い、取消を除いた記載から最新の CCr 記載を読み取る。

## 処方（2026-12-29 に `imedic_dev` で確認）

読み方の定義は `sql/prescriptions.cte.sql` に置き、`sql/patient_prescriptions.sql` と `sql/facesheet_complete.sql` が使う。

- 結合: `tbl_order_head` と `tbl_order_rp` は `kikan_cd`・`ptid`・`sinsatuymd`・`sinsatuid`・`orderid`・`orderkbn` の6列、`tbl_order_data` はそれに分包番号 `bunpou` を加えた7列。`bunpou` を外すと、薬と用法の誤った組み合わせが生じる。
- 処方は `orderkbn = 8`。取消は `ordered = '2'`。`mtbl_fukuyaku` には取消済みの処方の予定も残る。
- `tbl_order_rp.stdkbn`: `1` は服用日数を指定した処方（`suryo` は1日量、`kaisuu` は日数）。`2` は総量（主に外用薬。`suryo` が総量）。`3` は頓服（`suryo` が1回量、`tbl_order_data.kaisuu` が回数）。`2`・`3` の意味は推測。
- 日付を決めずに登録された処方は、`start_datetime`・`end_datetime` が `4000-01-01`。
- 服用タイミングは `you23_kisyou`・`you23_asa`・`you23_hiru`・`you23_yu`・`you23_minmae`。用法「任意１回量分配用法」では時間帯ごとに量が異なり、1回量は `suryo` × 値 ÷ 値の合計。時刻を指定する用法「時間指定（均等分割）」の時刻は `you5_hms1`〜`6`。
- 食事との関係 `you23_hukuyoutype` の `1` 食前、`2` 食間、`3` 食後、`4` 食直前は、用法の名称との対応からの推測。`0` は指定なし。`5` は意味を確認していない。
- 臨時は `tbl_yakuzai_wk.teiki_rinji = 1`（推測）。一部の処方しか記録されていない。
- 点眼薬は `v_yaku_m.yaku_kijun` の先頭3桁が `131`。剤形 `v_yaku_m.zaikei_kbn` は `1` 内服、`4` 注射、`6` 外用（薬品名からの判断）。
- 持参薬は `tbl_order_head.shoho_kbn = 6` とする（推測）。`mtbl_jisanyaku` に対応する処方は全期間ですべて `shoho_kbn = 6` だが、`shoho_kbn = 6` で `mtbl_jisanyaku` に無い明細が約2,000件あり、同じ注文の一部の明細だけが `mtbl_jisanyaku` にある注文もある（392件中42件）。

## 日ごとの在所の記録（施設業務日誌）

- `tbl_nyuin_kihon_d` は、日付（`beddate`）ごとの在所の記録。1日1人1行で、病棟（`byoutou_id`）・長期か短期か（`tyoutan_flg`）・入退所の区分（`nyuutai_flg`、`2` は退所日）を持つ。施設業務日誌の人数はここから数える。
- `ktbl_nissi_m`（`syurui_cd = '99'`）は、i-MEDIC 自身の業務日誌の集計の定義。人数の数え方は、これに合わせた（`sql/daily_log_counts.sql`）。
- 施設コードは `tbl_kikan_m` から引く。コードの値を SQL に書かない。

## 利用者の登録日（利用者選択の並び。2026-12-23 に `imedic_dev` で確認）

- 登録日は `tbl_ptinf.creymd`（作成日）。`sql/resident_directory.sql` が `registration_date` として読む。
- 利用者ID（`tbl_ptcnv.pt_num`）の順と `creymd` の順はほぼ一致する（順位相関 0.99998、1,415人）。
- 在所中でない2,078人のうち526人は `creymd` が空。空の人は利用者IDの小さい側（登録日のある人でいえば2022年4月ごろより前）に固まっている。登録日の欄は空のままにし、推測の日付を入れない。
- 内部キー `ptid` の順は登録の順と一致しない。並びには使わない（`imedic_dev` の `ptid` は匿名化で置き換えてある）。

## 詳しい記録の在り処

- 施設固有の全列一覧と匿名化ルールは作業フォルダ直下の `site/`（worker worktree 外）で管理する。
- `docs/phase1_verification_report.md` 〜 `docs/phase6_verification_report.md` — 領域ごとの実データ検証。1: 利用者基本情報・身体情報、2: 家族・キーパーソン・連絡先、3: 病棟・居室・ベッド・入退所、4: 病名・既往歴、5: 処方薬、6: 統合クエリ。計画は `docs/data_structure_verification_plan.md`。
- `sql/schema_inspection_result.txt`（問い合わせは `sql/schema_inspection.sql`）— 主要テーブルの主キーなど制約の調査結果。
- `sql/` の確定SQL（`facesheet_complete.sql`・`active_residents_roster.sql`・`patient_prescriptions.sql` など）— 調査で実証した読み方。
- 施設固有の匿名化記録は作業フォルダ直下の `site/`（worker worktree 外）にある。
- `docs/summary_field_mapping.md` — 看護サマリー・介護サマリーの項目と i-MEDIC DB の対応。i-MEDIC に無いと確かめた項目もここにある。

