# Phase 1 実データ構造検証報告書（利用者基本情報 ＆ 身体情報）

## 1. 調査目的
利用者基本情報（氏名、生年月日、年齢、性別等）と身体情報（身長、体重、BMI）について、`imedic_dev` データベースの実データに基づく格納実態、一意性、リレーション関係および最新値の特定ロジックを解明する。

---

## 2. 利用者基本台帳（`tbl_ptinf`）の検証結果

### 2.1 レコード件数と一意性
- **総レコード件数**: **2,271 件**
- **一意キー**: `ptid`（最小: 10000001、最大: 10002271）
- **重複・欠損**: なし（`ptid` は完全一意）
- **論理削除**: `del_flg` カラムは存在せず、`pt_die`（死亡フラグ）および `pt_die_date`（死亡年月日）で管理。

### 2.2 主要属性のデータ仕様とNULL率
| カラム名 | 物理型 | NULL率 | 値の定義・分布 | 備考 |
|---|---|---|---|---|
| `ptid` | numeric | 0% (2,271/2,271) | 10000001〜10002271 | システム共通の主キー |
| `pt_name` | varchar | 0% (2,271/2,271) | 漢字氏名 | 必須入力 |
| `pt_kana` | varchar | 0% (2,271/2,271) | カナ氏名 | 必須入力 |
| `pt_birthday` | date | 0% (2,271/2,271) | 1910年代〜2000年代 | 年齢計算の基準日 |
| `pt_sex` | varchar(1) | 13.2% (1,971/2,271) | `'1'`: 男 (857件)<br>`'2'`: 女 (1,114件) | JISコード準拠。300件はNULL |
| `pt_die` | varchar(1) | 75.2% (562件存在) | `'1'`: 死亡確定 (1件)<br>`'0'`: 生存 (11件)<br>`' '`: 未設定 (550件) | 死亡フラグ |
| `pt_die_date` | date | 13.2% (1,971件存在) | 日付 | 死亡年月日 |

---

## 3. 身体情報（身長・体重）の格納実態の解明 【最重要発見】

### 3.1 当初想定テーブル（`mtbl_ptinf_sub`）の実態
- テーブル定義上 `pt_height`, `pt_weight` を保持しているが、**全4,168行中、値はすべて `0.00`（未入力）**。
- 同様に `ktbl_ptprofile` の `pt_height`, `pt_weight` も全件 `0.00`。
- **結論**: カルテ拡張属性やプロファイルには直接身体測定値を格納せず、専門業務モジュール側で管理する運用となっている。

### 3.2 実際に記録されている真の身体情報テーブル
全テーブル探索の結果、以下の介護・栄養モジュールに実測値が継続的に記録されていることが実証された。

1. **`etbl3_eiyo_ass_d`（栄養アセスメント明細テーブル）**:
   - **実測レコード数**: **11,236 件**（879名の利用者が対象）
   - **身長（`height`）**: 10.00〜180.00cm（平均 153.7cm）
   - **体重（`weight`）**: 10.00〜98.00kg（平均 45.3kg）
   - **実施日（`jishi_date`）**: 2023年〜最新までの定期測定履歴
2. **`ktbl_life_kagaku_2024` / `ktbl_life_form_0000_2021`（科学的介護 LIFE提出データ）**:
   - LIFE提出データとして 6,332件（2024年様式）、4,309件（2021年様式）の身長・体重が記録。
   - 両者を組み合わせると **最大 1,241 名** の身体測定値をカバー可能。

---

## 4. 最新身体情報の特定ロジックと確定SQL

各利用者について「最も新しい実施日の測定値（身長・体重）」を1件に絞り込み、`tbl_ptinf` に外部結合（LEFT JOIN）する確定クエリを策定・検証した。

### 4.1 確定クエリ
```sql
WITH latest_body AS (
    SELECT 
        ptid,
        jishi_date as measure_date,
        height,
        weight,
        ROW_NUMBER() OVER(
            PARTITION BY ptid 
            ORDER BY jishi_date DESC NULLS LAST, cre_date DESC, rireki_id DESC
        ) as rn
    FROM etbl3_eiyo_ass_d
    WHERE height > 0 AND weight > 0
)
SELECT 
    p.ptid,
    p.pt_name,
    p.pt_kana,
    p.pt_birthday,
    date_part('year', age(CURRENT_DATE, p.pt_birthday)) as age,
    CASE p.pt_sex 
        WHEN '1' THEN '男' 
        WHEN '2' THEN '女' 
        ELSE '不明' 
    END as sex_label,
    b.measure_date,
    b.height,
    b.weight,
    ROUND(b.weight / POWER(b.height / 100.0, 2), 1) as bmi
FROM tbl_ptinf p
LEFT JOIN latest_body b ON p.ptid = b.ptid AND b.rn = 1
ORDER BY p.ptid;
```

### 4.2 検証結果
- **取得行数**: 2,271 行（`tbl_ptinf` の母数と100%一致。行数の肥大化・欠落なし）
- **BMI算出**: 身長・体重が存在するレコードに対し、正常に `ROUND(weight / (height/100)^2, 1)` が算出されることを実証。
