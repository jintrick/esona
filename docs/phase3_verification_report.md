# Phase 3 実データ構造検証報告書（病棟・居室・ベッド配置 ＆ 入退所履歴）

## 1. 調査目的
「今、誰がどの病棟・居室・ベッドにいるか」および「いつ入所し、いつ退所したか」について、`imedic_dev` データベースの実データに基づく格納実態、一意性、リレーション関係および在所者抽出確定SQLを解明する。

---

## 2. 病棟・病室・病床マスタ階層構造の検証結果

施設内の病床空間は、以下の3階層のマスタによって完全に構造化されている。

| 階層 | テーブル名 | 件数 | 主要カラム | 備考 |
|---|---|---|---|---|
| **第1階層: 病棟** | `tbl_byoutou_m` | 5 件 | `byoutou_id`, `byoutou_name` | ・2: 新館１Fフロア<br>・3: 新館２Fフロア<br>・4: ２Fフロア<br>・5: ３Fフロア<br>・6: ４Fフロア |
| **第2階層: 病室** | `tbl_room_m` | 68 件 | `byoutou_id`, `room_id`, `room_name` | 101号室, 102号室, 201号室等（`byoutou_id` との複合結合が必要） |
| **第3階層: ベッド** | `tbl_bed_m` | 201 件 | `bed_id`, `byoutou_id`, `room_id`, `bed_name` | ベッド1〜4等（施設全体の定員規模: 201床） |

---

## 3. 入退所・病床利用トランザクションの実態解明 【最重要発見】

### 3.1 事前想定テーブル（`btbl_jnyutai`）の確認結果
- `btbl_jnyutai` は **0件（空テーブル）**。月次帳票用の中間テーブル等であり、実トランザクションは別テーブルで運用されている。

### 3.2 真の入退所・病床配置テーブル
全テーブル探索により、以下の2大テーブルが中核を担っていることが実証された。

1. **`tbl_inout`（入退所・入退院トランザクションヘッダ）: 6,089 件**
   - **入所・入院起算日**: `io_nyuin_ymd`
   - **状態期間**: `io_ymd1`（開始日）〜 `io_ymd2`（終了日）
   - **入退所区分（`io_kbn`）**:
     - `'0'`: 入所・入院（2,324件）
     - `'1'`: 退所・退院（2,678件）
     - `'6'`: 病床移動・転床（681件）
     - `'4'`/`'7'`: 外泊・帰設（各199件）
   - **退所区分**: `taiin_kbn`、死亡フラグ `sibou_flg`
2. **`tbl_bedj`（ベッド状況トランザクション / Bed Journal）: 3,403 件**
   - ベッドごとの入床・退床の時系列台帳。
   - **入床日**: `ent_date`
   - **退床日**: `out_date`（未退床のアクティブ利用者は `3000-12-31`）
   - **レコード状態**: `rec_sts`（`'0'`=有効、`'1'`=取消・無効）

---

## 4. 在所者・ベッド配置の特定ロジックと重複排除

### 4.1 業務データ上の課題と解決
- `out_date = '3000-12-31'`（エンドレス日付）の単純抽出では、過去の転室時に更新漏れした古いレコードが存在し、同ベッドに複数名がヒットする問題が発生した。
- **解決策**: `rec_sts = '0'` の絞り込みに加え、利用者ごとに最新の入床履歴を `ROW_NUMBER() OVER(PARTITION BY ptid ORDER BY ent_date DESC, ioid DESC, io_seq DESC)` で1件に確定させる。

### 4.2 実証結果
- **現在在所者数**: **193 名**
- **使用中ベッド数**: **193 床**（1人1床、**ダブルブッキングは 0 件**）
- **空床数**: **8 床**（全201床 − 使用中193床）

---

## 5. 確定した病棟・居室・ベッド配置 ＆ 在所者一覧SQL

```sql
WITH latest_bed AS (
    SELECT 
        ptid,
        ioid,
        nyuinid,
        byoutou_id,
        room_id,
        bed_id,
        ent_date,
        out_date,
        ROW_NUMBER() OVER(
            PARTITION BY ptid 
            ORDER BY ent_date DESC, ioid DESC, io_seq DESC
        ) as rn
    FROM tbl_bedj
    WHERE rec_sts = '0'
),
current_inout AS (
    SELECT 
        ptid,
        io_nyuin_ymd,
        ROW_NUMBER() OVER(
            PARTITION BY ptid 
            ORDER BY io_ymd1 DESC, ioid DESC, io_seq DESC
        ) as rn
    FROM tbl_inout
    WHERE rec_sts = '0'
)
SELECT 
    b.ptid,
    p.pt_name,
    p.pt_kana,
    b.byoutou_id,
    byo.byoutou_name,
    rm.room_name,
    bm.bed_name,
    io.io_nyuin_ymd as admission_date,
    b.ent_date as current_bed_enter_date,
    CURRENT_DATE - io.io_nyuin_ymd as stay_days
FROM latest_bed b
JOIN tbl_ptinf p ON b.ptid = p.ptid
LEFT JOIN current_inout io ON b.ptid = io.ptid AND io.rn = 1
LEFT JOIN tbl_byoutou_m byo ON b.byoutou_id = byo.byoutou_id
LEFT JOIN tbl_room_m rm ON b.byoutou_id = rm.byoutou_id AND b.room_id::numeric = rm.room_id
LEFT JOIN tbl_bed_m bm ON b.bed_id::numeric = bm.bed_id
WHERE b.rn = 1 AND b.out_date = '3000-12-31'
ORDER BY b.byoutou_id, rm.room_name, bm.bed_name;
```

### 5.1 抽出結果サマリ（病棟別内訳）
| 病棟名 | 病棟ID | 在所者数 |
|---|---|---|
| **新館１Fフロア** | 2 | 26 名 |
| **新館２Fフロア** | 3 | 14 名 |
| **２Fフロア** | 4 | 51 名 |
| **３Fフロア** | 5 | 52 名 |
| **４Fフロア** | 6 | 50 名 |
| **合計** | - | **193 名** |
