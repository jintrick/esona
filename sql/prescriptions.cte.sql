-- 処方の読み方を1か所に置く CTE prescription。load_sql が patient_prescriptions.sql と facesheet_complete.sql の前に付ける。
-- :ptid は NULL なら全利用者。日付の絞り込みは、この CTE を読む SQL が行う。
-- 次の意味は推測（docs/imedic_db.md）:
--   shoho_kbn 6 は持参薬、teiki_rinji 1 は臨時、you23_hukuyoutype は 1 食前・2 食間・3 食後・4 食直前。
-- _raw で終わる列は、読み取れない値を判定して原文を示すためだけのもので、app/importer.py だけが使う。
WITH prescription_drug AS (
    -- rece_cd の重複があっても明細の行が増えないように、1行にまとめる
    SELECT rece_cd,
           bool_or(left(yaku_kijun, 3) = '131') AS is_eye_drops,
           bool_or(zaikei_kbn = 1) AS is_oral,
           NULLIF(btrim(min(yaku_kijun)), '') AS yaku_kijun
    FROM v_yaku_m
    GROUP BY rece_cd
),
prescription_line AS (
    SELECT
        h.ptid, h.kikan_cd, h.sinsatuymd, h.sinsatuid, h.orderid, h.orderkbn, r.bunpou, d.lno,
        h.shoho_kbn, d.odcode, d.odname, d.suryo, d.suryo_unit, d.kaisuu AS use_kaisuu,
        btrim(r.stdkbn) AS stdkbn, r.kaisuu AS rp_kaisuu, r.youname,
        r.start_datetime, r.end_datetime, r.you23_hukuyoutype,
        r.you23_kisyou, r.you23_asa, r.you23_hiru, r.you23_yu, r.you23_minmae,
        r.you5_hms1, r.you5_hms2, r.you5_hms3, r.you5_hms4, r.you5_hms5, r.you5_hms6,
        r.youname = '任意１回量分配用法' AS is_free_split
    FROM tbl_order_head h
    JOIN tbl_order_rp r
      ON r.kikan_cd = h.kikan_cd AND r.ptid = h.ptid AND r.sinsatuymd = h.sinsatuymd
     AND r.sinsatuid = h.sinsatuid AND r.orderid = h.orderid AND r.orderkbn = h.orderkbn
    JOIN tbl_order_data d
      ON d.kikan_cd = r.kikan_cd AND d.ptid = r.ptid AND d.sinsatuymd = r.sinsatuymd
     AND d.sinsatuid = r.sinsatuid AND d.orderid = r.orderid AND d.orderkbn = r.orderkbn
     AND d.bunpou = r.bunpou
    WHERE h.orderkbn = 8
      AND h.ordered = '1'
      AND (CAST(:ptid AS numeric) IS NULL OR h.ptid = CAST(:ptid AS numeric))
      -- 4000-01-01 は日付を決めずに登録された処方。開始日が無い行は、読み取れないことを示すために残す。
      AND (r.start_datetime IS NULL OR r.start_datetime < DATE '4000-01-01')
),
prescription_timing AS (
    -- 服用タイミングごとの量がある用法。timing_count は量のあるタイミングの数。
    SELECT l.kikan_cd, l.ptid, l.sinsatuymd, l.sinsatuid, l.orderid, l.orderkbn, l.bunpou, l.lno,
           count(*) AS timing_count,
           count(DISTINCT t.amount) AS amount_count,
           string_agg(
               t.label || CASE WHEN t.with_meal THEN COALESCE(
                   CASE l.you23_hukuyoutype WHEN 1 THEN '食前' WHEN 2 THEN '食間' WHEN 3 THEN '食後' WHEN 4 THEN '食直前' END, '')
                   ELSE '' END
               || ' ' || regexp_replace(regexp_replace(
                      round(l.suryo * t.amount / s.total, 3)::text, '(\.[0-9]*[1-9])0+$', '\1'), '\.0+$', ''),
               '、' ORDER BY t.position) AS breakdown
    FROM prescription_line l
    CROSS JOIN LATERAL (VALUES
        (1, '起床時', false, l.you23_kisyou), (2, '朝', true, l.you23_asa), (3, '昼', true, l.you23_hiru),
        (4, '夕', true, l.you23_yu), (5, '就寝前', false, l.you23_minmae)
    ) AS t(position, label, with_meal, amount)
    CROSS JOIN LATERAL (
        SELECT COALESCE(l.you23_kisyou, 0) + COALESCE(l.you23_asa, 0) + COALESCE(l.you23_hiru, 0)
             + COALESCE(l.you23_yu, 0) + COALESCE(l.you23_minmae, 0) AS total
    ) AS s
    WHERE t.amount > 0
    GROUP BY l.kikan_cd, l.ptid, l.sinsatuymd, l.sinsatuid, l.orderid, l.orderkbn, l.bunpou, l.lno
),
prescription AS (
    SELECT
        l.ptid, l.kikan_cd, l.sinsatuymd, l.sinsatuid, l.orderid, l.orderkbn, l.bunpou, l.lno,
        CASE
            WHEN l.stdkbn = '3' THEN 'as_needed'
            WHEN EXISTS (
                SELECT 1 FROM tbl_yakuzai_wk w
                WHERE w.kikan_cd = l.kikan_cd AND w.ptid = l.ptid AND w.sinsatuymd = l.sinsatuymd
                  AND w.sinsatuid = l.sinsatuid AND w.orderid = l.orderid AND w.orderkbn = l.orderkbn
                  AND w.bunpou = l.bunpou AND w.teiki_rinji = 1
            ) THEN 'temporary'
            ELSE 'regular'
        END AS category,
        l.odname AS drug_name,
        regexp_replace(regexp_replace(l.suryo::text, '(\.[0-9]*[1-9])0+$', '\1'), '\.0+$', '') AS amount_text,
        l.suryo_unit AS amount_unit,
        CASE l.stdkbn WHEN '1' THEN 'daily' WHEN '2' THEN 'total' WHEN '3' THEN 'per_use' END AS amount_kind,
        CASE WHEN l.stdkbn = '3' THEN
            regexp_replace(regexp_replace(l.use_kaisuu::text, '(\.[0-9]*[1-9])0+$', '\1'), '\.0+$', '')
        END AS use_count,
        CASE
            WHEN l.is_free_split AND t.timing_count IS NOT NULL THEN
                '1日' || t.timing_count || '回' || COALESCE(
                    ' ' || CASE l.you23_hukuyoutype WHEN 1 THEN '食前' WHEN 2 THEN '食間' WHEN 3 THEN '食後' WHEN 4 THEN '食直前' END, '')
            ELSE l.youname
        END AS usage_text,
        CASE
            WHEN l.youname = '時間指定（均等分割）' THEN
                NULLIF(concat_ws('、',
                    NULLIF(regexp_replace(l.you5_hms1, '^0', ''), ''), NULLIF(regexp_replace(l.you5_hms2, '^0', ''), ''),
                    NULLIF(regexp_replace(l.you5_hms3, '^0', ''), ''), NULLIF(regexp_replace(l.you5_hms4, '^0', ''), ''),
                    NULLIF(regexp_replace(l.you5_hms5, '^0', ''), ''), NULLIF(regexp_replace(l.you5_hms6, '^0', ''), '')), '')
            WHEN l.is_free_split OR t.amount_count > 1 THEN t.breakdown
        END AS dose_breakdown,
        l.start_datetime::date AS start_date,
        -- 終わりの日が記録されていない処方は NULL
        CASE
            WHEN l.end_datetime >= DATE '4000-01-01' THEN NULL
            WHEN l.end_datetime::date < l.start_datetime::date THEN NULL
            WHEN l.stdkbn IN ('2', '3') AND l.end_datetime::date = l.start_datetime::date THEN NULL
            ELSE l.end_datetime::date
        END AS end_date,
        l.start_datetime::text AS start_raw,
        l.end_datetime::text AS end_raw,
        l.stdkbn AS stdkbn_raw,
        CASE WHEN l.is_free_split OR t.amount_count > 1 THEN l.you23_hukuyoutype::text END AS meal_raw,
        CASE WHEN l.stdkbn = '1' THEN l.rp_kaisuu::int END AS days_supplied,
        COALESCE(l.shoho_kbn = 6, false) AS is_brought_in,
        COALESCE(m.is_eye_drops, false) AS is_eye_drops,
        COALESCE(m.is_oral, false) AS is_oral,
        m.yaku_kijun
    FROM prescription_line l
    LEFT JOIN prescription_timing t
      ON t.kikan_cd = l.kikan_cd AND t.ptid = l.ptid AND t.sinsatuymd = l.sinsatuymd AND t.sinsatuid = l.sinsatuid
     AND t.orderid = l.orderid AND t.orderkbn = l.orderkbn AND t.bunpou = l.bunpou AND t.lno = l.lno
    LEFT JOIN prescription_drug m ON m.rece_cd = l.odcode
)
