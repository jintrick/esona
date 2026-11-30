-- ==============================================================================
-- i-MEDIC 現在在所者一覧・病棟配置管理台帳SQL
-- ファイル名: active_residents_roster.sql
-- 
-- 【対象】現在施設に入所中（有効なベッド配置中）の全利用者（193名）
-- 【整列】病棟（階数）昇順、居室号数昇順、ベッド番号昇順
-- ==============================================================================

WITH latest_bed AS (
    SELECT 
        ptid,
        ioid,
        nyuinid,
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
latest_body AS (
    SELECT 
        ptid,
        jishi_date,
        height,
        weight,
        ROW_NUMBER() OVER(
            PARTITION BY ptid 
            ORDER BY jishi_date DESC NULLS LAST, cre_date DESC, rireki_id DESC
        ) as rn
    FROM etbl3_eiyo_ass_d
    WHERE height > 0 AND weight > 0
),
primary_disease AS (
    SELECT 
        b.ptid,
        COALESCE(NULLIF(b.direct_name, ''), m.byomei) as main_disease_name,
        ROW_NUMBER() OVER(
            PARTITION BY b.ptid 
            ORDER BY b.syubyou DESC, b.kaisi_ymd DESC
        ) as rn
    FROM mtbl_byoreki b
    LEFT JOIN mtbl_byomei_all m ON b.byomei_cd1 = m.byomei_cd
    WHERE (b.del_flg = 0 OR b.del_flg IS NULL)
)
SELECT 
    -- 病床配置
    byo.byoutou_name,
    rm.room_name as room_no,
    bm.bed_name as bed_no,
    -- 基本情報
    p.ptid,
    p.pt_name,
    p.pt_kana,
    date_part('year', age(CURRENT_DATE, p.pt_birthday))::int as age,
    p.pt_sex as sex_code,
    -- 入所・在所情報
    io.io_nyuin_ymd as admission_date,
    bed.current_bed_enter_date,
    CURRENT_DATE - io.io_nyuin_ymd as stay_days,
    -- キーパーソン
    prof.kg1_name as keyperson_name,
    z1.zokugara_nm as keyperson_relationship,
    prof.kg1_tel1 as keyperson_tel,
    p.pt_telk as emergency_tel_sub,
    -- 最新身体
    b.height,
    b.weight,
    ROUND(b.weight / POWER(b.height / 100.0, 2), 1) as bmi,
    -- 医療
    pd.main_disease_name
FROM latest_bed bed
JOIN tbl_ptinf p ON bed.ptid = p.ptid
LEFT JOIN current_inout io ON bed.ptid = io.ptid AND io.rn = 1
LEFT JOIN tbl_byoutou_m byo ON bed.byoutou_id = byo.byoutou_id
LEFT JOIN tbl_room_m rm ON bed.byoutou_id = rm.byoutou_id AND bed.room_id = rm.room_id::text
LEFT JOIN tbl_bed_m bm ON bed.bed_id = bm.bed_id::text
LEFT JOIN ktbl_ptprofile prof ON p.ptid = prof.ptid
LEFT JOIN ktbl_zokugara_m z1 ON prof.kg1_zoku = z1.zokugara_id
LEFT JOIN latest_body b ON p.ptid = b.ptid AND b.rn = 1
LEFT JOIN primary_disease pd ON p.ptid = pd.ptid AND pd.rn = 1
WHERE bed.rn = 1
ORDER BY bed.byoutou_id, rm.room_name, bm.bed_name;
