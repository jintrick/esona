-- ==============================================================================
-- i-MEDIC 利用者別現在処方・内服薬明細取得SQL
-- ファイル名: patient_prescriptions.sql
-- 
-- 【用途】指定した利用者（または全利用者）の直近処方オーダにおける
--         全処方薬の用法・用量・処方日数を明細形式で取得する。
-- ==============================================================================

WITH latest_order_date AS (
    SELECT ptid, max(sinsatuymd) as max_date
    FROM tbl_order_head
    GROUP BY ptid
),
latest_orders AS (
    SELECT DISTINCT ON (h.ptid, d.odname, r.youname)
        h.ptid,
        h.sinsatuymd as order_date,
        r.bunpou as rp_no,
        r.kaisuu as duration_days,
        r.kaisuu_unit as duration_unit,
        r.youname as usage_instruction,
        d.odcode as drug_code,
        d.odname as drug_name,
        d.suryo as dosage,
        d.suryo_unit as dosage_unit,
        d.siji as instruction_memo,
        y.yaku_kijun as yj_code,
        y.gaku as price,
        CASE y.zaikei_kbn 
            WHEN 1 THEN '内服' 
            WHEN 2 THEN '注射' 
            WHEN 3 THEN '外用' 
            ELSE 'その他' 
        END as dosage_form
    FROM latest_order_date lp
    JOIN tbl_order_head h ON lp.ptid = h.ptid AND lp.max_date = h.sinsatuymd
    JOIN tbl_order_rp r ON h.kikan_cd = r.kikan_cd AND h.ptid = r.ptid AND h.sinsatuymd = r.sinsatuymd AND h.sinsatuid = r.sinsatuid AND h.orderid = r.orderid
    JOIN tbl_order_data d ON r.kikan_cd = d.kikan_cd AND r.ptid = d.ptid AND r.sinsatuymd = d.sinsatuymd AND r.sinsatuid = d.sinsatuid AND r.orderid = d.orderid
    LEFT JOIN v_yaku_m y ON d.odcode = y.rece_cd
    ORDER BY h.ptid, d.odname, r.youname, h.orderid DESC
)
SELECT 
    lo.ptid,
    p.pt_name,
    lo.order_date,
    lo.rp_no,
    lo.drug_name,
    lo.dosage,
    lo.dosage_unit,
    lo.usage_instruction,
    lo.duration_days,
    lo.duration_unit,
    lo.dosage_form,
    lo.yj_code,
    lo.price,
    lo.instruction_memo
FROM latest_orders lo
JOIN tbl_ptinf p ON lo.ptid = p.ptid
-- WHERE lo.ptid = 10000004 -- 特定利用者指定時はここを有効化
ORDER BY lo.ptid, lo.order_date DESC, lo.rp_no, lo.drug_name;
