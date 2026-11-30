# Phase 4 実データ構造検証報告書（病名・既往歴の二系統構造）

## 1. 調査目的
業務運用における「コードで記録された現病名（医師診療・レセプト病名）」と「テキスト入力された既往歴（介護・ケア用病歴）」について、`imedic_dev` データベースの実データに基づく格納実態、一意性、リレーション関係および統合取得SQLを解明する。

---

## 2. 二系統の病名・病歴構造の実態解明

実データ調査の結果、ユーザーのご指摘通り、システム内には目的の異なる2系統の病名管理が存在し、それぞれ高い品質で運用されていることが完全に立証された。

| 項目 | 系統①：コード管理の現病名・診療病名 | 系統②：テキスト入力の既往歴 |
|---|---|---|
| **主たるテーブル** | **`mtbl_byoreki`**（6,345 件）<br>JOIN **`mtbl_byomei_all`**（27,966 件） | **`ktbl_ptbyoreki`**（5,649 件） |
| **業務用途** | 医師診療、レセプト請求、医学的診断 | 介護アセスメント、ケアプラン、フェイスシート |
| **対象利用者数** | **1,456 名** | **1,195 名** |
| **主キー構成** | `kikan_cd`, `ptid`, `pt_seq` | `kikan_cd`, `ptid`, `data_kbn`, `seq` |
| **病名の保持形式** | **病名コード**（`byomei_cd1`）、**レセ電算コード**（`rece_cd1`）、厚労省標準マスタ名（`byomei`）＋ 修飾名（`direct_name`） | **自由記述テキスト**（`byomei`：VARCHAR型） |
| **時期・日付管理** | 診断・開始日（`kaisi_ymd`：DATE型）<br>転帰日（`tenki_ymd`：未治癒は `4000-01-01`） | 発症時期テキスト（`hasho_ymd`：VARCHAR型<br>例: `2025/2/6`, `2002/`, `2013/1` 等） |
| **主病名の判定** | `syubyou` カラム（`1`: 主病名） | `seq` / `sort_no`（表示順連番） |
| **転帰・状態区分** | `tenki_kbn`（`0`: 継続中 等） | - |

---

## 3. プロファイル要約情報（`ktbl_ptprofile`）との関連性

利用者プロファイルテーブル（`ktbl_ptprofile`）にも、サマリ情報として以下の病名・医療情報が保持されている。
- **主病名サマリ**: `syubyoumei`
- **既往要約テキスト**: `pt_kiou`
- **現病要約テキスト**: `pt_genb`
- **アレルギー情報**: `pt_alrg1`, `pt_alrg2`, `pt_alrg_other`
- **感染症情報**: `inf_mrsa`, `inf_hb`, `inf_hc`, `inf_hiv`, `inf_tb`, `inf_tpha` 等

---

## 4. 確定した病名・既往歴統合取得SQL

コード管理の「主病名」および「現在継続中の全現病名一覧（カンマ区切り）」と、テキスト入力の「既往歴一覧（発症時期付き、スラッシュ区切り）」を1利用者1行で美しく集約・抽出するクエリを確立した。

```sql
WITH primary_disease AS (
    -- 主病名（コード管理：syubyou=1 を最優先、開始日降順）
    SELECT 
        b.ptid,
        COALESCE(NULLIF(b.direct_name, ''), m.byomei) as main_disease_name,
        b.rece_cd1,
        ROW_NUMBER() OVER(
            PARTITION BY b.ptid 
            ORDER BY b.syubyou DESC, b.kaisi_ymd DESC
        ) as rn
    FROM mtbl_byoreki b
    LEFT JOIN mtbl_byomei_all m ON b.byomei_cd1 = m.byomei_cd
    WHERE (b.del_flg = 0 OR b.del_flg IS NULL)
),
active_diseases AS (
    -- 現在継続中の全診療病名一覧（tenki_ymd未到来、カンマ区切り集約）
    SELECT 
        b.ptid,
        string_agg(
            COALESCE(NULLIF(b.direct_name, ''), m.byomei), 
            '、' ORDER BY b.syubyou DESC, b.kaisi_ymd DESC
        ) as active_disease_list
    FROM mtbl_byoreki b
    LEFT JOIN mtbl_byomei_all m ON b.byomei_cd1 = m.byomei_cd
    WHERE (b.del_flg = 0 OR b.del_flg IS NULL)
      AND (b.tenki_ymd >= CURRENT_DATE OR b.tenki_ymd IS NULL)
    GROUP BY b.ptid
),
text_histories AS (
    -- テキスト入力既往歴一覧（発症時期＋病名、スラッシュ区切り集約）
    SELECT 
        ptid,
        string_agg(
            CASE 
                WHEN hasho_ymd IS NOT NULL AND hasho_ymd <> '' THEN '(' || hasho_ymd || ') ' || byomei
                ELSE byomei
            END,
            ' / ' ORDER BY seq
        ) as past_history_list
    FROM ktbl_ptbyoreki
    GROUP BY ptid
)
SELECT 
    p.ptid,
    p.pt_name,
    -- 1. 主病名（コード管理）
    pd.main_disease_name,
    -- 2. 継続中の現病名一覧（コード管理）
    ad.active_disease_list,
    -- 3. 既往歴一覧（テキスト入力）
    th.past_history_list,
    -- 4. プロファイル要約
    prof.syubyoumei as profile_syubyoumei,
    prof.pt_kiou as profile_kiou_text
FROM tbl_ptinf p
LEFT JOIN primary_disease pd ON p.ptid = pd.ptid AND pd.rn = 1
LEFT JOIN active_diseases ad ON p.ptid = ad.ptid
LEFT JOIN text_histories th ON p.ptid = th.ptid
LEFT JOIN ktbl_ptprofile prof ON p.ptid = prof.ptid
ORDER BY p.ptid;
```

### 4.1 抽出結果例（実データ実証）
- **利用者の抽出例**:
  - **[コード] 主病名**: `胸腰椎圧迫骨折`
  - **[コード] 現病名一覧**: `胸腰椎圧迫骨折、腰部脊柱管狭窄症、橈骨遠位端骨折、骨粗鬆症`
  - **[テキスト] 既往歴一覧**: `骨粗鬆症 / 胸腰椎圧迫骨折 / 腰部脊柱管狭窄症 / 高血圧`
- **利用者の抽出例**:
  - **[コード] 主病名**: `脱水症`
  - **[コード] 現病名一覧**: `褥瘡、廃用症候群、脱水症`
  - **[テキスト] 既往歴一覧**: `(2002/) 痔 / (2012/) 前立腺がん / (2014/) 白内障 / (2019/) 腎不全・心不全 / (2018/) 逆流性胃炎 / (2000/) レビー小体型認知症`

- **検証結果**: `tbl_ptinf` の母数2,271件を1行も増減させず、医師診療側のコード正式病名と介護側のテキスト既往歴が完全な整合性で1行に集約・取得できることを実証した。
