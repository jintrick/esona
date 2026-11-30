-- ==============================================================================
-- i-MEDIC 統合総合フェイスシート抽出SQL
-- ファイル名: facesheet_complete.sql
-- 
-- 【抽出項目】
-- 1. 基本属性: ptid, 氏名, カナ, 生年月日, 年齢, 性別, 死亡状態
-- 2. 家族・キーパーソン: 主介護者氏名, 続柄, TEL, 住所, 基本台帳緊急TEL, 請求先氏名・TEL, 家族状況メモ
-- 3. 現在病床配置: 病棟名, 居室号数, ベッド名, 入所起算日, 在所日数
-- 4. 身体情報: 最新測定日, 身長, 体重, BMI
-- 5. 病名・医療情報: 主病名(コード), 継続中現病名一覧(コード), 既往歴一覧(テキスト), アレルギー, 感染症
-- 6. 現在処方薬: 最新処方日, 処方薬サマリ(薬品名・用量・用法)
-- ==============================================================================

WITH latest_body AS (
    -- 最新の身体測定値（栄養アセスメント明細）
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
),
latest_bed AS (
    -- 現在の病床配置（未退床: out_date が 3000年以降 かつ 有効: rec_sts = '0'）
    SELECT 
        ptid,
        byoutou_id,
        room_id,
        bed_id,
        ent_date as current_bed_enter_date,
        ROW_NUMBER() OVER(
            PARTITION BY ptid 
            ORDER BY ent_date DESC, ioid DESC, io_seq DESC
        ) as rn
    FROM tbl_bedj
    WHERE rec_sts = '0' 
      AND out_date >= DATE '3000-01-01'  -- 退床していない印は 3000-01-01
      AND byoutou_id > 0 
      AND bed_id <> ''
),
current_inout AS (
    -- 現在の入所起算日トランザクション
    SELECT 
        ptid,
        io_nyuin_ymd,
        ROW_NUMBER() OVER(
            PARTITION BY ptid 
            ORDER BY io_ymd1 DESC, ioid DESC, io_seq DESC
        ) as rn
    FROM tbl_inout
    WHERE rec_sts = '0' 
      AND io_kbn = '0' 
      AND io_ymd2 >= DATE '3000-01-01'  -- 退所していない印は 3000-01-01
),
primary_disease AS (
    -- 医師診療側の主病名（syubyou = 1 最優先、開始日降順）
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
    -- 介護ケア用テキスト入力既往歴一覧（発症時期＋病名、スラッシュ区切り集約）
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
),
latest_order_date AS (
    -- 最新処方オーダ日
    SELECT ptid, max(sinsatuymd) as max_date
    FROM tbl_order_head
    GROUP BY ptid
),
distinct_drugs AS (
    -- 重複排除した最新処方薬明細
    SELECT DISTINCT ON (h.ptid, d.odname, r.youname)
        h.ptid,
        h.sinsatuymd,
        d.odname,
        d.suryo,
        d.suryo_unit,
        r.youname
    FROM latest_order_date lp
    JOIN tbl_order_head h ON lp.ptid = h.ptid AND lp.max_date = h.sinsatuymd
    JOIN tbl_order_rp r ON h.kikan_cd = r.kikan_cd AND h.ptid = r.ptid AND h.sinsatuymd = r.sinsatuymd AND h.sinsatuid = r.sinsatuid AND h.orderid = r.orderid
    JOIN tbl_order_data d ON r.kikan_cd = d.kikan_cd AND r.ptid = d.ptid AND r.sinsatuymd = d.sinsatuymd AND r.sinsatuid = d.sinsatuid AND r.orderid = d.orderid
    ORDER BY h.ptid, d.odname, r.youname, h.orderid DESC
),
drug_summary AS (
    -- 最新処方薬サマリ（スラッシュ区切り集約）
    SELECT 
        ptid,
        sinsatuymd as latest_order_date,
        count(*) as drug_count,
        string_agg(
            odname || ' ' || suryo::text || suryo_unit || ' (' || COALESCE(youname, '用法指示') || ')',
            ' / ' ORDER BY youname, odname
        ) as drug_list
    FROM distinct_drugs
    GROUP BY ptid, sinsatuymd
)
SELECT 
    -- 1. 基本属性
    p.ptid,
    p.pt_name,
    p.pt_kana,
    p.pt_birthday,
    date_part('year', age(CURRENT_DATE, p.pt_birthday))::int as age,
    CASE p.pt_sex 
        WHEN '1' THEN '男' 
        WHEN '2' THEN '女' 
        ELSE '不明' 
    END as sex_label,
    p.pt_adrs1 as home_address,
    p.pt_tel1 as home_tel,
    CASE p.pt_die WHEN '1' THEN '死亡' ELSE '生存' END as alive_status,

    -- 2. 家族・キーパーソン・連絡先
    CASE WHEN prof.kg1_flg = '1' THEN '主介護者' ELSE '連絡先1' END as kg1_role,
    prof.kg1_name,
    z1.zokugara_nm as kg1_zokugara,
    prof.kg1_tel1,
    prof.kg1_adrs1,
    p.pt_telk as emergency_tel_default,
    prof.seikyu_name,
    prof.seikyu_tel,
    prof.pt_kzk as family_situation_memo,

    -- 3. 現在病床配置
    byo.byoutou_name,
    rm.room_name,
    bm.bed_name,
    io.io_nyuin_ymd as admission_date,
    bed.current_bed_enter_date,
    CURRENT_DATE - io.io_nyuin_ymd as stay_days,

    -- 4. 身体測定値
    b.measure_date,
    b.height,
    b.weight,
    ROUND(b.weight / POWER(b.height / 100.0, 2), 1) as bmi,

    -- 5. 病名・医療情報
    pd.main_disease_name,
    ad.active_disease_list,
    th.past_history_list,
    prof.pt_alrg1 as allergy_code,
    prof.pt_alrg_other as allergy_memo,

    -- 6. 現在処方薬情報
    ds.latest_order_date,
    ds.drug_count,
    ds.drug_list as prescription_summary

FROM tbl_ptinf p
LEFT JOIN latest_body b ON p.ptid = b.ptid AND b.rn = 1
LEFT JOIN latest_bed bed ON p.ptid = bed.ptid AND bed.rn = 1
LEFT JOIN current_inout io ON p.ptid = io.ptid AND io.rn = 1
LEFT JOIN tbl_byoutou_m byo ON bed.byoutou_id = byo.byoutou_id
LEFT JOIN tbl_room_m rm ON bed.byoutou_id = rm.byoutou_id AND bed.room_id = rm.room_id::text
LEFT JOIN tbl_bed_m bm ON bed.bed_id = bm.bed_id::text
LEFT JOIN ktbl_ptprofile prof ON p.ptid = prof.ptid
LEFT JOIN ktbl_zokugara_m z1 ON prof.kg1_zoku = z1.zokugara_id
LEFT JOIN primary_disease pd ON p.ptid = pd.ptid AND pd.rn = 1
LEFT JOIN active_diseases ad ON p.ptid = ad.ptid
LEFT JOIN text_histories th ON p.ptid = th.ptid
LEFT JOIN drug_summary ds ON p.ptid = ds.ptid
-- WHERE p.ptid = 10000004 -- 特定利用者指定時はここを有効化
ORDER BY p.ptid;
