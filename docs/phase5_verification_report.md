# Phase 5 実データ構造検証報告書（処方薬・内服薬情報）

## 1. 調査目的
利用者の処方薬（内服薬・外用薬等）、用法・用量、最新の有効処方および病棟での服薬実績について、`imedic_dev` データベースの実データに基づく階層構造、リレーション関係および抽出確定SQLを解明する。

---

## 2. 処方オーダ 3層階層構造の解明

処方データは、医療・オーダリングシステムの標準的な3層親子リレーションで運用されている。

```mermaid
erDiagram
    tbl_order_head ||--o{ tbl_order_rp : "1対多 (orderid)"
    tbl_order_rp ||--o{ tbl_order_data : "1対多 (orderid)"
    tbl_order_data }o--|| v_yaku_m : "N対1 (odcode = rece_cd)"

    tbl_order_head {
        numeric ptid "患者ID"
        date sinsatuymd "診察日・処方日"
        numeric orderid "オーダID"
        numeric orderkbn "オーダ区分"
    }
    tbl_order_rp {
        varchar bunpou "分包番号 (Rp1, Rp2..)"
        numeric kaisuu "処方日数 (例: 14)"
        varchar kaisuu_unit "日数単位 ('日')"
        varchar youname "用法名 (例: 1×＜朝食後＞)"
    }
    tbl_order_data {
        varchar odcode "厚労省レセ電算コード (9桁)"
        varchar odname "薬品名称"
        numeric suryo "1回量・用量 (例: 1.000)"
        varchar suryo_unit "単位 ('錠', '包', 'ｇ')"
    }
    v_yaku_m {
        varchar rece_cd "厚労省レセ電算コード"
        varchar yaku_kijun "YJコード (12桁)"
        numeric gaku "薬価"
        numeric zaikei_kbn "剤形 (1:内服, 2:注射, 3:外用)"
    }
```

### 2.1 各階層テーブルの役割と実データ規模
1. **`tbl_order_head`（オーダヘッダ: 57,360 件）**:
   - `ptid`、診察日・処方日（`sinsatuymd`）、オーダ番号（`orderid`）を管理。
2. **`tbl_order_rp`（処方RP・用法: 136,942 件）**:
   - 分包番号（`bunpou`: Rp1, Rp2等）、処方日数（`kaisuu`: 14日等）、用法名称（`youname`: 「１×＜朝食後＞」「２×＜朝、夕食後＞」「１×＜就寝前＞」等）を管理。
3. **`tbl_order_data`（薬剤明細: 239,091 件）**:
   - 厚労省レセ電算コード（`odcode`：9桁）、薬品名（`odname`）、1回量（`suryo`）、単位（`suryo_unit`：錠、包、ｇ等）を管理。

---

## 3. 医薬品マスタ（`v_yaku_m` / `mtbl_yaku_m`）との結合

- 処方明細の `odcode`（9桁の数値）は、**`v_yaku_m.rece_cd`（38,038 件）** と完全一致する。
- 結合により、以下の高度な薬品属性が取得可能：
  - **YJコード**（`yaku_kijun`: 12桁の薬価基準収載医薬品コード）
  - **薬価**（`gaku`: 円）
  - **剤形区分**（`zaikei_kbn`: 1=内服、2=注射、3=外用）

---

## 4. 病棟配薬・服薬チェック実績（`btbl_kusuri`）

- **総レコード数**: **773,315 件**
- **主要カラム**: 服薬対象日（`kudt`）、朝食前/後（`breakfast_prev`/`after`）、昼食前/後（`lunch_prev`/`after`）、夕食前/後（`dinner_prev`/`after`）、就寝前（`sleep_prev`）の服薬完了フラグ（`1`: 服用済、`0`: 未服用）。
- 処方オーダされた薬剤が病棟でいつ服用されたかの実行証跡が日単位で蓄積されている。

---

## 5. 確定した最新処方薬抽出SQL

各利用者の「最新処方日（直近の `sinsatuymd`）」における処方薬剤を抽出し、同一診察日内の重複オーダーを排除して美しく集約するクエリを確立した。

```sql
WITH latest_order_date AS (
    SELECT ptid, max(sinsatuymd) as max_date
    FROM tbl_order_head
    GROUP BY ptid
),
distinct_drugs AS (
    SELECT DISTINCT ON (h.ptid, d.odname, r.youname)
        h.ptid,
        h.sinsatuymd,
        d.odname,
        d.suryo,
        d.suryo_unit,
        r.youname,
        r.kaisuu,
        r.kaisuu_unit
    FROM latest_order_date lp
    JOIN tbl_order_head h ON lp.ptid = h.ptid AND lp.max_date = h.sinsatuymd
    JOIN tbl_order_rp r ON h.kikan_cd = r.kikan_cd AND h.ptid = r.ptid AND h.sinsatuymd = r.sinsatuymd AND h.sinsatuid = r.sinsatuid AND h.orderid = r.orderid
    JOIN tbl_order_data d ON r.kikan_cd = d.kikan_cd AND r.ptid = d.ptid AND r.sinsatuymd = d.sinsatuymd AND r.sinsatuid = d.sinsatuid AND r.orderid = d.orderid
    ORDER BY h.ptid, d.odname, r.youname, h.orderid DESC
)
SELECT 
    ptid,
    sinsatuymd as order_date,
    count(*) as drug_count,
    string_agg(
        odname || ' ' || suryo::text || suryo_unit || ' (' || COALESCE(youname, '用法指示') || ')',
        ' / ' ORDER BY youname, odname
    ) as drug_summary
FROM distinct_drugs
GROUP BY ptid, sinsatuymd
ORDER BY ptid;
```

### 5.1 抽出結果例（実データ実証）
- **利用者 A（処方日: 2026-08-05, 4薬品）**:
  - `アムロジピン錠５ｍｇ「クニヒロ」 1.000錠 (１×＜朝食後＞)` / `オルメサルタンＯＤ錠２０ｍｇ「ＤＳＥＰ」 1.000錠 (１×＜朝食後＞)` / `ドネペジル塩酸塩錠５ｍｇ「日医工」 1.000錠 (１×＜朝食後＞)` / `フェブキソスタット錠１０ｍｇ「ＤＳＥＰ」 1.000錠 (１×＜朝食後＞)`
- **利用者 B（処方日: 2027-02-03, 2薬品）**:
  - `グリメピリド錠１ｍｇ「フェルゼン」 0.500錠 (１×＜朝食後＞)` / `ジャヌビア錠５０ｍｇ 1.000錠 (１×＜朝食後＞)`
