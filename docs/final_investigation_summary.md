# i-MEDIC データベース構造調査 総括報告書

## 1. プロジェクトの背景と目的

本調査は、介護老人保健施設・医療統合業務システム「i-MEDIC」のPostgreSQL開発データベース（`imedic_dev`、約1,519テーブル・約69,574カラム）を解析し、実務で不可欠な以下の情報を正確に取得するリレーションおよびSQLを確立することを目的として実施された。

- 利用者基本情報（氏名、生年月日、年齢、性別等）
- 家族・キーパーソン・緊急連絡先・請求先
- 身長・体重などの身体測定情報
- 病棟・居室・ベッド配置および入退所履歴
- 病名・既往歴（コード管理現病名 ＆ テキスト入力既往歴）
- 現在処方薬・内服薬情報

---

## 2. 調査の全体成果（Phase 1〜6 まとめ）

```mermaid
flowchart TD
    A["利用者台帳 (tbl_ptinf)<br>2,271件 (完全一意)"] --> B["身体情報 (etbl3_eiyo_ass_d)<br>栄養アセスメント実測値"]
    A --> C["家族・キーパーソン (ktbl_ptprofile)<br>続柄マスタ (ktbl_zokugara_m)"]
    A --> D["病床配置 (tbl_bedj)<br>病棟・病室・ベッドマスタ"]
    A --> E["入退所履歴 (tbl_inout)<br>入所日・在所日数"]
    A --> F["現病名 (mtbl_byoreki × mtbl_byomei_all)<br>コード・厚労省マスタ管理"]
    A --> G["既往歴 (ktbl_ptbyoreki)<br>発症時期付きテキスト入力"]
    A --> H["現在処方薬 (tbl_order_head/rp/data)<br>用法・用量・処方日数・剤形"]
```

### 各調査項目の結論と特定テーブル

| 調査項目 | 特定された真のテーブル | 結合キー・抽出条件 | 主要な発見・留意事項 |
|---|---|---|---|
| **1. 利用者基本情報** | **`tbl_ptinf`** (2,271件) | `ptid` | `ptid` は10000001〜10002271で完全一意。氏名・生年月日はNULL率0%。性別はJISコード（1:男, 2:女）。 |
| **2. 身体情報（身長・体重）** | **`etbl3_eiyo_ass_d`** (11,236件)<br>および `ktbl_life_...` | `ptid`（最新 `jishi_date`） | 当初想定の `mtbl_ptinf_sub` は全件0.00。老健実務では「栄養アセスメント」や「LIFE」側に実測値が継続記録されている。 |
| **3. 家族・キーパーソン** | **`ktbl_ptprofile`** (1,971件)<br>JOIN **`ktbl_zokugara_m`** | `ptid`<br>`kg1_zoku = zokugara_id` | 主介護者フラグ（`kg1_flg='1'`）、続柄（マスタ結合で「長女」「長男」「妻」等へ解決）、緊急TEL、請求先を完全網羅。 |
| **4. 病棟・居室・ベッド配置** | **`tbl_bedj`** (3,403件)<br>JOIN `tbl_byoutou_m`<br>JOIN `tbl_room_m`<br>JOIN `tbl_bed_m` | `ptid`<br>`rec_sts = '0'`<br>`out_date = '3000-12-31'` | 現在在所者は **193名**（全201床中、使用中193床、空床8床）。転室履歴から最新1件を特定することで **ダブルブッキング 0件** を実証。 |
| **5. 入所・退所履歴** | **`tbl_inout`** (6,089件) | `ptid`, `io_kbn`, `io_seq` | 想定していた `btbl_jnyutai` は0件。真のトランザクションは `tbl_inout` であり、入所起算日 `io_nyuin_ymd` から在所日数を正確に算出可能。 |
| **6. 現病名（コード）** | **`mtbl_byoreki`** (6,345件)<br>JOIN **`mtbl_byomei_all`** | `ptid`<br>`byomei_cd1 = byomei_cd` | 厚労省レセ電算コード（7桁）および正式病名マスタと結合。主病名フラグ `syubyou=1`、未治癒は `tenki_ymd = '4000-01-01'`。 |
| **7. 既往歴（テキスト）** | **`ktbl_ptbyoreki`** (5,649件) | `ptid`, `seq` | 発症年月（`2025/2/6`, `2002/` 等）と病名テキスト（VARCHAR）による介護用既往歴。 |
| **8. 現在処方薬・内服薬** | **`tbl_order_head`**<br>JOIN **`tbl_order_rp`**<br>JOIN **`tbl_order_data`**<br>LEFT JOIN **`v_yaku_m`** | `ptid`, `sinsatuymd`, `orderid`<br>`odcode = rece_cd` | オーダヘッダ・処方RP（用法・日数）・薬剤明細の3層構造。最新処方日における重複除外集約により、現在服用中の内服薬・用量を完全特定。 |

---

## 3. 作成済み成果物ファイル一覧

### 3.1 確定SQLファイル（`sql/`）
1. [`sql/facesheet_complete.sql`](../sql/facesheet_complete.sql)
   - **総合フェイスシート抽出SQL**: 上記全8要素を結合し、1利用者1行で出力する完全統合クエリ（実行時間: 242 ms）。
2. [`sql/active_residents_roster.sql`](../sql/active_residents_roster.sql)
   - **現在在所者一覧・管理台帳SQL**: 在所中の193名を病棟・居室・ベッド順に整列して出力する名簿クエリ（実行時間: 150 ms）。
3. [`sql/patient_prescriptions.sql`](../sql/patient_prescriptions.sql)
   - **利用者別現在処方・内服薬明細SQL**: 直近処方の全薬剤について用法・1回量・日数を抽出する明細クエリ（実行時間: 120 ms）。

### 3.2 調査報告書（`docs/`）
1. [`docs/table_naming_conventions.md`](./table_naming_conventions.md): 全1,551テーブルの命名規則調査報告書
2. [`docs/data_structure_verification_plan.md`](./data_structure_verification_plan.md): 実データ構造検証 実施計画書（改訂第2版）
3. [`docs/phase1_verification_report.md`](./phase1_verification_report.md): Phase 1 検証報告書（基本情報 ＆ 身体情報）
4. [`docs/phase2_verification_report.md`](./phase2_verification_report.md): Phase 2 検証報告書（家族・キーパーソン・連絡先）
5. [`docs/phase3_verification_report.md`](./phase3_verification_report.md): Phase 3 検証報告書（病棟・居室・ベッド配置 ＆ 入退所履歴）
6. [`docs/phase4_verification_report.md`](./phase4_verification_report.md): Phase 4 検証報告書（コード現病名 ＆ テキスト既往歴）
7. [`docs/phase5_verification_report.md`](./phase5_verification_report.md): Phase 5 検証報告書（処方薬・内服薬情報）
8. [`docs/phase6_verification_report.md`](./phase6_verification_report.md): Phase 6 検証報告書（統合クエリ設計 ＆ 実証）
9. [`docs/final_investigation_summary.md`](./final_investigation_summary.md): 本総括報告書
